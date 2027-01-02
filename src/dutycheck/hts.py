"""Load the official U.S. tariff schedule (HTS) and its general duty rates into DuckDB.

Source: the USITC's Harmonized Tariff Schedule, JSON edition. Each edition is a
pinned file (URL and SHA-256), and each is stored separately in the database,
labelled by edition. Loading a new revision adds it alongside the old one
instead of silently replacing it.

What is loaded, one row per line of the schedule (table hts_lines):
  - the code, if the line has one, and its level (4, 6, 8 or 10 digits);
  - the line's own description, exactly as published, and the full path of
    descriptions above it ("Articles of apparel... > Of man-made fibers > ...");
  - the general duty rate text, exactly as published;
  - the rate that applies to the code, and a number only when that is certain.

What is NOT loaded (see the project guide): special (trade-agreement) rates,
column 2 rates, chapter 99 additional duties, and footnotes.

Run it with: uv run python -m dutycheck.hts
"""

import json
import re
import urllib.request
from pathlib import Path

import duckdb

from dutycheck.rulings import DATA_DIR, DATABASE_FILE, file_sha256

# Each edition is pinned to one exact file. To add a revision, add an entry here;
# the existing editions stay in the database unchanged.
EDITIONS = {
    "2027_basic": {
        "url": (
            "https://www.usitc.gov/sites/default/files/tata/hts/"
            "hts_2027_basic_edition_json.json"
        ),
        "sha256": "2d61f216cbf079121d5bbdf6aab8dbb36784be8c01e4e13d92218bd53f4e9d23",
    },
}
CURRENT_EDITION = "2027_basic"
HTS_DIR = DATA_DIR / "hts"

# Only these two forms are turned into numbers, because their meaning is certain.
# Everything else (per-unit rates like "2.2¢/kg", mixed rates, "The duty
# provided in the applicable subheading", "No change") stays as text only.
PERCENT_RATE_REGEX = re.compile(r"^(\d+(?:\.\d+)?)%$")


def edition_file(edition: str) -> Path:
    return HTS_DIR / f"{edition}.json"


def download_edition(edition: str) -> Path:
    """Download an edition once, and stop if it isn't the exact pinned file."""
    source = EDITIONS[edition]
    path = edition_file(edition)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if file_sha256(path) != source["sha256"]:
            raise SystemExit(
                f"{path} doesn't match the pinned checksum for edition {edition}. "
                "The local file changed. Delete it to download a fresh copy."
            )
        return path

    # Download to a .part file and check it before renaming, so an interrupted
    # or changed download never looks like the pinned file.
    partial = path.with_suffix(".part")
    print(f"Downloading {source['url']}")
    urllib.request.urlretrieve(source["url"], partial)
    if file_sha256(partial) != source["sha256"]:
        partial.unlink()
        raise SystemExit(
            f"The downloaded file doesn't match the pinned checksum for edition "
            f"{edition}. USITC may have replaced it. Add it as a new edition instead."
        )
    partial.rename(path)
    return path


# --- Turning the published lines into rows ---------------------------------------


def parse_rate(rate_text: str) -> tuple[str | None, float | None]:
    """Return (kind, percent) for a general rate, only where the meaning is certain.

    "ad_valorem" means a percentage of the goods' value.

    "Free" -> ("free", 0.0); "6.5%" -> ("ad_valorem", 6.5); any other text ->
    ("other", None); no rate -> (None, None).
    """
    text = rate_text.strip()
    if not text:
        return None, None
    if text == "Free":
        return "free", 0.0
    match = PERCENT_RATE_REGEX.match(text)
    if match:
        return "ad_valorem", float(match.group(1))
    return "other", None


