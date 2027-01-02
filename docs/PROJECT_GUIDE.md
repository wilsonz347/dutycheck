# DutyCheck Project Guide

A guide to how DutyCheck works. Updated as each major component is built.

## 1. What DutyCheck does

Every product imported into the U.S. is assigned a tariff code (an HTS code, such
as `7013.99.1000`), which sets the duty owed. A wrong code can mean overpaying, or
underpaying and facing penalties.

The goal: DutyCheck will take a product description and a proposed tariff code,
compare them with past U.S. Customs rulings, and recommend one of four verdicts:

- **agree**: the rulings support the proposed code.
- **disagree**: the rulings point to a different code.
- **need information**: the description is too vague to decide.
- **escalate**: the case needs an expert.

A person will approve every verdict.

**What exists today** is the data preparation (the rulings database, a reviewed
test set, and the 2027 tariff schedule with general duty rates), plus two search
methods that set the score the agent must beat: keyword search (BM25) and
embedding search. The agent is not built yet. Sections 4 to 8 describe what is
built; section 9 lists what is planned.

## 2. Overview

```mermaid
flowchart LR
  A["Customs rulings<br/>(public copy)"] --> D[("Local database<br/>DuckDB")]
  B["2027 tariff schedule<br/>(USITC)"] --> D
  D --> T["Frozen test set"]
  D --> S["Search<br/>(BM25, embeddings)"]
  T -- "inputs only" --> S
  S --> E["Scoring<br/>evaluate.py"]
  T -- "answer key" --> E
  D -.-> G["Agent<br/>(planned)"]
  G -.-> P["Person approves"]
```

The answer key only ever flows into scoring. Search, and later the agent, see
only the product description, the date and the proposed code.

| Component | Status |
|---|---|
| Rulings pipeline (`src/dutycheck/rulings.py`) | Built |
| Test set (`src/dutycheck/test_set.py`) | Built |
| Tariff schedule and general duty rates (`hts.py`) | Built |
| Search baseline and scoring (`baseline.py`, `evaluate.py`) | Built |
| Embedding search (`embedding_search.py`) | Built |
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
- **Local model (planned).** The agent will use Qwen3.5-9B, run on this Mac
  through Ollama, so no data is sent to an outside service. No code uses it yet.

## 4. Rulings pipeline (`src/dutycheck/rulings.py`)

### Purpose

Turns the raw rulings file into two tables that later steps rely on. The test set
is drawn from rulings with one clear answer, and the planned agent will search
the same tables for evidence.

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

```mermaid
flowchart LR
  F["Download<br/>rulings file"] --> C{"Checksum<br/>matches?"}
  C -- no --> X["Stop"]
  C -- yes --> L["Load letters<br/>(rulings table)"]
  L --> R["Find codes in each letter<br/>and label their role<br/>(ruling_codes table)"]
  R --> M["Mark rulings with<br/>one clear answer<br/>(test_eligible)"]
```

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
| `proposed` | Appears in a sentence where the importer suggests a code ("you suggest", "you have suggested", "you assert", ...) |
| `other` | Starts with `99` |
| `unknown` | None of the above |

Special cases:

- **Importer claims come first.** "You suggest the applicable subheading is X"
  uses Customs' wording, but X is the importer's claim, so it is `proposed`.
- **Customs agreeing.** In "As you suggest, the applicable subheading will be X",
  X is recorded as both `final` and `proposed`.
- **Importer arguing against a code.** In "you suggest that this would not be
  classified under X", X is not a proposal. This only applies when the negation
  is the importer's, coming after their phrase. In "this cannot be classified in
  X, as you suggest", Customs is rejecting the importer's proposal, so X stays
  `proposed`. The negation ends at "but", "rather", "instead", "alternatively" or
  a semicolon: in "should not be classified in X, but rather in Y", Y is the
  proposal.
- **Revocations.** Letters that revoke an earlier ruling quote it, including its
  old "will be" sentence. In letters that say REVOKED or MODIFIED (in capitals),
  only "will be" statements after the last HOLDING heading, where the new
  decision appears, count as final.

