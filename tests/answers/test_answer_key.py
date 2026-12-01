from __future__ import annotations

from django_ag_ui.answers.answer_key import answer_key


def test_subject_and_version_fields_stay_apart() -> None:
    assert answer_key("7", "explain", "r", "1", "23") != answer_key("7", "explain", "r", "12", "3")


def test_the_owner_is_part_of_the_key() -> None:
    assert answer_key("7", "explain", "r", "1", "2") != answer_key("8", "explain", "r", "1", "2")


def test_the_key_fits_a_thread_id_and_holds_no_slash() -> None:
    key = answer_key("7" * 200, "explain/x", "r", "a/b", "v")

    assert key.startswith("ans-")
    assert len(key) == 44
    assert "/" not in key
