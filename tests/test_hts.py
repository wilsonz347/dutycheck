"""Tests for loading the tariff schedule. Lines are copied from the 2027 edition."""

import duckdb
import pytest

from dutycheck.hts import build_rows, load_edition, parse_rate


def line(htsno, indent, description, general="", units=None):
    return {
        "htsno": htsno,
        "indent": str(indent),
        "description": description,
        "general": general,
        "units": units or [],
    }


# Consecutive lines from the 2027 schedule (women's apparel, heading 6211).
APPAREL = [
    line("6211", 0, "Track suits, ski-suits and swimwear; other garments:"),
    line("6211.43", 2, "Of man-made fibers:"),
    line("6211.43.05", 3, "Recreational performance outerwear", "16%"),
    line("", 4, "Coveralls, jumpsuits and similar apparel:"),
    line(
        "6211.43.05.07",
        5,
        "Other, insulated for cold weather protection (659)",
        units=["doz.", "kg"],
    ),
]


@pytest.fixture
def rows():
    return {row["line_no"]: row for row in build_rows(APPAREL, "2027_basic")}


def test_description_path_includes_lines_without_a_code(rows):
    assert rows[5]["description_path"] == (
        "Track suits, ski-suits and swimwear; other garments: > Of man-made fibers: > "
        "Recreational performance outerwear > Coveralls, jumpsuits and similar apparel: > "
        "Other, insulated for cold weather protection (659)"
    )
    assert rows[5]["parent_line_no"] == 4


def test_ten_digit_code_takes_the_rate_of_its_own_eight_digit_line(rows):
    assert rows[5]["general_rate_text"] == ""
    assert rows[5]["applicable_rate_text"] == "16%"
    assert rows[5]["rate_source"] == "8-digit parent"
    assert rows[5]["ad_valorem_percent"] == 16.0


def test_rate_is_not_guessed_from_a_different_code():
    # A 10-digit code whose nearest rated line above it is not its own 8-digit code.
    lines = [
        line("9999.00", 0, "Made-up heading"),
        line("9999.00.10", 1, "Rated line", "5%"),
        line("9999.00.20.00", 2, "Belongs to another 8-digit code"),
    ]
    rows = build_rows(lines, "test")
    assert rows[2]["applicable_rate_text"] is None
    assert rows[2]["rate_kind"] is None


def test_original_text_and_units_are_kept(rows):
    assert (
        rows[5]["description"] == "Other, insulated for cold weather protection (659)"
    )
    assert rows[5]["units"] == "doz., kg"
    assert rows[5]["code"] == "6211.43.05.07" and rows[5]["level"] == 10
    assert rows[4]["code"] is None and rows[4]["level"] is None


def test_parse_rate_only_converts_certain_forms():
    assert parse_rate("Free") == ("free", 0.0)
    assert parse_rate("6.5%") == ("ad_valorem", 6.5)
    assert parse_rate("6.5% ") == ("ad_valorem", 6.5)  # trailing space in the source
    assert parse_rate("46.3¢/kg + 14.9%") == ("other", None)
    assert parse_rate("The duty provided in the applicable subheading") == (
        "other",
        None,
    )
    assert parse_rate("") == (None, None)


def test_loading_an_edition_keeps_other_editions():
    db = duckdb.connect()
    load_edition(db, "2027_basic", "aaa", build_rows(APPAREL, "2027_basic"))
    load_edition(db, "2027_rev1", "bbb", build_rows(APPAREL[:2], "2027_rev1"))
    load_edition(db, "2027_rev1", "bbb", build_rows(APPAREL[:3], "2027_rev1"))  # reload
    counts = dict(
        db.execute("select edition, count(*) from hts_lines group by 1").fetchall()
    )
    assert counts == {"2027_basic": 5, "2027_rev1": 3}


def test_reloading_an_edition_from_a_different_file_stops():
    db = duckdb.connect()
    load_edition(db, "2027_basic", "aaa", build_rows(APPAREL, "2027_basic"))
    with pytest.raises(SystemExit):
        load_edition(db, "2027_basic", "changed", build_rows(APPAREL, "2027_basic"))
    count = db.execute("select count(*) from hts_lines").fetchone()[0]
    assert count == 5  # the existing edition is untouched
