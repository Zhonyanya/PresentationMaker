"""Potential disagreements. Never resolve a tie by order, frequency or recency."""

import re
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from app.presentations.source_blocks import SourceDocument, TextBlock

from .quantities import bound_kind, disjoint_bounds, extract_quantities, product_count

_MONTHS = ('января февраля марта апреля мая июня июля августа сентября октября ноября декабря'
           .split())
_DATE = r'\d{1,2} (?:' + '|'.join(_MONTHS) + r')(?: \d{4} года)?'
_EVENT = r'(?:переезд|открытие|встреча|заседание|конференция|запуск|форум|совещание|выставка)'
_SCHEDULE = re.compile(
    rf'(?:В протоколе (?P<version>[А-ЯЁA-Z]|\d{{1,4}})'
    rf'(?:, помеченном (?P<stamp>{_DATE}),)? указано: )?'
    rf'(?P<event>{_EVENT}(?: «[^«»\n]{{1,80}}»)?) запланирован[ао]? на (?P<day>{_DATE})'
    r'(?:, предусмотрено (?P<amount>\d+(?:[,.]\d+)?) (?P<unit>(?:(?:тыс\.|млн) )?рублей))?'
    r'(?:, ответственн(?:ая|ый) — [а-яё -]{2,80})?\.?', re.I,
)


def _day(text):
    day, month, *rest = text.lower().split()
    try:
        dt = date(int(rest[0]) if rest else 2000, _MONTHS.index(month) + 1, int(day))
    except ValueError:
        return None
    return dt.month, dt.day, dt.year if rest else None


def schedule(text):
    """Extract versioned or named events without borrowing the document year."""
    match = _SCHEDULE.fullmatch(text)
    if not match or not _day(match['day']):
        return
    version = match['version']
    if not version and '«' not in match['event']:
        return
    fields = {'version': version} if version else {}
    if stamp := match['stamp']:
        if not _day(stamp):
            return
        fields['version_date'] = stamp
    yield match['event'], 'scheduled_for', 'дата', dict(fields, value=match['day'])
    if match['amount']:
        if year := _day(match['day'])[2]:
            fields['event_year'] = str(year)
        yield match['event'], 'event_budget', 'бюджет', dict(
            fields, value=match['amount'], unit=match['unit'],
        )


@dataclass(frozen=True)
class Conflict:
    id: str
    kind: str


def _amount(fields):
    raw = fields['value'] + ' ' + fields['unit']
    q = next(extract_quantities(SourceDocument((TextBlock('v', raw),))), None)
    if q and q.kind == 'exact' and q.text == raw:
        return q.unit, q.value
    return None


def event_scope(edge):
    """Dates and budgets share quotes, so select all disputed versions together."""
    fields = dict(edge.qualifiers)
    year = (str(_day(fields['value'])[2] or '') if edge.relation == 'scheduled_for'
            else fields.get('event_year', ''))
    return edge.subject, year, bool(fields.get('version'))


_MONTH_NUMBER = {
    name: i for forms in (
        'январь февраль март апрель май июнь июль август сентябрь октябрь ноябрь декабрь',
        'январе феврале марте апреле мае июне июле августе сентябре октябре ноябре декабре',
    ) for i, name in enumerate(forms.split(), 1)
}


def period_key(period: str) -> str:
    if re.fullmatch(r'\d{4} (?:год[уа]?|г\.)', period):
        return period[:4]
    month = re.fullmatch(r'([а-я]+) (\d{4}) (?:год[уа]?|г\.)', period.casefold())
    if month and month[1] in _MONTH_NUMBER:
        return f'{month[2]}-{_MONTH_NUMBER[month[1]]:02d}'
    return period


def numeric_key(qualifiers):
    """Canonical identity for selection only. Leave raw values and units in the graph."""
    fields = dict(qualifiers)
    if 'period' in fields:
        fields['period'] = period_key(fields['period'])
    unit = fields.get('unit')
    if unit:
        converted = {}
        for key in ('value', 'delta', 'before', 'after', 'first_value', 'second_value'):
            if key not in fields:
                continue
            amount = _amount({'value': fields[key], 'unit': unit})
            if not amount:
                break
            converted['unit'], converted[key] = amount
        else:
            fields.update(converted)
    return tuple(sorted(fields.items()))


def observation_points(edge):
    """Index year pairs without adding edges or manufacturing new source addresses."""
    if edge.relation != 'metric_comparison' or edge.table_row is not None:
        return (edge,)
    fields = dict(edge.qualifiers)
    if not fields.get('unit') or not all(
        re.fullmatch(r'\d{4}', fields.get(f'{side}_period', '')) and f'{side}_value' in fields
        for side in ('first', 'second')
    ):
        return (edge,)
    common = {k: v for k, v in fields.items() if k not in {
        'first_period', 'second_period', 'first_value', 'second_value',
    }}
    points = []
    for side in ('first', 'second'):
        year = fields[f'{side}_period']
        point = dict(common, period=year, value=fields[f'{side}_value'])
        points.append(replace(edge, relation='metric_observation', qualifiers=tuple(point.items()),
                              conflict=edge.conflict if year in edge.disputed_periods else None))
    return tuple(points)


