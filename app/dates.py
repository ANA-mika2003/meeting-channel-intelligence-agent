"""Turning the wording of a deadline into a date, by fixed rules.

The model never supplies a date. It only quotes the wording, and these rules either resolve it or
refuse. Only known phrases are accepted, so anything vague, conditional or unfamiliar stays
unspecified. The rules are listed as decision D17 in ``docs/decisions.md``.
"""

import re
from datetime import date, timedelta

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


def _resolve_calendar_date(match: re.Match[str], meeting_date: date) -> date | None:
    """Return the first matching day on or after the meeting; it must fit a stated weekday."""
    day_text = match["day"] or match["bare_day"] or match["day_after"]
    day = ORDINALS.get(day_text) or int(re.sub(r"\D", "", day_text))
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