def build_rows(lines: list[dict], edition: str) -> list[dict]:
    """Turn the schedule's lines, in published order, into database rows.

    The schedule shows its hierarchy through indentation: a line belongs under
    the nearest earlier line with a smaller indent. Some of those parent lines
    have no code ("Other:"), but they are kept because they are part of the
    description.

    Rates: a 10-digit code is a statistical breakdown and usually has no rate
    of its own; its rate is on its 8-digit parent. We fill in that rate only
    when the nearest rated line above it is exactly its own 8-digit code.
    Otherwise the applicable rate is left empty rather than guessed.
    """
    rows = []
    open_parents: list[dict] = []  # the chain of lines above the current one
    for line_no, line in enumerate(lines, start=1):
        indent = int(line["indent"])
        while open_parents and open_parents[-1]["indent"] >= indent:
            open_parents.pop()
        parent = open_parents[-1] if open_parents else None

        code = line["htsno"].strip()
        digits = code.replace(".", "")
        # The rate text is stored exactly as published; stripped only to test it.
        published_rate = line["general"] or ""
        own_rate = published_rate.strip()
        description = line["description"] or ""

        applicable_rate, rate_source = (
            (published_rate, "own") if own_rate else (None, None)
        )
        if not own_rate and len(digits) == 10:
            rated = next((p for p in reversed(open_parents) if p["own_rate"]), None)
            if rated and rated["digits"] == digits[:8]:
                applicable_rate, rate_source = rated["published_rate"], "8-digit parent"
        kind, percent = parse_rate(applicable_rate or "")

        row = {
            "edition": edition,
            "line_no": line_no,
            "code": code or None,
            "digits": digits or None,
            "level": len(digits) or None,
            "indent": indent,
            "description": description,
            "description_path": " > ".join(
                [p["description"] for p in open_parents] + [description]
            ),
            "parent_line_no": parent["line_no"] if parent else None,
            "general_rate_text": published_rate,
            "applicable_rate_text": applicable_rate,
            "rate_source": rate_source,
            "rate_kind": kind,
            "ad_valorem_percent": percent,
            "units": ", ".join(line["units"] or []),
        }
        rows.append(row)
        open_parents.append(
            {
                "line_no": line_no,
                "indent": indent,
                "digits": digits,
                "own_rate": own_rate,
                "published_rate": published_rate,
                "description": description,
            }
        )
    return rows


# --- Building the table ----------------------------------------------------------


COLUMNS = [
    ("edition", "varchar"),
    ("line_no", "integer"),
    ("code", "varchar"),
    ("digits", "varchar"),
    ("level", "integer"),
    ("indent", "integer"),
    ("description", "varchar"),
    ("description_path", "varchar"),
    ("parent_line_no", "integer"),
    ("general_rate_text", "varchar"),
    ("applicable_rate_text", "varchar"),
    ("rate_source", "varchar"),
    ("rate_kind", "varchar"),
    ("ad_valorem_percent", "double"),
    ("units", "varchar"),
]


def load_edition(
    db: duckdb.DuckDBPyConnection, edition: str, sha256: str, rows: list[dict]
) -> None:
    """Store one edition's rows, replacing only that edition.

    Each edition records the checksum of the file it was loaded from. Reloading
    an edition from a different file stops with an error: a new file must be
    added as a new edition, so an existing one is never silently replaced.
    """
    column_sql = ", ".join(f"{name} {kind}" for name, kind in COLUMNS)
    db.execute(f"create table if not exists hts_lines ({column_sql})")
    db.execute(
        "create table if not exists hts_editions (edition varchar, sha256 varchar)"
    )
    recorded = db.execute(
        "select sha256 from hts_editions where edition = ?", [edition]
    ).fetchone()
    if recorded and recorded[0] != sha256:
        raise SystemExit(
            f"Edition {edition} was loaded from a different file. Add the new file "
            "as a new edition in EDITIONS instead of changing this one."
        )
    db.execute("begin transaction")
    if not recorded:
        db.execute("insert into hts_editions values (?, ?)", [edition, sha256])
    db.execute("delete from hts_lines where edition = ?", [edition])
    placeholders = ", ".join("?" for _ in COLUMNS)
    db.executemany(
        f"insert into hts_lines values ({placeholders})",
        [[row[name] for name, _ in COLUMNS] for row in rows],
    )
    db.execute("commit")


def main() -> None:
    path = download_edition(CURRENT_EDITION)
    rows = build_rows(json.loads(path.read_text()), CURRENT_EDITION)
    db = duckdb.connect(str(DATABASE_FILE))
    load_edition(db, CURRENT_EDITION, EDITIONS[CURRENT_EDITION]["sha256"], rows)
    print(
        db.sql(
            """
            select edition, count(*) as lines, count(code) as codes,
                   count(*) filter (where level = 10) as ten_digit_codes,
                   count(*) filter (where rate_source = 'own') as own_rates,
                   count(*) filter (where rate_source = '8-digit parent') as inherited_rates,
                   count(*) filter (where rate_kind in ('free', 'ad_valorem')) as numeric_rates,
                   count(*) filter (where rate_kind = 'other') as text_only_rates
            from hts_lines group by edition order by edition
            """
        )
    )
    db.close()


if __name__ == "__main__":
    main()
