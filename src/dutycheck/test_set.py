"""Choose the test set: 100 "agree" and 100 "disagree" cases from recent rulings.

Each test case is a real ruling where the importer proposed a tariff code:
  agree    - Customs chose the same code the importer proposed.
  disagree - Customs chose a different code.
The agent sees the product description and the importer's proposed code, and
should say whether it agrees. Customs' final code is the answer.

How cases are chosen:
1. Candidates: test-eligible rulings from 2022 onward with exactly one usable
   proposed code (10 digits, not chapter 98 or 99), a usable description,
   and an answer that doesn't depend on quota limits. Cases where the codes
   differ only in the last two digits are left out: the duty rate is the same,
   so they are neither a clean agree nor a clean disagree.
2. Rulings listed in eval/excluded_rulings.csv are skipped. These are decisions
   made in manual review, such as near-duplicate products.
3. Descriptions are cleaned automatically, then the fixes in
   eval/description_edits.csv are applied (also from manual review).
4. Each group is shuffled with a fixed random seed, and cases are taken in that
   order until the group has 100, with at most 13 agree or 12 disagree cases
   per chapter.
   The cap stops a few big chapters (machinery, toys, electronics) from dominating.

Outputs (all in data/test_set/, which git ignores):
  inputs.csv      - what the agent sees: no ruling ID, no answer.
  answer_key.csv  - the answers, kept in a separate file.
  audit.csv       - source sentences and descriptions, for a manual check.
The chosen ruling IDs (and nothing else) are written to eval/test_set_ids.csv,
which is committed so everyone tests on the same cases. The agree/disagree
labels stay out of git, so the agent can't come across them.

Run it with: uv run python -m dutycheck.test_set
"""

import csv
import hashlib
import random
import re
from collections import Counter
from pathlib import Path

import duckdb

from dutycheck.rulings import (
    ANY_CODE_REGEX,
    DATA_DIR,
    DATABASE_FILE,
    FINAL_STATEMENT_REGEX,
    IMPORTER_PROPOSAL_REGEX,
    SENTENCE_BREAK_REGEX,
)

RANDOM_SEED = 20270101
CASES_PER_GROUP = 100
# At most this many cases per chapter in each group. Agree cases are scarce and
# bunched in a few chapters, so after manual review removed some, the agree cap
# had to be 13 to reach 100 cases.
MAX_PER_CHAPTER = {"agree": 13, "disagree": 12}
EARLIEST_DATE = "2022-01-01"
MIN_DESCRIPTION_LENGTH = 40

OUTPUT_DIR = DATA_DIR / "test_set"
EVAL_DIR = Path(__file__).resolve().parents[2] / "eval"
IDS_FILE = EVAL_DIR / "test_set_ids.csv"
EXCLUDED_FILE = EVAL_DIR / "excluded_rulings.csv"
EDITS_FILE = EVAL_DIR / "description_edits.csv"

# Words that point at the classification itself rather than the product, e.g.
# "It is not classified as a bicycle", "falls under heading 8711", or
# "It is similar to the product in NY N014655 ruling".
REVEALING_WORDS_REGEX = re.compile(
    r"""\b(?: classif\w* | HTS\w* | tariff | subheadings? | headings? | chapter \s+ \d+
           | harmonized | GRI | rulings? | (?:NY|HQ) \s+ [A-Z]? \d{5,6} )\b""",
    re.IGNORECASE | re.VERBOSE,
)


def apply_description_edits(ruling_id: str, description: str, edits: list[dict]) -> str:
    """Apply the manual fixes for one ruling. Stops if a fix no longer applies.

    The `find` text is matched against the already-cleaned description (as shown
    in the audit file's cleaned_description column), not the original.

    Stopping matters: if the source text changed, a silently skipped fix could
    put a leaking phrase back into the test set.
    """
    for edit in edits:
        if edit["ruling_id"] != ruling_id:
            continue
        if edit["find"] not in description:
            raise SystemExit(
                f"Description edit for {ruling_id} no longer matches: {edit['find']!r}"
            )
        description = description.replace(edit["find"], edit["replace"])
    return description.strip()


def format_code(digits: str) -> str:
    """Write a code one standard way: 8302.49.6055 (or 8302.49.60 for 8 digits).

    Letters write codes in slightly different styles. If the agent saw those
    styles, it could learn patterns from the formatting instead of the product.
    """
    return f"{digits[:4]}.{digits[4:6]}.{digits[6:]}"