def annotate(edges):
    groups = defaultdict(list)
    directions = defaultdict(set)
    comparison_years = {}
    indexed = ((i, point) for i, original in enumerate(edges)
               for point in observation_points(original))
    for i, edge in indexed:
        fields = dict(edge.qualifiers)
        if edge.status in {'forecast', 'proposed'}:
            continue
        if edge.table_row is not None:
            if edge.table_column is None:
                continue
            fields.pop('table')
            fields.pop('row')
        if 'period' in fields:
            fields['period'] = period_key(fields['period'])
        negative = fields.pop('negated', '') == 'true' or edge.status == 'denied'
        status = 'reported' if edge.status == 'denied' else edge.status
        base = edge.subject, edge.relation, edge.product_lemma or edge.target, status
        kind = 'polarity'
        value = None
        if edge.relation in {'scheduled_for', 'event_budget'}:
            base += event_scope(edge)
            if edge.relation == 'scheduled_for':
                month, day, _ = _day(fields['value'])
                kind, value = 'date', (month, day)
            else:
                amount = _amount(fields)
                if not amount:
                    continue
                kind, value = 'budget', amount[1]
                base += (amount[0],)
        elif edge.relation == 'rate_decision':
            base += (_day(fields['period'].lower()),)
            kind = 'value'
            value = (fields['decision'], int(fields['change']),
                     Decimal(fields['after'].replace(',', '.')))
        elif edge.relation == 'metric_change':
            # Compare dated deltas only within the same unit and comparison context.
            if ('delta' not in fields or 'unit' not in fields or 'direction' not in fields
                    or not re.search(r'\b\d{4}\b', fields.get('period', ''))):
                continue
            amount = _amount(dict(value=fields.pop('delta'), unit=fields.pop('unit')))
            if not amount:
                continue
            kind, value = 'value', (fields.pop('direction'), amount[1])
            base += (amount[0], tuple(sorted(fields.items())))
        elif edge.relation in {'metric_observation', 'produces'}:
            if not re.search(r'\b\d{4}\b', fields.get('period', '')) or 'value' not in fields:
                continue
            if edge.relation == 'produces' or edge.product_lemma:
                unit, value = 'count', product_count(fields, edge.relation)
                fields.pop('scale', None)
            elif 'unit' in fields and (amount := _amount(fields)):
                unit, value = amount
            else:
                continue
            value = (bound_kind(fields), value)
            fields.pop('bound', None)
            fields.pop('value')
            fields.pop('unit', None)
            kind = 'value'
            direction = fields.pop('direction', None)
            base += (unit, tuple(sorted(fields.items())))
            if direction and not negative:
                directions[base].add(direction)
            if edges[i].relation == 'metric_comparison':
                comparison_years[base, i] = fields['period']
        else:
            if edge.relation not in {'participates_in', 'implements', 'used_for',
                                     'aims_at', 'caused_by', 'decision_by', 'serves_as'}:
                continue
            base += (edge.verb, tuple(sorted(fields.items())))
        groups[base].append((i, kind, value, negative))

    # A comparison may connect two disputed years. The prompt needs one atomic
    # bundle, but the verifier must know which individual years are disputed.
    links = defaultdict(set)
    kinds = {}
    periods = defaultdict(set)
    for base, members in groups.items():
        positive = {v for _, _, v, neg in members if not neg}
        denied = {v for _, _, v, neg in members if neg}
        disagreement = positive & denied
        incompatible = (disjoint_bounds(positive) if base[1] in {'produces', 'metric_observation'}
                        else len(positive) > 1)
        incompatible = incompatible or len(directions.get(base, ())) > 1
        if not incompatible and not disagreement:
            continue
        indices = [i for i, _, value, neg in members if not neg or value in disagreement]
        first = indices[0]
        for i in indices:
            links[first].add(i)
            links[i].add(first)
            if incompatible or i not in kinds:
                kinds[i] = members[0][1] if incompatible else 'polarity'
            if year := comparison_years.get((base, i)):
                periods[i].add(year)

    result = list(edges)
    visited = set()
    serial = 0
    for root in links:
        if root in visited:
            continue
        component = set()
        stack = [root]
        while stack:
            i = stack.pop()
            if i not in component:
                component.add(i)
                stack.extend(links[i] - component)
        visited.update(component)
        serial += 1
        kind = 'value' if any(kinds[i] == 'value' for i in component) else kinds[root]
        tag = Conflict(f'conflict-{serial}', kind)
        for i in component:
            result[i] = replace(edges[i], conflict=tag, disputed_periods=frozenset(periods[i]))
    return tuple(result)
