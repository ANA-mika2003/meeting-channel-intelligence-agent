"""Turning the wording of a deadline into a date, by fixed rules, and checking dates in answers.

The model never supplies a deadline. It only quotes the wording, and these rules either resolve it
or refuse. Only known phrases are accepted, so anything vague, conditional or unfamiliar stays
unspecified. The rules are listed as decision D17 in ``docs/decisions.md``. The second part uses
them to check that a day named in an answer comes from the quotes behind it (D72).
"""

import re
from collections.abc import Iterable
from datetime import date, timedelta
from typing import NamedTuple

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
MONTHS = (
    *("january", "february", "march", "april", "may", "june", "july"),
    *("august", "september", "october", "november", "december"),
)
_UNITS = (
    *("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth"),
    *("tenth", "eleventh", "twelfth", "thirteenth", "fourteenth", "fifteenth", "sixteenth"),
    *("seventeenth", "eighteenth", "nineteenth", "twentieth"),
)
ORDINALS = {word: day for day, word in enumerate(_UNITS, start=1)}
ORDINALS |= {f"twenty {word}": 20 + day for day, word in enumerate(_UNITS[:9], start=1)}
ORDINALS |= {"thirtieth": 30, "thirty first": 31}

_TIME_OF_DAY = r"(?: (?:morning|afternoon|evening|night))?"
_WEEKDAY = "|".join(WEEKDAYS)
_MONTH = "|".join(MONTHS)
_DAY = rf"\d{{1,2}}(?:st|nd|rd|th)|{'|'.join(sorted(ORDINALS, key=len, reverse=True))}"

_LEAD_IN = re.compile(r"(?:(?:by|on|due|until|no later than|the) )+")
_TODAY = re.compile(r"today|tonight|this (?:morning|afternoon|evening)|end of (?:the )?day")
_WEEKDAY_ONLY = re.compile(
    rf"(?P<this>this )?(?:coming )?(?P<weekday>{_WEEKDAY}){_TIME_OF_DAY}"
    r"(?P<this_week> this week)?"
)
_CALENDAR_DATE = re.compile(
    rf"(?:(?P<weekday>{_WEEKDAY}) (?:the )?)?"
    rf"(?:(?P<day>{_DAY})(?: (?:of )?(?P<month>{_MONTH}))?"
    rf"|(?P<bare_day>\d{{1,2}}) (?P<month_after>{_MONTH})"
    rf"|(?P<month_before>{_MONTH}) (?:the )?(?P<day_after>{_DAY}|\d{{1,2}}))"
    r"(?: (?P<year>\d{4}))?"
)

# Words next to the quoted wording that turn an exact date into a guess, a range or a condition.
_HEDGE_BEFORE = re.compile(
    r"\b(?:probably|maybe|perhaps|possibly|hopefully|ideally|sometime|around|about|roughly|before"
    r"|after|early|late|not|or|from|since|week of)(?: (?:by|on|the|of|until|sometime))*$"
)
_HEDGE_AFTER = re.compile(r"^ (?:or|if|unless|at the earliest|next week|week\b|ish\b)|^-?ish\b")


def _normalize(text: str) -> str:
    """Lower-case, without punctuation at the end, commas or repeated spaces."""
    cleaned = re.sub(r"[\s,]+", " ", text.lower())
    cleaned = re.sub(r"\b(twenty|thirty)-", r"\1 ", cleaned)
    return cleaned.strip(" .!?;:")


