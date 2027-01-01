"""Tests for test-set sampling and description cleaning."""

from collections import Counter

import pytest

from dutycheck.test_set import (
    apply_description_edits,
    clean_description,
    format_code,
    label_case,
    sample_group,
)

# Real description (NY ruling for an electric motorcycle) with a leaking last sentence.
MOTORCYCLE = (
    "Electric Motorcycle model HYP-EBB-1109, designed for children aged 5 and above, "
    "with max speed 13mph, max rider weight 120lbs, and range 6-7 miles. It lacks "
    "pedals and is not classified as a bicycle or e-bike."
)


def test_clean_description_drops_classification_sentence():
    assert clean_description(MOTORCYCLE) == (
        "Electric Motorcycle model HYP-EBB-1109, designed for children aged 5 and "
        "above, with max speed 13mph, max rider weight 120lbs, and range 6-7 miles."
    )


def test_clean_description_removes_stray_codes():
    assert clean_description("Steel bed rail, code 9403.20.0050 on label.") == (
        "Steel bed rail, code on label."
    )


def test_clean_description_drops_ruling_reference():
    assert (
        clean_description(
            "Nylon pet carrier with mesh sides. It is similar to the product in NY N014655."
        )
        == "Nylon pet carrier with mesh sides."
    )


def test_label_case():
    assert label_case("8302496055", "8302496055") == "agree"
    assert label_case("8807300030", "8302496055") == "disagree"
    # Same first 8 digits, different last two: left out.
    assert label_case("6211431076", "6211431078") is None


def test_format_code_is_uniform():
    assert format_code("8302496055") == "8302.49.6055"


def test_description_edit_is_applied():
    edits = [{"ruling_id": "NY N350018", "find": " CEASE", "replace": ""}]
    assert apply_description_edits("NY N350018", "Steel bed rail. CEASE", edits) == (
        "Steel bed rail."
    )


def test_description_edit_that_no_longer_matches_stops():
    edits = [{"ruling_id": "NY N350018", "find": "not in text", "replace": ""}]
    with pytest.raises(SystemExit):
        apply_description_edits("NY N350018", "Steel bed rail.", edits)


def test_excluding_a_case_only_swaps_that_case():
    cases = make_cases({f"{n:02d}": 5 for n in range(1, 40)})
    before = sample_group(cases, seed=3, max_per_chapter=12)
    removed = before[10]["ruling_id"]
    after = sample_group(
        cases, seed=3, max_per_chapter=12, excluded_ids=frozenset({removed})
    )
    before_ids = {c["ruling_id"] for c in before}
    after_ids = {c["ruling_id"] for c in after}
    assert len(after) == 100
    assert before_ids - after_ids == {removed}
    assert len(after_ids - before_ids) == 1


def make_cases(chapter_sizes: dict[str, int]) -> list[dict]:
    return [
        {"ruling_id": f"{chapter}-{i}", "chapter": chapter}
        for chapter, size in chapter_sizes.items()
        for i in range(size)
    ]


def test_sample_group_respects_chapter_cap():
    # One huge chapter and many small ones: the huge one must stop at the cap.
    cases = make_cases({"95": 80} | {f"{n:02d}": 3 for n in range(1, 40)})
    chosen = sample_group(cases, seed=1, max_per_chapter=12)
    assert len(chosen) == 100
    assert max(Counter(c["chapter"] for c in chosen).values()) <= 12


def test_sample_group_is_repeatable_and_order_independent():
    cases = make_cases({f"{n:02d}": 5 for n in range(1, 40)})
    first = sample_group(cases, seed=7, max_per_chapter=12)
    second = sample_group(list(reversed(cases)), seed=7, max_per_chapter=12)
    assert [c["ruling_id"] for c in first] == [c["ruling_id"] for c in second]
