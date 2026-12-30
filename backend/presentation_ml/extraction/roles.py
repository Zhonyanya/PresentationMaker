"""Bind a single clause to its explicit predicate. Never borrow another clause's roles."""

import re
from dataclasses import dataclass, replace

from app.presentations.source_blocks import SourceDocument, TextBlock

from .clauses import Clause
from .concepts import noun_groups
from .linguistic import Sentence, Token, analyze_source, morphology
from .quantities import split_bound
from .relations import (
    _DOWN,
    _FORECAST,
    _FUTURE,
    _MADE,
    _MEASURE,
    _OUTPUT_PLAN,
    _PERIOD,
    _PLAN,
    _PLAN_TIME,
    _PRODUCERS,
    _SHIP,
    _TIME,
    _UP,
    _WILL_MAKE,
    Assertion,
    _amount,
    _decimal,
    _production,
)

_ATTRIBUTION = re.compile(r', по данным (?:отч[её]та|ведомства|Росстата),$', re.I)
_UNCERTAIN = re.compile(
    r'\b(?:не|(?:возможн|вероятн|гипотетическ|предполагаем|прогноз|ожидаем|план|оценочн)\w*)\b',
    re.I,
)
_COMPARISON = re.compile(
    r' к (январю|февралю|марту|апрелю|маю|июню|июлю|августу|сентябрю|октябрю|ноябрю|декабрю)$',
)
_TRAILING = re.compile(rf' {_PERIOD}$', re.I)


@dataclass(frozen=True, slots=True)
class _Frame:
    sentence: Sentence
    root: Token
    head: Token
    subject: str
    tail: str
    period: str | None
    forecast: bool
    negative: bool


def _subject_span(sentence: Sentence, head: Token) -> tuple[int, int] | None:
    group = next((g for g in noun_groups(sentence) if g.start <= head.start < g.stop), None)
    if not group or _UNCERTAIN.search(group.text):
        return None
    # Keep an explicit brand or location attached to the subject, never a free adjunct.
    end = group.stop
    following = [t for t in sentence.tokens if t.start >= end]
    if following and following[0].relation == 'appos' and following[0].head == head.id:
        if following[0].pos != 'PROPN':
            return None
        end = following.pop(0).stop
    if following and following[0].text == 'в' and following[0].head:
        place = sentence.tokens[following[0].head - 1]
        if (place.id > following[0].id and place.relation == 'nmod' and place.head == head.id
                and (place.pos == 'PROPN' or place.lemma in {'область', 'край', 'республика'})):
            modifiers = following[1:following.index(place)]
            if any(t.relation != 'amod' or t.head != place.id for t in modifiers):
                return None
            end = place.stop
    return group.start, end


def _span_head(tokens: tuple[Token, ...], start: int, stop: int) -> Token | None:
    """A closed dependency subtree has exactly one link to its external governor."""
    span = [t for t in tokens if start <= t.start < stop and t.pos != 'PUNCT']
    ids = {t.id for t in span}
    heads = [t for t in span if t.head not in ids]
    return heads[0] if len(heads) == 1 else None


def _frame(sentence: Sentence) -> _Frame | None:
    text = sentence.text
    root = next(t for t in sentence.tokens if t.head is None)
    subjects = [t for t in sentence.tokens if t.head == root.id and t.relation == 'nsubj']
    if root.pos != 'VERB' or len(subjects) != 1 or subjects[0].pos not in {'NOUN', 'PROPN'}:
        return None
    head, = subjects
    span = _subject_span(sentence, head)
    if not span or span[1] >= root.start:
        return None
    start, stop = span
    subject = text[start:stop]
    prefix = text[:start].strip()
    forecast = bool(_FORECAST.match(prefix + ' '))
    if forecast:
        prefix = _FORECAST.sub('', prefix + ' ').strip()
    between = text[stop:root.start].strip()
    negative = between == 'не' or between.endswith(' не')
    if negative:
        if not any(t.text == 'не' and t.head == root.id and t.stop == root.start - 1
                   for t in sentence.tokens):
            return None
        between = between[:-2].strip()
    between = _ATTRIBUTION.sub('', between).strip()
    tail = text[root.stop:].strip()
    trailing = _TRAILING.search(tail) or _TRAILING.search(tail.removesuffix('.'))
    if trailing:
        tail = tail[:trailing.start()]
    else:
        tail = tail.removesuffix('.')
    dates = [s for s in (prefix.removesuffix(','), between,
                         trailing[0].strip() if trailing else '') if s]
    period = None
    if dates:
        pattern = _PLAN_TIME if _OUTPUT_PLAN.fullmatch(root.text.lower()) else _TIME
        if len(dates) != 1 or not (date := pattern.fullmatch(dates[0])):
            return None
        # The period must modify this action, not an embedded noun or another verb.
        pos = text.find(dates[0])
        modifier = _span_head(sentence.tokens, pos, pos + len(date[0]))
        if not modifier or modifier.head != root.id or modifier.relation != 'obl':
            return None
        period = date[1]
    return _Frame(sentence, root, head, subject, tail, period, forecast, negative)


def _attached(frame: _Frame, raw: str, offset: int, prep: str = '') -> bool:
    """Check that the number and its scale reach one unit governed by the predicate."""
    tokens = frame.sentence.tokens
    span = [t for t in tokens if offset <= t.start < offset + len(raw)]
    unit = _span_head(tokens, offset, offset + len(raw))
    if not unit or unit.head != frame.root.id or unit.relation not in {'obj', 'obl'}:
        return False
    if prep and not any(t.text == prep and t.relation == 'case' and t.head == unit.id
                        and t.stop == offset - 1 for t in tokens):
        return False
    ids = {t.id for t in span}
    numbers = [t for t in span if t.text[:1].isdigit()]
    for token in numbers:
        while token.id != unit.id:
            if not token.relation.startswith('nummod') or token.head not in ids:
                return False
            token = tokens[token.head - 1]
    return bool(numbers)


