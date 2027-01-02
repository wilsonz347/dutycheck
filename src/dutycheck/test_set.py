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
2. Descriptions are cleaned automatically, then the fixes in
   eval/description_edits.csv (from manual review) are applied.
3. Each group is shuffled with a fixed random seed, and cases are taken in that
   order until the group has 100, with at most 13 agree or 12 disagree cases
   per chapter. The cap stops a few big chapters (machinery, toys, electronics)
   from dominating. Rulings in eval/excluded_rulings.csv (decisions from manual
   review, such as near-duplicates) are skipped during this pick, so each
   exclusion swaps in just the next case.

Outputs (all in data/test_set/, which git ignores):
  inputs.csv      - what the agent sees: no ruling ID, no answer.
  answer_key.csv  - the answers, kept in a separate file.
  audit.csv       - source sentences and descriptions, for a manual check.
The chosen ruling IDs (and nothing else) are written to eval/test_set_ids.csv,
which is committed so everyone tests on the same cases. The agree/disagree
labels stay out of git, so the agent can't come across them.

The test set is frozen: eval/test_set_ids.csv is the official list of cases.
  uv run python -m dutycheck.test_set
      Rebuilds the files for exactly the listed cases. It stops if a listed case
      no longer qualifies, or if any case's input or answer changed (checked
      against eval/test_set_fingerprint.txt). A change to the extraction rules
      therefore can't quietly change the reviewed test set.
  uv run python -m dutycheck.test_set --refill
      Keeps every listed case that still qualifies and isn't excluded, and fills
      the gaps from the seeded order. Use it after adding to excluded_rulings.csv.
      New cases need manual review before the change is committed.
