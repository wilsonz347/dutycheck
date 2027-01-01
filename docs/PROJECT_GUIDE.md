# DutyCheck Project Guide

A guide to how DutyCheck works. Updated as each major component is built.

## 1. What DutyCheck does

Every product imported into the U.S. is assigned a tariff code (an HTS code, such
as `7013.99.1000`), which sets the duty owed. A wrong code can mean overpaying, or
underpaying and facing penalties.

DutyCheck takes a product description and a proposed tariff code, compares them
with past U.S. Customs rulings, and recommends one of four verdicts:

- **agree**: the rulings support the proposed code.
- **disagree**: the rulings point to a different code.
- **need information**: the description is too vague to decide.
- **escalate**: the case needs an expert.

A person approves every verdict.

## 2. Overview

```
  Data sources                Database (DuckDB)           Agent
  ────────────                ─────────────────           ─────
  Customs rulings  ──────▶  rulings, ruling_codes  ──┐
  Tariff schedule  ──────▶  hts (planned)          ──┼──▶  searches rulings,
  Yearly duty rates ─────▶  duty_rates (planned)   ──┘     asks the local model,
                                                           returns a verdict
                                                              │
                                                              ▼
                                                       person approves
```

| Component | Status |
|---|---|
| Rulings pipeline (`src/dutycheck/rulings.py`) | Built |
| Tariff schedule and duty rates pipelines | Planned |
| Test set and search baseline | Planned |
| Agent loop, verification, API and demo | Planned |

## 3. Background

- **Tariff code (HTS code).** The first 4 digits are the heading, a broad group
  such as glassware. Each extra pair of digits narrows it down. The legal code is
  8 digits; 10 digits adds a statistical breakdown.
- **Customs ruling.** A letter in which Customs tells an importer which code
  applies to their product. We use rulings both as evidence and as the answer key
  for testing.
- **NY and HQ rulings.** NY rulings come from the New York office and are usually
  short. HQ rulings come from headquarters and often review or revoke earlier
  rulings.
- **Chapter 99 codes.** Codes starting with `99` add extra duties, for example on
  some goods from China. They are reported alongside the product's code, never
  instead of it.
- **DuckDB.** A database that runs inside Python and is stored as one file,
  `data/dutycheck.duckdb`. It runs SQL on large files quickly without a server.
- **Local model.** The agent uses Qwen3.5-9B, run on this Mac through Ollama, so no
  data is sent to an outside service.

## 4. Rulings pipeline (`src/dutycheck/rulings.py`)

### Purpose

Turns the raw rulings file into two tables that later steps rely on. The test set
is drawn from rulings with one clear answer, and the agent searches the same
tables for evidence.

Run with `uv run python -m dutycheck.rulings`.

### Source data

The official source, Customs' CROSS website, blocks scripted downloads, so we use
an unofficial copy hosted on Hugging Face. Its known problems, and how the
pipeline handles them:

| Problem | Handling |
|---|---|
| The `hts_code` column is unreliable | Codes are read from the letter text |
| Ruling numbers before 2022 are often wrong | Those rulings are kept but marked not citable |
| Some rows have no letter text | Dropped |
| No stated license | Downloaded by the script, never committed to git |

### Steps

1. **Download and verify.** Downloads the file into `data/` and checks its SHA-256
   checksum. If it doesn't match the expected value, the script stops.
2. **Load the letters.** Adds one row per ruling to the `rulings` table, with the
   letter text unchanged. Rulings from 2022 onward get `safe_to_cite = true`.
3. **Extract codes.** Regex patterns find every tariff code in each letter, and
   fixed rules assign each code a role (below). Results go in `ruling_codes`.
4. **Mark the test set.** Sets `test_eligible = true` for rulings with one clear
   answer.

### Terms

- **Checksum (SHA-256).** A 64-character value computed from a file's contents.
  Any change to the file produces a different value, so it confirms we are using
  the same data every time.
- **Pinned revision.** The download URL points to one fixed version of the
  dataset, so later edits by its owner don't affect us.
- **Regex.** A text pattern. For example, "4 digits, a dot, 2 digits" matches the
  start of a tariff code.

### Code roles

Customs states its decision in a standard sentence, for example: "The applicable
subheading for the glass globe will be 7013.99.1000." Roles are assigned from that
wording:

| Role | Rule |
|---|---|
| `final` | Appears in the "applicable subheading ... will be" sentence and has 8 or 10 digits |
| `proposed` | Appears in a sentence such as "you suggest classification under ..." |
| `other` | Starts with `99` |
| `unknown` | None of the above |

Letters that revoke an earlier ruling quote it, including its old "will be"
sentence. In those letters, only statements after the HOLDING section, where the
new decision appears, count as final.

### Test set criteria

A ruling is test-eligible if it has:

- **Exactly one final code.** Letters that cover several products have several
  answers, and letters without a final code have none.
- **No HOLDING section.** In these letters, mostly HQ rulings, codes quoted from
  older rulings can be mistaken for the answer.

Rulings that aren't test-eligible stay in the database and can still be used as
evidence.

### Output tables

| Table | One row per | Main columns |
|---|---|---|
| `rulings` | ruling letter | `ruling_id`, `date`, `short_product_description`, `original_ruling_text`, `safe_to_cite`, `test_eligible` |
| `ruling_codes` | code found in a letter | `ruling_id`, `code`, `role` |

### Design decisions

- **Rules instead of a model for extracting answers.** Rules give the same result
  on every run, can be tested, and keep the answer key independent of the model
  being evaluated. Unusual wordings are missed and labelled `unknown`.
- **Columns that reveal the answer are removed.** `hts_code` and `reasoning` are
  dropped. Other description columns can also mention the code, so each field is
  checked before the model sees it.
- **Unclear codes are labelled unknown.** A wrong answer in the test set would
  skew every score; a missing one only makes the test set slightly smaller.

### Tests

`tests/test_rulings.py` checks code extraction on excerpts of real letters: a
single code, several codes, a rejected importer suggestion, chapter 99 codes, no
code, a revocation, a mistyped code, and alternative wordings. Run `uv run pytest`.

## 5. Planned components

- **Test set and search baseline.** Split rulings into a test set and a search
  set so no test ruling is used as its own evidence. Then measure how often the
  most similar past ruling has the right code. The agent should beat this score.
- **Tariff schedule and duty rates.** Load the official code list and yearly duty
  rates from USITC.
- **Agent loop.** Search the rulings, send 3 to 5 short passages to the local
  model, and return a verdict.
