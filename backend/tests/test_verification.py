import hashlib
from pathlib import Path

import pytest

from app.presentations.source_blocks import SourceDocument, TextBlock
from presentation_ml.source_document import text_blocks
from presentation_ml.verification import verify_document

FACT = 'В 2023 году прибыль составила 4 млн рублей.'


def check(source, claim):
    return verify_document(text_blocks(source), {'slides': [{'id': 's', 'body': claim}]})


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


def test_no_time_left_abstains():
    item, = verify_document(text_blocks(FACT), {'slides': [{'id': '1', 'body': FACT}]}, until=0)
    assert item.reason == 'budget' and item.verdict == 'UNVERIFIED'