def resolve_deadline(wording: str, context: str, meeting_date: date) -> date | None:
    """Return the date that ``wording`` means, or None if it does not name exactly one day.

    Args:
        wording: the deadline as quoted, such as "by Thursday".
        context: the whole segment containing it, used to notice hedges just outside the quote.
        meeting_date: the date of the meeting in its own time zone.
    """
    position = context.find(wording)
    if position >= 0:
        # Only the same clause counts: a hedge before a comma or full stop is about something else.
        before = re.split(r"[.,;:!?]", context[:position].lower())[-1].rstrip()
        after = re.sub(r"\s+", " ", context[position + len(wording) :].lower())
        if _HEDGE_BEFORE.search(before) or _HEDGE_AFTER.match(after):
            return None

    text = _normalize(wording)
    text = text[match.end() :] if (match := _LEAD_IN.match(text)) else text
    if _TODAY.fullmatch(text):
        return meeting_date
    if re.fullmatch(rf"tomorrow{_TIME_OF_DAY}", text):
        return meeting_date + timedelta(days=1)

    friday = meeting_date + timedelta(days=4 - meeting_date.weekday())
    if re.fullmatch(r"end of (?:the |this )?week", text):
        return friday if friday >= meeting_date else None
    if re.fullmatch(r"end of next week", text):
        return friday + timedelta(days=7)

    if match := _WEEKDAY_ONLY.fullmatch(text):
        days_ahead = (WEEKDAYS.index(match["weekday"]) - meeting_date.weekday()) % 7 or 7
        # "This Monday", said on a Wednesday, could mean the past one or the coming one.
        this_week = match["this_week"] or (match["this"] and "coming" not in text)
        if this_week and meeting_date.weekday() + days_ahead > 6:
            return None
        return meeting_date + timedelta(days=days_ahead)

    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            return _not_past(date.fromisoformat(text), meeting_date)
        except ValueError:
            return None
    if match := _CALENDAR_DATE.fullmatch(text):
        return _resolve_calendar_date(match, meeting_date)
    return None


def mentions_calendar_date(text: str) -> bool:
    """Return whether the text names a day together with its month, such as "11 January"."""
    found = _CALENDAR_DATE.finditer(_normalize(text))
    return any(m["month"] or m["month_after"] or m["month_before"] for m in found)


def _day_number(match: re.Match[str]) -> int:
    text = match["day"] or match["bare_day"] or match["day_after"]
    return ORDINALS.get(text) or int(re.sub(r"\D", "", text))


