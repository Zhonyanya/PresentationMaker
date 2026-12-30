import hashlib
from pathlib import Path

import pytest

from app.presentations.source_blocks import SourceDocument, TextBlock
from presentation_ml.source_document import text_blocks
from presentation_ml.verification import verify_document

FACT = 'В 2023 году прибыль составила 4 млн рублей.'


def check(source, claim):
    return verify_document(text_blocks(source), {'slides': [{'id': 's', 'body': claim}]})


@pytest.mark.parametrize('source,old,new', [
    (FACT, '2023', '2022'),
    ('В 2023 году завод отгрузил 62 комплекта запасных частей для компании АБВ.',
     'АБВ', 'ДЕЖ'),
    ('В 2024 году выручка выросла на 5%.', 'выросла', 'снизилась'),
    ('В 2025 году завод планировал выпустить 150 станков.',
     'планировал выпустить', 'выпустил'),
])
def test_acceptance_rejects_changed_qualifier(source, old, new):
    correct, = check(source, source)
    assert correct.verdict == 'SUPPORTED' and correct.evidence
    edited, = check(source, source.replace(old, new))
    assert edited.verdict in {'INSUFFICIENT_EVIDENCE', 'CONTRADICTED'}


@pytest.mark.parametrize('source', [
    FACT + '\n\n' + FACT.replace('4 млн', '5 млн'),
    'Результаты за 2023 год.',
])
def test_acceptance_requires_uncontested_evidence(source):
    result, = check(source, FACT)
    assert result.verdict == 'INSUFFICIENT_EVIDENCE'


@pytest.mark.parametrize('separator', ['2023', '2. Производство', 'Раздел 2'])
def test_undated_claim_cannot_cross_slide_section(separator):
    head = 'Итоги за 2024 год'
    body = 'Завод выпустил 10 станков.'
    source = text_blocks(head + '\n\n' + body)
    slide = {'id': 's', 'title': head, 'body': separator + '\n' + body}
    assert verify_document(source, {'slides': [slide]})[-1].verdict != 'SUPPORTED'


def test_opposite_undated_deltas_are_ambiguous():
    up = 'Выручка выросла на 5%.'
    down = 'Выручка снизилась на 5%.'
    for claim in (up, down):
        result, = check(up + '\n\n' + down, claim)
        assert (result.verdict, result.reason) == ('INSUFFICIENT_EVIDENCE', 'source_conflict')
        assert len(result.evidence) == 2
    result, = check(up + '\n\nВ 2024 году выручка снизилась на 5%.', up)
    assert result.verdict == 'SUPPORTED'


def test_frozen_pairs():
    path = Path(__file__).parent / 'fixtures' / 'holdout' / 'verification-v1.json'
    assert hashlib.sha256(path.read_text(encoding='utf8').encode()).hexdigest() == (
        'bf4c6474ee2c79c9dff4b194a70d74ed1bdba7a56aa4cd2898338c2d5461fbdf'
    )


@pytest.mark.parametrize('claim,expected', [
    (FACT, 'SUPPORTED'),
    (FACT.replace('4 млн', '14 млн'), 'CONTRADICTED'),
    (FACT.replace('2023', '2022'), 'INSUFFICIENT_EVIDENCE'),
    (FACT.replace('прибыль', 'выручка'), 'INSUFFICIENT_EVIDENCE'),
    ('Фантастический успех!', 'UNVERIFIED'),
])
def test_verdict_and_source_offsets(claim, expected):
    result, = check('Вводная. ' + FACT, claim)
    assert result.verdict == expected
    assert (result.slide_id, result.field) == ('s', 'body')
    assert (result.start, result.stop) == (0, len(claim))
    if expected in ('SUPPORTED', 'CONTRADICTED'):
        address, = result.evidence
        assert address.block_id == 'text-1'
        assert ('Вводная. ' + FACT)[address.start:address.stop] == FACT
    assert 'прибыль' not in repr(result)


def test_all_versions_and_no_resolving_by_literal_quote():
    result, = check(FACT + '\n\n' + FACT.replace('4 млн', '5 млн'), FACT)
    assert result.verdict == 'INSUFFICIENT_EVIDENCE'
    assert result.reason == 'source_conflict'
    assert {a.block_id for a in result.evidence} == {'text-1', 'text-2'}


def test_unknown_exact_sentence_has_location_but_is_not_proof():
    text = 'Луна состоит из сыра.'
    result, = check(text, text)
    assert result.verdict == 'UNVERIFIED' and result.evidence[0].start == 0


