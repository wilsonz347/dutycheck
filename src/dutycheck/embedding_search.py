"""Embedding search: the same experiment as the BM25 baseline, with semantic search.

Each description is turned into an embedding: a list of 1,024 numbers that
captures its meaning, so "sofa" and "couch" end up close together even though
they share no words. For each test case, we embed its description and find the
earlier ruling whose embedding is most similar, then predict that ruling's code.

Everything else is the same as the BM25 baseline, so the two can be compared
fairly: the same corpus (built by baseline.build_corpus), the same description
cleaning, the same rule that only rulings dated strictly before a case can be
retrieved, the same tie-breaking, and the same scoring (dutycheck.evaluate).
This file reads only the agent's inputs, never the answer key.

The model runs locally through Ollama (the Ollama app must be open). Its name
is set in pyproject.toml under [tool.dutycheck].

Run it with: uv run python -m dutycheck.embedding_search
Embedding the whole corpus takes a while the first time; the vectors are saved
and reused after that.
"""

import csv
import hashlib
import json
import tomllib
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

import duckdb

from dutycheck.baseline import TOP_K, build_corpus, majority_code
from dutycheck.rulings import DATA_DIR
from dutycheck.test_set import IDS_FILE, INPUTS_FILE, read_csv

PYPROJECT_FILE = Path(__file__).resolve().parents[2] / "pyproject.toml"
EMBEDDINGS_DATABASE_FILE = DATA_DIR / "embeddings.duckdb"
OLLAMA_URL = "http://localhost:11434/api/embed"
# How many numbers each embedding has. This is fixed by the model
# (qwen3-embedding:0.6b gives 1,024); a different model may need a new value.
EMBEDDING_SIZE = 1024
BATCH_SIZE = 64

# Qwen3 embedding models expect a task instruction on the query side only.
# Past rulings are embedded as plain text.
QUERY_INSTRUCTION = (
    "Instruct: Given a product description, retrieve U.S. Customs rulings "
    "for the most similar products\nQuery:"
)


def embedding_model() -> str:
    """The model name from pyproject.toml, so models can be swapped without code changes."""
    with PYPROJECT_FILE.open("rb") as file:
        return tomllib.load(file)["tool"]["dutycheck"]["embedding_model"]


def request_embeddings(
    texts: list[str], model: str, url: str = OLLAMA_URL
) -> list[list[float]]:
    """Ask the local Ollama server for one embedding per text."""
    body = json.dumps({"model": model, "input": texts}).encode()
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=600) as response:
            embeddings = json.load(response).get("embeddings")
    # HTTPError is checked first: it means Ollama answered with an error, such
    # as "model not found" when the model hasn't been downloaded.
    except urllib.error.HTTPError as error:
        raise SystemExit(f"Ollama returned an error: {error.read().decode()[:300]}")
    except urllib.error.URLError as error:
        raise SystemExit(
            f"Can't reach Ollama at {url}. Is the Ollama app open? ({error})"
        )
    except TimeoutError:
        raise SystemExit(f"Ollama took too long to answer ({len(texts)} texts).")
    if embeddings is None:
        raise SystemExit("Ollama's reply had no embeddings.")
    if len(embeddings) != len(texts):
        raise SystemExit(
            f"Ollama returned {len(embeddings)} embeddings for {len(texts)} texts."
        )
    return embeddings


def check_vector_size(vectors: list[list[float]], model: str) -> None:
    """Stop with a clear message if the model's vectors don't fit the table."""
    if vectors and len(vectors[0]) != EMBEDDING_SIZE:
        raise SystemExit(
            f"{model} makes vectors of size {len(vectors[0])}, but EMBEDDING_SIZE is "
            f"{EMBEDDING_SIZE}. Update EMBEDDING_SIZE in embedding_search.py."
        )


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


# --- Embedding the corpus ------------------------------------------------------


