"""Literal Russian quantities with offsets in a text block or one table cell."""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from app.presentations.source_blocks import SourceDocument, TableBlock, TextBlock

type Qualifier = Literal['exact', 'approx', 'lt', 'le', 'gt', 'ge', 'range']


@dataclass(frozen=True, slots=True)
class Quantity:
    block_id: str
    page: int | None
    row: int | None
    column: int | None
    start: int
    stop: int
    text: str
    value: Decimal
    upper: Decimal | None
    unit: str
    kind: Qualifier


# Keep SI prefixes case-sensitive. Never silently shorten an unknown compound unit.
_UNITS = {
    'freight': (r'(?i:тонно[-‑]километр(?:а|ов)?|т[·⋅]км)', 'т·км'),
    'tonnes': (r'(?i:тонн(?:а|ы)?)', 'т'),
    'basis': (r'(?i:б\.[ \t]*п\.|базисн(?:ый|ых|ого) пункт(?:а|ов)?)', 'б.п.'),
    'points': (r'(?i:п\.[ \t]*п\.|процентн(?:ый|ых|ого) пункт(?:а|ов)?)', 'п. п.'),
    'percent': (r'(?i:%|процент(?:а|ов)?)', '%'),
    'rubles': (r'(?i:₽|руб\.?|рубл(?:ь|я|ей))', 'RUB'),
    'usd': (r'(?i:USD|доллар(?:а|ов)?(?: США)?)', 'USD'),
    'euro': (r'(?i:EUR|€|евро)', 'EUR'),
    'people': (r'(?i:чел\.?|человек(?:а)?)', 'чел.'),
    'participants': (r'(?i:участник(?:а|ов)?)', 'участник'),
    'students': (r'(?i:студент(?:а|ов)?)', 'студент'),
    'pieces': (r'(?i:шт\.?|штук(?:а|и)?)', 'шт.'),
    'score': (r'(?i:балл(?:а|ов)?)', 'балл'),
    'times': (r'(?i:раз(?:а)?)', 'раз'),
    'hours': (r'(?i:ч|час(?:а|ов)?)', 'ч'),
    'minutes': (r'(?i:мин\.?|минут(?:а|ы)?)', 'мин'),
    'seconds': (r'(?i:сек\.?|секунд(?:а|ы)?)', 'с'),
    'degrees': (r'°[ \t]*[СC]', '°C'),
    'energy': (r'кВт[·⋅*]ч', 'кВт·ч'),
    'area': (r'м[²2]', 'м²'),
    'volume': (r'м[³3]', 'м³'),
    'si': (r'кг/м³|м³/ч|км/ч|м/с|км²|км|мм|см|мл|м|кг|мг|г|т|л|га|МВт|кВт|Вт|'
           r'Гц|кГц|МГц|кПа|МПа|Па|ГБ|МБ|кБ|мс', None),
}
_SPACE = r'[ \t\u00a0\u202f]'
_QUALIFIERS = {
    'le': rf'не{_SPACE}+(?:более|больше)|максимум|≤|<=',
    'ge': rf'не{_SPACE}+(?:менее|меньше)|минимум|≥|>=',
    'lt': r'менее|меньше|<',
    'gt': r'более|больше|свыше|>',
    'approx': r'примерно|около|приблизительно|≈|~',
}
_PREFIX = '|'.join(f'(?P<{k}>{v})' for k, v in _QUALIFIERS.items())
_BOUND = re.compile(rf'(?:{_PREFIX})(?= \d)', re.I)
COUNT_SCALES = {
    'тысяча': 3, 'тысячи': 3, 'тысяч': 3, 'тыс': 3, 'тыс.': 3,
    'миллион': 6, 'миллиона': 6, 'миллионов': 6, 'млн': 6, 'млн.': 6,
    'миллиард': 9, 'миллиарда': 9, 'миллиардов': 9, 'млрд': 9, 'млрд.': 9,
}


def split_bound(text: str) -> tuple[str, str]:
    match = _BOUND.match(text)
    if not match:
        return '', text
    return match[0], text[match.end() + 1:]


def bound_kind(fields: dict[str, str]) -> str:
    if 'bound' not in fields:
        return 'exact'
    return _BOUND.match(fields['bound'] + ' 0').lastgroup


