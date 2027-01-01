"""Download the CROSS rulings copy and load it into DuckDB.

Run: uv run python -m dutycheck.rulings
"""

import hashlib
import re
import urllib.request
from pathlib import Path

import duckdb

# Pinned to one dataset revision so the file can't change under us.
REVISION = "050ee2144e757db476a6c81cc54e160afd5586d5"
URL = (
    "https://huggingface.co/datasets/orlandowhite/hts-cross-rulings/resolve/"
    f"{REVISION}/cross_rulings.json"
)
SHA256 = "0c9fd8224d0085bf5a834d83b70846fed9f8fc89e6e66ceb88b0812d58758311"

DATA = Path(__file__).resolve().parents[2] / "data"
RAW = DATA / "cross_rulings.json"
DB = DATA / "dutycheck.duckdb"

CODE = r"\d{4}\.\d{2}(?:\.\d{2}(?:\.?\d{2})?)?"
# The lookahead rejects typo'd codes ("4820.50.000") instead of trimming them.
CODE_RE = re.compile(rf"(?<![\d.]){CODE}(?![\d.]*\d)")
# "The applicable subheading for X will be [subheading] 7013.99.1000" (or "is", or a
# list of codes). Product names can contain dots, so allow any text up to 400 chars.
FINAL_RE = re.compile(
    rf"applicable\s+subheadings?\b[\s\S]{{0,400}}?\b(?:will\s+be|is)\s+"
    rf"(?:subheadings?\s+)?((?:{CODE}[\s,]*(?:and|or)?\s*)+)",
    re.IGNORECASE,
)
PROPOSED_RE = re.compile(
    r"\byou\s+(?:suggest|propose|believe|contend|claim)|\b(?:suggested|proposed)\s+"
    r"(?:classification|subheading)|\bclassification\s+you\s+(?:suggest|propose)",
    re.IGNORECASE,
)
SENTENCE_RE = re.compile(r"\.\s+(?=[A-Z])")
HOLDING_RE = re.compile(r"\bHOLDING\b")
REVOKES_RE = re.compile(r"\b(?:REVOKED|MODIFIED)\b")


def extract_codes(text: str) -> list[tuple[str, str]]:
    """Return sorted, distinct (code, role) pairs found in a ruling letter.

    Roles: final, proposed, other (chapter 99), unknown. We never guess.
    """
    # Revocation letters quote the earlier ruling before their HOLDING section, so a
    # "will be" statement there may be the code being revoked. Plain NY letters can
    # also end in "HOLDING: The country of origin ...", so only cut revocations.
    holdings = [m.start() for m in HOLDING_RE.finditer(text)]
    holding_at = holdings[-1] if holdings and REVOKES_RE.search(text) else 0
    final_spans = [
        m.span(1) for m in FINAL_RE.finditer(text) if m.start() >= holding_at
    ]
    proposal_spans = []
    pos = 0
    for sentence in SENTENCE_RE.split(text):
        start = text.index(sentence, pos)
        pos = start + len(sentence)
        if PROPOSED_RE.search(sentence):
            proposal_spans.append((start, pos))

    found = set()
    for m in CODE_RE.finditer(text):
        code, at = m.group(), m.start()
        if code.startswith("99"):
            role = "other"
        elif len(code.replace(".", "")) in (8, 10) and any(
            a <= at < b for a, b in final_spans
        ):
            role = "final"
        elif any(a <= at < b for a, b in proposal_spans):
            role = "proposed"
        else:
            role = "unknown"
        found.add((code, role))
    return sorted(found)


def download() -> None:
    DATA.mkdir(exist_ok=True)
    if RAW.exists():
        digest = hashlib.sha256(RAW.read_bytes()).hexdigest()
        if digest != SHA256:
            raise SystemExit(
                f"Checksum mismatch for {RAW}: expected {SHA256}, got {digest}. "
                "The local file changed. Stopping."
            )
        return
    # Download to a .part file so an interrupted download never looks complete.
    part = RAW.with_suffix(".part")
    print(f"Downloading {URL}")
    urllib.request.urlretrieve(URL, part)
    digest = hashlib.sha256(part.read_bytes()).hexdigest()
    if digest != SHA256:
        part.unlink()
        raise SystemExit(
            f"Checksum mismatch: expected {SHA256}, got {digest}. "
            "The source changed. Stopping."
        )
    part.rename(RAW)


def build() -> None:
    con = duckdb.connect(str(DB))
    # hts_code (unreliable) and reasoning (states the answer) are left out.
    con.execute(f"""
        create or replace table rulings as
        select
            ruling_id,
            strptime(date, '%b %d, %Y')::date as date,
            short_product_description,
            full_description,
            ruling_info,
            original_ruling_text,
            strptime(date, '%b %d, %Y') >= date '2022-01-01' as safe_to_cite
        from read_json('{RAW}', maximum_object_size=100000000)
        where trim(coalesce(original_ruling_text, '')) <> ''
    """)

    rows = [
        (ruling_id, code, role)
        for ruling_id, text in con.execute(
            "select ruling_id, original_ruling_text from rulings"
        ).fetchall()
        for code, role in extract_codes(text)
    ]
    con.execute(
        "create or replace table ruling_codes "
        "(ruling_id varchar, code varchar, role varchar)"
    )
    con.executemany("insert into ruling_codes values (?, ?, ?)", rows)

    # Test set: exactly one final code. Multi-code letters and no-code letters are out,
    # and so are letters with a HOLDING section, where quoted codes can look final.
    con.execute("""
        create or replace table rulings as
        select r.*,
               coalesce(f.n = 1, false)
               and not regexp_matches(original_ruling_text, '\\bHOLDING\\b')
               as test_eligible
        from rulings r
        left join (
            select ruling_id, count(distinct replace(code, '.', '')) n
            from ruling_codes where role = 'final' group by 1
        ) f using (ruling_id)
    """)

    print(
        con.sql("""
        select count(*) rulings,
               count(*) filter (where safe_to_cite) safe_to_cite,
               count(*) filter (where test_eligible) test_eligible
        from rulings
    """)
    )
    print(
        con.sql(
            "select role, count(*) codes, count(distinct ruling_id) rulings "
            "from ruling_codes group by 1 order by 2 desc"
        )
    )
    con.close()


def main() -> None:
    download()
    build()


if __name__ == "__main__":
    main()
