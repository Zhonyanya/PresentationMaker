"""Development examples for word order and scoped production metrics."""
import pytest

from presentation_ml.source_document import build_source_payload, text_blocks
from presentation_ml.verification import verify_document


def packet(text, **options):
    return build_source_payload(text_blocks(text), **options)


def facts(text):
    return packet(text)['source_facts']


def verdict(text, claim):
    item, = verify_document(text_blocks(text), {'slides': [{'id': 'a', 'body': claim}]})
    return item.verdict


@pytest.mark.parametrize('sentence,relation,status', [
    ('В программе «Практика» АНО «Мир» не участвует.', 'participates_in', 'denied'),
    ('В программе «Практика» АНО «Мир» участвует.', 'participates_in', 'reported'),
    ('В программе «Практика» участвует АНО «Мир».', 'participates_in', 'reported'),
    ('За реализацию программы «Практика» отвечает АНО «Мир».', 'responsible_for', 'reported'),
])
def test_program_fronted_object_is_not_the_actor(sentence, relation, status):
    item, = facts(sentence)
    assert (item['subject'], item['target']) == ('АНО «Мир»', 'Практика')
    assert item['relation'] == relation and item['status'] == status
    assert item['quote'] == sentence and item['source']['stop'] == len(sentence)


def test_polarity_and_reference_survive_reordering():
    source = 'В программе «Шаг» ООО «Порт» не участвует.'
    positive = 'ООО «Порт» участвует в программе «Шаг».'
    assert verdict(source, positive) == 'CONTRADICTED'
    assert packet(source + ' ' + positive)['source_conflicts'][0]['kind'] == 'polarity'


@pytest.mark.parametrize('ref,expected,predicate', [
    ('На графике № 12', 'График 12', 'illustrated_by'),
    ('На диаграмме 3', 'Диаграмма 3', 'illustrated_by'),
    ('В таблице 25', 'Таблица 25', 'tabulated_in'),
])
def test_reference_first_keeps_topic_and_unchanged_span(ref, expected, predicate):
    text = 'Вводная. ' + ref + '  показана динамика числа заявок.'
    item, = facts(text)
    assert (item['subject'], item['target']) == ('динамика числа заявок', expected)
    assert item['relation'] == predicate
    a = item['source']
    assert text[a['start']:a['stop']] == item['quote'] == text[len('Вводная. '):]


@pytest.mark.parametrize('text', [
    'В программе «Рост» АНО «Сад» может участвовать.',
    'За реализацию программы «Рост» отвечает АНО «Сад» или ООО «Мир».',
    'За реализацию программы «Рост» не отвечает ООО «Мир».',
    'В программе «Рост» ООО «Сад» и АНО «Мир» участвуют.',
    'На графике 1 не показана динамика числа заявок.',
    'На графике 2 показана динамика числа заявок?',
    'На графике 2 показана динамика числа заявок, а в таблице 3 — расходы.',
    'С 30 до 21 тонн выросла масса сырья за 2022 год.',
    'С 30 кг до 21 тонны снизилась масса сырья за 2022 год.',
    'С 30 до 21 тонн не снизилась масса сырья за 2022 год.',
    'С 30 до 21 тонн снизилась оценочная масса сырья за 2022 год.',
    'В 2023 году фабрика могла отгрузить 74 комплекта.',
    'За 2023 год фабрика отгрузила примерно 74 комплекта или 86 штук.',
    'За 2023 год фабрика отгрузила 74 комплекта для школы.',
    'На май 2023 года цех запланировал выпуск 30 млн.',
    'На май 2023 года цех не запланировал выпуск 30 лодок.',
    'На май 2023 года цех запланировал выпуск 30 или 40 лодок.',
    'В 2021 году мощность двигателя равнялась примерно 12 кВт или 16 кВт.',
])
def test_no_invented_assertions(text):
    assert not facts(text)


def test_numeric_change_and_equality():
    text = 'С 32 до 26 тонн сократилась масса сырья за 2022 год.'
    change, = facts(text)
    assert change['subject'] == change['target'] == 'масса сырья'
    assert change['relation'] == 'metric_change'
    assert change['qualifiers'] == dict(before='32', after='26', unit='тонн', period='2022 год')
    assert verdict(text, 'За 2022 год масса сырья сократилась с 32 до 26 тонн.') == 'SUPPORTED'
    power, = facts('Средняя мощность двигателя в 2023 году равнялась 1,8 кВт.')
    assert power['qualifiers'] == dict(value='1,8', unit='кВт', period='2023 году')


