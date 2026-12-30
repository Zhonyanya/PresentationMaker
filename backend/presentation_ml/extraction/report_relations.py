"""Self-contained measurements in report prose and lists, without guessing a year."""

import re
from collections.abc import Iterator
from dataclasses import dataclass

from app.presentations.source_blocks import SourceDocument, TextBlock

from .concepts import noun_groups
from .linguistic import analyze_source
from .quantities import split_bound
from .relations import _DOWN, _TAX_METRIC, _UP, Assertion, _amount, _change, _decimal

# Unlike the syntax-based extractor, these closed grammars must account for
# every word. A metric is a nominal phrase with an explicit measurement head.
_HEAD = (
    r'балл|доля|выручка|прибыль|маржа|расходы|затраты|доходы?|стоимость|'
    r'площадь|время|ожидание|продолжительность|задержка|простои|'
    r'число|количество|объ[её]м|температура|масса|мощность|скорость|'
    r'давление|длина|высота|глубина|охват|нагрузка|производительность'
)
_MODIFIER = (
    r'средн(?:ий|яя|ее|ие)|медианн(?:ый|ая|ое|ые)|общ(?:ий|ая|ее|ие)|'
    r'суммарн(?:ый|ая|ое|ые)|чистая|валовая|операционная|'
    r'зафиксированные|дополнительные|фактическ(?:ий|ая|ое|ие)'
)
_NOMINAL = re.compile(rf'(?:(?:{_MODIFIER}) )?(?:{_HEAD})(?: [а-яё-]+){{0,8}}', re.I)
_UNSAFE = re.compile(
    r'\b(?:не|нет|ни|если|либо|или|бы|план\w*|прогноз\w*|ожида(?!ни)\w*|предполаг\w*|'
    r'оценк\w*|долж\w*|мож\w*|мог\w*|буд(?:у|ешь|ет|ем|ете|ут)|почти|примерно|якобы|возможно|'
    r'за|на|при|к|до|после|без|от|с|из|и|но)\b', re.I,
)
_MONTH = (r'январе|феврале|марте|апреле|мае|июне|июле|августе|сентябре|'
          r'октябре|ноябре|декабре')
_QUARTER = r'(?:(?:первый|второй|третий|четв[её]ртый|[1-4]-й) )?квартал'
_PERIOD = rf'(?:{_QUARTER}|месяц|год|полугодие|неделю)(?: \d{{4}} года)?'
_HEADING = re.compile(r'(?:итоги|результаты|показатели|отч[её]т) за (\d{4} год):?', re.I)
_PENDING = re.compile(
    r'^(?:\d+[.)] )?(?:план\w*|задачи|цели|прогноз\w*|предложени\w*|'
    r'рекомендации|ожидаемые|пример\w*|цитат\w*|гипотез\w*|проект решения)\b', re.I,
)
_PASSIVE_DECISION = re.compile(
    r'^(?:план|предложение)(?: [а-яё-]+){0,6} '
    r'(?:утвержд[её]н|согласован|одобрен)[оы]? ', re.I,
)
_BULLET = re.compile(r'^[ \t]*[-•–—][ \t]+', re.M)
_COUNT = re.compile(
    r'(В (?:[а-яё-]+ )?(?:проекте|пилоте|курсе|опросе|исследовании|эксперименте)'
    r'(?: «[^«»\n]{1,80}»| [А-ЯЁ][а-яё-]+)?) участвовал[ои] (\d+) '
    r'(студент(?:а|ов)?|школьник(?:а|ов)?|ученик(?:а|ов)?|участник(?:а|ов)?|'
    r'специалист(?:а|ов)?|человек(?:а)?|педагог(?:а|ов)?|респондент(?:а|ов)?)',
)
_LEVEL = re.compile(
    r'([А-ЯЁ][а-яё-]+(?: [а-яё-]+){0,3} грамотность) [—–-] уровень '
    r'((?:выше|ниже) базового|базовый) у (\d+(?:[.,]\d+)?)% '
    r'(учащихся|выпускников|студентов|школьников|учеников)',
)
_STATISTICS = re.compile(
    r'Медианное (.+?) составило (.+?), ([1-9]\d?-й процентиль) [—–-] (.+)',
)
_SHIFT = re.compile(rf'с (.+?) в ({_MONTH}) до (.+?) в ({_MONTH})')
_COMPARE = re.compile(r'(.+?) против (.+?) в ((?:первом|втором|третьем|четв[её]ртом) квартале)')
_GOAL = re.compile(rf'Цель на ({_PERIOD}) [—–-] (.+?) (\d.+)')
_CLAUSE = re.compile(
    rf'(.+?)(?: за ({_PERIOD}))? (составил[аои]?|{_UP.pattern}|{_DOWN.pattern}|[—–]) (.+)',
)


