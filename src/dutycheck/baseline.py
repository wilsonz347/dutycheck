"""Search baseline: predict each test case's code from the most similar earlier ruling.

For each test case, we search past rulings with BM25 (keyword search) using the
case's product description, and take the final code of the best match as the
prediction. If that code equals the importer's proposed code, the baseline
"agrees"; otherwise it "disagrees". The agent will have to beat this.

This file only makes predictions. It reads the agent's inputs
(data/test_set/inputs.csv) and never the answer key. Scoring is done separately
by dutycheck.evaluate.

How leakage is prevented:
- The 200 test rulings are removed from the search corpus.
- Each case can only retrieve rulings published strictly before its own date.
- Word statistics used for scoring (how rare a word is, the average description
  length) are computed from those earlier rulings only. DuckDB's built-in BM25
  computes them over every indexed ruling, including later ones, so we compute
  the score ourselves.

Run it with: uv run python -m dutycheck.baseline
(after dutycheck.rulings and dutycheck.test_set)
"""

import csv
from collections import Counter

import duckdb

from dutycheck.rulings import DATA_DIR, DATABASE_FILE
from dutycheck.test_set import (
    IDS_FILE,
    INPUTS_FILE,
    MIN_DESCRIPTION_LENGTH,
    clean_description,
    format_code,
    read_csv,
)

# The search corpus and its index live in their own file, so the main database
# is never modified by the baseline.
BASELINE_DATABASE_FILE = DATA_DIR / "baseline.duckdb"
PREDICTIONS_FILE = DATA_DIR / "baseline" / "bm25_predictions.csv"

# Standard BM25 settings: K1 limits how much repeating a word helps, B how much
# long descriptions are scaled down.
K1 = 1.2
B = 0.75
TOP_K = 5


# --- Building the search corpus ------------------------------------------------


def build_corpus(db: duckdb.DuckDBPyConnection, test_ruling_ids: set[str]) -> None:
    """Create the `corpus` table: one row per past ruling that can be retrieved.

    Uses the same reliability rules as the test set: exactly one final code and
    no HOLDING section (test_eligible). Descriptions are cleaned with the same
    function as the test inputs, so both sides of the search look alike.
    """
    db.execute(f"attach '{DATABASE_FILE}' as main_db (read_only)")
    rows = db.execute("""
        select r.ruling_id, r.date, r.full_description, min(c.code) as final_code
        from main_db.rulings r
        join main_db.ruling_codes c on c.ruling_id = r.ruling_id and c.role = 'final'
        where r.test_eligible
        group by r.ruling_id, r.date, r.full_description
    """).fetchall()
    db.execute("detach main_db")

    corpus_rows = []
    for ruling_id, date, description, final_code in rows:
        if ruling_id in test_ruling_ids:
            continue  # a test ruling must never be found as its own evidence
        cleaned = clean_description(description or "")
        if len(cleaned) < MIN_DESCRIPTION_LENGTH:
            continue
        corpus_rows.append(
            (ruling_id, date, format_code(final_code.replace(".", "")), cleaned)
        )

    db.execute(
        "create or replace table corpus "
        "(ruling_id varchar, date date, final_code varchar, description varchar)"
    )
    db.executemany("insert into corpus values (?, ?, ?, ?)", corpus_rows)


def build_index(db: duckdb.DuckDBPyConnection) -> None:
    """Build DuckDB's full-text index over the corpus descriptions.

    The index splits each description into words, lowercases them, drops common
    English words ("the", "and") and reduces words to their stem ("gloves" ->
    "glove"). Numbers are dropped; letters inside model codes ("HYP-EBB-1109"
    becomes "hyp", "ebb") are kept as words.
    """
    db.execute("install fts; load fts")
    db.execute(
        "pragma create_fts_index('corpus', 'ruling_id', 'description', "
        "stemmer='porter', stopwords='english', lower=1, strip_accents=1, overwrite=1)"
    )


# --- Searching -------------------------------------------------------------------


