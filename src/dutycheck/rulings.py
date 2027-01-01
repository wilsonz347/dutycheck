"""Build the rulings tables in DuckDB from past U.S. Customs (CBP) ruling letters.

Source: an unofficial Hugging Face copy of Customs' CROSS rulings site. We use the
copy because CROSS blocks scripted downloads.

What this script does:
1. Downloads the rulings file into data/ and checks it is exactly the file we expect.
2. Loads every ruling letter into a `rulings` table, marking which ones are
   recent enough to cite (safe_to_cite).
3. Finds the tariff codes written in each letter and saves them in a
   `ruling_codes` table, labelling what role each code plays.
4. Marks which rulings can go in the test set (test_eligible).

Why we read codes from the letter text: the dataset's own `hts_code` column is
unreliable, so we only trust what Customs actually wrote.

Run it with: uv run python -m dutycheck.rulings
"""

import hashlib
import re
import urllib.request
from pathlib import Path

import duckdb

# --- Where the data comes from -------------------------------------------------

# We pin one exact version of the dataset and its SHA-256 fingerprint. If the
# file ever changes, the script stops instead of quietly building from new data.
DATASET_REVISION = "050ee2144e757db476a6c81cc54e160afd5586d5"
DOWNLOAD_URL = (
    "https://huggingface.co/datasets/orlandowhite/hts-cross-rulings/resolve/"
    f"{DATASET_REVISION}/cross_rulings.json"
)
EXPECTED_SHA256 = "0c9fd8224d0085bf5a834d83b70846fed9f8fc89e6e66ceb88b0812d58758311"

# data/ sits at the repo root and is ignored by git, so the rulings are never committed.
DATA_DIR = Path(__file__).resolve().parents[2] / "data"
RULINGS_FILE = DATA_DIR / "cross_rulings.json"
DATABASE_FILE = DATA_DIR / "dutycheck.duckdb"

# --- Text patterns for finding codes in a letter -------------------------------

# A tariff code as Customs writes it: 7013.99, 7013.99.10, 7013.99.1000 or 7013.99.10.00.
TARIFF_CODE = r"\d{4}\.\d{2}(?:\.\d{2}(?:\.?\d{2})?)?"

# Every tariff code in the letter. The two guards around the code make sure we
# match whole codes only. A typo like "4820.50.000" is skipped entirely, rather
# than being cut down to a shorter code that Customs never wrote.
ANY_CODE_REGEX = re.compile(rf"(?<![\d.]){TARIFF_CODE}(?![\d.]*\d)")

# Customs' standard wording for its decision:
#   "The applicable subheading for the glass globe will be 7013.99.1000"
# It also accepts "is" instead of "will be", "will be subheading 7013...", and
# lists like "will be 6402.99.31 and 6402.99.90". Product names can contain dots
# ("Style No. 5"), so we allow any text (up to 400 characters) in between.
# The codes themselves are captured as group 1.
FINAL_STATEMENT_REGEX = re.compile(
    rf"""
    applicable \s+ subheadings? \b
    [\s\S]{{0,400}}?                          # the product name
    \b (?: will \s+ be | is ) \s+
    (?: subheadings? \s+ )?
    ( (?: {TARIFF_CODE} [\s,]* (?:and|or)? \s* )+ )   # one or more codes
    """,
    re.IGNORECASE | re.VERBOSE,
)

# Phrases showing the importer is suggesting a code, e.g. "you suggest
# classification under 9817.00.5000" or "You have suggested that ... is under
# 8517.62.0090". Customs often rejects these suggestions.
# We don't match "you requested a tariff classification ruling", which is in
# nearly every letter and names no code.
IMPORTER_PROPOSAL_REGEX = re.compile(
    r"""
      \b you \s+ (?: have \s+ | had \s+ )? (?: also \s+ )?
         (?: suggest | propose | believe | contend | claim | assert ) \w*
    | \b you \s+ (?: also \s+ )? state \s+ that
    | \b you \s+ (?: have \s+ )? (?: also \s+ )? requested \s+ classification
    | \b (?: suggested | proposed ) \s+ (?: classification | subheading )
    | \b classification \s+ you \s+ (?: suggest | propose )
    """,
    re.IGNORECASE | re.VERBOSE,
)