def _metric(name: str) -> bool:
    if _TAX_METRIC.fullmatch(name):
        return True
    # Preserve the measured population and denominator as part of the name.
    core = re.sub(r' (?:в (?:будний|рабочий|выходной) день|по [а-яё-]+(?: [а-яё-]+)?)$',
                  '', name)
    if not _NOMINAL.fullmatch(core) or _UNSAFE.search(name):
        return False
    if ' по ' in name and ('балл' not in core.lower() or ' по ' in core
                           or 'ожидани' in name.lower()):
        return False
    # Validate a free complement as one noun group, not an adverb or a conditional.
    base = re.sub(rf'^(?:{_MODIFIER}) ', '', core, flags=re.I)
    if ' ' not in base:
        return True
    # A standalone noun phrase can have no syntactic root. Retry only that
    # parser failure with final punctuation, never a conflicting valid parse.
    for form in (base, base + '.'):
        parsed = tuple(analyze_source(SourceDocument((TextBlock('metric', form),))))
        if len(parsed) != 1:
            return False
        if parsed[0].issue != 'invalid_tree':
            return any(g.text == base for g in noun_groups(parsed[0]))
    return False


def _value(text: str) -> tuple[str, str] | None:
    if match := re.fullmatch(r'(\d+(?:[.,]\d+)?) (гектар(?:а|ов)?|тысяч[аи]? рублей)', text):
        return match[1], match[2]
    return _amount(text)


def _observation(name: str, amount: tuple[str, str], *, planned=False, **fields) -> Assertion:
    fields.update(value=amount[0], unit=amount[1])
    return Assertion(name, 'metric_observation', name,
                     'planned' if planned else 'reported', tuple(fields.items()))


def _monthly(metric: str, match: re.Match, up: bool) -> dict[str, str] | None:
    left, first, right, second = match.groups()
    if first == second:
        return None
    if re.search(r'\b(?:число|количество)\b', metric, re.I) and left.isdigit() and right.isdigit():
        fields = {'before': left, 'after': right}
    else:
        a, b = _value(left), _value(right)
        if not a or not b or a[1] != b[1]:
            return None
        fields = {'before': a[0], 'after': b[0], 'unit': a[1]}
    before, after = _decimal(fields['before']), _decimal(fields['after'])
    if before == after or (after > before) != up:
        return None
    return dict(fields, first_period=first, second_period=second)


