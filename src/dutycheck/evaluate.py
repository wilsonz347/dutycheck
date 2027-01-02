"""Score predictions against the test set's answer key.

This is the only code that reads the answer key. Prediction code (the baseline
now, the agent later) writes a predictions file, and this module compares it
with what Customs decided.

A predictions file has one row per case_id with:
  predicted_code - the single predicted code (empty if there was no prediction)
  vote_code      - optional: the majority-vote code among the top results
  top_codes      - optional: the codes of the top results, separated by spaces

Verdict: "agree" if the predicted code equals the importer's proposed code (all
10 digits), otherwise "disagree". A case with no prediction counts as wrong.

Results are reported separately for agree and disagree cases. The test set is
half and half by design, so a pooled number would hide how each group does.

Results are reported twice: on all 200 cases, and on the cases whose answer
code still exists in the current tariff schedule (loaded by dutycheck.hts).
The test answers are the codes Customs gave at the time; some have since been
renumbered, and an agent checking codes against today's schedule could never
give them.

Run it with: uv run python -m dutycheck.evaluate
To summarise which test answers still exist in the schedule:
    uv run python -m dutycheck.evaluate --check-schedule
"""

import argparse
from pathlib import Path

import duckdb

from dutycheck.baseline import PREDICTIONS_FILE
from dutycheck.hts import CURRENT_EDITION
from dutycheck.rulings import DATABASE_FILE
from dutycheck.test_set import ANSWER_KEY_FILE, EVAL_DIR, read_csv

RESULTS_DIR = EVAL_DIR / "results"
SCHEDULE_CHECK_FILE = RESULTS_DIR / f"test_set_hts_{CURRENT_EDITION}_check.md"


def verdict(predicted_code: str, proposed_code: str) -> str | None:
    """Return "agree" or "disagree", or None if nothing was predicted."""
    if not predicted_code:
        return None
    return "agree" if predicted_code == proposed_code else "disagree"


def group_metrics(cases: list[dict]) -> dict:
    """Metrics for one group of cases, each joined with its prediction."""
    n = len(cases)

    def rate(count: int) -> float:
        return count / n if n else 0.0

    return {
        "cases": n,
        "verdict_accuracy": rate(
            sum(
                verdict(c["predicted_code"], c["proposed_code"]) == c["group"]
                for c in cases
            )
        ),
        "correct_code": rate(
            sum(c["predicted_code"] == c["final_code"] for c in cases)
        ),
        "hit_at_5": rate(sum(c["final_code"] in c["top_codes"].split() for c in cases)),
        "vote_verdict_accuracy": rate(
            sum(
                verdict(c["vote_code"], c["proposed_code"]) == c["group"] for c in cases
            )
        ),
        "vote_correct_code": rate(
            sum(c["vote_code"] == c["final_code"] for c in cases)
        ),
        "no_prediction": sum(not c["predicted_code"] for c in cases),
    }


def evaluate(predictions: list[dict], answer_key: list[dict]) -> dict[str, dict]:
    """Return metrics for the agree group, the disagree group, and both."""
    by_case = {p["case_id"]: p for p in predictions}
    missing = [a["case_id"] for a in answer_key if a["case_id"] not in by_case]
    if missing:
        raise SystemExit(
            f"Predictions are missing {len(missing)} cases, e.g. {missing[:3]}"
        )

    joined = [
        {
            **answer,
            "predicted_code": by_case[answer["case_id"]]["predicted_code"],
            "vote_code": by_case[answer["case_id"]].get("vote_code", ""),
            "top_codes": by_case[answer["case_id"]].get("top_codes", ""),
        }
        for answer in answer_key
    ]
    results = {
        group: group_metrics([c for c in joined if c["group"] == group])
        for group in ("agree", "disagree")
    }
    results["all"] = group_metrics(joined)
    # Balanced accuracy: the average of the two groups, so always answering
    # "disagree" (or always "agree") scores 50%.
    results["all"]["balanced_verdict_accuracy"] = (
        results["agree"]["verdict_accuracy"] + results["disagree"]["verdict_accuracy"]
    ) / 2
    return results


ROW_LABELS = [
    ("verdict_accuracy", "Verdict accuracy (top-1)"),
    ("correct_code", "Correct code (top-1)"),
    ("hit_at_5", "Correct code in top 5 (hit@5)"),
    ("vote_verdict_accuracy", "Verdict accuracy (top-5 vote)"),
    ("vote_correct_code", "Correct code (top-5 vote)"),
]


