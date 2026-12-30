"""Explicit decisions and statistical table cells. Do not compute an implied rate or trend."""

import re
from collections.abc import Iterator
from dataclasses import dataclass

from .conflicts import _DATE, _day

_RATE = re.compile(
    r'(?P<actor>Совет директоров Банка России|Правление Национального банка'
    r'(?: Республики)? [А-ЯЁ][а-яё-]+) '
    rf'(?P<date>{_DATE})'
    r' (?P<verb>приняло?) решение (?P<decision>повысить|снизить) '
    r'(?P<rate>ключевую|базовую) ставку на (?P<points>[1-9]\d{0,4}) б\. ?п\.,? '
    r'до (?P<result>\d{1,3}(?:[.,]\d{1,4})?) ?% годовых\.?',
)
_RATES = {'ключевую': 'ключевая ставка', 'базовую': 'базовая ставка'}


def rate_decision(quote: str) -> tuple[str, str, dict[str, str]] | None:
    match = _RATE.fullmatch(quote)
    if not match or not (day := _day(match['date'])) or not day[2]:
        return None
    if match['verb'] != ('принял' if match['actor'].startswith('Совет') else 'приняло'):
        return None
    fields = dict(decision=match['decision'], change=match['points'], change_unit='б.п.',
                  after=match['result'], unit='% годовых', period=match['date'])
    return match['actor'], _RATES[match['rate']], fields


_YEAR = r'(?:19|20)\d{2} (?:г\.|год)'
_AMOUNT_HEADER = re.compile(
    rf'({_YEAR}), ((?:(?:тыс\.|млн|млрд) )?(?:рублей|руб\.|тонн|тонно-километров|человек))',
    re.I,
)
_BASE_HEADER = re.compile(rf'в % к ({_YEAR})', re.I)
_NOTE = re.compile(r' ?(\d{1,2}\)|\*{1,3})$')
_NUMBER = re.compile(r'(?:\d{1,3}(?: \d{3}){1,6}|\d{1,18})(?:[,.]\d{1,8})?')

# A pair of abbreviated years can produce an invalid dependency tree. Require
# a complete construction, a known indicator and an explicit base year.
_INDICATOR = (
    r'(?P<metric>индекс (?:промышленного производства|потребительских цен|'
    r'производства|цен производителей)|оборот (?:розничной|оптовой) торговли|'
    r'выручка|прибыль|объём продаж)'
)
_REFERENCE = (
    r'(?:в|за) (?P<period>(?P<current>(?:19|20)\d{2}) (?:г\.|году|год) '
    r'(?:по сравнению с|к) (?P<base>(?:19|20)\d{2}) (?:г\.|годом|году))'
)
_RELATIVE = tuple(re.compile(
    rf'{_INDICATOR} {body} (?:[—–] )?(?P<value>\d+(?:[.,]\d+)?) ?%\.?', re.I,
) for body in (rf'составила? {_REFERENCE}', rf'{_REFERENCE} составила?'))
_FIRST_BULLET = re.compile(
    r'(?P<header>[^\r\n]{1,140})[ \t]*\r?\n[ \t]*[–—•-][ \t]+'
    r'(?P<item>[^\r\n]{1,150}?[%;.])(?=[ \t]*(?:\r?\n[ \t]*[–—•-][ \t]+|\Z))',
)
_CURRENT_MONTHS = ('январе феврале марте апреле мае июне июле августе сентябре октябре '
                   'ноябре декабре').split()
_BASE_MONTHS = ('январю февралю марту апрелю маю июню июлю августу сентябрю октябрю '
                'ноябрю декабрю').split()
_TURNOVER = re.compile(
    r'В (?P<period>(?P<start>[а-я]+) [–—-] (?P<stop>[а-я]+) (?P<year>(?:19|20)\d\d) года) '
    r'(?P<metric>оборот (?:оптовой|розничной) торговли) составил '
    rf'(?P<amount>{_NUMBER.pattern}) (?P<unit>(?:тыс\.|млн|млрд) рублей) или '
    r'(?P<percent>\d+(?:[.,]\d+)?) ?% к '
    r'(?P<reference>(?P<left>[а-я]+) [–—-] (?P<right>[а-я]+) (?P<base>(?:19|20)\d\d) года) '
    r'\((?P<condition>в сопоставимых ценах)\)\.?', re.I,
)


def statistical_levels(quote: str) -> Iterator[tuple[str, dict[str, str]]]:
    for pattern in _RELATIVE:
        if match := pattern.fullmatch(quote):
            if match['current'] != match['base']:
                yield match['metric'], dict(period=match['period'], value=match['value'], unit='%')
            return
    pair = _TURNOVER.fullmatch(quote)
    if not pair or pair['year'] == pair['base']:
        return
    try:
        start, stop = (_CURRENT_MONTHS.index(pair[k].lower()) for k in ('start', 'stop'))
    except ValueError:
        return
    if (start >= stop or pair['left'].lower() != _BASE_MONTHS[start]
            or pair['right'].lower() != _BASE_MONTHS[stop]):
        return
    yield pair['metric'], dict(period=pair['period'], value=pair['amount'], unit=pair['unit'])
    yield pair['metric'], dict(period=pair['period'] + ' к ' + pair['reference'],
                               value=pair['percent'], unit='%', condition=pair['condition'])


def annual_bullet(sentence: str):
    """Keep the original heading and first complete annual item as one citation."""
    match = _FIRST_BULLET.match(sentence)
    if not match:
        return
    header = ' '.join(match['header'].split())
    if not header.lower().endswith(' составил:'):
        return
    indicator = header[:-len(' составил:')]
    note = _NOTE.search(indicator)
    if note:
        indicator = indicator[:note.start()]
    item = ' '.join(match['item'].split()).removesuffix(';')
    for metric, fields in statistical_levels(f'{indicator} составил {item}'):
        if note:
            fields['footnote'] = note[1]
        yield metric, fields, match.end()


@dataclass(frozen=True)
class Observation:
    row: int
    column: int
    metric: str
    period: str
    unit: str
    value: str
    footnote: str | None


def observations(rows: tuple[tuple[str | None, ...], ...]) -> Iterator[Observation]:
    """One current level column followed by its index relative to a named base year."""
    if len(rows) < 2 or len(rows[0]) != 3:
        return
    label, current, relative = (' '.join((s or '').split()) for s in rows[0])
    if label.casefold() not in {'', 'показатель', 'показатели', 'наименование показателя'}:
        return
    level = _AMOUNT_HEADER.fullmatch(_NOTE.sub('', current))
    base = _BASE_HEADER.fullmatch(_NOTE.sub('', relative))
    if not level or not base or level[1][:4] == base[1][:4]:
        return
    columns = ((level[1], level[2], _NOTE.search(current)),
               (f'{level[1]} к {base[1]}', '%', _NOTE.search(relative)))
    for i, row in enumerate(rows[1:], 2):
        if len(row) != 3:
            continue
        name = ' '.join((row[0] or '').split())
        if not re.fullmatch(r'[А-ЯЁа-яё][А-ЯЁа-яё -]{1,179}', name):
            continue
        for j, (period, unit, note) in enumerate(columns, 2):
            value = ' '.join((row[j - 1] or '').split())
            if _NUMBER.fullmatch(value):
                yield Observation(i, j, name, period, unit, value, note[1] if note else None)