def label_case(proposed_digits: str, final_digits: str) -> str | None:
    """Return "agree", "disagree", or None for cases we leave out.

    Codes that match on the first 8 digits but differ in the last two have the
    same duty rate, so they are neither a clean agree nor a clean disagree.
    """
    if proposed_digits == final_digits:
        return "agree"
    if proposed_digits[:8] == final_digits[:8]:
        return None
    return "disagree"


def clean_description(description: str) -> str:
    """Remove tariff codes and classification language from a product description.

    Sentences that mention classification are dropped whole, and any tariff code
    left over is deleted. Product details (materials, size, use) are kept.
    """
    sentences = re.split(r"(?<=[.!?])\s+", description)
    kept = [s for s in sentences if not REVEALING_WORDS_REGEX.search(s)]
    without_codes = ANY_CODE_REGEX.sub("", " ".join(kept))
    return re.sub(r"\s+", " ", without_codes).strip()


def case_id_for(ruling_id: str) -> str:
    """A short, stable case ID derived from the ruling ID, e.g. "case_3f9a2c".

    Stable so that swapping one case doesn't renumber all the others during
    review. It looks random, so it says nothing about the case's group.
    """
    digest = hashlib.sha256(f"{RANDOM_SEED}:{ruling_id}".encode()).hexdigest()
    return f"case_{digest[:6]}"


def read_csv(path: Path) -> list[dict]:
    with path.open(newline="") as file:
        return list(csv.DictReader(file))


def sample_group(
    candidates: list[dict],
    seed: int,
    max_per_chapter: int,
    excluded_ids: frozenset[str] = frozenset(),
) -> list[dict]:
    """Shuffle the candidates and take them in order, skipping full chapters.

    Candidates are sorted by ruling ID first, so the result depends only on the
    seed and the data, not on the order the database returned them in.
    """
    in_random_order = sorted(candidates, key=lambda case: case["ruling_id"])
    random.Random(seed).shuffle(in_random_order)

    # Excluded rulings are skipped here rather than removed before shuffling.
    # Removing them first would change the shuffle and replace the whole sample,
    # instead of just swapping in the next case for each exclusion.
    chosen = []
    per_chapter = Counter()
    for case in in_random_order:
        if case["ruling_id"] in excluded_ids:
            continue
        if per_chapter[case["chapter"]] < max_per_chapter:
            chosen.append(case)
            per_chapter[case["chapter"]] += 1
        if len(chosen) == CASES_PER_GROUP:
            break
    return chosen


def find_proposal_sentence(letter_text: str, code: str) -> str:
    """Return the first sentence where the importer proposes this code."""
    for sentence in SENTENCE_BREAK_REGEX.split(letter_text):
        if code in sentence and IMPORTER_PROPOSAL_REGEX.search(sentence):
            return sentence.strip()
    return ""


def find_final_statement(letter_text: str, code: str) -> str:
    """Return Customs' "applicable subheading ... will be" statement for this code.

    Matched on the whole letter, the same way the code was extracted, because
    abbreviations like "item no. DC103" can look like a sentence break.
    """
    for match in FINAL_STATEMENT_REGEX.finditer(letter_text):
        if code in match.group(0):
            return match.group(0).strip()
    return ""