def _resolve_calendar_date(match: re.Match[str], meeting_date: date) -> date | None:
    """Return the first matching day on or after the meeting; it must fit a stated weekday."""
    day = _day_number(match)
    month_name = match["month"] or match["month_after"] or match["month_before"]
    if match["year"] and not month_name:
        return None
    if month_name:
        month = MONTHS.index(month_name) + 1
        years = [int(match["year"])] if match["year"] else range(meeting_date.year, 9999)[:2]
        options = [(year, month) for year in years]
    else:
        # Two months are enough: a day that exists in neither does not occur.
        first = meeting_date.year * 12 + meeting_date.month - 1
        options = [(index // 12, index % 12 + 1) for index in (first, first + 1)]

    for year, month in options:
        try:
            resolved = date(year, month, day)
        except ValueError:
            continue
        if resolved >= meeting_date:
            stated = match["weekday"]
            return resolved if not stated or WEEKDAYS[resolved.weekday()] == stated else None
    return None


def _not_past(resolved: date, meeting_date: date) -> date | None:
    return resolved if resolved >= meeting_date else None


# --- Days named in an answer ----------------------------------------------------------------------

_ISO_DATE = re.compile(r"(?<![\d-])(\d{4})-(\d{2})-(\d{2})(?!\d)")
_NUMERIC_DATE = re.compile(r"(?<!\d)(\d{1,2})[/.](\d{1,2})[/.](\d{4})(?!\d)")
_NAMED_DATE = re.compile(rf"\b(?:{_CALENDAR_DATE.pattern})\b")
_NAMED_WEEKDAY = re.compile(rf"\b(?:{_WEEKDAY})\b")
_RELATIVE_DAY = re.compile(
    rf"(?<!next )(?<!last )(?<!day after )\b(?:{_TODAY.pattern}|tomorrow"
    rf"|end of (?:the |this |next )?week|(?:this )?(?:coming )?(?:{_WEEKDAY})(?: this week)?)\b"
)
_SHORT_MONTHS = {name[:3]: name for name in MONTHS if name != "may"} | {"sept": "september"}
_SHORT_MONTH = re.compile(rf"\b({'|'.join(sorted(_SHORT_MONTHS, reverse=True))})\b\.?")
# "The first" is usually about order. In a claim it is not taken for a day unless a month follows.
_BEFORE_A_DAY = re.compile(r"\b(?:on|by|until|before|after|from|for|to) the $")
_ORDER_WORDS = {"first", "second", "third"}


class _NamedDay(NamedTuple):
    """A day as a text states it. What the text leaves out is None."""

    wording: str
    day: int | None = None
    month: int | None = None
    year: int | None = None
    weekday: int | None = None

    def fits(self, other: "_NamedDay") -> bool:
        """Return whether everything stated here is stated there as well."""
        return all(mine in (None, theirs) for mine, theirs in zip(self[1:], other[1:], strict=True))


def find_unsupported_days(claim: str, evidence: Iterable[tuple[str, date]]) -> list[str]:
    """Return the days that a claim names although its evidence does not.

    Args:
        claim: one sentence of an answer.
        evidence: each cited quote, with the day on which it was said or written.

    A day is supported if a quote names it in any format, if a quote means it by the rules of D17
    ("by Thursday"), or if it is the date on which a quote was said. A weekday or a day of the
    month alone has to come from a quote. Months, years and clock times alone are not checked.
    Takes time linear in the length of the texts, for the few dates that a sentence contains.
    """
    # In lower case, "may" is a verb: "all 5 may start".
    stated = _find_named_days(re.sub(r"\bmay\b", "might", claim), in_claim=True)
    if not stated:
        return []
    known: list[_NamedDay] = []
    said_on: list[_NamedDay] = []
    for quote, spoken_on in evidence:
        named = _find_named_days(quote)
        known += named
        known += [_as_named(day) for day in _find_meant_days(quote, named, spoken_on)]
        said_on.append(_as_named(spoken_on))
    supported = {
        item.wording
        for item in stated
        if any(item.fits(other) for other in [*known, *(said_on if item.month else [])])
    }
    return [
        name for name in dict.fromkeys(item.wording for item in stated) if name not in supported
    ]


def _prepare(text: str) -> str:
    return _SHORT_MONTH.sub(lambda match: _SHORT_MONTHS[match[1]], _normalize(text))


def _without_dates(text: str) -> str:
    """Remove "Monday the eleventh", whose weekday does not mean the coming Monday."""
    return _NAMED_DATE.sub(lambda match: "|" if match["weekday"] else match[0], text)


def _find_named_days(text: str, in_claim: bool = False) -> list[_NamedDay]:
    text = _prepare(text)
    found = [_NamedDay(m[0], int(m[3]), int(m[2]), int(m[1])) for m in _ISO_DATE.finditer(text)]
    for match in _NUMERIC_DATE.finditer(text):  # 11/01 is a day in January or in November
        first, second, year = map(int, match.groups())
        found += [
            _NamedDay(match[0], first, second, year),
            _NamedDay(match[0], second, first, year),
        ]
    for match in _NAMED_DATE.finditer(text):
        month = match["month"] or match["month_after"] or match["month_before"]
        if not month and not match["weekday"]:
            before = text[: match.start()]
            counts = _BEFORE_A_DAY.search(before) and match["day"] not in _ORDER_WORDS
            if not (counts if in_claim else before.endswith("the ")):
                continue
        found.append(
            _NamedDay(
                match[0],
                _day_number(match),
                MONTHS.index(month) + 1 if month else None,
                int(match["year"]) if match["year"] else None,
                WEEKDAYS.index(match["weekday"]) if match["weekday"] else None,
            )
        )
    weekdays = _NAMED_WEEKDAY.finditer(_without_dates(text))
    return found + [_NamedDay(m[0], weekday=WEEKDAYS.index(m[0])) for m in weekdays]


def _find_meant_days(quote: str, named: Iterable[_NamedDay], spoken_on: date) -> set[date]:
    """Return the full dates that a quote means, seen from the day on which it was said."""
    text = _prepare(quote)
    meant = {
        resolve_deadline(match[0], "", spoken_on)
        for match in _RELATIVE_DAY.finditer(_without_dates(text))
    }
    if re.search(r"(?<!day before )\byesterday\b", text):
        meant.add(spoken_on - timedelta(days=1))
    for item in named:
        if not item.day:
            continue
        meant.add(resolve_deadline(item.wording, "", spoken_on))
        if item.month:
            # D17 only looks ahead, but "it shipped on 3 December" can also be about the past.
            near = range(spoken_on.year - 1, spoken_on.year + 2)
            years = [item.year] if item.year else near
            options = [_as_date(year, item.month, item.day) for year in years]
            meant.add(min(filter(None, options), key=lambda d: abs(d - spoken_on), default=None))
    return {day for day in meant if day}


def _as_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _as_named(day: date) -> _NamedDay:
    return _NamedDay("", day.day, day.month, day.year, day.weekday())
