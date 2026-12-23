"""Small development controls, separate from the frozen document pilot."""

from dataclasses import replace

import pytest

from presentation_ml.extraction import roles
from presentation_ml.extraction.clauses import Clause, split_clauses
from presentation_ml.extraction.linguistic import Sentence
from presentation_ml.extraction.roles import extract_roles


def clause(text):
    return Clause(text, 17, 17 + len(text), None)


def test_roles_keep_scope():
    s = 'В 2024 году завод, по данным отчёта, выпустил около 60 насосов.'
    item, = extract_roles(Clause(s, 0, len(s), None))
    assert (item.subject, item.relation, item.target) == ('завод', 'produces', 'насосов')
    assert dict(item.qualifiers) == dict(value='60', bound='около', period='2024 году')
    for s in ('Завод или цех выпустил 60 насосов.',
              'Если завод выпустит 60 насосов, заказ продлят.'):
        assert not extract_roles(Clause(s, 0, len(s), None))


# Expected subject, relation, target, status and ALL qualifiers, in action order.
CASES = (
    ('В 2024 году завод, по данным отчёта, выпустил около 60 насосов.', (
        ('завод', 'produces', 'насосов', 'reported',
         dict(value='60', bound='около', period='2024 году')),)),
    ('Завод выпустил 12 станков.', (
        ('Завод', 'produces', 'станков', 'reported', dict(value='12')),)),
    ('Завод Vega в Казани в 2023 году выпустил около 20 тысяч автомобилей.', (
        ('Завод Vega в Казани', 'produces', 'автомобилей', 'reported',
         dict(value='20', bound='около', unit='тысяч', period='2023 году')),)),
    ('Завод отгрузил 62 комплекта запасных частей для компании АБВ.', (
        ('Завод', 'metric_observation', 'отгрузка', 'reported',
         dict(value='62', unit='комплекта запасных частей', recipient='компании АБВ')),)),
    ('Цех планирует выпустить 70 насосов.', (
        ('Цех', 'produces', 'насосов', 'planned', dict(value='70')),)),
    ('В 2024 году завод не выпустил 8 станков.', (
        ('завод', 'produces', 'станков', 'reported',
         dict(value='8', period='2024 году', negated='true')),)),
    ('Выручка составила не менее 8,5 млн рублей.', (
        ('Выручка', 'metric_observation', 'Выручка', 'reported',
         dict(value='8,5', bound='не менее', unit='млн рублей')),)),
    ('Валовая прибыль увеличилась на 12%, до 8,2 млрд рублей.', (
        ('Валовая прибыль', 'metric_change', 'Валовая прибыль', 'reported',
         dict(delta='12', direction='increase', unit='%')),
        ('Валовая прибыль', 'metric_observation', 'Валовая прибыль', 'reported',
         dict(value='8,2', unit='млрд рублей', direction='increase')))),
    ('Цены в Омской области в июне 2025 года, по данным ведомства, выросли на 2% к маю.', (
        ('Цены в Омской области', 'metric_change', 'Цены в Омской области', 'reported',
         dict(delta='2', unit='%', direction='increase', period='июне 2025 года',
              comparison_period='маю')),)),
    ('Прибыль снизилась на 4%.', (
        ('Прибыль', 'metric_change', 'Прибыль', 'reported',
         dict(delta='4', unit='%', direction='decrease')),)),
    ('По прогнозу, в 2026 году выручка составит 5 млн рублей.', (
        ('выручка', 'metric_observation', 'выручка', 'forecast',
         dict(value='5', unit='млн рублей', period='2026 году')),)),
    ('Завод выпустил 7 станков в 2024 году.', (
        ('Завод', 'produces', 'станков', 'reported', dict(value='7', period='2024 году')),)),
)
REJECT = (
    'Завод или цех выпустил 60 насосов.',
    'Если завод выпустит 60 насосов, заказ продлят.',
    'Завод, возможно, выпустил 60 насосов.',
    'Завод, по прогнозу, выпустил 60 насосов.',
    'Завод, при наличии заказа, выпустил 60 насосов.',
    'Завод выпустил либо 60, либо 70 насосов.',
    'Завод выпустил 60 насосов и 7 станков.',
    'Цех не выпустил около 5 станков.',
    'Завод выпустил 60 насосов, а склад принял 3 детали.',
    'Завод выпустил 5 насосов для компании АБВ или ВГД.',
    'Он произвёл 5 насосов.',
    'В 2024 году завод выпустил 5 машин в 2025 году.',
    'В 2024 году выпустили 5 машин.',
    'Выручка увеличилась на 3%, до 7.',
    'Прибыль не выросла на 5%.',
    'Выручка составила от 5 до 10 млн рублей.',
    'Выручка составила 4 млн рублей?',
    'Выручка составила 4 млн рублей. Прибыль снизилась на 5%.',
)