def _extract(text: str, heading: str | None) -> tuple[Assertion, ...]:
    if len(text) > 500 or not re.search(r'\d', text):
        return ()
    text = ' '.join(text.split()).removesuffix('.')
    fields = {'period': heading} if heading else {}
    if match := _COUNT.fullmatch(text):
        return (_observation('Число участников', (match[2], match[3]), scope=match[1], **fields),)
    if match := _LEVEL.fullmatch(text):
        if _decimal(match[3]) > 100 or _UNSAFE.search(match[1]):
            return ()
        return (_observation(match[1], (match[3], '%'), level=match[2],
                             population=match[4], **fields),)
    if match := _GOAL.fullmatch(text):
        if not heading and _metric(match[2]) and (value := _value(match[3])):
            return (_observation(match[2], value, planned=True, period=match[1]),)
        return ()
    if match := _STATISTICS.fullmatch(text):
        name, first, statistic, second = match.groups()
        a, b = _value(first), _value(second)
        if not _metric(name) or not a or not b:
            return ()
        rank = int(statistic.split('-')[0])
        median, quantile = _decimal(a[0]), _decimal(b[0])
        if ((rank >= 50 and quantile < median) or (rank <= 50 and quantile > median)
                or min(median, quantile) < 0):
            return ()
        # Compare unit families, keeping each original inflection in the evidence.
        if not any(all(re.fullmatch(pattern, unit) for unit in (a[1], b[1]))
                   for pattern in (r'минут[ыау]?', r'секунд[ыау]?', r'час(?:а|ов)?', 'мс')):
            return ()
        return (_observation(name, a, statistic='медиана', **fields),
                _observation(name, b, statistic=statistic, **fields))
    clause = _CLAUSE.fullmatch(text)
    if not clause:
        return ()
    name, period, verb, tail = clause.groups()
    if not _metric(name) or (period and heading):
        return ()
    if period:
        fields['period'] = period
    if _UP.fullmatch(verb) or _DOWN.fullmatch(verb):
        up = bool(_UP.fullmatch(verb))
        if pair := _SHIFT.fullmatch(tail):
            if fields:
                return ()
            change = _monthly(name, pair, up)
        else:
            change = _change(tail, up)
        if not change:
            return ()
        qualifiers = tuple((fields | change).items())
        return (Assertion(name, 'metric_change', name, 'reported', qualifiers),)
    if pair := _COMPARE.fullmatch(tail):
        a, b = _value(pair[1]), _value(pair[2])
        if period != 'квартал' or not a or not b or a[1] != b[1]:
            return ()
        comparison = dict(first_period=period, first_value=a[0],
                          second_period=pair[3], second_value=b[0], unit=a[1])
        return (Assertion(name, 'metric_comparison', name, 'reported', tuple(comparison.items())),)
    if condition := re.fullmatch(r'(.+?) (при (?:постоянной )?нагрузке \d+(?:[.,]\d+)? [кМ]?Вт)',
                                 tail):
        tail, fields['condition'] = condition.groups()
    bound, tail = split_bound(tail)
    if bound:
        fields['bound'] = bound
    if amount := _value(tail):
        return (_observation(name, amount, **fields),)
    return ()


def pending_heading(text: str) -> bool:
    """A sentence about a plan is not a forecast section for the following facts."""
    if not _PENDING.match(text) or _PASSIVE_DECISION.match(text):
        return False
    return not text.endswith(('.', '!', '?')) or bool(re.fullmatch(
        r'(?:\d+[.)] )?(?:прогнозы?|планы?|задачи|цели)(?: на [^.!?]+)?\.', text, re.I,
    ))


def results_heading(text: str) -> bool:
    return bool(_HEADING.fullmatch(text)) or text.lower().rstrip(':') in {
        'итоги', 'результаты', 'фактические результаты', 'достижения',
    }


@dataclass
class ReportContext:
    """Keep quoted instructions and non-factual headings out of undated claims."""

    quoted: int = 0
    ascii_quote: bool = False
    pending: bool = False

    def allows(self, phrase: str) -> bool:
        inside = self.quoted or self.ascii_quote
        self.quoted = max(0, self.quoted + phrase.count('«') - phrase.count('»'))
        self.ascii_quote ^= bool(phrase.count('"') % 2)
        if inside or self.quoted or self.ascii_quote:
            return False
        for line in phrase.splitlines():
            stripped = line.strip()
            if _PENDING.match(stripped) and not _PASSIVE_DECISION.match(stripped):
                if pending_heading(stripped):
                    self.pending = True
                return False
            if results_heading(stripped):
                self.pending = False
        return not self.pending


def report_assertions(sentence: str) -> Iterator[tuple[int, str, Assertion]]:
    """Only split explicit list boundaries or a temperature abbreviation before a capital."""
    if len(sentence) > 16_000:
        return
    bullets = list(_BULLET.finditer(sentence))
    if bullets:
        if any(mark in sentence for mark in '«»"“”'):
            return
        for i, bullet in enumerate(bullets):
            stop = bullets[i + 1].start() if i + 1 < len(bullets) else len(sentence)
            item = sentence[bullet.end():stop].rstrip()
            for fact in _extract(item, None):
                yield bullet.end(), item, fact
        return
    lines = sentence.splitlines()
    if len(lines) == 2 and (heading := _HEADING.fullmatch(lines[0].strip())):
        for fact in _extract(lines[1], heading[1]):
            yield 0, sentence, fact
        return
    start = 0
    for part in re.split(r'(?<=°[CС]\.)\s+(?=[А-ЯЁ])', sentence):
        start = sentence.index(part, start)
        for fact in _extract(part, None):
            yield start, part, fact
        start += len(part)