### Test-eligible rulings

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
| `rulings` | ruling letter | `ruling_id`, `date`, `short_product_description`, `full_description`, `original_ruling_text`, `safe_to_cite`, `test_eligible` |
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
single code, several codes, a rejected importer suggestion, Customs agreeing with
the importer, chapter 99 codes, no code, a revocation, a mistyped code, and
alternative wordings. Run `uv run pytest`.

## 5. Test set (`src/dutycheck/test_set.py`)

### Purpose

Chooses 200 real cases for measuring the agent once it exists: 100 where Customs
agreed with the importer's proposed code and 100 where it didn't. The agent will
get the product description and the proposed code, and its verdict will be
compared with what Customs decided.

Run with `uv run python -m dutycheck.test_set`, after the rulings pipeline.

### Which rulings can be chosen

A candidate ruling must:

- be test-eligible (section 4) and dated 2022 or later,
- have exactly one importer-proposed code with 10 digits. Chapter 98 codes are
  excluded: they are special duty provisions claimed on top of the product's
  code, not alternatives to it. 8-digit proposals are excluded because Customs'
  answers are almost always 10 digits, so an 8-digit proposal would almost
  always mean "disagree", a shortcut the agent could learn,
- have an answer that doesn't depend on quota limits,
- still have a usable description after cleaning (below).

Each candidate goes into one group:

| Group | Meaning |
|---|---|
| `agree` | Customs' final code is the importer's proposed code |
| `disagree` | Customs chose a different code |

Cases where the two codes differ only in the last two digits are left out. The
duty rate is the same, so they are neither a clean agree nor a clean disagree.

### Sampling

Each group is shuffled with a fixed random seed (`RANDOM_SEED` in the code) and
cases are taken in that order until the group has 100, with a cap on cases per
chapter: 12 for disagree, 13 for agree. The cap stops a few large chapters from
dominating. It is applied to each group separately, because agree cases are
concentrated in a few chapters (machinery, toys, electronics, instruments). The
agree cap is 13 because after manual review removed some agree cases, a cap of 12
only fit 98. Because so few agree cases exist, the agree group is close to all of
them, while the disagree group is a random sample.

Results should be reported separately for each group. The 50/50 split is a design
choice and doesn't reflect how often importers are actually wrong.

### Description cleaning

The agent will see the long product description, because the short one ("powder",
"tool bag") is usually too vague to classify. Sentences that mention
classification ("It is not classified as a bicycle") or point to another ruling
("similar to the product in NY N014655") are removed, along with any tariff code.
The original description is kept in the audit file.

### Manual review

Every case was reviewed by hand using the audit file. Decisions are stored in two
committed files, keyed by ruling ID, and applied each time the script runs:

- `eval/excluded_rulings.csv`: rulings left out, with the reason. Mostly
  near-duplicates, where one importer asked about almost the same product in
  several letters. Keeping all of them would reward the agent for seeing the same
  product several times.
- `eval/description_edits.csv`: phrases to remove or reword in a description,
  such as Customs' conclusions ("not street legal") or tariff wording. If a phrase
  is no longer found, the script stops instead of skipping it.

### Freezing

`eval/test_set_ids.csv` is the official list of test cases. Running the script
rebuilds the files for exactly those cases; it doesn't sample again. This matters
because any change to the extraction rules changes which rulings are candidates,
and sampling again would then pick a different set than the one reviewed.

```mermaid
flowchart TD
  Start["Run test_set"] --> Mode{"--refill?"}
  Mode -- "no (normal run)" --> Load["Rebuild exactly the<br/>listed cases"]
  Load --> Q{"Every listed case<br/>still qualifies?"}
  Q -- no --> Stop1["Stop and name them"]
  Q -- yes --> F{"Fingerprint<br/>matches?"}
  F -- no --> Stop2["Stop, list what changed,<br/>write audit_changed.csv"]
  F -- yes --> W["Write the files<br/>(identical to before)"]
  Mode -- yes --> K["Keep every listed case<br/>that still qualifies"]
  K --> Fill["Fill the gaps in<br/>seeded order"]
  Fill --> Rep["Print every added, removed<br/>or changed case for review"]
```