def schedule_codes(edition: str = CURRENT_EDITION) -> set[str] | None:
    """All 10-digit codes (digits only) in a loaded schedule edition, or None."""
    if not DATABASE_FILE.exists():
        return None
    try:
        db = duckdb.connect(str(DATABASE_FILE), read_only=True)
    except duckdb.IOException:
        raise SystemExit(
            f"{DATABASE_FILE} is in use by another process. Wait for it to finish."
        )
    try:
        rows = db.execute(
            "select digits from hts_lines where edition = ? and level = 10", [edition]
        ).fetchall()
    except duckdb.CatalogException:  # the schedule hasn't been loaded yet
        return None
    finally:
        db.close()
    return {digits for (digits,) in rows} or None


def still_in_schedule(answer_key: list[dict], codes: set[str]) -> list[dict]:
    """The cases whose answer code exists, all 10 digits, in the schedule."""
    return [a for a in answer_key if a["final_code"].replace(".", "") in codes]


def schedule_check(answer_key: list[dict], codes: set[str]) -> str:
    """A Markdown summary of how many answers and proposals still exist."""
    eight_digit = {code[:8] for code in codes}
    lines = [
        f"# Test set codes in the {CURRENT_EDITION} tariff schedule",
        "",
        "Counts only; no individual cases.",
        "",
        "| Codes | Group | Exact 10-digit code exists | Only its 8-digit code exists | Not in schedule |",
        "|---|---|---:|---:|---:|",
    ]
    for field, label in (
        ("final_code", "Customs' answers"),
        ("proposed_code", "Proposals"),
    ):
        for group in ("agree", "disagree"):
            digits = [
                a[field].replace(".", "") for a in answer_key if a["group"] == group
            ]
            exact = sum(d in codes for d in digits)
            only_8 = sum(d not in codes and d[:8] in eight_digit for d in digits)
            missing = len(digits) - exact - only_8
            lines.append(f"| {label} | {group} | {exact} | {only_8} | {missing} |")
    return "\n".join(lines) + "\n"


def format_report(name: str, results: dict[str, dict], heading: str = "#") -> str:
    """A Markdown table of the results, one column per group."""
    counts = " | ".join(str(results[g]["cases"]) for g in ("agree", "disagree", "all"))
    lines = [
        f"{heading} {name}",
        "",
        "| Metric | Agree | Disagree | All |",
        "|---|---:|---:|---:|",
        f"| Cases | {counts} |",
    ]
    for key, label in ROW_LABELS:
        cells = " | ".join(
            f"{results[g][key]:.1%}" for g in ("agree", "disagree", "all")
        )
        lines.append(f"| {label} | {cells} |")
    lines.append(
        f"| No prediction | {results['agree']['no_prediction']} "
        f"| {results['disagree']['no_prediction']} | {results['all']['no_prediction']} |"
    )
    balanced = results["all"]["balanced_verdict_accuracy"]
    note = "Always answering the same verdict scores 50%."
    lines += ["", f"Balanced verdict accuracy (top-1): {balanced:.1%}. {note}", ""]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Score predictions on the test set.")
    parser.add_argument(
        "predictions",
        nargs="?",
        default=str(PREDICTIONS_FILE),
        help="Predictions CSV (default: the BM25 baseline).",
    )
    parser.add_argument("--name", default="BM25 search baseline")
    parser.add_argument("--output", default=str(RESULTS_DIR / "bm25_baseline.md"))
    parser.add_argument(
        "--check-schedule",
        action="store_true",
        help="Only summarise which test codes still exist in the current schedule.",
    )
    args = parser.parse_args()

    answer_key = read_csv(ANSWER_KEY_FILE)
    codes = schedule_codes()

    if args.check_schedule:
        if codes is None:
            raise SystemExit("Load the schedule first: uv run python -m dutycheck.hts")
        summary = schedule_check(answer_key, codes)
        print(summary)
        SCHEDULE_CHECK_FILE.parent.mkdir(parents=True, exist_ok=True)
        SCHEDULE_CHECK_FILE.write_text(summary)
        print(f"Written to {SCHEDULE_CHECK_FILE}")
        return

    predictions = read_csv(Path(args.predictions))
    report = format_report(args.name, evaluate(predictions, answer_key))
    if codes is None:
        report += "\n(Schedule not loaded, so no results for still-valid cases.)\n"
    else:
        valid = still_in_schedule(answer_key, codes)
        report += "\n" + format_report(
            f"Cases whose answer still exists in the {CURRENT_EDITION} schedule",
            evaluate(predictions, valid),
            heading="##",
        )
    print(report)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(report)
    print(f"Written to {output}")


if __name__ == "__main__":
    main()
