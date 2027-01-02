# eval/

Files that define the test set. They hold no answers, so the agent can't
come across them. See section 5 of [docs/PROJECT_GUIDE.md](../docs/PROJECT_GUIDE.md).

| File | What it is |
|---|---|
| `test_set_ids.csv` | The 200 ruling IDs in the test set. This is the official list. |
| `test_set_fingerprint.txt` | A SHA-256 of every case's inputs and answers. The build stops if it no longer matches, so the test set can't change without notice. |
| `excluded_rulings.csv` | Rulings left out after manual review, with the reason for each. |
| `description_edits.csv` | Phrases removed from product descriptions because they hinted at the answer. |
| `results/` | Summary scores for each method (e.g. `bm25_baseline.md`), by group only, on all 200 cases and on the 177 whose answer still exists in the 2027 schedule. Also `test_set_hts_2027_basic_check.md`, counting which test codes still exist. Per-case predictions stay in `data/`, since they reveal answers. |

## The test set is frozen

Every case was reviewed by hand, so the test set should only change on
purpose. `uv run python -m dutycheck.test_set` rebuilds exactly the listed
cases and never changes these files.

If that build stops with a mismatch, something upstream changed (usually the
extraction rules in `rulings.py`). Don't accept it straight away: compare
`data/test_set/audit_changed.csv` with the reviewed `data/test_set/audit.csv`
first.

## Changing the test set on purpose

1. Add the rulings to remove to `excluded_rulings.csv`, with a reason.
2. Run `uv run python -m dutycheck.test_set --refill`. It keeps every other
   case, fills the gaps, and rewrites `test_set_ids.csv` and
   `test_set_fingerprint.txt`. It prints every case it added, removed or
   changed.
3. Review the new cases in `data/test_set/audit.csv` against their original
   ruling letters.
4. Commit `excluded_rulings.csv`, `test_set_ids.csv` and
   `test_set_fingerprint.txt` together, so the reviewed list and its
   fingerprint always match.