Two checks stop the script instead of letting the test set change silently:

- **A listed case no longer qualifies**, for example because a rule change means
  its proposal is no longer recognised. The script names the rulings.
- **A case's input or answer changed.** `eval/test_set_fingerprint.txt` holds a
  SHA-256 of every case's description, codes and label. It is one value for the
  whole set, so it reveals nothing about any case, but any change gives a
  different value. The script then lists each changed field (for example
  `group 'agree' -> 'disagree'`) and writes the rebuilt cases to
  `data/test_set/audit_changed.csv`, leaving the reviewed `audit.csv` as it was
  for comparison.

To replace cases on purpose, add them to `eval/excluded_rulings.csv` and run with
`--refill`. It keeps every listed case that still qualifies and fills only the
gaps, taking the next cases in the seeded order. It prints every added, removed
and changed case, which need manual review before the change is committed. It
stops if a kept case changed group and pushed a group over 100 or a chapter over
its cap.

Changes are compared with `data/test_set/audit.csv`, the last version built on
this machine. It isn't in git, so on a fresh clone there is nothing to compare
with and the script says the changes are unknown. `--refill` overwrites
`audit.csv`, so its printed list is the only record of what changed: read it
before committing.

| Command | What it does |
|---|---|
| `uv run python -m dutycheck.test_set` | Rebuild the frozen test set, or stop if it changed |
| `uv run python -m dutycheck.test_set --refill` | Replace excluded or no-longer-qualifying cases, keep the rest |

### Output files

| File | Contents | Committed |
|---|---|---|
| `eval/test_set_ids.csv` | ruling IDs only | Yes |
| `eval/test_set_fingerprint.txt` | SHA-256 of all inputs and answers | Yes |
| `data/test_set/inputs.csv` | what the agent sees: case ID, date, cleaned description, proposed code | No |
| `data/test_set/answer_key.csv` | case ID, ruling ID, group, proposed and final code | No |
| `data/test_set/audit.csv` | everything above plus the source sentences, for manual review | No |

The agent's input file has no ruling ID and no answer. Case IDs (`case_3f9a2c`)
are derived from the ruling ID, so they stay the same when other cases are
swapped, and they look random, so they don't reveal the group. Every code is
written in one format (`8302.49.6055`), so the code's style doesn't reveal the
group either.

The agree/disagree labels are kept out of git so the agent can't come across
them. They are rebuilt from the database by the script. The files in `data/` are
built from the rulings dataset, so they also stay out of git.

### Rules for anything that uses the test set

Both search methods (sections 6 and 7) follow these rules, and the agent must too:

- **Time rule.** For each test case, search may only use rulings published before
  that case's date. An importer can only rely on rulings that already exist.
- **No self-lookup.** The 200 test rulings are removed from the search data
  entirely.
- **Answers are historical.** The answer is the code Customs gave at the time.
  23 of them no longer exist as exact 10-digit codes (most were split or
  renumbered in the last two digits), so results are also reported on the 177
  that still exist in the 2027 schedule (section 8).

### Tests

`tests/test_test_set.py` checks that description cleaning removes a leaking
sentence and stray codes, and that sampling respects the chapter cap and gives the
same result for the same seed. It also checks the freeze: the listed cases survive
a change in the candidates (as after a rule change), a case that no longer
qualifies stops the run, a changed label changes the fingerprint and is named,
refilling replaces only the gap, and a group over 100 stops the run.

## 6. Search baseline and scoring (`baseline.py`, `evaluate.py`)

### Purpose

A simple method to compare the agent against: for each test case, find the most
similar earlier ruling and predict its code. If the agent can't beat this, it
isn't adding anything.

Run, in order, after the test set is built:

```
uv run python -m dutycheck.baseline    # predictions -> data/baseline/bm25_predictions.csv
uv run python -m dutycheck.evaluate    # scores -> eval/results/bm25_baseline.md
```

### How BM25 works

BM25 is keyword search. It scores how well a past ruling's description matches
the test case's description:

- Shared words count, and rare words count more: "thermistor" (in few rulings)
  outweighs "plastic" (in thousands).