# BM25, restricted to rulings published before the cutoff date. For each word in
# the query, a ruling scores higher if it contains the word (more so if the word
# is rare among earlier rulings), with diminishing returns for repeats and a
# penalty for long descriptions. A ruling's score is the sum over query words.
STRICT_BM25_SQL = f"""
with query_terms as (
    -- The query goes through the same word processing as the indexed descriptions.
    select distinct term from fts_main_corpus.analyze_text($query)
),
earlier as (
    select d.docid, d.len, c.ruling_id, c.final_code, c.date
    from fts_main_corpus.docs d
    join corpus c on c.ruling_id = d.name
    where c.date < $cutoff
),
stats as (
    select count(*) as n_docs, avg(len) as avg_len from earlier
),
matches as (
    -- How often each query word appears in each earlier ruling.
    select t.docid, t.termid, count(*) as tf
    from fts_main_corpus.terms t
    join fts_main_corpus.dict w on w.termid = t.termid
    join earlier e on e.docid = t.docid
    where w.term in (select term from query_terms)
    group by t.docid, t.termid
),
doc_freq as (
    -- In how many earlier rulings each query word appears.
    select termid, count(*) as df from matches group by termid
),
scores as (
    -- log10 to match DuckDB's built-in BM25 exactly. The log base only scales
    -- every score by the same factor, so it doesn't change the ranking.
    select m.docid,
           sum(
               log10(1 + (s.n_docs - f.df + 0.5) / (f.df + 0.5))
               * m.tf * ({K1} + 1)
               / (m.tf + {K1} * (1 - {B} + {B} * e.len / s.avg_len))
           ) as score
    from matches m
    join doc_freq f on f.termid = m.termid
    join earlier e on e.docid = m.docid
    cross join stats s
    group by m.docid
)
select e.ruling_id, e.final_code, e.date, s.score
from scores s
join earlier e on e.docid = s.docid
-- Ties go to the more recent ruling, then to the ruling ID, so results are repeatable.
order by s.score desc, e.date desc, e.ruling_id
limit $limit
"""


def search(
    db: duckdb.DuckDBPyConnection, query: str, cutoff_date: str, limit: int = TOP_K
) -> list[tuple]:
    """Return the best-matching rulings published before cutoff_date.

    Each result is (ruling_id, final_code, date, score), best first. An empty
    list means no earlier ruling shares a word with the query.
    """
    return db.execute(
        STRICT_BM25_SQL, {"query": query, "cutoff": cutoff_date, "limit": limit}
    ).fetchall()


# --- Predicting ---------------------------------------------------------------


def majority_code(codes: list[str]) -> str:
    """The most common code; a tie goes to the code that ranked highest."""
    counts = Counter(codes)
    best = max(counts.values())
    return next(code for code in codes if counts[code] == best)


def predict_case(db: duckdb.DuckDBPyConnection, case: dict) -> dict:
    results = search(db, case["cleaned_description"], case["date"])
    codes = [final_code for _, final_code, _, _ in results]
    return {
        "case_id": case["case_id"],
        "predicted_code": codes[0] if codes else "",
        "vote_code": majority_code(codes) if codes else "",
        "top_codes": " ".join(codes),
        "top_ruling_ids": " | ".join(ruling_id for ruling_id, _, _, _ in results),
        "top_scores": " ".join(f"{score:.3f}" for _, _, _, score in results),
    }


def main() -> None:
    test_ruling_ids = {row["ruling_id"] for row in read_csv(IDS_FILE)}
    cases = read_csv(INPUTS_FILE)

    db = duckdb.connect(str(BASELINE_DATABASE_FILE))
    build_corpus(db, test_ruling_ids)
    build_index(db)
    corpus_size = db.execute("select count(*) from corpus").fetchone()[0]
    predictions = [predict_case(db, case) for case in cases]
    db.close()

    PREDICTIONS_FILE.parent.mkdir(parents=True, exist_ok=True)
    with PREDICTIONS_FILE.open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(predictions[0]))
        writer.writeheader()
        writer.writerows(predictions)

    no_match = sum(1 for p in predictions if not p["predicted_code"])
    print(
        f"Corpus: {corpus_size} past rulings. Predictions for {len(predictions)} cases."
    )
    print(f"Cases with no earlier matching ruling: {no_match}")
    print(
        f"Written to {PREDICTIONS_FILE}. Score with: uv run python -m dutycheck.evaluate"
    )


if __name__ == "__main__":
    main()
