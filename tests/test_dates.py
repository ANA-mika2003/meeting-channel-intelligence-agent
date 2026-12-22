"""Deadlines (D17) and days in answers (D72). The meeting is on Wednesday, 4 March 2026."""

from datetime import date

import pytest

from app.dates import find_unsupported_days, resolve_deadline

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


# --- Days named in an answer ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("claim", "quote"),
    [
        # The same day in another format
        ("The gate opens on 18 March 2026.", "the gate opens on the eighteenth of March"),
        ("The gate opens on March 18th, 2026.", "the gate opens on 18 March"),
        ("The gate opens on 2026-03-18.", "the gate opens on Wednesday the eighteenth"),
        ("The gate opens on Wednesday, 18 March.", "it opens on 18 Mar."),
        ("The gate opens on 18/03/2026.", "it opens on 18 March"),
        ("The gate opens on 3/18/2026.", "it opens on 18 March"),
        ("The gate opens on 18 March.", "due 2026-03-18"),
        ("The gate opens on the 18th.", "it opens on the eighteenth"),
        ("The gate opens on the twenty-first.", "it opens on the 21st"),
        ("The gate opens on 5 January 2027.", "it opens on 5 January"),
        ("It moved from 12 March to 18 March.", "on the 18th of March instead of the twelfth"),
        # Meant by the rules for relative dates
        ("Ben paints on Thursday, 5 March 2026.", "I'll paint it tomorrow"),
        ("Ben paints on 6 March.", "I'll paint it by Friday"),
        ("Ben paints on Friday.", "I'll paint it by the end of the week"),
        ("Ben finishes by 13 March.", "by the end of next week"),
        ("Ben painted it on 3 March.", "I painted it yesterday"),
        ("The gate broke on 27 February 2026.", "it broke on 27 February"),
        # The day of the conversation itself
        ("On 4 March 2026 the team chose green.", "let's take green"),
        # Not resolved, but repeated
        ("Ben paints next Friday.", "I'll paint it next Friday"),
        # No day at all
        ("The gate opens in March 2026.", "the gate opens soon"),
        ("The first gate is the second of 18.", "one gate after the other"),
        ("After the first test, all 5 may start.", "test one, then everybody starts"),
        ("Ben works Mondays and marches on.", "every week"),
    ],
)
def test_a_day_that_the_evidence_gives_is_accepted(claim: str, quote: str) -> None:
    assert find_unsupported_days(claim, [(quote, WEDNESDAY)]) == []


@pytest.mark.parametrize(
    ("claim", "quote", "wrong"),
    [
        ("The gate opens on 25 March.", "it opens on the eighteenth of March", "25 march"),
        ("The gate opens on 18 April.", "it opens on the eighteenth of March", "18 april"),
        ("The gate opens on 18 March 2027.", "it opens on 18 March", "18 march 2027"),
        ("The gate opens on Monday 18 March.", "it opens on 18 March", "monday 18 march"),
        ("The gate opens on 2026-03-19.", "it opens on 18 March", "2026-03-19"),
        ("The gate opens on 19/03/2026.", "it opens on 18 March", "19/03/2026"),
        ("The gate opens on Mar 19.", "it opens on 18 March", "march 19"),
        ("The gate opens on the 19th.", "it opens on the eighteenth", "19th"),
        ("The gate opens on May 5.", "it opens in May", "may 5"),
        ("The gate opens on 18 March.", "the gate opens soon", "18 march"),
        ("Ben paints on Friday.", "I'll paint it by Thursday", "friday"),
        ("Ben paints on 6 March.", "I'll paint it tomorrow", "6 march"),
        ("Ben paints on 12 March.", "I'll paint it on Thursday", "12 march"),
        # People disagree on what these mean, so no date may be made of them
        ("Ben paints on 13 March.", "I'll paint it next Friday", "13 march"),
        ("Ben paints on 5 March.", "I'll paint it the day after tomorrow", "5 march"),
        # The weekday of a full date does not also mean the coming one
        ("The gate opens on 9 March.", "it opens on Monday the sixteenth of March", "9 march"),
        # The meeting was on a Wednesday, but nobody named that day
        ("Ben paints on Wednesday.", "I'll paint it soon", "wednesday"),
        ("It moved from 11 March to 18 March.", "it opens on 18 March now", "11 march"),
    ],
)
def test_a_day_that_the_evidence_does_not_give_is_named(claim: str, quote: str, wrong: str) -> None:
    assert find_unsupported_days(claim, [(quote, WEDNESDAY)]) == [wrong]


def test_relative_days_count_from_the_quote_that_contains_them() -> None:
    quotes = [("I'll paint it tomorrow", date(2026, 3, 4)), ("done", date(2026, 3, 9))]

    assert find_unsupported_days("Planned for 5 March, done on 9 March.", quotes) == []
    assert find_unsupported_days("It was done on 10 March.", quotes) == ["10 march"]
