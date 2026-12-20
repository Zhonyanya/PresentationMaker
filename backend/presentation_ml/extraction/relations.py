"""Conservative, sentence-local relations. Syntax identifies the arguments.
Closed surface patterns keep the scope of time, modality and quantity explicit.
"""

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from app.presentations.source_blocks import SourceDocument, TextBlock

from .concepts import noun_groups
from .linguistic import Sentence, analyze_source
from .quantities import COUNT_SCALES, extract_quantities, split_bound

type Predicate = Literal['metric_observation', 'metric_change', 'metric_comparison', 'produces']
type Status = Literal['reported', 'forecast', 'planned']


@dataclass(frozen=True, slots=True)
class Assertion:
    subject: str
    relation: Predicate
    target: str
    status: Status
    qualifiers: tuple[tuple[str, str], ...]
    named_output: bool = False
    product_lemma: str | None = None


_MONTH = (r'(?:январ[ье]|феврал[ье]|март[ае]?|апрел[ье]|ма[йе]|июн[ье]|июл[ье]|'
          r'август[ае]?|сентябр[ье]|октябр[ье]|ноябр[ье]|декабр[ье])')
_PERIOD = rf'(?:в|за|по итогам) ((?:{_MONTH} )?(?:19|20)\d\d (?:год[уа]?|г\.))'
_TIME = re.compile(_PERIOD, re.I)
_PLAN_TIME = re.compile(rf'на ((?:{_MONTH} )?(?:19|20)\d\d (?:год[а]?|г\.))', re.I)
_FORECAST = re.compile(r'^по прогнозу,? ', re.I)
_MEASURE = re.compile(r'составил[аои]?|достиг(?:л[аои])?|равнял(?:ся|ась|ось|ись)')
_SHIP = re.compile(r'отгрузил[аои]?')
_OUTPUT_PLAN = re.compile(r'запланировал[аои]?')
_FUTURE = re.compile(r'состав(?:ит|ят)|достигн(?:ет|ут)')
_UP = re.compile(r'вырос(?:л[аои])?|увеличил(?:ся|ась|ось|ись)')
_DOWN = re.compile(r'снизил(?:ся|ась|ось|ись)|сократил(?:ся|ась|ось|ись)|упал[аои]?')
_MADE = re.compile(r'выпустил[аои]?|изготовил[аои]?|произв[её]л[аои]?')
_WILL_MAKE = re.compile(r'выпуст(?:ит|ят)|изготов(?:ит|ят)|произвед(?:ет|ёт|ут)')
_PLAN = re.compile(r'планир(?:ует|уют|овал[аои]?)')
_PRODUCERS = {'завод', 'цех', 'мастерская', 'фабрика', 'комбинат', 'предприятие',
              'компания', 'производитель', 'корпорация', 'концерн', 'верфь'}
_NON_PRODUCTS = {
    'год', 'месяц', 'день', 'тысяча', 'миллион', 'миллиард', 'тыс', 'млн', 'млрд',
    'метр', 'сантиметр', 'километр', 'грамм', 'килограмм', 'литр', 'гектар', 'процент',
}
_PRODUCT = re.compile(
    r'(?:(выпустить|выпускать|изготовить|произвести) )?(.+?)'
    r'(?:, но (\w+) (?:только )?(\d+))?',
)
_COUNTED = re.compile(
    r'((?:\d{1,3}(?: \d{3}){1,6}|\d+)(?:[.,]\d+)?) '
    r'(?:(' + '|'.join(map(re.escape, COUNT_SCALES)) + r') )?'
    r'([а-яё-]+(?: [а-яё-]+){0,5})(?: ([A-Z][a-zA-Z0-9-]{1,39}))?'
    r'(?: для ((?:компании|организации|предприятия) (?:[А-ЯЁA-Z]{2,16}|«[А-ЯЁA-Z][\w-]{1,39}»)))?',
)
_TAX_METRIC = re.compile(
    r'(?:(?:чистая|валовая|операционная) )?прибыль (?:до|после) '
    r'(?:налогообложения|уплаты налогов|уплаты налога на прибыль)', re.I,
)
_NUMBER = re.compile(r'[+−-]?(?:\d{1,3}(?: \d{3})+|\d+)(?:[.,]\d+)?')
_FREIGHT = re.compile(
    r'(\d+(?:[.,]\d+)?) ((?:(?:тыс\.|млн|млрд) )?тонно[-‑]километр(?:а|ов)?)'
    r', перевезено грузов [–—] (\d+(?:[.,]\d+)?) ((?:(?:тыс\.|млн|млрд) )?тонн(?:а|ы)?)',
)
_SECOND = re.compile(r'(.+?), (?:а )?в ((?:19|20)\d\d) году [—–-] (.+)', re.I)
_CANDIDATE = re.compile(
    r'\b(?:состав|достиг|равнял|вырос|увеличил|снизил|сократил|упал|выпус|изготов|'
    r'произв|отгрузил|запланировал)', re.I,
)