# "As you suggest, the applicable subheading will be ...": Customs agreeing with
# the importer. The code is both the importer's proposal and the final decision.
CUSTOMS_AGREES_REGEX = re.compile(
    r"\b as \s+ you \s+ (?: have \s+ )? (?: also \s+ )? (?: suggest | propose ) \w*",
    re.IGNORECASE | re.VERBOSE,
)

# A rough sentence break: a period (or ? or !), an optional closing quote, a
# space, then a capital letter. The quote matters: letters often quote tariff
# text, as in 'of other materials.” The applicable subheading ...'.
SENTENCE_BREAK_REGEX = re.compile(r"[.?!][\"”’']?\s+(?=[\"“]?[A-Z])")

# A negated classification, as in "you suggest that this would not be classified
# under X" or "cannot be considered for classification in X". The importer is
# arguing against X, so X is not their proposal. A plain "not" isn't enough:
# tariff wording like "not elsewhere specified" or "whether or not" is common.
NEGATED_CLASSIFICATION_REGEX = re.compile(
    r"""\b (?: not | cannot | can[’']t | never ) \s+ (?: be \s+ )?
        (?: properly \s+ | correctly \s+ )?
        (?: classif\w* | considered \s+ for \s+ classification )""",
    re.IGNORECASE | re.VERBOSE,
)
# What ends a negation: in "should not be classified in X, but rather in Y", Y is
# the importer's real proposal. A semicolon also starts a new clause.
# Known limit: a clause that turns without one of these words ("not in X and
# should be in Y") would also drop Y. No letter in the data does this today.
NEGATION_ENDS_REGEX = re.compile(
    r"\b(?:but|rather|instead|alternatively)\b|;", re.IGNORECASE
)

# Some letters have a "HOLDING" section with the final decision.
HOLDING_SECTION_REGEX = re.compile(r"\bHOLDING\b")
# Words showing a letter overturns or changes an earlier ruling.
REVOCATION_REGEX = re.compile(r"\b(?:REVOKED|MODIFIED)\b")


# --- Finding and labelling codes -----------------------------------------------


def extract_codes(letter_text: str) -> list[tuple[str, str]]:
    """Find every tariff code in a ruling letter and label its role.

    Roles:
      final    - the code Customs decided on ("The applicable subheading ... will be").
      proposed - a code the importer suggested. If Customs agrees ("As you
                 suggest, the applicable subheading will be ..."), the code is
                 recorded as both final and proposed. A code the importer
                 argues against ("you suggest this would not be classified
                 under ...") is not a proposal.
      other    - a chapter 99 code. These add extra duties (e.g. on goods from
                 China) and are never the product's own classification.
      unknown  - anything else. When we can't tell, we say so instead of guessing.

    Returns sorted, distinct (code, role) pairs. The same code can appear twice
    with different roles if the letter mentions it in different places.
    """
    final_spans = find_final_statement_spans(letter_text)
    proposal_spans = find_sentence_spans(letter_text, IMPORTER_PROPOSAL_REGEX)
    agreement_spans = find_sentence_spans(letter_text, CUSTOMS_AGREES_REGEX)

    codes_found = set()
    for match in ANY_CODE_REGEX.finditer(letter_text):
        code, position = match.group(), match.start()
        # A real final code has 8 or 10 digits. 6-digit codes are too general to be the answer.
        has_final_length = len(code.replace(".", "")) in (8, 10)
        in_final_statement = has_final_length and is_inside_any(position, final_spans)

        if code.startswith("99"):
            codes_found.add((code, "other"))
        elif in_final_statement and is_inside_any(position, agreement_spans):
            codes_found.add((code, "final"))
            codes_found.add((code, "proposed"))
        # Checked before "final": in "You state that the applicable subheading is
        # 1701.91.54", the code is the importer's claim, not Customs' decision.
        elif is_inside_any(position, proposal_spans) and not is_negated_proposal(
            letter_text, position, proposal_spans
        ):
            codes_found.add((code, "proposed"))
        elif in_final_statement:
            codes_found.add((code, "final"))
        else:
            codes_found.add((code, "unknown"))
    return sorted(codes_found)


