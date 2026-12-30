"""Reconstruct local numeric predicates without reading proposed argument values."""

import re
from dataclasses import dataclass

from .quantities import amount_matches
from .relations import _DOWN, _MEASURE, _MONTH, _UP
from .report_relations import _metric

# The entire sentence must be accounted for. A number placeholder has one owner.
_YEAR = r"(?:19|20)[0-9]{2}(?: год[ау]?| г\.)?"
_PART = (
    rf"{_MONTH}|(?:(?:перв|втор|четв[её]рт)(?:ом|ый|ого|ое)|треть(?:ем|его|е)|третий|"
    r"[1-4](?:-й|-м)?|I{1,3}|IV) (?:квартал[ае]?|кв\.|полугоди[еяи])|"
    r"(?:[1-9]|1[0-2]) (?:месяцев|мес\.)|полугоди[еяи]"
)
_PERIOD = rf"(?:по итогам|за|в) ((?:(?:{_PART}) )?{_YEAR})"
_FRONT = re.compile(rf"^{_PERIOD},? ", re.I)
_BACK = re.compile(rf" {_PERIOD}$", re.I)
_FINANCIAL = re.compile(
    r"(?:(?:консолидированн(?:ая|ые|ый)|скорректированн(?:ая|ые|ый)|общ(?:ая|ие|ий)|"
    r"чист(?:ая|ые|ый)|валов(?:ая|ые|ый)|операционн(?:ая|ые|ый)|процентн(?:ая|ые|ый)|"
    r"свободный|совокупн(?:ая|ые|ый)|розничная|денежный) ){0,3}"
    r"(?:выручка|прибыль|убыток|доходы?|расходы|продажи|затраты|инвестиции|долг|"
    r"рентабельность(?: по EBITDA)?|маржа|EBITDA|EBIT|OIBDA|чистый денежный поток|"
    r"капитальные затраты|активы|кредитный портфель|объ[её]мы? (?:продаж|производства|реализации))"
    r"(?: группы| компании| банка)?",
    re.I,
)
_LEVEL = rf"(?:{_MEASURE.pattern}|был[аои]? рав(?:ен|на|но|ны))"
_BASIS = (
    r"(?:год к году|г/г|по сравнению с (?:предыдущим годом|"
    r"аналогичным периодом (?:прошлого|предыдущего) года))"
)
_ACTION = re.compile(
    rf"^(.+?)(?: (?:({_LEVEL})|({_UP.pattern}|{_DOWN.pattern})) | ?(?:—|–|:) )(.+)$", re.I
)
_GROWTH = re.compile(rf"на @0(?: ({_BASIS}))?(?:(?:,? до| и {_LEVEL}|, достигнув) @1)?", re.I)
_RESULT = re.compile(
    rf"@0(?:, (увеличившись|снизившись|сократившись) на @1(?: ({_BASIS}))?)?", re.I
)


@dataclass(frozen=True)
class Reading:
    name: str
    relation: str
    fields: tuple[tuple[str, str], ...]


def readings(quote):
    if len(quote) > 500 or "@" in quote or "\n" in quote:
        return ()
    matches = list(amount_matches(quote))
    if not 1 <= len(matches) <= 2:
        return ()
    parts, values, start = [], [], 0
    for i, match in enumerate(matches):
        value = match["number"]
        if match.start() != match.start("number") or not re.fullmatch(
            r"(?:[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3})+|[0-9]+)(?:[.,][0-9]+)?", value
        ):
            return ()
        parts.extend((quote[start : match.start()], f"@{i}"))
        values.append((value, quote[match.end("number") : match.end()].strip()))
        start = match.end()
    parts.append(quote[start:])
    text = re.sub(r"^[•–—-] ", "", " ".join("".join(parts).split())).rstrip(".;")
    front = _FRONT.match(text)
    action = _ACTION.fullmatch(text[front.end() :] if front else text)
    if not action:
        return ()
    name, level, change, tail = action.groups()
    middle = _BACK.search(name)
    back = _BACK.search(tail)
    periods = [m[1] for m in (front, middle, back) if m]
    if len(periods) > 1:
        return ()
    if middle:
        name = name[: middle.start()]
    if back:
        tail = tail[: back.start()]
    period = periods[0] if periods else None
    if len(name) > 120 or name not in quote or (period and period not in quote):
        return ()
    if not _FINANCIAL.fullmatch(name) and not _metric(name):
        return ()
    if change:
        if tail == "до @0" and period:
            if matches[0]["points"] or matches[0]["basis"]:
                return ()
            return (
                Reading(
                    name,
                    "metric_observation",
                    (
                        ("period", period),
                        ("direction", "increase" if _UP.fullmatch(change.lower()) else "decrease"),
                        ("value", values[0][0]),
                        ("unit", values[0][1]),
                    ),
                ),
            )
        match = _GROWTH.fullmatch(tail)
        if not match:
            return ()
        up = bool(_UP.fullmatch(change.lower()))
        basis = match[1]
        delta, final = 0, 1
    else:
        match = _RESULT.fullmatch(tail)
        if not match or (not level and (not period or len(values) != 1)):
            return ()
        up = (match[1] or "").lower() == "увеличившись"
        basis = match[2]
        delta, final = 1, 0
    result = []
    fields = {"period": period} if period else {}
    if final < len(values):
        value, unit = values[final]
        if matches[final]["points"] or matches[final]["basis"]:
            return ()
        result.append(
            Reading(name, "metric_observation", tuple(dict(fields, value=value, unit=unit).items()))
        )
    if delta < len(values) and (period or (basis and final >= len(values))):
        value, unit = values[delta]
        if basis:
            fields["comparison_period" if period else "basis"] = basis
        fields.update(delta=value, unit=unit, direction="increase" if up else "decrease")
        result.append(Reading(name, "metric_change", tuple(fields.items())))
    return tuple(result)
