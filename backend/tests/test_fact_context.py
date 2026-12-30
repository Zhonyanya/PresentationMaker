"""Year headings must be local, verifiable evidence, never a document-wide default."""

import pytest

from app.presentations.source_blocks import IllustrationBlock, SourceDocument, TableBlock, TextBlock
from presentation_ml.source_document import build_source_payload, prepare_evidence, text_blocks
from presentation_ml.verification import verify_document

HEAD = 'Итоги за 2024 год'
FACT = 'Выручка составила 8 млн рублей.'
DATED = 'В 2024 году выручка составила 8 млн рублей.'
# The same positive and negative controls are used before and after the integration.
CASES = (
    (HEAD, FACT, DATED),
    ('Результаты за 2024 год:', 'Прибыль составила 5 млн рублей.',
     'В 2024 году прибыль составила 5 млн рублей.'),
    ('Показатели за 2024 год', 'Выручка выросла на 5%.', 'В 2024 году выручка выросла на 5%.'),
    ('Отчёт за 2024 год', 'Завод выпустил 10 станков.', 'В 2024 году завод выпустил 10 станков.'),
    (HEAD, 'Цех отгрузил 7 комплектов.', 'В 2024 году цех отгрузил 7 комплектов.'),
    (HEAD, 'ООО «Маяк» выпустило 25 двигателей.',
     'В 2024 году ООО «Маяк» выпустило 25 двигателей.'),
)
BARRIERS = (
    TextBlock('new', 'Обсуждение'),
    TextBlock('empty', ''),
    TextBlock('quote', '«Выручка составила 5 млн рублей.»'),
    TextBlock('years', 'Итоги за 2022 и 2023 годы'),
    TextBlock('note', 'Пояснение к показателям.'),
    TableBlock('table', (('Год', 'Значение'), ('2021', '8'))),
    TableBlock('ocr', (('Итого',),), comparable=False),
    IllustrationBlock('figure', 'diagram'),
)


def check(source, claim=DATED, **kwargs):
    return verify_document(source, {'slides': [{'id': 's', 'body': claim}]}, **kwargs)[-1]


def test_explicit_heading():
    source = text_blocks('Итоги за 2024 год\n\nВыручка составила 8 млн рублей.')
    item, = build_source_payload(source)['source_facts']
    assert item['qualifiers']['period'] == '2024 год'
    assert item['period_source']['block_id'] == 'text-1'
    assert item['source']['block_id'] == 'text-2'


@pytest.mark.parametrize(('head', 'body', 'claim'), CASES)
def test_two_addresses_and_changed_year(head, body, claim):
    source = text_blocks(head + '\n\n' + body)
    fact, = build_source_payload(source)['source_facts']
    assert fact['quote'] == body
    assert fact['period_source']['quote'] == head
    assert fact['qualifiers']['period'] == '2024 год'
    verified = check(source, claim)
    assert verified.verdict == 'SUPPORTED'
    main, period = verified.evidence
    assert (main.block_id, main.start, main.stop) == ('text-2', 0, len(body))
    assert period.role == 'period_source'
    assert (period.block_id, period.start, period.stop) == ('text-1', 0, len(head))
    assert period.quote == head
    assert check(source, claim.replace('2024', '2023')).verdict != 'SUPPORTED'


@pytest.mark.parametrize('middle', BARRIERS)
def test_any_intervening_block_expires_the_heading(middle):
    doc = SourceDocument((TextBlock('h', HEAD), middle, TextBlock('f', FACT)))
    assert not any('period_source' in f for f in build_source_payload(doc)['source_facts'])
    assert check(doc).verdict != 'SUPPORTED'


@pytest.mark.parametrize(('first', 'second'), [(1, 2), (1, None), (None, 1)])
def test_page_change_resets(first, second):
    doc = SourceDocument((TextBlock('h', HEAD, first), TextBlock('f', FACT, second)))
    item, = build_source_payload(doc)['source_facts']
    assert 'period' not in item['qualifiers'] and 'period_source' not in item


def test_exact_heading_offsets_despite_spacing():
    heading = ' \tОтчёт  за\u00a02024 год:  \n'
    doc = SourceDocument((TextBlock('h', heading, 3), TextBlock('f', '  ' + FACT, 3)))
    item, = build_source_payload(doc)['source_facts']
    src = item['period_source']
    assert src == dict(block_id='h', page=3, start=2, stop=len(heading.rstrip()),
                       quote=heading.strip())
    assert heading[src['start']:src['stop']] == src['quote']
    assert item['source'] == dict(block_id='f', page=3, start=2, stop=2 + len(FACT))
    assert check(doc).verdict == 'SUPPORTED'