def _amount(raw: str) -> tuple[str, str] | None:
    """Keep written scale and decimal spelling. Reject partial matches and ranges."""
    match = _NUMBER.match(raw)
    if not match:
        return None
    unit = raw[match.end():].strip()
    if not unit:
        return None
    source = SourceDocument((TextBlock('value', raw),))
    quantity = next(extract_quantities(source), None)
    if quantity and quantity.kind == 'exact' and quantity.text == raw:
        return match[0], unit
    if re.fullmatch(r'тонн(?:а|ы)?', unit, re.I):
        return match[0], unit
    return None


def _decimal(value: str) -> Decimal:
    return Decimal(value.replace(' ', '').replace(',', '.').replace('−', '-'))


def _change(tail: str, increase: bool) -> dict[str, str] | None:
    if tail.startswith('на '):
        amount = _amount(tail[3:])
        if amount and _decimal(amount[0]) > 0:
            return dict(delta=amount[0], unit=amount[1],
                        direction='increase' if increase else 'decrease')
        return None
    pair = re.fullmatch(r'с (.+?) до (.+)', tail)
    if not pair or not (right := _amount(pair[2])):
        return None
    after, unit = right
    if _NUMBER.fullmatch(pair[1]):
        before = pair[1]
    elif (left := _amount(pair[1])) and left[1] == unit:
        before = left[0]
    else:
        return None
    a, b = _decimal(before), _decimal(after)
    if a == b or (b > a) != increase:
        return None
    return dict(before=before, after=after, unit=unit)


def _count_attached(sentence, action, obj, value, scale):
    """Every digit group must reach the product through numeric dependencies."""
    parent = obj
    if scale:
        parent = next((t for t in sentence.tokens if t.head == obj.id
                       and t.text == scale.rstrip('.') and t.relation.startswith('nummod')), None)
        if not parent:
            return False
    elif not value.replace(' ', '').isdigit():
        return False
    numbers = [t for t in sentence.tokens if action.stop <= t.start < parent.start
               and t.text[:1].isdigit()]
    ids = {t.id for t in numbers}
    return (' '.join(t.text for t in numbers) == value
            and all(t.relation.startswith('nummod') and t.head in ids | {parent.id}
                    for t in numbers))


def _counted_product(sentence, action, named, match):
    value, scale, product, brand, recipient = match.groups()
    dependency = 'nmod' if named else 'obj'
    obj = next((t for t in sentence.tokens if t.head == action.id and t.relation == dependency
                and t.pos == 'NOUN'), None)
    if not obj:
        return None
    group = next((g for g in noun_groups(sentence) if g.start <= obj.start < g.stop), None)
    if not group or group.text != product:
        return None
    if (dict(obj.features).get('Animacy') == 'Anim' or obj.lemma in _NON_PRODUCTS
            or obj.text.lower() in _NON_PRODUCTS or _amount(f'{value} {obj.text}')):
        return None
    if not _count_attached(sentence, action, obj, value, scale):
        return None
    lemmas = list(group.lemmas)
    if brand:
        if not any(t.text == brand and t.head == obj.id and t.relation in {'appos', 'nmod'}
                   for t in sentence.tokens):
            return None
        lemmas.append(brand.casefold())
    if recipient:
        # "для" must introduce a named organization attached to the goods or verb.
        heads = {t.id for t in sentence.tokens if group.start <= t.start < group.stop}
        prep = next((t for t in sentence.tokens if t.text == 'для' and t.start >= group.stop
                     and t.relation == 'case'), None)
        if not prep or not prep.head:
            return None
        org = sentence.tokens[prep.head - 1]
        if org.text != recipient.split()[0] or org.head not in heads | {action.id}:
            return None
    return ' '.join(lemmas)


