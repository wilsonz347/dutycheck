"""Tests for embedding search. None of them need Ollama running."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import duckdb
import pytest

from dutycheck.embedding_search import (
    EMBEDDING_SIZE,
    check_vector_size,
    request_embeddings,
    search,
    update_embeddings,
)

MODEL = "test-model"


def unit_vector(position: int) -> list[float]:
    """A vector of length 1 pointing along one direction."""
    vector = [0.0] * EMBEDDING_SIZE
    vector[position] = 1.0
    return vector


def fake_embed(texts: list[str], model: str) -> list[list[float]]:
    # Texts mentioning gloves point one way, everything else another way.
    return [unit_vector(0 if "glove" in text else 1) for text in texts]


@pytest.fixture
def db():
    connection = duckdb.connect()
    connection.execute(
        "create table corpus "
        "(ruling_id varchar, date date, final_code varchar, description varchar)"
    )
    connection.executemany(
        "insert into corpus values (?, ?, ?, ?)",
        [
            ("NY A1", "2019-05-01", "4203.29.0000", "Leather ski gloves"),
            ("NY A2", "2021-03-01", "6116.10.7520", "Knit gloves for gardening"),
            ("NY A3", "2021-07-01", "9503.00.0073", "Plastic toy car"),
            ("NY A4", "2023-02-01", "4203.21.6000", "Insulated gloves for skiing"),
        ],
    )
    update_embeddings(connection, MODEL, embed=fake_embed)
    return connection


def test_only_earlier_rulings_are_returned(db):
    results = search(db, unit_vector(0), MODEL, "2023-02-01")
    # NY A4 is on the cutoff date, so it's excluded (strictly earlier only).
    assert "NY A4" not in [ruling_id for ruling_id, *_ in results]


def test_ties_go_to_the_more_recent_ruling(db):
    # NY A1 and NY A2 are equally similar; the more recent one comes first.
    results = search(db, unit_vector(0), MODEL, "2022-01-01", limit=2)
    assert [ruling_id for ruling_id, *_ in results] == ["NY A2", "NY A1"]


def test_most_similar_ruling_comes_first(db):
    results = search(db, unit_vector(1), MODEL, "2099-01-01", limit=1)
    assert results[0][0] == "NY A3"


def test_saved_embeddings_are_reused(db):
    assert update_embeddings(db, MODEL, embed=fake_embed) == 0


def test_changed_description_is_embedded_again(db):
    db.execute(
        "update corpus set description = 'Plastic toy truck' where ruling_id = 'NY A3'"
    )
    assert update_embeddings(db, MODEL, embed=fake_embed) == 1
    count = db.execute(
        "select count(*) from embeddings where ruling_id = 'NY A3'"
    ).fetchone()[0]
    assert count == 1


class FakeOllama(BaseHTTPRequestHandler):
    """Answers like Ollama's /api/embed, with a short vector per input text."""

    drop_one = False

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        vectors = [[float(len(text))] for text in body["input"]]
        if FakeOllama.drop_one:
            vectors = vectors[:-1]
        payload = json.dumps({"model": body["model"], "embeddings": vectors}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


@pytest.fixture
def fake_ollama_url():
    server = HTTPServer(("127.0.0.1", 0), FakeOllama)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/api/embed"
    server.shutdown()
    FakeOllama.drop_one = False


def test_request_embeddings_returns_one_vector_per_text(fake_ollama_url):
    assert request_embeddings(["ab", "abcd"], MODEL, url=fake_ollama_url) == [
        [2.0],
        [4.0],
    ]


def test_wrong_number_of_embeddings_stops(fake_ollama_url):
    FakeOllama.drop_one = True
    with pytest.raises(SystemExit):
        request_embeddings(["ab", "abcd"], MODEL, url=fake_ollama_url)


def test_unreachable_ollama_stops():
    with pytest.raises(SystemExit):
        request_embeddings(["ab"], MODEL, url="http://127.0.0.1:9/api/embed")


def test_wrong_vector_size_stops():
    with pytest.raises(SystemExit):
        check_vector_size([[0.1, 0.2]], MODEL)


class FakeOllamaError(BaseHTTPRequestHandler):
    """Answers like Ollama does when the model hasn't been downloaded."""

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(404)
        self.end_headers()
        self.wfile.write(b'{"error":"model \\"test-model\\" not found"}')

    def log_message(self, *args):
        pass


def test_ollama_error_reply_is_reported(capsys):
    server = HTTPServer(("127.0.0.1", 0), FakeOllamaError)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with pytest.raises(SystemExit, match="not found"):
            request_embeddings(
                ["ab"], MODEL, url=f"http://127.0.0.1:{server.server_port}/api/embed"
            )
    finally:
        server.shutdown()