"""

import argparse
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
INPUTS_FILE = OUTPUT_DIR / "inputs.csv"
ANSWER_KEY_FILE = OUTPUT_DIR / "answer_key.csv"
AUDIT_FILE = OUTPUT_DIR / "audit.csv"
# Written only when a rebuild finds changes, for comparison with audit.csv.
CHANGED_AUDIT_FILE = OUTPUT_DIR / "audit_changed.csv"
AUDIT_COLUMNS = [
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
]
EVAL_DIR = Path(__file__).resolve().parents[2] / "eval"
IDS_FILE = EVAL_DIR / "test_set_ids.csv"
EXCLUDED_FILE = EVAL_DIR / "excluded_rulings.csv"
EDITS_FILE = EVAL_DIR / "description_edits.csv"
FINGERPRINT_FILE = EVAL_DIR / "test_set_fingerprint.txt"

# Words that point at the classification itself rather than the product, e.g.
# "It is not classified as a bicycle", "falls under heading 8711", or
# "It is similar to the product in NY N014655 ruling". GRI stands for the General
# Rules of Interpretation, the rules Customs cites when classifying.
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
    keep_ids: frozenset[str] = frozenset(),
) -> list[dict]:
    """Shuffle the candidates and take them in order, skipping full chapters.

    Cases in keep_ids (already-reviewed cases) are taken first, so refilling
    only adds cases for the gaps and never replaces a reviewed one.

    Candidates are sorted by ruling ID first, so the result depends only on the
    seed and the data, not on the order the database returned them in.
    """
    in_random_order = sorted(candidates, key=lambda case: case["ruling_id"])
    random.Random(seed).shuffle(in_random_order)

    kept = [
        case
        for case in in_random_order
        if case["ruling_id"] in keep_ids and case["ruling_id"] not in excluded_ids
    ]
    chosen = list(kept)
    per_chapter = Counter(case["chapter"] for case in kept)

    # Excluded rulings are skipped here rather than removed before shuffling.
    # Removing them first would change the shuffle and replace the whole sample,
    # instead of just swapping in the next case for each exclusion.
    for case in in_random_order:
        if len(chosen) >= CASES_PER_GROUP:
            break
        if case["ruling_id"] in excluded_ids or case["ruling_id"] in keep_ids:
            continue
        if per_chapter[case["chapter"]] < max_per_chapter:
            chosen.append(case)
            per_chapter[case["chapter"]] += 1
    return chosen


def select_frozen_cases(candidates: list[dict], frozen_ids: list[str]) -> list[dict]:
    """Return exactly the listed cases. Stops if any no longer qualifies.

    A listed case can stop qualifying when the extraction rules change, for
    example if its proposal is no longer recognised. Dropping it silently would
    change the reviewed test set, so we stop and say which ones.
    """
    by_id = {case["ruling_id"]: case for case in candidates}
    missing = [ruling_id for ruling_id in frozen_ids if ruling_id not in by_id]
    if missing:
        raise SystemExit(
            f"These test-set rulings no longer qualify: {missing}. Check why, add "
            "them to eval/excluded_rulings.csv if they should go, then run with --refill."
        )
    return [by_id[ruling_id] for ruling_id in frozen_ids]


# The parts of a case that the agent sees or is graded on.
FINGERPRINT_FIELDS = (
    "date",
    "cleaned_description",
    "proposed_code",
    "final_code",
    "group",
)


def fingerprint(cases: list[dict]) -> str:
    """A SHA-256 of every case's input and answer, in ruling ID order.

    Committed instead of the answers themselves: it is one value for the whole
    set, so it reveals nothing about any case, but any change to a description,
    code or label gives a different value.
    """
    lines = sorted(
        "|".join([case["ruling_id"]] + [case[field] for field in FINGERPRINT_FIELDS])
        for case in cases
    )
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def describe_changes(reviewed: list[dict], current: list[dict]) -> list[str]:
    """List how each case differs from the reviewed version, one line per change.

    reviewed is the last audit file written (in data/test_set/), which is what
    was checked by hand. Cases that are new or gone are reported elsewhere.
    """
    reviewed_by_id = {case["ruling_id"]: case for case in reviewed}
    changes = []
    for case in sorted(current, key=lambda c: c["ruling_id"]):
        before = reviewed_by_id.get(case["ruling_id"])
        if before is None:
            continue
        for field in FINGERPRINT_FIELDS:
            if before[field] != case[field]:
                changes.append(
                    f"{case['ruling_id']}: {field} {before[field]!r} -> {case[field]!r}"
                )
    return changes


def check_group_limits(cases: list[dict]) -> None:
    """Stop if a group has more than 100 cases or a chapter is over its cap.

    This can only happen when reviewed cases are kept but changed group, for
    example if a rule change turns an agree case into a disagree case.
    """
    for group, max_per_chapter in MAX_PER_CHAPTER.items():
        in_group = [case for case in cases if case["group"] == group]
        per_chapter = Counter(case["chapter"] for case in in_group)
        over_cap = {ch: n for ch, n in per_chapter.items() if n > max_per_chapter}
        if len(in_group) > CASES_PER_GROUP or over_cap:
            raise SystemExit(
                f"The {group} group has {len(in_group)} cases (limit {CASES_PER_GROUP}); "
                f"chapters over the cap: {over_cap or 'none'}. Some kept cases probably "
                "changed group. Review them and exclude any that should go."
            )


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


def assign_case_ids(cases: list[dict]) -> None:
    """Give each case its stable ID and sort by it, which mixes the two groups."""
    for case in cases:
        case["case_id"] = case_id_for(case["ruling_id"])
    cases.sort(key=lambda case: case["case_id"])
    # Two rulings sharing a short ID would merge rows in the answer key.
    if len({case["case_id"] for case in cases}) != len(cases):
        raise SystemExit("Two cases got the same case ID. Use a longer ID.")


def report_refill(
    frozen_ids: list[str], reviewed: list[dict], chosen: list[dict]
) -> None:
    """Print everything a refill changed, so it can be reviewed before committing."""
    chosen_ids = {case["ruling_id"] for case in chosen}
    added = sorted(chosen_ids - set(frozen_ids))
    removed = sorted(set(frozen_ids) - chosen_ids)
    changes = describe_changes(reviewed, chosen)
    # Without a local audit.csv (e.g. on a fresh clone) there is nothing to compare
    # with, so say so rather than reporting zero changes.
    changed = f"changed {len(changes)} fields" if reviewed else "changes unknown"
    print(f"Added {len(added)} cases, removed {len(removed)}, {changed}.")
    if frozen_ids and not reviewed:
        print("  No reviewed audit.csv on this machine to compare kept cases with.")
    for ruling_id in added:
        print(f"  added:   {case_id_for(ruling_id)}  {ruling_id}")
    for ruling_id in removed:
        print(f"  removed: {ruling_id}")
    for line in changes:
        print(f"  changed: {line}")
    if added or changes:
        print("Review these in data/test_set/audit.csv before committing.")


def load_candidates_with_edits(edits: list[dict]) -> list[dict]:
    """Load every possible test case, and stop if a manual edit would never run."""
    db = duckdb.connect(str(DATABASE_FILE), read_only=True)
    candidates = load_candidates(db, edits)
    db.close()
    candidate_ids = {case["ruling_id"] for case in candidates}
    unused_edits = {edit["ruling_id"] for edit in edits} - candidate_ids
    if unused_edits:
        raise SystemExit(
            f"Description edits for rulings that aren't candidates: {unused_edits}"
        )
    return candidates


def sample_cases(
    candidates: list[dict], excluded_ids: frozenset[str], frozen_ids: list[str]
) -> list[dict]:
    """Sample both groups, keeping every listed case that still qualifies."""
    chosen = []
    for group in ("agree", "disagree"):
        group_candidates = [c for c in candidates if c["group"] == group]
        chosen += sample_group(
            group_candidates,
            RANDOM_SEED,
            MAX_PER_CHAPTER[group],
            excluded_ids,
            keep_ids=frozenset(frozen_ids),
        )
    check_group_limits(chosen)
    return chosen


def stop_if_changed_since_review(chosen: list[dict], reviewed: list[dict]) -> None:
    """Stop if a frozen case's input or answer no longer matches the fingerprint,
    or if there is no fingerprint yet.

    The rebuilt cases are written to a separate file so they can be compared
    with the reviewed audit.csv, which is left untouched.
    """
    if not FINGERPRINT_FILE.exists():
        raise SystemExit(
            f"{FINGERPRINT_FILE} is missing. Run with --refill to create it."
        )
    if fingerprint(chosen) == FINGERPRINT_FILE.read_text().strip():
        return
    write_csv(CHANGED_AUDIT_FILE, chosen, AUDIT_COLUMNS)
    changes = describe_changes(reviewed, chosen)
    listed = (
        "\n".join(f"  {line}" for line in changes)
        or "  (no reviewed audit.csv to compare with)"
    )
    raise SystemExit(
        "The test set changed since it was reviewed, probably because the "
        f"extraction rules changed:\n{listed}\n"
        f"The rebuilt cases are in {CHANGED_AUDIT_FILE}. If the changes are "
        "correct, accept them with --refill."
    )


def write_test_set_files(chosen: list[dict]) -> None:
    """Write the agent's inputs, the answer key, and the audit file."""
    write_csv(
        INPUTS_FILE, chosen, ["case_id", "date", "cleaned_description", "proposed_code"]
    )
    write_csv(
        ANSWER_KEY_FILE,
        chosen,
        ["case_id", "ruling_id", "group", "proposed_code", "final_code", "chapter"],
    )
    write_csv(AUDIT_FILE, chosen, AUDIT_COLUMNS)
    # A comparison file left over from an earlier mismatch is out of date now.
    CHANGED_AUDIT_FILE.unlink(missing_ok=True)