def find_final_statement_spans(letter_text: str) -> list[tuple[int, int]]:
    """Return the (start, end) text positions of Customs' final-decision statements."""
    # A letter that revokes an earlier ruling first quotes that ruling, including
    # its old "will be" statement. The new decision comes in the HOLDING section
    # near the end, so we ignore any "will be" statement before it.
    # We only do this for revocations: ordinary NY letters can also end with
    # "HOLDING: The country of origin is ...", and their real decision comes earlier.
    ignore_before = 0
    holding_positions = [m.start() for m in HOLDING_SECTION_REGEX.finditer(letter_text)]
    if holding_positions and REVOCATION_REGEX.search(letter_text):
        ignore_before = holding_positions[-1]

    return [
        match.span(1)
        for match in FINAL_STATEMENT_REGEX.finditer(letter_text)
        if match.start() >= ignore_before
    ]


def find_sentence_spans(
    letter_text: str, phrase_regex: re.Pattern
) -> list[tuple[int, int]]:
    """Return the (start, end) text positions of sentences containing the phrase."""
    spans = []
    search_from = 0
    for sentence in SENTENCE_BREAK_REGEX.split(letter_text):
        start = letter_text.index(sentence, search_from)
        end = start + len(sentence)
        search_from = end
        if phrase_regex.search(sentence):
            spans.append((start, end))
    return spans


def is_negated_proposal(
    letter_text: str, position: int, proposal_spans: list[tuple[int, int]]
) -> bool:
    """True if the importer is arguing against this code rather than proposing it.

    "You suggest that this would not be classified under 3926.90.2100" argues
    against the code.

    The negation must be the importer's: it has to come after their phrase
    ("you suggest that ... not ...") and before the code. When Customs writes
    "this cannot be classified in X, as you suggest", Customs is rejecting the
    importer's proposal X, so X stays proposed.

    The negation covers every code after it in the same sentence, until the
    clause turns with "but", "rather", "instead", "alternatively" or a semicolon.
    """
    for start, end in proposal_spans:
        if start <= position < end:
            before_code = letter_text[start:position]
            phrases = list(IMPORTER_PROPOSAL_REGEX.finditer(before_code))
            if not phrases:
                return False
            after_phrase = before_code[phrases[-1].end() :]
            negations = list(NEGATED_CLASSIFICATION_REGEX.finditer(after_phrase))
            if not negations:
                return False
            return not NEGATION_ENDS_REGEX.search(after_phrase[negations[-1].end() :])
    return False


def is_inside_any(position: int, spans: list[tuple[int, int]]) -> bool:
    """True if the text position falls inside any of the (start, end) spans."""
    return any(start <= position < end for start, end in spans)


# --- Downloading ----------------------------------------------------------------


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def download_rulings() -> None:
    """Download the rulings file once, and stop if it isn't the exact file we expect."""
    DATA_DIR.mkdir(exist_ok=True)

    if RULINGS_FILE.exists():
        if file_sha256(RULINGS_FILE) != EXPECTED_SHA256:
            raise SystemExit(
                f"{RULINGS_FILE} doesn't match the expected checksum. "
                "The local file changed. Delete it to download a fresh copy."
            )
        return

    # Download to a temporary ".part" file first, so an interrupted download is
    # never mistaken for a complete one.
    partial_file = RULINGS_FILE.with_suffix(".part")
    print(f"Downloading {DOWNLOAD_URL}")
    urllib.request.urlretrieve(DOWNLOAD_URL, partial_file)
    if file_sha256(partial_file) != EXPECTED_SHA256:
        partial_file.unlink()
        raise SystemExit(
            "The downloaded file doesn't match the expected checksum. "
            "The source dataset changed. Stopping."
        )
    partial_file.rename(RULINGS_FILE)


