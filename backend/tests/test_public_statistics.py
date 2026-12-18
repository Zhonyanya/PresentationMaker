"""Development examples distinct from the frozen public excerpts."""
import pytest

from app.presentations.source_blocks import SourceDocument, TableBlock, TextBlock
from presentation_ml.extraction.quantities import extract_quantities
from presentation_ml.source_document import build_source_payload, text_blocks
from presentation_ml.verification import verify_document

RATE = ('Совет директоров Банка России 12 апреля 2023 года принял решение '
        'снизить ключевую ставку на 50 б. п. до 8,25% годовых.')
INDEX = 'Индекс потребительских цен составил в 2021 г. по сравнению с 2020 г. — 102,7%.'
CARGO = 'В марте 2022 г. грузооборот речного транспорта составил 4,8 млн тонно-километров.'


def facts(text):
    return build_source_payload(text_blocks(text))['source_facts']


def verdict(source, text):
    item, = verify_document(source, {'slides': [{'id': 'a', 'body': text}]})
    return item


def test_decision_is_distinct_from_the_resulting_rate():
    raw = 'Введение. ' + RATE.replace('50 ', '50\u00a0')
    source = SourceDocument((TextBlock('s', raw, page=3),))
    fact, = build_source_payload(source)['source_facts']
    assert fact['relation'] == 'rate_decision' and fact['status'] == 'reported'
    assert fact['subject'] == 'Совет директоров Банка России'
    assert fact['target'] == 'ключевая ставка'
    assert fact['qualifiers'] == dict(decision='снизить', change='50', change_unit='б.п.',
                                      after='8,25', unit='% годовых', period='12 апреля 2023 года')
    ref = fact['source']
    assert ref['page'] == 3 and raw[ref['start']:ref['stop']] == fact['quote']
    assert verdict(source, RATE).verdict == 'SUPPORTED'
    for old, new in [('снизить', 'повысить'), ('50', '25'), ('8,25', '8,75')]:
        assert verdict(source, RATE.replace(old, new)).verdict == 'CONTRADICTED'


def test_rate_conflicts_are_atomic_and_decisions_on_different_dates_are_separate():
    text = RATE + ' ' + RATE.replace('8,25', '8,50')
    source = text_blocks(text)
    assert not build_source_payload(source, limit=1)['source_facts']
    assert verdict(source, RATE).reason == 'source_conflict'
    other = RATE.replace('12 апреля', '13 апреля').replace('8,25', '8,50')
    assert 'source_conflicts' not in build_source_payload(text_blocks(RATE + ' ' + other))


def test_comparison_base_is_part_of_index_not_a_growth_delta():
    item, = facts(INDEX)
    assert item['subject'].casefold() == item['target'].casefold() == 'индекс потребительских цен'
    assert item['relation'] == 'metric_observation'
    assert item['qualifiers'] == dict(value='102,7', unit='%',
                                      period='2021 г. по сравнению с 2020 г.')
    assert verdict(text_blocks(INDEX), INDEX.replace('2020', '2018')).verdict == (
        'INSUFFICIENT_EVIDENCE'
    )


def test_transport_unit_keeps_its_scale():
    source = text_blocks(CARGO)
    value, = extract_quantities(source)
    assert value.value == 4800000 and value.unit == 'т·км'
    fact, = facts(CARGO)
    assert fact['qualifiers'] == dict(value='4,8', unit='млн тонно-километров',
                                      period='марте 2022 г.')
    assert verdict(source, CARGO.replace('4,8', '5,8')).verdict == 'CONTRADICTED'


def test_index_also_accepts_both_periods_before_the_verb():
    sentence = 'Индекс потребительских цен в 2021 г. по сравнению с 2020 г. составил 102,7%.'
    item, = facts(sentence)
    assert item['qualifiers'] == dict(period='2021 г. по сравнению с 2020 г.',
                                      unit='%', value='102,7')


