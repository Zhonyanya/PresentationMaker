"""Literal argument spans. Contextual links remain hypotheses for review."""
import re
from dataclasses import dataclass

from .context import _LOCAL_TIME, _OWNER
from .quantities import _QUALIFIERS, amount_matches
from .relations import _DOWN, _UP
from .representation import _surface

_YEAR = re.compile(r'\b(?:19|20)\d{2}\b')
_UNSAFE = re.compile(
    r'\b(?:не|нет|если|либо|прогноз\w*|ожида\w*|план\w*|предполага\w*|возможно|'
    r'будет|может|оценк\w*|против|сравнени\w*|квартал\w*|полугоди\w*)\b', re.I,
)
_REPORT = re.compile(r'\b(?:итог\w*|результат\w*|отч[её]т\w*)\b', re.I)


@dataclass(frozen=True)
class Argument:
    role: str
    block_id: str
    page: int | None
    start: int
    stop: int


@dataclass(frozen=True)
class Segment:
    block_id: str
    page: int | None
    start: int
    quote: str
    block_index: int
    ordinal: int

    def span(self, role, start, stop):
        return Argument(role, self.block_id, self.page, self.start + start, self.start + stop)

    def locate(self, role, term):
        hits = list(re.finditer(r'(?<!\w)' + re.escape(term) + r'(?!\w)', self.quote))
        if len(hits) == 1:
            return self.span(role, *hits[0].span())


def local_spans(fact, segment):
    spans = []
    for role in ('subject', 'target', 'period', 'comparison_period', 'bound'):
        term = getattr(fact, role)
        if term and (hit := segment.locate(role, term)):
            spans.append(hit)
    if fact.relation in ('metric_change', 'metric_observation'):
        matches = []
        for m in amount_matches(segment.quote):
            unit = segment.quote[m.end('number'):m.end()].strip()
            bound = next((m[k] for k in _QUALIFIERS if m[k]), None)
            if (not m['left'] and not m['from_value'] and m['number'] == fact.value
                    and unit == fact.unit and bound == fact.bound):
                matches.append(m)
        if len(matches) == 1:
            m, = matches
            spans.extend([segment.span('value', *m.span('number')),
                          segment.span('unit', m.end() - len(fact.unit), m.end())])
    return tuple(spans)


def contextual_spans(fact, main, previous, owner, *, local_year=False):
    """Only one adjacent reporting segment can supply an explicitly claimed year."""
    if (previous is None or previous.page != main.page
            or main.block_index - previous.block_index not in (0, 1)
            or main.ordinal != previous.ordinal + 1):
        return ()
    q, anchor = main.quote, previous.quote
    if (fact.status != 'reported' or fact.negated or fact.comparison_period
            or not fact.period or (not local_year and (_LOCAL_TIME.search(q) or _YEAR.search(q)))
            or _UNSAFE.search(q) or _UNSAFE.search(anchor)
            or len(_YEAR.findall(anchor)) != 1
            or not re.fullmatch(r'(?:19|20)\d{2} год(?:у|а)?', fact.period)
            or not (_REPORT.search(anchor) or re.fullmatch(r'\d{4} год[.:]?', anchor))
            or _OWNER.search(q) or re.search('[«»"]', q)):
        return ()
    period = previous.locate('period', _surface(fact.period, anchor, True))
    owners = list(_OWNER.finditer(anchor))
    if not period or len(owners) > 1 or (owner and (not owners or owners[0][0] != owner)):
        return ()
    spans = local_spans(fact, main)
    if not {'subject', 'value', 'unit'} <= {s.role for s in spans}:
        return ()
    if len(list(amount_matches(q))) != 1:
        return ()
    # Do not transfer a date into a second clause or a different actor's statement.
    verb = r'составил[аио]?'
    if fact.relation == 'metric_change':
        pattern = (_UP if fact.direction == 'increase' else _DOWN).pattern
        verb = '(?:' + pattern + ') на'
    number = next(s for s in spans if s.role == 'value')
    begin = next((s.start for s in spans if s.role == 'bound'), number.start)
    prefix = ''
    if local_year:
        if not any(s.role == 'period' for s in spans):
            return ()
        prefix = r'(?i:в|за|по итогам)\s+' + re.escape(fact.period) + r'\s+'
    if not re.fullmatch(prefix + re.escape(fact.subject) + r'\s+(?:' + verb + r')\s+',
                        q[:begin - main.start]):
        return ()
    unit = next(s for s in spans if s.role == 'unit')
    if q[unit.stop - main.start:].strip() not in ('', '.'):
        return ()
    if owners:
        spans += (previous.span('owner', *owners[0].span()),)
    return spans if local_year else spans + (period,)