# --- Building the database ------------------------------------------------------


def build_database() -> None:
    db = duckdb.connect(str(DATABASE_FILE))
    load_rulings_table(db)
    build_ruling_codes_table(db)
    mark_test_eligible(db)
    print_summary(db)
    db.close()


def load_rulings_table(db: duckdb.DuckDBPyConnection) -> None:
    """Load one row per ruling letter, keeping the letter text exactly as written.

    We leave out two dataset columns on purpose:
      hts_code  - unreliable; we read codes from the letter instead.
      reasoning - it states the answer.
    Rulings from before 2022 often have wrong ruling numbers, so they are kept
    but marked safe_to_cite = false.
    """
    db.execute(f"""
        create or replace table rulings as
        select
            ruling_id,
            strptime(date, '%b %d, %Y')::date as date,
            short_product_description,
            full_description,
            ruling_info,
            original_ruling_text,
            strptime(date, '%b %d, %Y') >= date '2022-01-01' as safe_to_cite
        from read_json('{RULINGS_FILE}', maximum_object_size=100000000)
        where trim(coalesce(original_ruling_text, '')) <> ''  -- drop empty letters
    """)


def build_ruling_codes_table(db: duckdb.DuckDBPyConnection) -> None:
    """Save every code found in every letter, one row per (ruling, code, role)."""
    letters = db.execute(
        "select ruling_id, original_ruling_text from rulings"
    ).fetchall()
    code_rows = [
        (ruling_id, code, role)
        for ruling_id, letter_text in letters
        for code, role in extract_codes(letter_text)
    ]
    db.execute(
        "create or replace table ruling_codes "
        "(ruling_id varchar, code varchar, role varchar)"
    )
    db.executemany("insert into ruling_codes values (?, ?, ?)", code_rows)


def mark_test_eligible(db: duckdb.DuckDBPyConnection) -> None:
    """Add a test_eligible column: true only when a ruling has one clear answer.

    A ruling is eligible when:
      - it has exactly one final code. Letters covering several products, or
        with no final code found, have no single answer to test against.
      - it has no HOLDING section. In those letters, codes quoted from older
        rulings can look like the final answer, so we leave them out to be safe.
    Dots are removed before counting, so 2817.00.0000 and 2817.00.00.00 count as one code.
    """
    # A raw string (r"""), so DuckDB receives \b (a word boundary) exactly as written.
    db.execute(r"""
        create or replace table rulings as
        select
            rulings.*,
            coalesce(final_counts.final_code_count = 1, false)
                and not regexp_matches(original_ruling_text, '\bHOLDING\b')
                as test_eligible
        from rulings
        left join (
            select ruling_id, count(distinct replace(code, '.', '')) as final_code_count
            from ruling_codes
            where role = 'final'
            group by ruling_id
        ) as final_counts using (ruling_id)
    """)


def print_summary(db: duckdb.DuckDBPyConnection) -> None:
    print(
        db.sql("""
            select count(*) as rulings,
                   count(*) filter (where safe_to_cite) as safe_to_cite,
                   count(*) filter (where test_eligible) as test_eligible
            from rulings
        """)
    )
    print(
        db.sql("""
            select role, count(*) as codes, count(distinct ruling_id) as rulings
            from ruling_codes
            group by role
            order by codes desc
        """)
    )


def main() -> None:
    download_rulings()
    build_database()


if __name__ == "__main__":
    main()
