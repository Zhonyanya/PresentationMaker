"""Closed grammar for dated nominal measurements when dependency parsing abstains."""

import re
from functools import lru_cache

from .linguistic import morphology
from .quantities import split_bound
from .relations import _DOWN, _UP, Assertion, _amount, _decimal

_YEAR = r'(?:19|20)\d\d'
_SOFT = r'(?:январ|феврал|апрел|ма|июн|июл|сентябр|октябр|ноябр|декабр)'
_HARD = r'(?:март|август)'
_MONTH = rf'(?:{_SOFT}|{_HARD})е'
_BASE_MONTH = rf'(?:{_SOFT}[её]м|{_HARD}ом)'
_PERIOD = re.compile(
    rf'\b(?:в|за|по итогам) ((?:{_MONTH} )?{_YEAR} (?:году|года|год|г\.))(?=,? )', re.I,
)
_REFERENCE = re.compile(
    rf' по сравнению с ((?:{_BASE_MONTH} )?{_YEAR} (?:годом|года|г\.))(?=,? |$)', re.I,
)
_VERB = re.compile(r'\b(?:вырос(?:л[аои])?|увеличил(?:ся|ась|ось|ись)|снизил(?:ся|ась|ось|ись)|'
                   r'сократил(?:ся|ась|ось|ись)|упал[аои]?|составил[аио]?) ')
_ATTRIBUTION = re.compile(
    r', сообщ(?:ил[аои]?|ает|ают) ([А-ЯЁа-яё -]{2,90})(?: \([А-ЯЁ]{2,10}\))?$',
)
_WIRE = re.compile(r'^[A-Z]{2,24}\.[A-Z]{2,5} [–—-] *')
_NAME = re.compile(r' (?:«[\w -]{1,60}»|"[\w -]{1,60}")$')
_WORD = re.compile(r'[а-яёА-ЯЁ]+(?:-[а-яёА-ЯЁ]+)*')
_UNSAFE = re.compile(
    r'\b(?:не|ни|по|либо|план\w*|прогноз\w*|ожида(?!ни)\w*|предполага\w*|вероят\w*|гипотетич\w*|'
    r'возмож\w*|оцен\w*|проект\w*|пример\w*|целевая|целевой|целевые|целевое|условн\w*)\b', re.I,
)


@lru_cache(maxsize=2048)
def _forms(word):
    return tuple(p.tag for p in morphology().parse(word))


def _nominal(text, agreement=None):
    """One nominative head with adjectives and dependent genitives only."""
    words = _NAME.sub('', text).split()
    if not 1 <= len(words) <= 9 or _UNSAFE.search(text):
        return False
    head = False
    for word in words:
        if not _WORD.fullmatch(word):
            return False
        tags = _forms(word)
        if head:
            if not any(t.POS in ('NOUN', 'ADJF') and t.case == 'gent' for t in tags):
                return False
        elif any(t.POS == 'NOUN' and t.case == 'nomn' and (
            agreement is None or t.number == 'plur' and agreement == 'plur'
            or t.number == 'sing' and t.gender == agreement
        ) for t in tags):
            head = True
        elif not any(t.POS == 'ADJF' and t.case == 'nomn' for t in tags):
            return False
    return head


def _agreement(verb):
    return {'и': 'plur', 'а': 'femn', 'о': 'neut'}.get(verb.removesuffix('сь')[-1], 'masc')


def dated_metrics(text: str) -> tuple[Assertion, ...]:
    """Accept only a complete level or change with an explicit date and one subject."""
    if len(text) > 500 or any(c in text for c in '?;!\n'):
        return ()
    text = _WIRE.sub('', text).removesuffix('.')
    if attribution := _ATTRIBUTION.search(text):
        if not _nominal(attribution[1]):
            return ()
        text = text[:attribution.start()]
    verb = _VERB.search(text)
    if not verb:
        return ()
    action = verb[0].strip()
    prefix, tail = text[:verb.start()], text[verb.end():]
    periods = list(_PERIOD.finditer(prefix))
    if len(periods) != 1:
        return ()
    date, = periods
    if date.start() == 0:
        subject = prefix[date.end():].removeprefix(',').strip()
    elif date.end() == len(prefix.rstrip()):
        subject = prefix[:date.start()].strip()
    else:
        return ()
    if not _nominal(subject, _agreement(action)):
        return ()
    period = date[1].lower()
    fields = dict(period=period)

    def fact(kind, data):
        return Assertion(subject, kind, subject, 'reported', tuple(data.items()))

    if action.startswith('составил'):
        bound, raw = split_bound(tail)
        if not (level := _amount(raw)):
            return ()
        if bound:
            fields['bound'] = bound
        return (fact('metric_observation', dict(fields, value=level[0], unit=level[1])),)

    if not tail.startswith('на ') or not (_UP.fullmatch(action) or _DOWN.fullmatch(action)):
        return ()
    direction = 'increase' if _UP.fullmatch(action) else 'decrease'
    parts = re.split(r'(,? до | и составил[аои]? )', tail[3:], maxsplit=1)
    if reference := _REFERENCE.search(parts[0]):
        base = reference[1].lower()
        if (reference.end() != len(parts[0]) or base[0].isdigit() != period[0].isdigit()
                or int(re.search(_YEAR, base)[0]) >= int(re.search(_YEAR, period)[0])):
            return ()
        fields['comparison_period'] = base
        parts[0] = parts[0][:reference.start()]
    delta = _amount(parts[0])
    if not delta or _decimal(delta[0]) <= 0:
        return ()
    change = fact('metric_change', dict(fields, direction=direction, delta=delta[0], unit=delta[1]))
    if len(parts) == 1:
        return (change,)
    if 'составил' in parts[1] and _agreement(parts[1].strip()) != _agreement(action):
        return ()
    if not (level := _amount(parts[2])):
        return ()
    observed = dict(period=period, direction=direction, value=level[0], unit=level[1])
    return change, fact('metric_observation', observed)
