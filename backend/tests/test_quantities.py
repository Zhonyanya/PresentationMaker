from decimal import Decimal

import pytest

from app.presentations.source_blocks import SourceDocument, TableBlock, TextBlock
from presentation_ml.extraction.quantities import extract_quantities


def parse(text):
    return list(extract_quantities(SourceDocument((TextBlock('p', text, 7),))))


@pytest.mark.parametrize(('raw', 'value', 'unit', 'kind'), [
    ('−4,05 °С', '-4.05', '°C', 'exact'),
    ('+12,50%', '12.5', '%', 'exact'),
    ('примерно 2,1 млрд рублей', '2100000000', 'RUB', 'approx'),
    ('менее 0,007 кг', '0.007', 'кг', 'lt'),
    ('≥ 12,5 кВт·ч', '12.5', 'кВт·ч', 'ge'),
    ('не больше 4 млн руб.', '4000000', 'RUB', 'le'),
    ('3\u00a0000 м²', '3000', 'м²', 'exact'),
    ('2 процентных пункта', '2', 'п. п.', 'exact'),
    ('5,5 процента', '5.5', '%', 'exact'),
    ('0,000000000000000000000000000001 м', '1e-30', 'м', 'exact'),
])
def test_exact_values_and_source_addresses(raw, value, unit, kind):
    text = '📊  Показатель — ' + raw + ' по протоколу.'
    result, = parse(text)
    assert (result.value, result.upper, result.unit, result.kind) == (
        Decimal(value), None, unit, kind,
    )
    assert result.text == text[result.start:result.stop] == raw
    assert (result.block_id, result.page, result.row, result.column) == ('p', 7, None, None)


@pytest.mark.parametrize('raw', ['от 1,25 до 4,75 млн руб.', '1,25–4,75 млн руб.'])
def test_ranges_share_one_scale(raw):
    q, = parse(raw)
    assert (q.kind, q.value, q.upper, q.unit) == ('range', 1250000, 4750000, 'RUB')


def test_cells_keep_source_location_and_do_not_borrow_units():
    table = TableBlock('table', (('Брутто', 'Нетто'), ('7 кг', None), ('7 кг', '6')), 3)
    a, b = extract_quantities(SourceDocument((table,)))
    assert [(q.block_id, q.page, q.row, q.column, q.start, q.stop) for q in (a, b)] == [
        ('table', 3, 2, 1, 0, 4), ('table', 3, 3, 1, 0, 4),
    ]


def test_change_preserves_both_numbers_without_guessing_a_range():
    a, b = parse('Цена выросла с 10 руб. до 14 руб.')
    assert (a.value, b.value) == (10, 14)
    assert a.kind == b.kind == 'exact'


@pytest.mark.parametrize('text', [
    'На 12.06.2026 г. объявили набор.', 'См. № 2026 г.', 'AB-12 кг', '1/3 кг',
    'Скорость 5 м/минуту.', '2.7.4 кг', '30 мкг', '42 кгс', '7.5e4 кг', '125',
])
def test_no_partial_matches_or_invented_units(text):
    assert not parse(text)


def test_ocr_digit_chain_cannot_become_a_partial_amount():
    assert not parse('100 ' * 60 + 'кг')
    assert not parse('12 34 кг')
    assert parse('1 234 567 кг')[0].value == 1234567


def test_word_minus_and_unicode_minus_in_range():
    assert parse('минус 8 °С')[0].value == -8
    result, = parse('5−9 кг')
    assert (result.kind, result.value, result.upper) == ('range', 5, 9)


@pytest.mark.parametrize(('raw', 'kind'), [
    ('не\u00a0более 5 кг', 'le'), ('не  меньше 6 км', 'ge'),
    ('НЕ\u202fМЕНЕЕ 7 %', 'ge'), ('не\tбольше 8 г', 'le'),
])
def test_whitespace_cannot_invert_a_negated_comparison(raw, kind):
    q, = parse(raw)
    assert q.kind == kind and q.text == raw


@pytest.mark.parametrize('text', [
    '100 руб./м²', '100 руб. / м²', '15 кВт*с', '20 кг ⋅ м', '8 кг × м',
    'не\nболее 7 кг', 'не\r\nменее 5 км',
])
def test_no_truncated_compound_or_inverted_multiline_limit(text):
    assert not parse(text)


@pytest.mark.parametrize('raw', ['− 5 °C', '−\u202f5 °C', '- 5 °C'])
def test_detached_minus_keeps_sign_and_exact_source(raw):
    q, = parse(raw)
    assert q.value == -5 and q.text == raw