def update_embeddings(
    db: duckdb.DuckDBPyConnection,
    model: str,
    embed: Callable[[list[str], str], list[list[float]]] = request_embeddings,
) -> int:
    """Embed every corpus description that doesn't have a saved embedding yet.

    Saved embeddings are keyed by model and by a hash of the description, so a
    changed description (for example after a cleaning change) is embedded again.
    Progress is saved after every batch, so an interrupted run can continue.
    Returns how many descriptions were embedded.
    """
    db.execute(f"""
        create table if not exists embeddings (
            model varchar, ruling_id varchar, description_hash varchar,
            vector float[{EMBEDDING_SIZE}]
        )
    """)
    corpus = db.execute("select ruling_id, description from corpus").fetchall()
    saved = set(
        db.execute(
            "select ruling_id, description_hash from embeddings where model = ?",
            [model],
        ).fetchall()
    )
    to_embed = [
        (ruling_id, description)
        for ruling_id, description in corpus
        if (ruling_id, text_hash(description)) not in saved
    ]

    for start in range(0, len(to_embed), BATCH_SIZE):
        batch = to_embed[start : start + BATCH_SIZE]
        vectors = embed([description for _, description in batch], model)
        check_vector_size(vectors, model)
        db.execute("begin transaction")
        db.executemany(
            "delete from embeddings where model = ? and ruling_id = ?",
            [(model, ruling_id) for ruling_id, _ in batch],
        )
        db.executemany(
            "insert into embeddings values (?, ?, ?, ?)",
            [
                (model, ruling_id, text_hash(description), vector)
                for (ruling_id, description), vector in zip(batch, vectors)
            ],
        )
        db.execute("commit")
        done = start + len(batch)
        if done % (BATCH_SIZE * 50) < BATCH_SIZE or done == len(to_embed):
            print(f"  embedded {done} of {len(to_embed)}")
    return len(to_embed)


# --- Searching -------------------------------------------------------------------


# Cosine similarity: 1 means the same meaning, around 0 means unrelated. It
# compares direction only, so it works whether or not a model's vectors are
# scaled to length 1 (Ollama's qwen3 vectors are).
SEARCH_SQL = f"""
select c.ruling_id, c.final_code, c.date,
       array_cosine_similarity(e.vector, $query::float[{EMBEDDING_SIZE}]) as score
from corpus c
join embeddings e on e.ruling_id = c.ruling_id and e.model = $model
where c.date < $cutoff
-- Same tie-breaking as BM25: the more recent ruling, then the ruling ID.
order by score desc, c.date desc, c.ruling_id
limit $limit
"""


def search(
    db: duckdb.DuckDBPyConnection,
    query_vector: list[float],
    model: str,
    cutoff_date: str,
    limit: int = TOP_K,
) -> list[tuple]:
    """Return the most similar rulings published before cutoff_date, best first.

    Each result is (ruling_id, final_code, date, score), the same shape as the
    BM25 search, so predictions are made the same way.
    """
    return db.execute(
        SEARCH_SQL,
        {"query": query_vector, "model": model, "cutoff": cutoff_date, "limit": limit},
    ).fetchall()


def predict_case(
    db: duckdb.DuckDBPyConnection, case: dict, model: str, query_vector: list[float]
) -> dict:
    results = search(db, query_vector, model, case["date"])
    codes = [final_code for _, final_code, _, _ in results]
    return {
        "case_id": case["case_id"],
        "predicted_code": codes[0] if codes else "",
        "vote_code": majority_code(codes) if codes else "",
        "top_codes": " ".join(codes),
        "top_ruling_ids": " | ".join(ruling_id for ruling_id, _, _, _ in results),
        "top_scores": " ".join(f"{score:.4f}" for _, _, _, score in results),
    }


def predictions_file(model: str) -> Path:
    safe_name = model.replace(":", "-").replace("/", "-")
    return DATA_DIR / "embedding" / f"{safe_name}_predictions.csv"


def main() -> None:
    model = embedding_model()
    test_ruling_ids = {row["ruling_id"] for row in read_csv(IDS_FILE)}
    cases = read_csv(INPUTS_FILE)

    db = duckdb.connect(str(EMBEDDINGS_DATABASE_FILE))
    build_corpus(db, test_ruling_ids)  # exactly the BM25 corpus
    print(f"Embedding corpus descriptions with {model} (saved ones are reused)...")
    embedded = update_embeddings(db, model)
    print(f"Newly embedded: {embedded}")

    query_vectors = request_embeddings(
        [QUERY_INSTRUCTION + case["cleaned_description"] for case in cases], model
    )
    check_vector_size(query_vectors, model)
    predictions = [
        predict_case(db, case, model, vector)
        for case, vector in zip(cases, query_vectors)
    ]
    db.close()

    output = predictions_file(model)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(predictions[0]))
        writer.writeheader()
        writer.writerows(predictions)

    results_name = output.name.removesuffix("_predictions.csv")
    print(f"Predictions for {len(predictions)} cases written to {output}.")
    print(
        f"Score with: uv run python -m dutycheck.evaluate {output} "
        f'--name "Embedding search ({model})" '
        f"--output eval/results/embedding_{results_name}.md"
    )


if __name__ == "__main__":
    main()