def _metrics(frame: _Frame) -> tuple[Assertion, ...]:
    verb = frame.root.text.lower()
    subject = frame.subject
    tail = frame.tail
    common = {'period': frame.period} if frame.period else {}
    pos = frame.root.stop + 1
    if (_FUTURE if frame.forecast else _MEASURE).fullmatch(verb):
        bound, raw = split_bound(tail)
        amount = _amount(raw)
        if not amount or (bound and frame.negative) or not _attached(frame, tail, pos):
            return ()
        fields = dict(value=amount[0], unit=amount[1], **common)
        if bound:
            fields['bound'] = bound
        if frame.negative:
            fields['negated'] = 'true'
        return (Assertion(subject, 'metric_observation', subject,
                          'forecast' if frame.forecast else 'reported', tuple(fields.items())),)

    up = bool(_UP.fullmatch(verb))
    if frame.forecast or frame.negative or not (up or _DOWN.fullmatch(verb)):
        return ()
    if tail.startswith('до '):
        return _level(frame, tail[3:], pos + 3, common)
    delta, sep, level = tail.partition(', до ' if ', до ' in tail else ' до ')
    if not delta.startswith('на '):
        return ()
    if comparison := _COMPARISON.search(delta):
        base = _span_head(frame.sentence.tokens, pos + comparison.start(), pos + len(delta))
        if (sep or not frame.period or not base or base.head != frame.root.id
                or base.relation != 'obl' or base.start != pos + comparison.start(1)):
            return ()
        common['comparison_period'] = comparison[1]
        delta = delta[:comparison.start()]
    amount = _amount(delta[3:])
    if not amount or _decimal(amount[0]) <= 0 or not _attached(frame, delta[3:], pos + 3, 'на'):
        return ()
    change = dict(delta=amount[0], unit=amount[1], direction='increase' if up else 'decrease',
                  **common)
    item = Assertion(subject, 'metric_change', subject, 'reported', tuple(change.items()))
    if not sep:
        return (item,)
    # Both measurements must be independently attached. Do not retain a partial pair.
    observed = _level(frame, level, pos + len(delta) + len(sep), common)
    return (item, *observed) if observed else ()


def _level(frame: _Frame, raw: str, pos: int, common: dict[str, str]) -> tuple[Assertion, ...]:
    final = _amount(raw)
    if not final or not _attached(frame, raw, pos, 'до'):
        return ()
    direction = 'increase' if _UP.fullmatch(frame.root.text.lower()) else 'decrease'
    fields = dict(value=final[0], unit=final[1], direction=direction, **common)
    return (Assertion(frame.subject, 'metric_observation', frame.subject, 'reported',
                      tuple(fields.items())),)


def _product_sentence(frame: _Frame) -> Sentence:
    """Natasha sometimes tags a final counted noun without a full stop as ADJ."""
    sentence = frame.sentence
    last = sentence.tokens[-1]
    parent = sentence.tokens[last.head - 1] if last.head else None
    if (last.pos == 'ADJ' and last.relation == 'obj' and parent
            and (parent == frame.root or (parent.head == frame.root.id
                 and parent.relation == 'xcomp' and _PLAN.fullmatch(frame.root.text.lower())))
            and dict(last.features).get('Case') == 'Gen'
            and any(t.head == last.id and t.relation.startswith('nummod')
                    for t in sentence.tokens)):
        parses = morphology().parse(last.text)
        if parses and all(p.normal_form == last.lemma and {'NOUN', 'inan', 'gent'} in p.tag
                          for p in parses):
            return replace(sentence, tokens=(*sentence.tokens[:-1], replace(last, pos='NOUN')))
    return sentence


def extract_roles(clause: Clause) -> tuple[Assertion, ...]:
    """Return local assertions without changing the source slice or generating evidence."""
    if len(clause.text) > 800 or '?' in clause.text:
        return ()
    text = ' '.join(clause.text.split())
    parsed = tuple(analyze_source(SourceDocument((TextBlock('clause', text),))))
    if len(parsed) != 1 or parsed[0].issue or parsed[0].text != text:
        return ()
    frame = _frame(parsed[0])
    if not frame:
        return ()
    verb = frame.root.text.lower()
    if any(p.fullmatch(verb) for p in (_PLAN, _MADE, _WILL_MAKE, _OUTPUT_PLAN, _SHIP)):
        if frame.head.lemma not in _PRODUCERS or ', ' in frame.tail:
            return ()
        # A plural nominative can be a singular dative recipient («компании»).
        if _SHIP.fullmatch(verb) and any(
            p.tag.case == 'datv' for p in morphology().parse(frame.head.text)
        ):
            return ()
        start = frame.root.stop + 1
        product, sep, recipient = frame.tail.partition(' для ')
        obj = _span_head(frame.sentence.tokens, start, start + len(product))
        if not obj or obj.head != frame.root.id or obj.relation not in {'obj', 'xcomp'}:
            return ()
        if sep:
            org_start = start + len(product) + len(sep)
            org = _span_head(frame.sentence.tokens, org_start, org_start + len(recipient))
            if not org or org.start != org_start or org.relation not in {'nmod', 'obl'}:
                return ()
        return _production(_product_sentence(frame), frame.subject, verb, frame.tail, frame.period,
                           frame.forecast, frame.negative)
    return _metrics(frame)
