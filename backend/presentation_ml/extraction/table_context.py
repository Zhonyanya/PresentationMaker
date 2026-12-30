"""Two-level column paths and independently located support for reported changes."""

import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from razdel import sentenize

from app.presentations.source_blocks import TableBlock, TextBlock


def _clean(value):
    return " ".join((value or "").split()).casefold().replace("ё", "е")


@dataclass(frozen=True)
class Header:
    row: int
    column: int
    text: str


@dataclass(frozen=True)
class Column:
    column: int
    path: tuple[Header, ...]
    role: str | None = None


def prompt_columns(rows) -> tuple[Column, ...]:
    """Expose complete plan groups to the planner without changing fact eligibility."""
    if len(rows) < 3 or not 2 <= len(rows[0]) <= 24:
        return ()
    if any(len(row) != len(rows[0]) for row in rows):
        return ()
    # A single cell above Plan/Actual is their common title, not a preamble.
    start = int(bool(rows[0][0] and not any(rows[0][1:]) and _clean(rows[1][0]) != "план"))
    if len(rows) < start + 3:
        return ()
    top, sub = rows[start : start + 2]
    labels = [_clean(s) for s in sub]
    if "план" not in labels:
        return columns(rows)
    if any(len(v or "") > 160 for v in (*top, *sub)):
        return ()
    first = labels.index("план")
    if any(labels[:first]) or any(not _clean(v) for v in top[1:first]):
        return ()
    # Only explicit parent cells may start a group. Require the whole group
    # to match so that an unlabelled sibling cannot inherit a guessed role.
    groups = [i for i in range(first, len(top)) if _clean(top[i])]
    if not groups or groups[0] != first or len({_clean(top[i]) for i in groups}) != len(groups):
        return ()
    result = []
    for left, end in zip(groups, [*groups[1:], len(top)], strict=True):
        children = labels[left:end]
        if children[:2] != ["план", "факт"]:
            return ()
        if len(children) != 2 and not (
            len(children) == 3 and children[2] in {"%", "% исполнения", "% выполнения"}
        ):
            return ()
        parent = Header(start + 1, left + 1, top[left])
        for i in range(left, end):
            role = ("plan", "actual", "percent")[i - left]
            child = Header(start + 2, i + 1, sub[i])
            result.append(Column(i + 1, (parent, child), role))
    return tuple(result)


def columns(rows) -> tuple[Column, ...]:
    """Accept explicit total/detail and plan/actual groups, never arbitrary fill-right."""
    if len(rows) < 3 or not 3 <= len(rows[0]) <= 24:
        return ()
    # A merged introductory paragraph may precede the grid in a native PDF.
    start = int(bool(rows[0][0] and not any(rows[0][1:])))
    if len(rows) < start + 3 or any(len(row) != len(rows[0]) for row in rows):
        return ()
    top, sub = rows[start : start + 2]
    if sub[0] or any(len(c or "") > 160 for c in (*top, *sub)):
        return ()
    result = []
    grouped = False
    parent = None
    for i in range(1, len(top)):
        if _clean(top[i]):
            parent = Header(start + 1, i + 1, top[i])
        elif parent is None:
            return ()
        path = (parent,)
        if sub[i]:
            path += (Header(start + 2, i + 1, sub[i]),)
        if parent.column != i + 1:
            first, child = _clean(sub[parent.column - 1]), _clean(sub[i])
            if not (
                (first == "всего" and child.startswith("в том числе "))
                or (first == "план" and child == "факт" and i == parent.column)
            ):
                return ()
            grouped = True
        result.append(Column(i + 1, path))
    keys = [tuple(_clean(h.text) for h in col.path) for col in result]
    return tuple(result) if grouped and len(set(keys)) == len(keys) else ()


_MONTHS = "январь февраль март апрель май июнь июль август сентябрь октябрь ноябрь декабрь".split()
_GENITIVE = (
    "января февраля марта апреля мая июня июля августа сентября октября ноября декабря"
).split()
_DATED = re.compile(
    r"(?P<metric>[а-я][а-я -]{1,79}?) (?P<period>за (?P<month>[а-я]+) [1-9]\d{3} г\."
    r"|на (?P<day>\d{2}\.\d{2}\.\d{4}))"
)
_CHANGE = re.compile(r"(?:прирост|изменение),? (м/м|г/г)")
_NUM = r"(?:0|[1-9]\d{0,11})(?:[,.]\d{1,6})?"
_PERCENT = re.compile(rf"([+−-]?)({_NUM}) ?%")
_LEVEL = re.compile(rf"({_NUM}) ((?:(?:тыс\.|млн|млрд|трлн) )?(?:руб\.|шт\.|ед\.|т|кг))")
_UP = r"(?:(?:вырос|возрос)(?:ла|ли|ло)?|увеличил(?:ся|ась|ись|ось))"
_DOWN = r"(?:снизил(?:ся|ась|ись|ось)|сократил(?:ся|ась|ись|ось)|упал(?:а|и|о)?)"
_UNSAFE = re.compile(
    r"\b(?:не|ни|если|без|или|около|более|менее|почти|прогноз\w*|ожида\w*|план\w*|оцен\w*"
    r"|возможно|предположительно)\b"
)


