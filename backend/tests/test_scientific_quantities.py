from decimal import Decimal, localcontext

import pytest

from app.presentations.source_blocks import SourceDocument, TableBlock, TextBlock
from presentation_ml.extraction.quantities import extract_quantities
from presentation_ml.extraction.relations import _amount, _change
from presentation_ml.source_document import build_source_payload, prepare_evidence


def parse(text):
    return list(extract_quantities(SourceDocument((TextBlock('q', text, 7),))))


@pytest.mark.parametrize(('raw', 'value', 'unit', 'kind'), [
    ('2,4 × 10³ км', '2400', 'км', 'exact'),
    ('4 х 10⁻² кг', '0.04', 'кг', 'exact'),
    ('не менее 1,5·10⁵ м/с', '150000', 'м/с', 'ge'),
    ('≈ −1.013⋅10^5 Па', '-101300', 'Па', 'approx'),
    ('+10⁺¹² Гц', '1e12', 'Гц', 'exact'),
    ('10⁻⁹ мг', '1e-9', 'мг', 'exact'),
    ('−10^−3 г', '-0.001', 'г', 'exact'),
    ('минус 2,5*10^-2 °C', '-0.025', '°C', 'exact'),
    ('≤ 1.234567890123456789e-9 МВт', '1.234567890123456789e-9', 'МВт', 'le'),
    ('1,2E+03 м²', '1200', 'м²', 'exact'),
    ('7.5e4 кг', '75000', 'кг', 'exact'),
    ('1,2\u202fx\u00a010^−3\u00a0кг/м³', '0.0012', 'кг/м³', 'exact'),
    ('0 × 10⁰ м', '0', 'м', 'exact'),
    ('3e-3 млн рублей', '3000', 'RUB', 'exact'),
    ('2X10²%', '200', '%', 'exact'),
])
def test_literal_and_exact_decimal(raw, value, unit, kind):
    text = '📌 Показатель — ' + raw + ' по протоколу.'
    with localcontext() as ctx:
        ctx.prec = 3
        q, = parse(text)
    assert q.text == text[q.start:q.stop] == raw
    assert (q.kind, q.value, q.upper, q.unit) == (kind, Decimal(value), None, unit)


@pytest.mark.parametrize('bad', [
    '2 × 103 мм', '2 х 103 км', '2 x 102 мм', '2·103 мм', '2*103 мм', '2 × 10-3 кг',
    '2 × 10 3 кг', '2 × 10° км', '2 × 10? км', '2 × 10³ град', '10 ^ - 3 кг',
    '1.2e -3 кг', '10^1000 м', '10⁻⁻³ м', '3 × 2 × 10³ м', '10^2^3 м',
    '3 × 10³ м/минуту', '5e-2 кг * м', 'X10^3 км', 'AB-12e3 кг', '1/3e4 кг',
    '10⁻³\nкг', '1,2 ×\n10³ кг', '1,2e999999999999999 кг', '10^−3.5 м',
    '10^3e2 м', '10^3⁴ кг', '1,2 × 10⁻³', '5 ⋅ 10^', '10³ км²/ч', '2–4 × 10³ м',
    '2 × 10^- 3 м', '10^+ 3 кг', '1/ 3e4 кг', '1,2 ± 0,1 × 10³ м', '3,0 × 10³3 м',
    '1,0 × 103–2,0 × 103 м', '3e- 2 кг', '2,5 × 103 м',
    '5 × 10² 10³ км', '10⁻⁴  7 Гц', '10⁺⁵\u202f3e4 м',
])
def test_no_tail_as_independent_measure(bad):
    assert not parse(bad)


@pytest.mark.parametrize('raw', ['от 1e-6 до 2·10⁻³ м', '10⁻⁶–2e-3 м', '10^-6-2×10^-3 м'])
def test_range_uses_each_exponent(raw):
    q, = parse(raw)
    assert (q.kind, q.value, q.upper, q.text) == ('range', Decimal('1e-6'), Decimal('2e-3'), raw)


def test_cells_and_following_literal_are_independent():
    table = TableBlock('table', (('Путь', '2,4 х 10³ км'), ('4×10⁻²', 'кг')), 9)
    q, = extract_quantities(SourceDocument((table,)))
    assert (q.row, q.column, q.page, q.text, q.value) == (1, 2, 9, '2,4 х 10³ км', 2400)
    assert [q.value for q in parse('2 × 103 мм, затем 103 мм и 10³ мм.')] == [103, 1000]


def test_relation_keeps_value_and_unit_separate():
    assert _amount('4 × 10⁻² кг') == ('4 × 10⁻²', 'кг')
    assert _change('с 10⁻² до 2e-2 кг', True) == {
        'before': '10⁻²', 'after': '2e-2', 'unit': 'кг',
    }
    assert not _change('с 10⁻² до 2e-2 кг', False)


def test_dated_fact_preserves_quote():
    text = 'В 2025 году масса составила 4 × 10⁻² кг.'
    source = SourceDocument((TextBlock('q', text, 7),))
    fact, = build_source_payload(source)['source_facts']
    assert fact['quote'] == text
    assert fact['qualifiers']['value'] == '4 × 10⁻²'
    assert fact['qualifiers']['unit'] == 'кг'


@pytest.mark.parametrize(('other', 'conflict'), [('0,04', False), ('4e-2', False), ('4', True)])
def test_graph_compares_scale_not_spelling(other, conflict):
    text = ' '.join(f'В 2025 году масса составила {v} кг.' for v in ('4 × 10⁻²', other))
    graph, _ = prepare_evidence(SourceDocument((TextBlock('q', text, 7),)), limit=None)
    assert [bool(e.conflict) for e in graph.edges] == [conflict, conflict]


def test_detached_sign_and_prose_survive():
    assert parse('На 1 м² 5 кг')[1].value == 5
    assert [q.value for q in parse('* 3 кг\n  · 2e3 м')] == [3, 2000]
    assert [q.value for q in parse('На 3 кг, с − 3 кг, 1 кг, 2 кг. В 2024 году — 3 кг.')] == [
        3, -3, 1, 2, 3,
    ]