def test_new_header_replaces_the_old_and_is_consumed_once():
    src = text_blocks('\n\n'.join((HEAD, 'Результаты за 2023 год', FACT,
                                   'Прибыль составила 5 млн рублей.')))
    first, second = build_source_payload(src)['source_facts']
    assert first['period_source']['block_id'] == 'text-2'
    assert first['qualifiers']['period'] == '2023 год'
    assert 'period_source' not in second and 'period' not in second['qualifiers']


@pytest.mark.parametrize(('body', 'expected'), [
    ('В 2022 году выручка составила 8 млн рублей.', '2022 году'),
    ('Выручка за квартал составила 8 млн рублей.', 'квартал'),
    ('В июне 2024 года завод выпустил 12 станков.', 'июне 2024 года'),
])
def test_local_period_wins(body, expected):
    fact, = build_source_payload(text_blocks(HEAD + '\n\n' + body))['source_facts']
    assert fact['qualifiers']['period'] == expected
    assert 'period_source' not in fact


@pytest.mark.parametrize('heading', [
    'Итоги за 2023–2024 годы', 'Отчёт за 2024 год и прогноз', 'Пример за 2024 год',
    '«Итоги за 2024 год»', 'Итоги за 2024 год\nКомментарий', 'Итоги за 0000 год',
])
def test_ambiguous_or_quoted_heading(heading):
    src = text_blocks(heading + '\n\n' + FACT)
    assert not any('period_source' in f for f in build_source_payload(src)['source_facts'])


@pytest.mark.parametrize('lead', [
    '«Пример». ', '“Пример”. ', '"Пример". ', 'Новый раздел\n', 'В 2023 году был другой итог. ',
    'В прошлом году результаты улучшились. ', 'Результаты за 2023. ',
    'В июне прибыль выросла. ', 'За первый квартал прибыль выросла. ',
    'Итоги за I квартал. ', 'Данные прошлого года. ', 'Июль. ', 'Отчёт за май. ',
    'Отчётность на 31.12.2023. ', 'Показатели за 9 месяцев. ',
])
def test_boundary_inside_next_block(lead):
    src = text_blocks(HEAD + '\n\n' + lead + FACT)
    assert not any('period_source' in f for f in build_source_payload(src)['source_facts'])


def test_date_enters_conflicts_and_duplicates_before_ranking():
    source = text_blocks(HEAD + '\n\n' + FACT + '\n\n' + DATED)
    graph, packet = prepare_evidence(source, limit=1)
    assert len(graph.edges) == 2 and len(packet) == 1
    assert not graph.conflicts
    disputed = text_blocks(HEAD + '\n\n' + FACT + '\n\n' + DATED.replace('8', '9'))
    assert not build_source_payload(disputed, limit=1)['source_facts']
    assert check(disputed).verdict == 'INSUFFICIENT_EVIDENCE'


def test_each_action_has_heading_and_own_slice():
    text = 'Завод выпустил 90 насосов, а цех отгрузил 7 комплектов.'
    source = text_blocks(HEAD + '\n\n' + text)
    a, b = build_source_payload(source)['source_facts']
    assert a['period_source'] == b['period_source']
    assert a['quote'] != b['quote']
    assert not build_source_payload(source, limit=1)['source_facts']


def test_reference_and_heading_have_separate_evidence():
    text = 'ООО «Маяк» реализует проект «Парк». Компания выпустила 25 двигателей.'
    src = text_blocks(HEAD + '\n\n' + text)
    item, = [f for f in build_source_payload(src)['source_facts'] if f['relation'] == 'produces']
    assert item['subject'] == 'ООО «Маяк»'
    assert item['reference']['mention'] == 'Компания'
    assert item['period_source']['block_id'] == 'text-1'
    result = check(src, CASES[-1][2])
    assert result.verdict == 'SUPPORTED'
    assert len(result.evidence) == 3


def test_two_organizations_do_not_supply_a_subject():
    text = 'ООО «Маяк» и АО «Юг» обсудили сотрудничество. Компания выпустила 25 двигателей.'
    src = text_blocks(HEAD + '\n\n' + text)
    assert not any('reference' in f or 'period_source' in f
                   for f in build_source_payload(src)['source_facts'])
    assert check(src, CASES[-1][2]).verdict != 'SUPPORTED'