@dataclass(frozen=True)
class Support:
    block_id: str
    page: int
    start: int
    stop: int
    quote: str
    row: int | None = None
    column: int | None = None


@dataclass(frozen=True)
class Change:
    metric: str
    row: int
    column: Column
    period: str
    basis: str
    delta: str
    direction: str
    support: Support


def _proof_pattern(metric, previous, basis, direction, delta, level):
    """Match one clause. A matching percentage anywhere on the page is insufficient."""
    verb = _UP if direction == "increase" else _DOWN
    when = (
        rf"(?:относительно {previous}|к предыдущему месяцу|за месяц)"
        if basis == "м/м"
        else r"(?:за год|год к году)"
    )
    action = rf"(?:{verb} {when}|{when} {verb})"
    amount, unit = level.groups()
    units = re.escape(unit).replace(r"руб\.", r"(?:руб\.|рублей|рубля|рубль)")
    total = rf"{re.escape(amount)} {units}"
    percent = rf"{re.escape(delta)} ?%"
    direct = rf"на {percent} и составил[аои]? {total}"
    # A parenthetical rate can follow the new level and a historical comparison.
    rate = "годовой" if basis == "г/г" else "месячный"
    parenthesis = (
        rf"с (?P<before>{_NUM}) до {total} \({rate} темп прироста составил {percent}"
        rf"(?:, за \d{{4}} г\. [–—-] {_NUM} ?%)?\)"
    )
    modifier = r"(?: по [а-я-]+)?(?:, [а-я-]+нн(?:ых|ым|ые|ая|ого) [^\d,.;:%!?]{1,60},)?"
    return re.compile(rf"{re.escape(metric)}{modifier} {action} (?:{direct}|{parenthesis})\.?")


def _consistent(match, level, delta, direction):
    """Allow rounding of both printed levels, but never reverse the reported direction."""
    if not match:
        return False
    if not match["before"]:
        return True
    before, after, rate = (Decimal(v.replace(",", ".")) for v in (match["before"], level, delta))
    if not before or before == after or (after > before) != (direction == "increase"):
        return False
    factor = 1 + (rate if direction == "increase" else -rate) / 100
    if factor < 0:
        return False

    def rounding(number):
        return Decimal("0.5").scaleb(number.as_tuple().exponent)

    tolerance = rounding(after) + rounding(before) * factor + before * rounding(rate) / 100
    return abs(before * factor - after) <= tolerance


def changes(table: TableBlock, preceding: TextBlock | None):
    """Promote only a named, dated total whose level AND change are repeated in prose."""
    paths = columns(table.rows)
    if not table.comparable or not paths or table.page is None:
        return
    offset = paths[0].path[0].row - 1
    levels = table.rows[offset + 2]
    if levels[0]:
        return
    if offset:
        text, block_id = table.rows[0][0], table.id
    elif preceding and preceding.page == table.page:
        text, block_id = preceding.text, preceding.id
    else:
        return
    if len(text) > 8000:
        return
    sentences = [
        s for s in sentenize(text) if len(s.text) <= 480 and not _UNSAFE.search(_clean(s.text))
    ]
    labels = [
        (i, m[1])
        for i, row in enumerate(table.rows[offset + 3 :], offset + 4)
        if (m := _CHANGE.fullmatch(_clean(row[0])))
    ]
    counts = Counter(basis for _, basis in labels)
    candidates = []
    for col in paths:
        if len(col.path) > 1 and _clean(col.path[1].text) != "всего":
            continue
        header = " ".join(col.path[0].text.split())
        match = _DATED.fullmatch(_clean(header))
        level = _LEVEL.fullmatch(_clean(levels[col.column - 1]))
        if not match or not level or _UNSAFE.search(_clean(header)):
            continue
        if match["day"]:
            try:
                month = datetime.strptime(match["day"], "%d.%m.%Y").month
            except ValueError:
                continue
        elif match["month"] in _MONTHS:
            month = _MONTHS.index(match["month"]) + 1
        else:
            continue
        previous = _GENITIVE[month - 2]
        for row, basis in labels:
            value = _PERCENT.fullmatch(_clean(table.rows[row - 1][col.column - 1]))
            if counts[basis] != 1 or not value or not any(c in "123456789" for c in value[2]):
                continue
            direction = "decrease" if value[1] in ("-", "−") else "increase"
            pattern = _proof_pattern(match["metric"], previous, basis, direction, value[2], level)
            proofs = [
                s
                for s in sentences
                if _consistent(pattern.fullmatch(_clean(s.text)), level[1], value[2], direction)
            ]
            if len(proofs) != 1:
                continue
            s = proofs[0]
            proof = Support(
                block_id,
                table.page,
                s.start,
                s.stop,
                s.text,
                1 if offset else None,
                1 if offset else None,
            )
            candidates.append(
                Change(
                    header[: match.end("metric")],
                    row,
                    col,
                    header[match.start("period") :],
                    basis,
                    value[2],
                    direction,
                    proof,
                )
            )
    # One sentence cannot select between otherwise identical columns for different years.
    uses = Counter(c.support for c in candidates)
    yield from (c for c in candidates if uses[c.support] == 1)
