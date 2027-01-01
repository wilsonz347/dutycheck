"""Tests for test-set sampling and description cleaning."""

from collections import Counter

import pytest

from dutycheck.test_set import (
    apply_description_edits,
    check_group_limits,
    clean_description,
    describe_changes,
    fingerprint,
    format_code,
    label_case,
    sample_group,
    select_frozen_cases,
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


# --- Freezing the test set --------------------------------------------------


def make_full_cases(ruling_ids: list[str], group: str = "agree") -> list[dict]:
    return [
        {
            "ruling_id": ruling_id,
            "chapter": ruling_id[:2],
            "date": "2024-01-01",
            "cleaned_description": f"product {ruling_id}",
            "proposed_code": "8302.49.6055",
            "final_code": "8302.49.6055",
            "group": group,
        }
        for ruling_id in ruling_ids
    ]


def test_frozen_cases_survive_a_change_in_candidates():
    # Simulates an extraction-rule change that removes one non-test ruling from
    # the candidates. Resampling from scratch would reshuffle; frozen selection
    # must return exactly the listed cases.
    frozen_ids = ["10-a", "20-b", "30-c"]
    before = make_full_cases(frozen_ids + ["40-d", "50-e"])
    after = make_full_cases(frozen_ids + ["50-e"])
    assert [
        c["ruling_id"] for c in select_frozen_cases(after, frozen_ids)
    ] == frozen_ids
    assert fingerprint(select_frozen_cases(before, frozen_ids)) == fingerprint(
        select_frozen_cases(after, frozen_ids)
    )


def test_frozen_case_that_no_longer_qualifies_stops():
    with pytest.raises(SystemExit):
        select_frozen_cases(make_full_cases(["10-a"]), ["10-a", "20-b"])


def test_fingerprint_changes_when_an_answer_changes():
    cases = make_full_cases(["10-a", "20-b"])
    changed = [dict(case) for case in cases]
    changed[0]["group"] = "disagree"
    assert fingerprint(cases) != fingerprint(changed)


def test_refill_keeps_reviewed_cases_and_fills_only_the_gap():
    cases = make_cases({f"{n:02d}": 5 for n in range(1, 40)})
    reviewed = sample_group(cases, seed=5, max_per_chapter=12)
    reviewed_ids = frozenset(c["ruling_id"] for c in reviewed)
    dropped = reviewed[0]["ruling_id"]
    # Shrink the candidate pool (as a rule change might), and exclude one case.
    smaller_pool = [c for c in cases if c["ruling_id"] not in reviewed_ids][
        :20
    ] + reviewed
    refilled = sample_group(
        smaller_pool,
        seed=5,
        max_per_chapter=12,
        excluded_ids=frozenset({dropped}),
        keep_ids=reviewed_ids,
    )
    refilled_ids = {c["ruling_id"] for c in refilled}
    assert len(refilled) == 100
    assert reviewed_ids - refilled_ids == {dropped}


def test_describe_changes_names_the_changed_field():
    reviewed = make_full_cases(["10-a", "20-b"])
    current = [dict(case) for case in reviewed]
    current[1]["group"] = "disagree"
    assert describe_changes(reviewed, current) == ["20-b: group 'agree' -> 'disagree'"]


def test_group_over_100_after_a_label_flip_stops():
    # 100 agree cases kept, plus one kept case that flipped into agree.
    cases = make_full_cases([f"{n % 90:02d}-{n}" for n in range(101)])
    with pytest.raises(SystemExit):
        check_group_limits(cases)