def _production(sentence: Sentence, subject: str, verb: str, tail: str, period: str | None,
                forecast: bool, negative: bool) -> tuple[Assertion, ...]:
    named = bool(_OUTPUT_PLAN.fullmatch(verb))
    shipping = bool(_SHIP.fullmatch(verb))
    if named:
        if not tail.startswith('выпуск ') or negative or forecast:
            return ()
        tail = tail.removeprefix('выпуск ')
    match = _PRODUCT.fullmatch(tail)
    if not match:
        return ()
    infinitive, count, result_verb, result = match.groups()
    bound, count = split_bound(count)
    counted = _COUNTED.fullmatch(count)
    if not counted or (bound and negative):
        return ()
    value, scale, product, brand, recipient = counted.groups()
    if (recipient and not shipping) or (result and (bound or scale or brand)):
        return ()
    plan = bool(_PLAN.fullmatch(verb))
    if plan != bool(infinitive) or (plan and forecast):
        return ()
    if not (plan or named or shipping) and not (_WILL_MAKE if forecast else _MADE).fullmatch(verb):
        return ()
    root = next(t for t in sentence.tokens if t.head is None)
    action = root
    if named:
        action = next((t for t in sentence.tokens if t.head == root.id and t.relation == 'obj'
                       and t.text == 'выпуск'), None)
        if not action:
            return ()
    if plan:
        action = next((t for t in sentence.tokens if t.head == root.id and t.relation == 'xcomp'
                       and t.text == infinitive), None)
        if not action:
            return ()
    if not (lemma := _counted_product(sentence, action, named, counted)):
        return ()
    if brand:
        product += ' ' + brand
    fields = dict(value=value)
    if period is not None:
        fields['period'] = period
    if bound:
        fields['bound'] = bound
    if scale:
        fields['scale' if shipping else 'unit'] = scale
    if recipient:
        fields['recipient'] = recipient
    if negative:
        fields['negated'] = 'true'
    if shipping:
        if forecast or result:
            return ()
        fields['unit'] = product
        return (Assertion(subject, 'metric_observation', 'отгрузка', 'reported',
                          tuple(fields.items()), product_lemma=lemma),)
    first = Assertion(subject, 'produces', product,
                      'planned' if plan or named else 'forecast' if forecast else 'reported',
                      tuple(fields.items()), named_output=named, product_lemma=lemma)
    if result is None:
        return (first,)
    # Ellipsis is allowed only for a coordinated repetition of the same action.
    if not period or not plan or negative or not _MADE.fullmatch(result_verb) or not any(
        t.head == root.id and t.relation == 'conj' and t.lemma == action.lemma
        and t.text == result_verb for t in sentence.tokens
    ):
        return ()
    return first, Assertion(subject, 'produces', product, 'reported',
                            (('value', result), ('period', period)), product_lemma=lemma)


