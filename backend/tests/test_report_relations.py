from pathlib import Path

import pytest

from app.presentations.source_blocks import SourceDocument, TextBlock
from presentation_ml.source_document import build_source_payload, text_blocks
from tools.long_report_benchmark import benchmark


def facts(text):
    source = SourceDocument((TextBlock('local', text, page=2),))
    items = build_source_payload(source)['source_facts']
    for item in items:
        address = item['source']
        assert address['block_id'] == 'local' and address['page'] == 2
        assert text[address['start']:address['stop']] == item['quote']
    return items


def test_independent_bullets_retain_exact_offsets_and_do_not_inherit_dates():
    text = ('Достижения\n- Средний балл по физике увеличился на 2,5 балла\n'
            '- Прибыль составила 6 млн рублей\n- Обсуждение итогов')
    change, observed = facts(text)
    assert change['target'] == 'Средний балл по физике'
    assert change['qualifiers'] == {'delta': '2,5', 'direction': 'increase', 'unit': 'балла'}
    assert observed['quote'] == 'Прибыль составила 6 млн рублей'
    assert 'period' not in observed['qualifiers']


def test_local_period_heading_is_part_of_evidence():
    text = 'Результаты за 2023 год\nПрибыль составила 6 млн рублей.'
    item, = facts(text)
    assert item['qualifiers']['period'] == '2023 год'
    assert item['quote'] == text


def test_two_months_do_not_become_a_calendar_year():
    item, = facts('Время ремонта снизилось с 19 часов в январе до 12 часов в мае.')
    assert item['qualifiers'] == {
        'before': '19', 'after': '12', 'unit': 'часов',
        'first_period': 'январе', 'second_period': 'мае',
    }


def test_target_and_reported_values_are_distinct():
    observed, plan = facts(
        'Выручка составила 7 млн рублей. Цель на второй квартал — выручка 9 млн рублей.',
    )
    assert (observed['status'], plan['status']) == ('reported', 'planned')
    assert plan['qualifiers']['period'] == 'второй квартал'


def test_preserve_percentile_and_condition():
    median, upper = facts('Медианное время доставки составило 8 минут, 95-й процентиль — 20 минут.')
    assert [f['qualifiers']['statistic'] for f in (median, upper)] == ['медиана', '95-й процентиль']
    measurement, = facts('Среднее время работы составило 35 минут при нагрузке 8 Вт.')
    assert measurement['qualifiers']['condition'] == 'при нагрузке 8 Вт'


def test_new_project_and_educational_population():
    count, = facts('В проекте «Сад» участвовали 17 студентов.')
    assert count['qualifiers'] == {'scope': 'В проекте «Сад»', 'value': '17', 'unit': 'студентов'}
    level, = facts('Научная грамотность — уровень ниже базового у 22% выпускников.')
    assert level['qualifiers']['population'] == 'выпускников'
    assert level['qualifiers']['level'] == 'ниже базового'


@pytest.mark.parametrize('text', [
    'Планы\n- Прибыль составила 7 млн рублей',
    'Прогноз на июль\n- Прибыль составила 7 млн рублей',
    'По оценке прибыль составила 7 млн рублей.',
    'Выручка предположительно составила 7 млн рублей.',
    'Прибыль едва ли составила 3 млн рублей.',
    'Выручка в случае успеха — 9 млн рублей.',
    'Прибыль по ожиданиям составила 7 млн рублей.',
    'Средний балл по прогнозу вырос на 12%.',
    'Прогноз. Выручка составила 7 млн рублей.',
    'В письме сказано: «Это пример. Маржа выросла с 10% до 20%. Так писать нельзя».',
    'Медианное время ожидания составило 8 минут, 95-й процентиль — 3 минуты.',
    'Средний балл по плану увеличился на 6 баллов.',
    'В проекте не участвовали 19 студентов.',
    'Предполагаемая прибыль составила 7 млн рублей.',
    'В письме сказано: «Прибыль составила 8 млн рублей. Маржа выросла с 10% до 20%.»',
    'Если выручка составила 12 млн рублей, пересмотрите план.',
    'Выручка не составила 7 млн рублей.',
    'Выручка составила до 7 млн рублей.',
    'Среднее время работы составило 35 минут при неизвестной нагрузке.',
    'Время простоя снизилось с 9 часов в мае до 11 часов в июне.',
    'Время простоя снизилось с 9 часов в мае до 3 минут в июне.',
    'Время простоя снизилось с 9 часов в мае до 3 часов в мае.',
    'Медианное время ожидания составило 6 минут, 90-й процентиль — 50 рублей.',
    'Площадь парка — 40 гектаров или 50 гектаров.',
    'На собрании не участвовали 27 учеников.',
    'В проекте «План» могли участвовать 27 учеников.',
    'Требуется увеличить охват до 90%.',
    'По условиям соглашения выручка составила 90 млн рублей?',
])
def test_unresolved_or_unsafe_statements_are_not_facts(text):
    assert not facts(text)


@pytest.mark.parametrize('text', [
    'Прогноз на июль\n\n- Прибыль составила 7 млн рублей',
    'Редактор написал: «\n- Прибыль составила 7 млн рублей\n»',
    'Введение\nПланы\n- Прибыль составила 7 млн рублей',
    '- Прибыль составила 7 млн рублей\n  или 9 млн рублей.',
    '- Прибыль составила 7 млн рублей\n  по предварительной оценке.',
    'В образце сказано: «Пример.\n\nПрибыль составила 7 млн рублей.\n\nКонец».',
])
def test_block_boundaries_do_not_turn_excerpts_or_plans_into_results(text):
    assert not build_source_payload(text_blocks(text))['source_facts']


def test_actual_section_ends_forecast_context():
    source = text_blocks(
        'Прогноз на июль\n\n- Прибыль составила 7 млн рублей\n\n'
        'Результаты\n\n- Прибыль составила 5 млн рублей',
    )
    item, = build_source_payload(source)['source_facts']
    assert item['qualifiers'] == {'value': '5', 'unit': 'млн рублей'}
    assert item['source']['block_id'] == 'text-4'


def test_partial_report_reference_is_delivered_and_addressable():
    scores = benchmark(Path(__file__).parent / 'fixtures')
    assert len(scores['reports']) == 14
    assert scores['total']['matched'] == scores['total']['targets'] == 15
    assert scores['total']['invalid_spans'] == 0
    assert scores['total']['covered'] >= 10