def test_context_is_not_reused_with_stale_evidence():
    original = text_blocks(HEAD + '\n\n' + FACT)
    graph, _ = prepare_evidence(original, limit=12)
    assert check(original, graph=graph).verdict == 'SUPPORTED'
    for text in (HEAD.replace('2024', '2023') + '\n\n' + FACT,
                 HEAD + '\n\n' + FACT.replace('8', '9')):
        assert check(text_blocks(text), graph=graph).verdict != 'SUPPORTED'


def test_slide_heading_covers_product_too():
    src = text_blocks(HEAD + '\n\n' + CASES[3][1])
    slide = {'id': 's', 'title': HEAD, 'body': CASES[3][1]}
    assert verify_document(src, {'slides': [slide]})[-1].verdict == 'SUPPORTED'
    slide['title'] = HEAD.replace('2024', '2023')
    assert verify_document(src, {'slides': [slide]})[-1].verdict != 'SUPPORTED'


def test_context_state_consumes_any_block_including_a_table():
    from presentation_ml.extraction.context import PeriodContext

    ctx = PeriodContext()
    assert ctx.observe(TextBlock('h', HEAD)) is None
    assert ctx.observe(BARRIERS[5]) is None
    assert ctx.observe(TextBlock('f', FACT)) is None


def test_explicit_forecast_is_not_converted_to_annual_result():
    source = text_blocks(HEAD + '\n\nКомпания планирует выпустить 10 станков.')
    item, = build_source_payload(source)['source_facts']
    assert item['status'] == 'planned'
    assert 'period_source' not in item and 'period' not in item['qualifiers']


def test_changed_grouping_invalidates_cached_period():
    header = TextBlock('h', HEAD, 2)
    body = TextBlock('f', FACT, 2)
    original = SourceDocument((header, body))
    graph, _ = prepare_evidence(original, limit=1)
    assert check(original, graph=graph).verdict == 'SUPPORTED'
    for changed in (
        (header, TableBlock('table', (('Год', 'Значение'),), page=2), body),
        (header, TextBlock('f', FACT, 3)),
        (body, header),
    ):
        assert check(SourceDocument(changed), graph=graph).verdict != 'SUPPORTED'


def test_correct_year_does_not_hide_changed_value():
    source = text_blocks(HEAD + '\n\n' + FACT)
    result = check(source, DATED.replace('8', '9'))
    assert result.verdict == 'CONTRADICTED'
    assert [a.block_id for a in result.evidence] == ['text-2', 'text-1']


def test_soft_wrap_inside_a_fact_preserves_both_original_slices():
    body = 'Выручка составила 8\nмлн рублей.'
    doc = text_blocks(HEAD + '\n\n' + body)
    item, = build_source_payload(doc)['source_facts']
    assert item['period_source']['quote'] == HEAD
    assert item['quote'] == body
    assert check(doc).verdict == 'SUPPORTED'


@pytest.mark.parametrize('extra', [
    ' Выручка составила 9 млн рублей.',
    '\n\nВ 2024 году выручка составила 9 млн рублей.',
])
def test_cached_graph_must_see_new_conflicts(extra):
    text = HEAD + '\n\n' + FACT
    graph, _ = prepare_evidence(text_blocks(text), limit=12)
    result = check(text_blocks(text + extra), graph=graph)
    assert (result.verdict, result.reason) == ('INSUFFICIENT_EVIDENCE', 'source_conflict')


@pytest.mark.parametrize('heading', [
    'Доходы за 2023 год', 'Итоги за I квартал', 'Новый раздел', 'Май', '«Цитата».',
])
def test_slide_title_cannot_cross_another_heading_or_quotation(heading):
    src = text_blocks(HEAD + '\n\n' + CASES[3][1])
    slide = {'id': 's', 'title': HEAD, 'body': heading + '\n' + CASES[3][1]}
    assert verify_document(src, {'slides': [slide]})[-1].verdict != 'SUPPORTED'


def test_named_producer_under_slide_heading():
    body = CASES[-1][1]
    source = text_blocks(HEAD + '\n\n' + body)
    slide = {'id': 's', 'title': HEAD, 'body': body}
    assert verify_document(source, {'slides': [slide]})[-1].verdict == 'SUPPORTED'