def signature(item):
    return item.subject, item.relation, item.target, item.status, dict(item.qualifiers)


@pytest.mark.parametrize(('text', 'expected'), CASES)
def test_complete_arguments(text, expected):
    assert tuple(map(signature, extract_roles(clause(text)))) == expected


@pytest.mark.parametrize('text', REJECT)
def test_uncertain_or_incomplete_arguments(text):
    assert extract_roles(clause(text)) == ()


def test_invalid_tree(monkeypatch):
    s = CASES[0][0]
    broken = Sentence('t', None, 0, len(s), s, (), 'invalid_tree')
    monkeypatch.setattr(roles, 'analyze_source', lambda _: iter([broken]))
    assert extract_roles(clause(s)) == ()


def test_two_actions_have_separate_roles():
    s = 'В 2024 году завод выпустил 90 насосов, а в 2025 году цех отгрузил 7 комплектов.'
    a, b = split_clauses(s, start=10)
    first, = extract_roles(a)
    second, = extract_roles(b)
    assert (first.subject, first.target) == ('завод', 'насосов')
    assert dict(first.qualifiers) == dict(value='90', period='2024 году')
    assert (second.subject, second.target) == ('цех', 'отгрузка')
    assert dict(second.qualifiers) == dict(value='7', unit='комплектов', period='2025 году')
    assert not extract_roles(clause('отгрузил 7 комплектов.'))


@pytest.mark.parametrize('word', ['рабочих', 'красных', 'сотрудников', 'запасных'])
def test_no_guessed_product(word):
    assert not extract_roles(clause('В 2024 году завод выпустил 90 ' + word))


@pytest.mark.parametrize(('example', 'token'), [
    (0, '60'), (0, 'году'), (0, 'насосов'), (3, 'компании'), (6, '8,5'),
    (7, '12'), (7, 'млрд'), (7, 'рублей'), (8, 'маю'),
    (0, '2024'), (3, 'АБВ'), (5, 'не'), (0, 'около'), (6, 'менее'),
])
def test_wrong_attachment_rejects_the_whole_claim(monkeypatch, example, token):
    original = roles.analyze_source

    def broken(doc):
        sentence, = original(doc)
        subject = next(t for t in sentence.tokens if t.relation == 'nsubj')
        assert any(t.text == token for t in sentence.tokens)
        yield replace(sentence, tokens=tuple(
            replace(t, head=subject.id) if t.text == token else t for t in sentence.tokens
        ))

    monkeypatch.setattr(roles, 'analyze_source', broken)
    assert not extract_roles(clause(CASES[example][0]))


def test_negation_stays_with_its_own_action():
    a = clause('Цех планировал выпустить 70 насосов.')
    b = clause('Завод не выпустил 50 насосов.')
    plan, = extract_roles(a)
    actual, = extract_roles(b)
    assert plan.status == 'planned' and dict(plan.qualifiers) == {'value': '70'}
    assert actual.status == 'reported' and dict(actual.qualifiers) == {
        'value': '50', 'negated': 'true',
    }


@pytest.mark.parametrize(('text', 'relation', 'fields'), [
    ('Доля снизилась до 8%.', 'metric_observation',
     dict(value='8', unit='%', direction='decrease')),
    ('Доля снизилась на 8%.', 'metric_change', dict(delta='8', unit='%', direction='decrease')),
])
def test_same_number_level_vs_change(text, relation, fields):
    fact, = extract_roles(clause(text))
    assert fact.relation == relation
    assert dict(fact.qualifiers) == fields


def test_paired_level_without_comma():
    change, level = extract_roles(clause('Выручка выросла на 5% до 4 млн рублей.'))
    assert dict(change.qualifiers) == dict(delta='5', direction='increase', unit='%')
    assert dict(level.qualifiers) == dict(value='4', unit='млн рублей', direction='increase')


@pytest.mark.parametrize('text', [
    'Компании АБВ отгрузили 60 насосов.',
    'Вероятный убыток составил 5 млн рублей.',
    'Гипотетический убыток составил 5 млн рублей.',
    'Предполагаемая прибыль составила 4 млн рублей.',
])
def test_ambiguous_recipient_or_modality(text):
    assert not extract_roles(clause(text))


def test_trailing_year_abbreviation():
    item, = extract_roles(clause('Прибыль выросла на 5% в 2024 г.'))
    assert dict(item.qualifiers) == dict(
        period='2024 г.', delta='5', direction='increase', unit='%',
    )
