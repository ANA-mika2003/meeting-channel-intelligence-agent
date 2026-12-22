"""Deadline rules (decision D17). The reference meeting is on Wednesday, 4 March 2026."""

from datetime import date

import pytest

from app.dates import resolve_deadline

WEDNESDAY = date(2026, 3, 4)


@pytest.mark.parametrize(
    ("wording", "expected"),
    [
        ("today", "2026-03-04"),
        ("by the end of the day", "2026-03-04"),
        ("tomorrow morning", "2026-03-05"),
        ("by Thursday", "2026-03-05"),
        ("Thursday this week", "2026-03-05"),
        ("this Friday", "2026-03-06"),
        ("by Wednesday", "2026-03-11"),  # never the day of the meeting itself
        ("on Monday", "2026-03-09"),
        ("this coming Monday", "2026-03-09"),
        ("by the end of the week", "2026-03-06"),
        ("by the end of next week", "2026-03-13"),
        ("by the eighteenth", "2026-03-18"),
        ("by the 4th", "2026-03-04"),
        ("by the third", "2026-04-03"),
        ("the twenty-first", "2026-03-21"),
        ("by 18 March", "2026-03-18"),
        ("the first of April", "2026-04-01"),
        ("February 2nd", "2027-02-02"),
        ("on Monday the ninth of March.", "2026-03-09"),
        ("May 5, 2027", "2027-05-05"),
        ("2026-03-20", "2026-03-20"),
    ],
)
def test_exact_wording_is_resolved_from_the_meeting_date(wording: str, expected: str) -> None:
    resolved = resolve_deadline(wording, f"I'll send it {wording}", WEDNESDAY)

    assert resolved == date.fromisoformat(expected)


@pytest.mark.parametrize(
    "wording",
    [
        "next week",
        "probably sometime next week",
        "next Friday",  # this week's or next week's: people disagree
        "this Monday",  # already past, or meant as the coming one
        "in a couple of days",
        "soon",
        "before the launch",
        "once the paint is dry",
        "by the 31st of February",
        "Tuesday the ninth of March",  # 9 March 2026 is a Monday
        "2026-02-30",
        "2026-03-03",  # already past
        "by the eighteenth of 2026",
        "18",
        "",
    ],
)
def test_vague_conditional_or_contradictory_wording_is_never_resolved(wording: str) -> None:
    assert resolve_deadline(wording, f"I'll send it {wording}", WEDNESDAY) is None


@pytest.mark.parametrize(
    ("wording", "context"),
    [
        ("tomorrow", "Maybe tomorrow, we'll see."),
        ("Friday", "It has to be done before Friday."),
        ("Friday", "I'll do it after Friday."),
        ("by Friday", "I'll have it probably by Friday."),
        ("Thursday", "Thursday or Friday, I'm not sure."),
        ("by Friday", "I'll do it by Friday if the paint is dry."),
        ("Monday", "I'll start the Monday week."),
    ],
)
def test_a_hedge_just_outside_the_quote_is_noticed(wording: str, context: str) -> None:
    assert resolve_deadline(wording, context, WEDNESDAY) is None


def test_a_hedge_in_another_clause_does_not_matter() -> None:
    context = "It's probably dull, but I'll do it by Friday, as soon as the paint arrives."

    assert resolve_deadline("by Friday", context, WEDNESDAY) == date(2026, 3, 6)


def test_the_year_changes_when_the_day_has_passed() -> None:
    assert resolve_deadline("the fifth", "", date(2026, 12, 29)) == date(2027, 1, 5)
