"""Lossless surface matching for indexed candidates, never cross sentence boundaries."""
import re
from decimal import Decimal

from .quantities import _AMOUNT, _QUALIFIERS, _UNITS, amount_matches

_PERIOD = {
    'год': 'год', 'года': 'год', 'году': 'год', 'годом': 'год',
    'квартал': 'квартал', 'квартале': 'квартал', 'квартала': 'квартал',
    'кварталом': 'квартал', 'период': 'период', 'периоде': 'период',
}
_TOKEN = re.compile(r'\w+|[^\w\s]')


def _surface(raw, quote, temporal):
    if not isinstance(raw, str) or not raw or len(raw) > 180 or raw.strip() != raw:
        return raw

    def key(word):
        if word.isupper() or not re.fullmatch('[А-Яа-яЁё]+', word):
            return word
        word = word.lower()
        return _PERIOD.get(word, word) if temporal else word

    wanted = [key(t) for t in _TOKEN.findall(raw)]
    tokens = list(_TOKEN.finditer(quote))
    keys = [key(t[0]) for t in tokens]
    size = len(wanted)
    if not size:
        return raw
    hits = [quote[tokens[i].start():tokens[i + size - 1].end()]
            for i in range(len(tokens) - size + 1) if keys[i:i + size] == wanted]
    return hits[0] if len(hits) == 1 else raw


def _number(text):
    return Decimal(''.join(text.split()).replace(',', '.').replace('−', '-'))


def _key(match):
    if match['from_value'] or match['left'] or len(match['number']) > 48:
        return None
    kind = next(k for k in _UNITS if match[k])
    unit = _UNITS[kind][1] or match['unit']
    scale = (match['scale'] or '').lower().rstrip('.')
    bound = next((match[k] for k in _QUALIFIERS if match[k]), None)
    if not re.fullmatch(r'[+−-]?\d[\d\s.,]*', match['number']):
        return None
    return _number(match['number']), scale, unit, bound


def normalize(row, quote):
    result = dict(row)
    for field in ('subject', 'target', 'period', 'comparison_period'):
        if field in row:
            result[field] = _surface(row[field], quote, field.endswith('period'))
    value, unit = row.get('value'), row.get('unit')
    if not isinstance(value, str) or len(value) > 48:
        return result
    if value.endswith('%') and 'unit' in row and unit is None:
        value, unit = value[:-1], '%'
    if not isinstance(unit, str) or len(unit) > 180 or not unit or unit.strip() != unit:
        return result
    if not re.fullmatch(r'[+−-]?(?:\d{1,3}(?:[ \u00a0\u202f]\d{3})+|\d+)(?:[.,]\d+)?', value):
        return result
    candidate = _AMOUNT.fullmatch(value + ' ' + unit)
    if not candidate or candidate['number'] != value:
        return result
    wanted = _key(candidate)
    if not wanted:
        return result
    hits = [m for m in amount_matches(quote)
            if _key(m) == (*wanted[:3], row.get('bound'))]
    if len(hits) == 1:
        match, = hits
        result.update(value=match['number'], unit=quote[match.end('number'):match.end()].strip())
    return result