def test_combined_transport_bulletin_keeps_mass_and_freight_separate():
    sentence = CARGO[:-1] + ', перевезено грузов – 42,3 тыс. тонн.'
    first, second = facts(sentence)
    assert first['target'] == 'грузооборот речного транспорта'
    assert first['qualifiers']['unit'] == 'млн тонно-километров'
    assert second['qualifiers'] == dict(value='42,3', unit='тыс. тонн', period='марте 2022 г.')
    assert first['source'] == second['source']
    assert not build_source_payload(text_blocks(sentence), limit=1)['source_facts']
    assert not facts(sentence.replace('перевезено', 'планируется перевезти'))


def test_date_is_required_and_another_named_board_works():
    other = RATE.replace('Совет директоров Банка России', 'Правление Национального банка')
    other = other.replace('банка 12', 'банка Республики Казахстан 12')
    other = other.replace('принял', 'приняло').replace('ключевую', 'базовую')
    decision, = facts(other)
    assert decision['target'] == 'базовая ставка'
    assert not facts(other.replace(' 2023 года', ''))


@pytest.mark.parametrize('bad', [
    RATE.replace('принял', 'не принял'), RATE.replace('принял', 'может принять'),
    RATE.replace('12 апреля', '31 апреля'), RATE.replace('б. п.', 'п. п.'),
    RATE.replace('50 ', '0 '), RATE.replace('50 ', '-50 '), RATE.replace('.', '?', 1),
    RATE.replace('годовых.', 'годовых?'), RATE.replace('годовых.', 'годовых при условии роста.'),
    INDEX.replace('составил', 'не составил'), INDEX.replace('2020', '2021'),
    INDEX.replace('102,7', 'примерно 102,7'), INDEX.replace('102,7%', '102,7 пункта'),
    CARGO.replace('километров', 'километров/день'),
])
def test_reject_ambiguous_statements(bad):
    assert not facts(bad)


def table(header, *rows):
    return SourceDocument((TableBlock('sales', (header, *rows), page=5),))


HEADER = ('Показатель', '2021 г., тыс. рублей', 'В % к 2020 г.')
ROW = ('Выручка', '1 234,5', '98,4')


def test_two_cells_are_not_two_periods_of_the_same_quantity():
    source = table(HEADER, ROW, ('Прибыль', '0', '—'))
    items = build_source_payload(source)['source_facts']
    assert len(items) == 3
    assert [f['qualifiers'] for f in items] == [
        dict(value='1 234,5', unit='тыс. рублей', period='2021 г.'),
        dict(value='98,4', unit='%', period='2021 г. к 2020 г.'),
        dict(value='0', unit='тыс. рублей', period='2021 г.'),
    ]
    for item, (row, column) in zip(items, [(2, 2), (2, 3), (3, 2)], strict=True):
        assert item['source'] == {'block_id': 'sales', 'row': row, 'column': column, 'page': 5}
        assert item['source_header'] == list(HEADER)
        assert item['source_row'][column - 1] == item['qualifiers']['value']
    assert not build_source_payload(source, relations=frozenset({'metric_comparison'}))[
        'source_facts'
    ]
    checked = verdict(source, 'В 2021 году выручка составила 1234,5 тыс. рублей.')
    assert checked.verdict == 'SUPPORTED' and checked.evidence[0].column == 2
    percent = 'Выручка в 2021 г. к 2020 г. составила 98,4%.'
    verified = verdict(source, percent)
    assert verified.verdict == 'SUPPORTED' and verified.evidence[0].column == 3
    assert verdict(source, percent.replace('98,4', '90')).verdict == 'CONTRADICTED'
    assert verdict(source, percent.replace('2020', '2018')).verdict == 'INSUFFICIENT_EVIDENCE'