def product_count(fields: dict[str, str], relation: str) -> Decimal:
    # In a projected metric the unit holds the product, so scale is separate.
    scale = fields.get('unit' if relation == 'produces' else 'scale')
    return _decimal(fields['value'], COUNT_SCALES[scale] if scale else 0)


def disjoint_bounds(measures) -> bool:
    """Intersect one-sided bounds and points. No invented tolerance for 'about'."""
    low, high = (Decimal('-Infinity'), 0), (Decimal('Infinity'), 0)
    for kind, number in measures:
        if kind in {'gt', 'ge', 'exact'}:
            low = max(low, (number, int(kind == 'gt')))
        if kind in {'lt', 'le', 'exact'}:
            high = min(high, (number, -int(kind == 'lt')))
    return low > high


_UNIT = '|'.join(f'(?P<{k}>{v})' for k, (v, _) in _UNITS.items())
# Cap grouped digits to prevent quadratic retries on a column of OCR numbers.
_SIGN = rf'(?:[+−-]{_SPACE}*|(?i:минус|плюс){_SPACE}+)?'
_NUMBER = rf'{_SIGN}(?:\d{{1,3}}(?:{_SPACE}\d{{3}}){{1,6}}|\d+)(?:[.,]\d+)?'
_AMOUNT = re.compile(
    rf'(?<![\w+−/–-])(?<!\d[.,:])(?<!\d{_SPACE})'
    rf'(?:(?i:от){_SPACE}+(?P<from_value>{_NUMBER}){_SPACE}+(?i:до){_SPACE}+'
    rf'|(?P<left>{_NUMBER}){_SPACE}*[-–—−]{_SPACE}*'
    rf'|(?i:{_PREFIX}){_SPACE}*)?'
    rf'(?P<number>{_NUMBER}){_SPACE}*'
    rf'(?:(?P<scale>(?i:тыс\.?|млн\.?|млрд\.?)){_SPACE}*)?'
    rf'(?P<unit>{_UNIT})(?![\w²³])(?!\.?{_SPACE}*[/·⋅*×])',
)
_POWERS = {'тыс': 3, 'млн': 6, 'млрд': 9}


def _decimal(raw: str, power: int) -> Decimal:
    # Construct from digits and exponent directly, without Decimal context rounding.
    digits = ''.join(raw.split()).lower().replace('−', '-').replace(',', '.')
    digits = digits.replace('минус', '-').replace('плюс', '+')
    return Decimal(f'{digits}e{power}')


def _scan(block, text, row=None, column=None) -> Iterator[Quantity]:
    for match in _AMOUNT.finditer(text):
        # An OCR line break can leave "не" outside a positive comparison.
        # Never reinterpret a detached negative operator as its opposite.
        if match['lt'] or match['gt']:
            pos = match.start()
            while pos and text[pos - 1].isspace():
                pos -= 1
            if text[max(0, pos - 2):pos].casefold() == 'не' and (
                pos == 2 or not text[pos - 3].isalnum()
            ):
                continue
        number = match['number']
        if match['unit'] == 'г' and re.fullmatch(r'(?:19|20)\d{2}', number):
            continue  # ambiguous year abbreviation
        scale = (match['scale'] or '').lower().rstrip('.')
        power = _POWERS.get(scale, 0)
        first = match['from_value'] or match['left']
        value = _decimal(first or number, power)
        upper = _decimal(number, power) if first else None
        kind = 'range' if first else next((k for k in _QUALIFIERS if match[k]), 'exact')
        name = next(k for k in _UNITS if match[k])
        unit = _UNITS[name][1] or match['unit']
        yield Quantity(block.id, block.page, row, column, match.start(), match.end(),
                       match[0], value, upper, unit, kind)


def extract_quantities(source: SourceDocument) -> Iterator[Quantity]:
    """Rows and columns are one-based. No unit inference across cells or lines."""
    for block in source.blocks:
        if isinstance(block, TextBlock):
            yield from _scan(block, block.text)
        elif isinstance(block, TableBlock):
            for row, cells in enumerate(block.rows, 1):
                for column, cell in enumerate(cells, 1):
                    if cell:
                        yield from _scan(block, cell, row, column)