PLAN = 'На май 2023 года цех запланировал выпуск 75 лодок.'
ACTUAL = 'В мае 2023 года цех выпустил 56 лодок.'


def test_named_measure_aligns_both_directions_without_duplicating_results():
    for source in (PLAN + ' ' + ACTUAL, ACTUAL + ' ' + PLAN):
        items = facts(source)
        assert len(items) == 2
        plan, result = sorted(items, key=lambda x: x['status'])
        assert plan['status'] == 'planned' and result['status'] == 'reported'
        for item in (plan, result):
            assert (item['subject'], item['relation'], item['target']) == (
                'цех', 'metric_observation', 'выпуск',
            )
        assert plan['qualifiers'] == dict(value='75', unit='лодок', period='май 2023 года')
        assert result['qualifiers'] == dict(value='56', unit='лодок', period='мае 2023 года')
        assert plan['quote'] == PLAN and result['quote'] == ACTUAL
        assert verdict(source, ACTUAL) == 'SUPPORTED'
        assert verdict(source, ACTUAL.replace('56', '75')) == 'CONTRADICTED'
        assert not packet(source, limit=1)['source_facts']
    assert facts(ACTUAL)[0]['relation'] == 'produces'
    assert verdict(PLAN, ACTUAL) == 'INSUFFICIENT_EVIDENCE'


@pytest.mark.parametrize('other', [
    ACTUAL.replace('мае', 'июне'), ACTUAL.replace('цех', 'завод'),
    ACTUAL.replace('лодок', 'станков'), ACTUAL.replace('2023', '2022'),
])
def test_other_metric_or_context_is_not_a_pair(other):
    first, second = facts(PLAN + ' ' + other)
    assert first['status'] == 'planned' and second['relation'] == 'produces'
    assert len(packet(PLAN + ' ' + other, limit=1)['source_facts']) == 1


def test_shipping_does_not_assert_production():
    text = 'За 2022 год фабрика отгрузила 650 комплектов.'
    item, = facts(text)
    assert (item['subject'], item['relation'], item['target']) == (
        'фабрика', 'metric_observation', 'отгрузка',
    )
    assert item['qualifiers'] == dict(period='2022 год', value='650', unit='комплектов')
    assert verdict(text, text.replace('650', '930')) == 'CONTRADICTED'
    assert verdict(text, text.replace('отгрузила', 'выпустила')) == 'INSUFFICIENT_EVIDENCE'


SHIP = 'За 2022 год фабрика отгрузила 650 комплектов.'


@pytest.mark.parametrize('context', [
    'Примеры\n\n' + SHIP,
    'В образце сказано: «Пример.\n\n' + SHIP + '\n\nКонец».',
])
def test_non_factual_context_cannot_confirm_a_shipment(context):
    assert not facts(context)
    assert verdict(context, SHIP) == 'INSUFFICIENT_EVIDENCE'


def test_forecast_does_not_consume_space_for_plan_and_result():
    forecast = 'По прогнозу, в мае 2023 года цех выпустит 70 лодок.'
    text = ' '.join((PLAN, ACTUAL, forecast))
    assert facts(text)[2]['relation'] == 'produces'
    assert {f['status'] for f in packet(text, limit=2)['source_facts']} == {'planned', 'reported'}


@pytest.mark.parametrize('text', [
    PLAN + ' ' + ACTUAL + '\n\n' + ACTUAL,
    ACTUAL + '\n\n' + PLAN + ' ' + ACTUAL,
])
def test_repeated_result_cannot_escape_budget(text):
    assert len(facts(text)) == 2
    assert not packet(text, limit=1)['source_facts']


def test_no_pair_across_blocks():
    assert facts(PLAN + '\n\n' + ACTUAL)[1]['relation'] == 'produces'


@pytest.mark.parametrize('first,second', [
    (SHIP, 'За 2022 год фабрика отгрузила 652 комплекта.'),
    (ACTUAL, 'В мае 2023 года цех выпустил 52 лодки.'),
])
def test_product_inflection_keeps_conflicts(first, second):
    text = (PLAN + ' ' if first == ACTUAL else '') + first + ' ' + second
    assert packet(text)['source_conflicts'][0]['kind'] == 'value'
    assert verdict(text, first) == 'INSUFFICIENT_EVIDENCE'
    assert verdict(first, second) == 'CONTRADICTED'
    if first == ACTUAL:
        assert not packet(text, limit=2)['source_facts']
        assert facts(text)[2]['qualifiers']['unit'] == 'лодки'