def load_candidates(db: duckdb.DuckDBPyConnection, edits: list[dict]) -> list[dict]:
    """Return every ruling that could be a test case, labelled agree or disagree."""
    rows = db.execute(
        r"""
        with final_code as (
            select ruling_id, min(code) as code
            from ruling_codes where role = 'final'
            group by ruling_id
        ),
        proposed_code as (
            -- Only full 10-digit proposals that could be a product's own code.
            -- Final codes are almost always 10 digits, so allowing 8-digit
            -- proposals would mean "8 digits" almost always signals disagree.
            select ruling_id, min(code) as code,
                   count(distinct replace(code, '.', '')) as distinct_proposals
            from ruling_codes
            where role = 'proposed'
              and length(replace(code, '.', '')) = 10
              and left(code, 2) not in ('98', '99')
            group by ruling_id
        )
        select r.ruling_id, r.date, r.full_description, r.original_ruling_text,
               f.code as final_code, p.code as proposed_code
        from rulings r
        join final_code f using (ruling_id)
        join proposed_code p using (ruling_id)
        where r.test_eligible
          and r.date >= ?
          and p.distinct_proposals = 1
          -- Quota-dependent answers have two correct codes, depending on quantity.
          and not regexp_matches(r.original_ruling_text, '(?i)if imported in quantities|quota')
        """,
        [EARLIEST_DATE],
    ).fetchall()

    candidates = []
    for ruling_id, date, description, letter, final_code, proposed_code in rows:
        final_digits = final_code.replace(".", "")
        proposed_digits = proposed_code.replace(".", "")
        group = label_case(proposed_digits, final_digits)
        if group is None:
            continue

        cleaned = clean_description(description or "")
        edited = apply_description_edits(ruling_id, cleaned, edits)
        # If a manual edit made a description too short, the case would drop out
        # of the candidates and reshuffle the whole group. Stop instead.
        if len(edited) < MIN_DESCRIPTION_LENGTH <= len(cleaned):
            raise SystemExit(f"Description edit leaves {ruling_id} too short to use.")
        if len(edited) < MIN_DESCRIPTION_LENGTH:
            continue
        cleaned = edited

        candidates.append(
            {
                "ruling_id": ruling_id,
                "date": date.isoformat(),
                "chapter": final_digits[:2],
                "group": group,
                "proposed_code": format_code(proposed_digits),
                "final_code": format_code(final_digits),
                "original_description": description,
                "cleaned_description": cleaned,
                "proposal_sentence": find_proposal_sentence(letter, proposed_code),
                "final_sentence": find_final_statement(letter, final_code),
            }
        )
    return candidates


def write_csv(path: Path, rows: list[dict], columns: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    edits = read_csv(EDITS_FILE)
    excluded_ids = frozenset(row["ruling_id"] for row in read_csv(EXCLUDED_FILE))

    db = duckdb.connect(str(DATABASE_FILE), read_only=True)
    candidates = load_candidates(db, edits)
    db.close()

    # An edit for a ruling that isn't a candidate would never run. Catch that.
    candidate_ids = {case["ruling_id"] for case in candidates}
    unused_edits = {edit["ruling_id"] for edit in edits} - candidate_ids
    if unused_edits:
        raise SystemExit(
            f"Description edits for rulings that aren't candidates: {unused_edits}"
        )

    chosen = []
    for group in ("agree", "disagree"):
        group_candidates = [c for c in candidates if c["group"] == group]
        chosen += sample_group(
            group_candidates, RANDOM_SEED, MAX_PER_CHAPTER[group], excluded_ids
        )

    # Sorting by the random-looking case ID mixes the two groups in every file.
    for case in chosen:
        case["case_id"] = case_id_for(case["ruling_id"])
    chosen.sort(key=lambda case: case["case_id"])
    # Two rulings sharing a short ID would merge rows in the answer key.
    if len({case["case_id"] for case in chosen}) != len(chosen):
        raise SystemExit("Two cases got the same case ID. Use a longer ID.")

    write_csv(
        OUTPUT_DIR / "inputs.csv",
        chosen,
        ["case_id", "date", "cleaned_description", "proposed_code"],
    )
    write_csv(
        OUTPUT_DIR / "answer_key.csv",
        chosen,
        ["case_id", "ruling_id", "group", "proposed_code", "final_code", "chapter"],
    )
    write_csv(
        OUTPUT_DIR / "audit.csv",
        chosen,
        [
            "case_id",
            "ruling_id",
            "date",
            "group",
            "chapter",
            "proposed_code",
            "final_code",
            "proposal_sentence",
            "final_sentence",
            "original_description",
            "cleaned_description",
        ],
    )
    write_csv(IDS_FILE, sorted(chosen, key=lambda c: c["ruling_id"]), ["ruling_id"])

    available = Counter(c["group"] for c in candidates)
    picked = Counter(c["group"] for c in chosen)
    for group in ("agree", "disagree"):
        print(f"{group}: {picked[group]} chosen from {available[group]} candidates")
        if picked[group] < CASES_PER_GROUP:
            print(
                f"WARNING: {group} has only {picked[group]} of {CASES_PER_GROUP} cases. "
                "Not enough candidates left under the chapter cap."
            )


if __name__ == "__main__":
    main()
