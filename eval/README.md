# eval/

Files that define the test set. They hold no answers, so the agent can't
come across them. See section 5 of [docs/PROJECT_GUIDE.md](../docs/PROJECT_GUIDE.md).

| File | What it is |
|---|---|
| `test_set_ids.csv` | The 200 ruling IDs in the test set. This is the official list. |
| `test_set_fingerprint.txt` | A SHA-256 of every case's inputs and answers. The build stops if it no longer matches, so the test set can't change without notice. |
| `excluded_rulings.csv` | Rulings left out after manual review, with the reason for each. |
| `description_edits.csv` | Phrases removed from product descriptions because they hinted at the answer. |

To change the test set on purpose, add rulings to `excluded_rulings.csv`
and run `uv run python -m dutycheck.test_set --refill`, then review the new
cases it lists.