- Repeating a word has diminishing returns, and long descriptions are scaled
  down so they don't win just by containing more words.

Words are lowercased, common words ("the", "and") are dropped, and words are
reduced to their stem ("gloves" -> "glove"). Numbers are dropped, but letters
inside model codes are kept as words ("HYP-EBB-1109" becomes "hyp" and "ebb"). DuckDB's full-text extension does this word processing and stores an
index of the words in each description.

### The search corpus

Past rulings that can be retrieved, stored in `data/baseline.duckdb` (built from
the main database, which is never modified):

- Rulings with exactly one final code and no HOLDING section, the same
  reliability rules as the test set. A prediction needs one code per ruling.
- The 200 test rulings are removed.
- Descriptions are cleaned with the same function as the test inputs, so both
  sides of the search are prepared the same way. Pre-2022 rulings are included:
  their numbers can't be cited, but they are valid evidence for a prediction.

### Preventing leakage

- **No self-lookup.** Test rulings are not in the corpus.
- **Time rule.** Each case can only retrieve rulings published strictly before
  its date.
- **Time-correct scoring.** DuckDB's built-in BM25 computes word rarity and
  average description length over every indexed ruling, including later ones.
  `baseline.py` computes BM25 itself, counting only earlier rulings. A test
  checks that its scores equal DuckDB's exactly when no time filter applies.
- **Answers stay out.** `baseline.py` reads only the agent's inputs. The answer
  key is read only by `evaluate.py`.

### Evaluation

The prediction is the top-1 ruling's final code. The verdict is "agree" if it
equals the proposed code (all 10 digits), otherwise "disagree". A case with no
prediction counts as wrong. Every metric is reported for agree and disagree
cases separately:

| Metric | Question it answers |
|---|---|
| Verdict accuracy | Did it give the right verdict? |
| Correct code | Did it find Customs' exact code? For disagree cases, this shows whether it found the right alternative or just disagreed. |
| hit@5 | Is Customs' code among the top 5 results? The agent will read about that many, so this limits what the agent can get right. |
| Top-5 vote | The most common code in the top 5, scored like top-1. |
| Balanced accuracy | The average of the two groups' verdict accuracy. Always giving the same verdict scores 50%. |

`evaluate.py` works on any predictions file with a `case_id` and
`predicted_code`, so the agent will be scored the same way.

### Results

Full tables are in `eval/results/bm25_baseline.md`. The headline:

| | BM25 |
|---|---:|
| Right code as the top result | about 1 in 4 |
| Right code somewhere in the top 5 | about 4 in 10 |
| Balanced verdict accuracy | 58% (50% is the "always the same verdict" level) |

Disagree cases look easy: any wrong code counts as "disagree", even when the
predicted code is also wrong. So the correct-code rate and the top-5 rate are
the better measures of what search actually finds.

Small things that nudge the numbers, none of which changes the picture:

- **8-digit corpus codes.** A few hundred corpus rulings have only an 8-digit
  final code. Under the 10-digit rule these can never match, so they push
  verdicts slightly toward "disagree".
- **Excluded near-duplicates.** Rulings excluded from the test set as
  near-duplicates stay in the corpus and can be retrieved when dated earlier.
  That's fair under the time rule, and rerunning without them left every top
  result the same.
- **Manual edits.** The automatic description cleaning is identical for the
  corpus and the test inputs. The manual edits in `eval/description_edits.csv`
  apply only to test inputs, since they were made while reviewing those cases.

### Tests

`tests/test_baseline.py` checks that scores equal DuckDB's built-in BM25 when
nothing is filtered, that only strictly earlier rulings are returned, that later
rulings don't change scores, the majority vote's tie-breaking, and the metrics
on a small worked example.

## 7. Embedding search (`embedding_search.py`)

### Purpose

The same experiment as the BM25 baseline, with semantic search instead of
keyword search, to see whether matching by meaning finds better evidence.

Run after the test set is built, with the Ollama app open:

```
uv run python -m dutycheck.embedding_search
uv run python -m dutycheck.evaluate data/embedding/qwen3-embedding-0.6b_predictions.csv \
    --name "Embedding search (qwen3-embedding:0.6b)" \
    --output eval/results/embedding_qwen3-embedding-0.6b.md
```

### How it works

An embedding model turns each description into a list of 1,024 numbers that
captures its meaning. Descriptions about similar products get similar lists,
even when they use different words ("sofa" and "couch"). Similarity is measured
with cosine similarity: 1 means the same meaning, around 0 means unrelated.

- **Model:** `qwen3-embedding:0.6b` (639 MB), run locally through Ollama, so no
  data leaves the machine. Its name is set in `pyproject.toml` under
  `[tool.dutycheck]`, so a different model can be tried without changing code.
- **Queries and documents differ slightly.** Qwen3 embedding models expect a
  short task instruction before the query ("retrieve U.S. Customs rulings for
  the most similar products"). Past rulings are embedded as plain text.
- **Embeddings are saved** in `data/embeddings.duckdb`, keyed by model and by a
  hash of the description. Embedding the whole corpus took about 35 minutes on
  an M4 MacBook Air the first time. After that only new or changed descriptions are embedded.

### What stays the same as BM25

For a fair comparison, everything except the search method is shared:

- The corpus is built by the same function (`baseline.build_corpus`), so it has
  the same rulings, the same cleaning, and no test rulings.
- Only rulings dated strictly before a case can be retrieved.
- Ties go to the more recent ruling, then the ruling ID.
- The same top-1 prediction, top-5 vote, and `evaluate.py` metrics.

The time rule is simpler here than for BM25: each ruling's embedding depends
only on its own text, so there are no corpus-wide statistics that later rulings
could affect.

### Results

Embedding search did worse than BM25 on the same cases (full tables in
`eval/results/embedding_qwen3-embedding-0.6b.md`):

| | BM25 | Embeddings |
|---|---:|---:|
| Right code as the top result | 27% | 21% |
| Right code in the top 5 | 44% | 36% |

The gap is unlikely to be chance: on cases where only one method got it right,
BM25 won about three times as often (a sign test puts the chance of a split that
uneven, if both were equally good, at about 2%).

Why: embeddings match the general kind of product, but tariff codes often turn
on specific details. For example, a woven top and a knit top are in different
chapters (62 and 61). BM25 matches the exact word "woven"; the embedding treats
two viscose tops as close. Some BM25 wins are luck, though: a shared phrase like
"100% polyester woven fabric" can pull in an unrelated product with the right
code.

The two methods often find different rulings. Together, the right code is in
the top 5 of at least one of them for about half the cases, more than either
alone, so combining them is a possible next step.

### Caveat

The embedding model was trained on large amounts of public web text, which may
include some published Customs rulings. BM25 learns nothing in advance, so this
could flatter the embedding results slightly. It can't be fully ruled out.

### Tests

`tests/test_embedding_search.py` checks the strict date rule, tie-breaking,
ranking, that saved embeddings are reused and changed descriptions are embedded
again, and the Ollama request (against a fake server, so the tests don't need
Ollama running).

## 8. Tariff schedule and general duty rates (`hts.py`)

### Purpose

The official list of U.S. tariff codes and their general duty rates. The agent
will use it to check that a code exists and to read its legal description and
rate. It is also used to see which test answers are still valid codes today.

Run with `uv run python -m dutycheck.hts`.

### Source and versions

The source is the USITC's Harmonized Tariff Schedule, 2027 Basic Edition, in
JSON (published 1 January 2027). Each edition is pinned to one exact file (URL
and SHA-256 in `EDITIONS` in `hts.py`), and the script stops if the downloaded
file doesn't match. Every row in the database is labelled with its edition.
When USITC publishes a revision, it is added as a new edition alongside the old
one; an existing edition is never silently replaced. The `hts_editions` table
records the checksum each edition was loaded from, and loading an edition from
a different file stops with an error.

The separate USITC DataWeb duty-rate files are not used, because the schedule
already contains the 2027 general rates.

### What is stored

One row per line of the schedule in `hts_lines`, in published order:

| Column | Meaning |
|---|---|
| `code`, `digits`, `level` | The code as published (`6211.43.05.07`), digits only, and 4, 6, 8 or 10 digits. Empty for heading lines such as "Other:". |
| `description` | The line's own text, exactly as published. |
| `description_path` | Every description above it, joined with " > ", including lines without a code. |
| `general_rate_text` | The line's own general rate text, exactly as published (often empty). |
| `applicable_rate_text` | The rate that applies to the code (see below). |
| `rate_kind`, `ad_valorem_percent` | The rate as a number, only where that is certain. "Ad valorem" means a percentage of the goods' value. |

```mermaid
flowchart TD
  H["6211 · Track suits, ski-suits and swimwear; other garments"] --> S["6211.43 · Of man-made fibers"]
  S --> R["6211.43.05 · Recreational performance outerwear<br/>general rate: 16%"]
  R --> N["(no code) · Coveralls, jumpsuits and similar apparel"]
  N --> C["6211.43.05.07 · Other, insulated for cold weather<br/>takes its rate from 6211.43.05"]
```

The hierarchy comes from indentation: a line belongs under the nearest earlier
line with a smaller indent.

### How rates are handled

- **Which rate applies.** Rates are usually set on 8-digit lines; 10-digit codes
  are statistical breakdowns without a rate of their own. A 10-digit code gets
  its 8-digit line's rate only when that line is exactly its own 8-digit code.
  Otherwise the applicable rate is left empty rather than guessed. In the 2027
  edition, every 10-digit code has a rate except `9802.00.91.00`.
- **Converting to numbers.** Only two forms are converted: "Free" (0%) and a plain
  percentage such as "6.5%". Everything else stays as text with no number:
  per-unit rates ("2.2¢/kg"), mixed rates ("46.3¢/kg + 14.9%"), and references
  such as "The duty provided in the applicable subheading". Calculating a duty
  for these needs the quantity, weight or another line, which this table doesn't
  attempt.

### What is not included

DutyCheck compares general duty rates only. These parts of the schedule are
deliberately left out:

- **Special rates (trade agreements).** The "special" column lists lower rates
  for goods that qualify under programs such as USMCA or GSP. Whether a product
  qualifies depends on its origin and paperwork, which DutyCheck doesn't check.
- **Column 2 rates.** The "other" column, for the few countries without normal
  trade relations.
- **Chapter 99 additional duties.** Extra duties, such as Section 301 duties on
  some goods from China, are listed in chapter 99 and added on top of the general
  rate. They depend on the country of origin and change often, so the general
  rate shown is not necessarily the total duty owed.
- **Footnotes.** Notes attached to lines, often pointing to chapter 99.

### Test answers in the 2027 schedule

The test answers are the codes Customs gave at the time, and they stay frozen.
Most (177 of 200) still exist exactly in 2027. Nearly all the others were split
or renumbered in their last two digits; for example, `3824.99.3900` is now
`3824.99.39.10` and `.90`. The counts are in
`eval/results/test_set_hts_2027_basic_check.md`. `evaluate.py` reports every
result twice: on all 200 cases, and on the 177 that still exist. Create the summary with
`uv run python -m dutycheck.evaluate --check-schedule`.

### Tests

`tests/test_hts.py` uses lines copied from the 2027 schedule. It checks the
description path (including lines without a code), rate inheritance from a
code's own 8-digit line, that rates are not taken from a different code, that
original text is kept, which rate forms are converted to numbers, and that
loading one edition leaves other editions untouched.

## 9. Planned components

- **Agent loop.** Search the rulings (BM25, the better of the two methods), check
  the code and its rate against the 2027 schedule, send 3 to 5 short passages to
  the local model, and return one of the four verdicts.
- **Mandatory verification.** Check the agent's answer before it is shown, for
  example that any code it names exists in the schedule.
- **API and demo.** A small API for the agent, and a demo for a person to review
  and approve verdicts.
- **Combined search (optional).** BM25 and embeddings find different rulings:
  together, the right code is in the top 5 for 51% of cases, against 43.5% for
  BM25 alone. Combining them could give the agent better evidence.