def test_period_normalization_still_works_for_production():
    source = text_blocks('В 2021 году завод выпустил 10 станков.')
    assert verdict(source, 'За 2021 год завод выпустил 10 станков.').verdict == 'SUPPORTED'


def test_disputed_cells_do_not_leak_through_another_column_of_the_row():
    source = table(HEADER, ROW, ('Выручка', '1 334,5', '98,4'))
    assert not build_source_payload(source, limit=1)['source_facts']
    assert verdict(source, 'В 2021 году выручка составила 1234,7 тыс. рублей.').reason == (
        'source_conflict'
    )


def test_tonnes_keep_scale_even_outside_a_combined_bulletin():
    value, = extract_quantities(text_blocks('Перевезено 45,3 тыс. тонн.'))
    assert value.value == 45300 and value.unit == 'т'


def test_year_comparison_preserves_price_basis_and_rejects_misaligned_months():
    phrase = ('В январе – мае 2022 года оборот оптовой торговли составил 34,8 млн рублей '
              'или 97,1 % к январю – маю 2021 года (в сопоставимых ценах).')
    level, relative = facts(phrase)
    assert level['qualifiers'] == dict(period='январе – мае 2022 года',
                                       unit='млн рублей', value='34,8')
    assert relative['qualifiers'] == dict(
        period='январе – мае 2022 года к январю – маю 2021 года', unit='%', value='97,1',
        condition='в сопоставимых ценах',
    )
    assert not facts(phrase.replace('маю', 'июлю'))
    assert not facts(phrase.replace('2021', '2022'))
    assert not facts(phrase.replace('составил', 'не составил'))


def test_industrial_index_with_preverbal_period():
    item, = facts('Индекс промышленного производства в 2023 г. по сравнению с 2022 г. '
                  'составил 99,2%.')
    assert item['qualifiers']['value'] == '99,2'


def test_heading_and_first_annual_bullet_have_a_single_exact_span():
    first = 'Индекс потребительских цен* составил:\n– в 2022 г. к 2021 г. – 101,7%;'
    raw = first + '\n– в мае к апрелю – 100,2%.'
    item, = facts(raw)
    assert item['target'] == 'Индекс потребительских цен'
    assert item['quote'] == first and item['source']['stop'] == len(first)
    assert item['qualifiers']['value'] == '101,7'
    assert not facts(first.replace('составил', 'может составить'))


def test_freight_wrapped_after_hyphen_keeps_exact_quote():
    raw = CARGO.replace('тонно-', 'тонно-\n')
    item, = facts(raw)
    assert item['quote'] == raw and item['source']['stop'] == len(raw)
    assert item['qualifiers']['unit'] == 'млн тонно-километров'


def test_footnote_markers_stay_attached_to_their_own_columns():
    header = (None, '2021 г., тыс. рублей 1)', 'В % к 2020 г.2)')
    source = table(header, ROW)
    absolute, relative = build_source_payload(source)['source_facts']
    assert absolute['source_header'] == relative['source_header'] == list(header)
    assert absolute['qualifiers']['footnote'] == '1)'
    assert relative['qualifiers']['footnote'] == '2)'
    assert verdict(source, 'В 2021 году выручка составила 1234,5 тыс. рублей.').verdict == (
        'INSUFFICIENT_EVIDENCE'
    )


@pytest.mark.parametrize('header,row', [
    (HEADER, ('Доход', '', '—')), (HEADER, ('Доход', '12 34', '15–20')),
    (HEADER, ('Доход', '15')), (HEADER, ('', '120', '103')),
    (('Показатель', '2021 г.', 'В % к 2020 г.'), ROW),
    (('Показатель', '2021 г., тыс. рублей', 'В % к 2021 г.'), ROW),
    (('Показатель', '2021 г., тыс. рублей', 'Изменение в %'), ROW),
])
def test_no_guessing_from_invalid_or_ambiguous_headers_and_cells(header, row):
    assert not build_source_payload(table(header, row))['source_facts']