def extract_relations(text: str, *, organizations: tuple[str, ...] = ()) -> tuple[Assertion, ...]:
    """Accept an entire clause or abstain. Never infer a link from proximity alone."""
    if len(text) > 800 or '?' in text or not _CANDIDATE.search(text):
        return ()
    # Offsets used here are local to the parse. The graph retains the untouched quote.
    text = ' '.join(text.split())
    if not _TIME.search(text) and not _PLAN_TIME.match(text):
        return ()
    parsed = tuple(analyze_source(SourceDocument((TextBlock('sentence', text),))))
    if len(parsed) != 1 or parsed[0].issue:
        return ()
    sentence, = parsed
    root = next(t for t in sentence.tokens if t.head is None)
    subjects = [t for t in sentence.tokens if t.head == root.id and t.relation == 'nsubj']
    if len(subjects) != 1 or root.pos != 'VERB':
        return ()
    head = subjects[0]
    group = next((g for g in noun_groups(sentence) if g.start <= head.start < g.stop), None)
    if not group:
        return ()
    subject = group.text
    # Natasha separates a quoted apposition from its head. Restore only a name
    # already recognized in this sentence, at the exact syntactic subject.
    named = [name for name in organizations
             if name.startswith(group.text + ' «') and name.endswith('»')
             and text.startswith(name, group.start)]
    if len(named) == 1:
        subject = named[0]
    if re.search(r'\b(?:не|возможн\w*|прогноз\w*|ожидаем\w*|план\w*|оценочн\w*)\b', subject, re.I):
        return ()
    if group.start > root.stop:
        return _fronted_change(text, root, group)
    if group.stop >= root.start:
        return ()
    prefix = text[:group.start].strip()
    forecast = bool(_FORECAST.match(prefix + ' '))
    if forecast:
        prefix = _FORECAST.sub('', prefix + ' ').strip()
    between = text[group.start + len(subject):root.start].strip()
    tax = _TAX_METRIC.match(text, group.start)
    if tax and tax.end() <= root.start and text[tax.end()] == ' ':
        subject = tax[0]
        between = text[tax.end():root.start].strip()
    negative = between == 'не' or between.endswith(' не')
    if negative:
        between = between[:-2].strip()
    tail = text[root.stop:].strip().removesuffix('.')
    trailing = re.search(rf' {_PERIOD}$', tail, re.I)
    if trailing:
        tail = tail[:trailing.start()]
    times = [s for s in (prefix.removesuffix(','), between,
                         trailing[0].strip() if trailing else '') if s]
    verb = root.text.lower()
    pattern = _PLAN_TIME if _OUTPUT_PLAN.fullmatch(verb) else _TIME
    if len(times) != 1 or not (time := pattern.fullmatch(times[0])):
        return ()
    period = time[1]
    if any(p.fullmatch(verb) for p in (_PLAN, _MADE, _WILL_MAKE, _OUTPUT_PLAN, _SHIP)):
        producer = head.lemma in _PRODUCERS or subject in named
        if not producer or (', но ' in tail and not prefix):
            return ()
        return _production(sentence, subject, verb, tail, period, forecast, negative)
    if _UP.fullmatch(verb) or _DOWN.fullmatch(verb):
        if negative or forecast or not (fields := _change(tail, bool(_UP.fullmatch(verb)))):
            return ()
        fields['period'] = period
        return (Assertion(subject, 'metric_change', subject, 'reported', tuple(fields.items())),)
    if not (_FUTURE if forecast else _MEASURE).fullmatch(verb):
        return ()
    if (subject.casefold().startswith('грузооборот ') and not forecast and not negative
            and prefix and (freight := _FREIGHT.fullmatch(tail))):
        # The second clause inherits the date and mode of transport, not the unit.
        mass = 'объём перевозок грузов ' + subject.split(' ', 1)[1]
        return tuple(
            Assertion(name, 'metric_observation', name, 'reported',
                      (('value', value), ('unit', unit), ('period', period)))
            for name, value, unit in ((subject, freight[1], freight[2]),
                                      (mass, freight[3], freight[4]))
        )
    if pair := _SECOND.fullmatch(tail):
        if forecast or negative or not re.fullmatch(r'\d{4} году', period) or period[:4] == pair[2]:
            return ()
        left, right = _amount(pair[1]), _amount(pair[3])
        if not left or not right or left[1] != right[1]:
            return ()
        fields = dict(first_period=period[:4], first_value=left[0],
                      second_period=pair[2], second_value=right[0], unit=left[1])
        comparison = Assertion(subject, 'metric_comparison', subject, 'reported',
                               tuple(fields.items()))
        return (comparison,)
    bound, tail = split_bound(tail)
    if (bound and negative) or not (amount := _amount(tail)):
        return ()
    fields = dict(value=amount[0], unit=amount[1], period=period)
    if bound:
        fields['bound'] = bound
    if negative:
        fields['negated'] = 'true'
    return (Assertion(subject, 'metric_observation', subject,
                      'forecast' if forecast else 'reported', tuple(fields.items())),)


def _fronted_change(text, root, group) -> tuple[Assertion, ...]:
    """The entire initial amount pair must belong to this verb and subject."""
    verb = root.text.lower()
    up = bool(_UP.fullmatch(verb))
    if not (up or _DOWN.fullmatch(verb)) or text[root.stop:group.start].strip():
        return ()
    suffix = text[group.stop:].strip()
    period = _TIME.fullmatch(suffix) or _TIME.fullmatch(suffix.removesuffix('.'))
    prefix = text[:root.start].strip()
    if not period or not prefix.lower().startswith('с '):
        return ()
    values = _change('с ' + prefix[2:], up)
    if not values:
        return ()
    values['period'] = period[1]
    return (Assertion(group.text, 'metric_change', group.text, 'reported',
                      tuple(values.items())),)
