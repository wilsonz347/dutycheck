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

Run it with: uv run python -m dutycheck.evaluate
"""

import argparse
from pathlib import Path

from dutycheck.baseline import PREDICTIONS_FILE
from dutycheck.test_set import ANSWER_KEY_FILE, EVAL_DIR, read_csv

RESULTS_DIR = EVAL_DIR / "results"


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


def format_report(name: str, results: dict[str, dict]) -> str:
    """A Markdown table of the results, one column per group."""
    counts = " | ".join(str(results[g]["cases"]) for g in ("agree", "disagree", "all"))
    lines = [
        f"# {name}",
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
    args = parser.parse_args()

    results = evaluate(read_csv(Path(args.predictions)), read_csv(ANSWER_KEY_FILE))
    report = format_report(args.name, results)
    print(report)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(report)
    print(f"Written to {output}")


if __name__ == "__main__":
    main()