def save_new_frozen_list(chosen: list[dict]) -> None:
    """Record the chosen ruling IDs and their fingerprint as the official test set."""
    write_csv(IDS_FILE, sorted(chosen, key=lambda c: c["ruling_id"]), ["ruling_id"])
    FINGERPRINT_FILE.write_text(fingerprint(chosen) + "\n")


def print_group_counts(candidates: list[dict], chosen: list[dict]) -> None:
    available = Counter(c["group"] for c in candidates)
    picked = Counter(c["group"] for c in chosen)
    for group in ("agree", "disagree"):
        print(f"{group}: {picked[group]} chosen from {available[group]} candidates")
        if picked[group] < CASES_PER_GROUP:
            print(
                f"WARNING: {group} has only {picked[group]} of {CASES_PER_GROUP} cases. "
                "Not enough candidates left under the chapter cap."
            )


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the DutyCheck test set.")
    parser.add_argument(
        "--refill",
        action="store_true",
        help=(
            "Replace excluded or no-longer-qualifying cases, keeping all others, "
            "and accept any changes to kept cases. Prints everything that changed."
        ),
    )
    refill = parser.parse_args().refill

    frozen_ids = (
        [row["ruling_id"] for row in read_csv(IDS_FILE)] if IDS_FILE.exists() else []
    )
    excluded_ids = frozenset(row["ruling_id"] for row in read_csv(EXCLUDED_FILE))
    # The last audit file written is the version that was reviewed by hand.
    reviewed = read_csv(AUDIT_FILE) if AUDIT_FILE.exists() else []
    candidates = load_candidates_with_edits(read_csv(EDITS_FILE))

    # Sample only when refilling or when there is no frozen list yet; otherwise
    # rebuild exactly the listed cases and stop if anything about them changed.
    sampling = refill or not frozen_ids
    if sampling:
        chosen = sample_cases(candidates, excluded_ids, frozen_ids)
        assign_case_ids(chosen)
    else:
        chosen = select_frozen_cases(candidates, frozen_ids)
        assign_case_ids(chosen)
        stop_if_changed_since_review(chosen, reviewed)

    write_test_set_files(chosen)
    if sampling:
        save_new_frozen_list(chosen)
        report_refill(frozen_ids, reviewed, chosen)
    print_group_counts(candidates, chosen)


if __name__ == "__main__":
    main()
