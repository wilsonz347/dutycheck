"""Tests for the BM25 search baseline and the evaluation metrics."""

import duckdb
import pytest

from dutycheck.baseline import build_index, majority_code, search
from dutycheck.evaluate import evaluate, schedule_check, still_in_schedule, verdict

CORPUS = [
    ("NY A1", "2019-05-01", "4203.29.0000", "Leather ski gloves with insulated lining"),
    (
        "NY A2",
        "2020-03-01",
        "6116.10.7520",
        "Knit gloves coated with plastic for gardening",
    ),
    ("NY A3", "2021-07-01", "9503.00.0073", "Plastic toy car for children with wheels"),
    (
        "NY A4",
        "2022-02-01",
        "4203.21.6000",
        "Insulated leather gloves designed for skiing",
    ),
    ("NY A5", "2023-09-01", "9503.00.0073", "Plush toy bear for children"),
]


@pytest.fixture
def db():
    connection = duckdb.connect()
    connection.execute(
        "create table corpus "
        "(ruling_id varchar, date date, final_code varchar, description varchar)"
    )
    connection.executemany("insert into corpus values (?, ?, ?, ?)", CORPUS)
    build_index(connection)
    return connection


def test_scores_match_duckdb_bm25_when_nothing_is_filtered(db):
    # With a cutoff after every ruling, our strict scoring must give exactly the
    # same scores as DuckDB's built-in BM25.
    ours = {
        rid: score
        for rid, _, _, score in search(db, "insulated leather gloves", "2099-01-01")
    }
    builtin = dict(
        db.execute(
            "select ruling_id, fts_main_corpus.match_bm25(ruling_id, 'insulated leather gloves') "
            "from corpus where fts_main_corpus.match_bm25(ruling_id, 'insulated leather gloves') "
            "is not null"
        ).fetchall()
    )
    assert ours.keys() == builtin.keys()
    for ruling_id, score in builtin.items():
        assert ours[ruling_id] == pytest.approx(score)


def test_only_earlier_rulings_are_returned(db):
    results = search(db, "insulated leather gloves skiing", "2022-02-01")
    # NY A4 is dated exactly on the cutoff, so it is excluded (strictly earlier only).
    assert [rid for rid, *_ in results] == ["NY A1", "NY A2"]


def test_later_rulings_do_not_change_scores(db):
    before = search(db, "toy for children", "2022-01-01")
    db.execute(
        "insert into corpus values ('NY A6', '2024-01-01', '9503.00.0073', "
        "'Toy toy toy for children children')"
    )
    build_index(db)
    after = search(db, "toy for children", "2022-01-01")
    assert after == before


def test_no_shared_words_gives_no_results(db):
    assert search(db, "hydraulic excavator bucket", "2099-01-01") == []


def test_majority_code_tie_goes_to_higher_rank():
    assert majority_code(["b", "a", "a", "b", "c"]) == "b"
    assert majority_code(["c", "a", "a"]) == "a"


def test_verdict():
    assert verdict("8302.49.6055", "8302.49.6055") == "agree"
    assert verdict("8302.49.6000", "8302.49.6055") == "disagree"
    assert verdict("", "8302.49.6055") is None


def test_evaluate_reports_each_group():
    answers = [
        {
            "case_id": "c1",
            "group": "agree",
            "proposed_code": "1111.11.1111",
            "final_code": "1111.11.1111",
        },
        {
            "case_id": "c2",
            "group": "disagree",
            "proposed_code": "2222.22.2222",
            "final_code": "3333.33.3333",
        },
        {
            "case_id": "c3",
            "group": "disagree",
            "proposed_code": "4444.44.4444",
            "final_code": "5555.55.5555",
        },
    ]
    predictions = [
        # Right verdict and right code.
        {
            "case_id": "c1",
            "predicted_code": "1111.11.1111",
            "vote_code": "1111.11.1111",
            "top_codes": "1111.11.1111",
        },
        # Right verdict (disagrees) but wrong code; the right code is in the top 5.
        {
            "case_id": "c2",
            "predicted_code": "9999.99.9999",
            "vote_code": "3333.33.3333",
            "top_codes": "9999.99.9999 3333.33.3333",
        },
        # No prediction at all: counts as wrong.
        {"case_id": "c3", "predicted_code": "", "vote_code": "", "top_codes": ""},
    ]
    results = evaluate(predictions, answers)
    assert results["agree"]["verdict_accuracy"] == 1.0
    assert results["disagree"]["verdict_accuracy"] == 0.5
    assert results["disagree"]["correct_code"] == 0.0
    assert results["disagree"]["hit_at_5"] == 0.5
    assert results["disagree"]["vote_correct_code"] == 0.5
    assert results["disagree"]["no_prediction"] == 1
    assert results["all"]["balanced_verdict_accuracy"] == 0.75


def test_missing_predictions_stop_evaluation():
    answers = [
        {"case_id": "c1", "group": "agree", "proposed_code": "1", "final_code": "1"}
    ]
    with pytest.raises(SystemExit):
        evaluate([], answers)


def test_still_in_schedule_keeps_only_existing_answers():
    answers = [
        {
            "case_id": "c1",
            "group": "agree",
            "proposed_code": "3824.99.3900",
            "final_code": "3824.99.3900",
        },
        {
            "case_id": "c2",
            "group": "agree",
            "proposed_code": "9503.00.0073",
            "final_code": "9503.00.0073",
        },
    ]
    # 3824.99.3900 was split into 3824.99.39.10 and .90 in the 2027 schedule.
    codes = {"3824993910", "3824993990", "9503000073"}
    assert [a["case_id"] for a in still_in_schedule(answers, codes)] == ["c2"]


def test_schedule_check_counts_each_category():
    answers = [
        {
            "case_id": "c1",
            "group": "agree",
            "proposed_code": "3824.99.3900",
            "final_code": "3824.99.3900",
        },
        {
            "case_id": "c2",
            "group": "agree",
            "proposed_code": "9503.00.0073",
            "final_code": "9503.00.0073",
        },
        {
            "case_id": "c3",
            "group": "disagree",
            "proposed_code": "1111.11.1111",
            "final_code": "2106.90.9898",
        },
    ]
    report = schedule_check(answers, {"3824993910", "9503000073", "2106909971"})
    assert "| Customs' answers | agree | 1 | 1 | 0 |" in report
    assert "| Customs' answers | disagree | 0 | 0 | 1 |" in report
    assert "| Proposals | disagree | 0 | 0 | 1 |" in report