def test_full_graph_outside_packet_and_nested_fields():
    first = ' '.join(f'ООО «Мир» участвует в программе «Проект {i}».' for i in range(18))
    last = 'ООО «Мир» участвует в программе «Проект 17».'
    source = SourceDocument((TextBlock('b', first, page=2),))
    items = verify_document(source, {'slides': [
        {'id': 'a', 'title': last, 'left': [last], 'right': [last], 'notes': last},
        {'id': 'b', 'subtitle': last, 'bullets': [last]},
    ]})
    assert {r.field for r in items} == {'title', 'left[0]', 'right[0]', 'notes',
                                        'subtitle', 'bullets[0]'}
    assert all(r.verdict == 'SUPPORTED' and r.evidence[0].page == 2 for r in items)


def test_plan_and_result_are_separate_and_contradiction_is_local():
    source = 'В 2025 году завод планировал выпустить 150 станков, но выпустил только 120.'
    results = check(source, source.replace('120', '100'))
    assert [r.verdict for r in results] == ['SUPPORTED', 'CONTRADICTED']
    assert len({r.part for r in results}) == 2


def test_negation_does_not_prove_an_alternative():
    negation = FACT.replace('составила', 'не составила')
    result, = check(negation, FACT.replace('4 млн', '9 млн'))
    assert result.verdict == 'INSUFFICIENT_EVIDENCE'


def test_unknown_visual_not_silently_counted_as_supported():
    deck = {'slides': [{'id': 'a', 'composition': {'kind': 'metric', 'values': [
        {'label': 'Прибыль', 'value': '999'},
    ]}}]}
    item, = verify_document(text_blocks(FACT), deck)
    assert item.verdict == 'UNVERIFIED' and item.field == 'composition'


def test_chart_values_checked_independently_of_verified_body():
    from app.presentations.source_blocks import TableBlock

    source = SourceDocument((TableBlock('t', (
        ('Группа', 'Охват', None), (None, '2022', '2023'), ('Клуб', '10%', '12%'),
    ), page=2),))
    slide = {'id': 'a', 'title': 'Охват', 'body': 'Клуб\n2022 — 10%\n2023 — 12%',
             'composition': {'kind': 'comparison', 'unit': '%', 'categories': ['Клуб'],
                             'series': [{'label': '2022', 'values': [10.]},
                                        {'label': '2023', 'values': [14.]}]}}
    _, body, chart = verify_document(source, {'slides': [slide]})
    assert body.verdict == 'SUPPORTED' and chart.verdict == 'CONTRADICTED'
    assert chart.evidence[0].row == 3 and chart.evidence[0].page == 2


def test_no_time_left_abstains(monkeypatch):
    from presentation_ml import verification

    def forbidden(*args, **kwargs):
        pytest.fail('Do not rebuild the graph after the deadline')

    monkeypatch.setattr(verification, 'prepare_evidence', forbidden)
    item, = verify_document(text_blocks(FACT), {'slides': [{'id': '1', 'body': FACT}]}, until=0)
    assert item.reason == 'budget' and item.verdict == 'UNVERIFIED'


def test_equivalent_scale_in_change_and_irrelevant_year_in_schedule():
    change = 'В 2024 году выручка выросла с 10 до 18 млн рублей.'
    result, = check(change, change.replace('10 до 18 млн', '10000 до 18000 тыс.'))
    assert result.verdict == 'SUPPORTED'
    event = 'Открытие «Весна» запланировано на 4 мая 2024 года.'
    result, = check(event, event.replace('2024', '2025'))
    assert result.verdict == 'INSUFFICIENT_EVIDENCE'


def test_no_support_for_claim_in_different_heading_year():
    source = 'Результаты за 2022 год\nПрибыль составила 6 млн рублей.'
    deck = {'slides': [{'id': 'a', 'title': 'Результаты за 2022 год',
                        'body': 'Прибыль составила 6 млн рублей.'}]}
    _, correct = verify_document(text_blocks(source), deck)
    assert correct.verdict == 'SUPPORTED'
    deck['slides'][0]['title'] = 'Результаты за 2023 год'
    _, changed = verify_document(text_blocks(source), deck)
    assert changed.verdict == 'INSUFFICIENT_EVIDENCE'


def test_date_format_and_unparsed_owner_are_separate():
    event = 'Форум «Мир» запланирован на 3 мая 2024 года, ответственный — Иван.'
    edited = event.replace('3 мая', '03 мая').replace('Иван', 'Алексей')
    date, owner = check(event, edited)
    assert date.verdict == 'SUPPORTED'
    assert owner.verdict == 'UNVERIFIED'
    assert 'Алексей' in edited[owner.start:owner.stop]


def test_body_heading_context_and_forecast_do_not_disappear():
    body = 'Результаты за 2022 год\nПрибыль составила 6 млн рублей.'
    _, correct = check(body, body)
    assert correct.verdict == 'SUPPORTED'
    for fields in ({'title': 'Прогноз', 'body': FACT}, {'body': 'Прогноз\n' + FACT}):
        deck = {'slides': [{'id': 'forecast', **fields}]}
        assert verify_document(text_blocks(FACT), deck)[-1].verdict == 'UNVERIFIED'
