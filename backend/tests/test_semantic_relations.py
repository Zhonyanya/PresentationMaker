import pytest

from app.presentations.source_blocks import SourceDocument, TextBlock
from presentation_ml.source_document import build_source_payload, prepare_evidence
from presentation_ml.source_reply import table_claim_from_fact


def facts(text):
    source = SourceDocument((TextBlock('excerpt', text, page=8),))
    return build_source_payload(source)['source_facts']


def test_plan_and_result_have_separate_edges_and_share_exact_evidence():
    quote = 'В 2025 году завод  планировал выпустить 150 станков, но выпустил только 120.'
    prefix = 'Введение.\n\n'
    text = prefix + quote
    plan, actual = facts(text)
    for fact, status, value in [(plan, 'planned', '150'), (actual, 'reported', '120')]:
        assert (fact['subject'], fact['relation'], fact['target']) == (
            'завод', 'produces', 'станков',
        )
        assert fact['status'] == status
        assert fact['qualifiers'] == {'period': '2025 году', 'value': value}
        assert fact['source'] == {'block_id': 'excerpt', 'page': 8,
                                  'start': len(prefix), 'stop': len(text)}
        assert fact['quote'] == quote


def test_forecast_does_not_override_observation_or_negation():
    text = ('По прогнозу, в 2026 году доля импорта составит 15%. '
            'В 2026 году доля импорта не достигла 15%. '
            'В 2026 году доля импорта достигла 15%.')
    prediction, negative, positive = facts(text)
    assert [f['status'] for f in (prediction, negative, positive)] == [
        'forecast', 'reported', 'reported',
    ]
    assert negative['qualifiers']['negated'] == 'true'
    assert 'negated' not in positive['qualifiers']
    assert all(f['target'].lower() == 'доля импорта' for f in (prediction, negative, positive))


def test_comparison_is_evidence_but_cannot_be_a_table():
    text = 'В 2022 году выручка составила 1 млн рублей, а в 2023 году — 2 млн рублей.'
    comparison, = facts(text)
    assert comparison['relation'] == 'metric_comparison'
    assert comparison['qualifiers'] == {
        'first_period': '2022', 'second_period': '2023', 'unit': 'млн рублей',
        'first_value': '1', 'second_value': '2',
    }
    with pytest.raises(ValueError):
        table_claim_from_fact(comparison)


def test_period_and_direction_are_preserved_on_relative_changes():
    fact, = facts('В 2023 году выручка выросла на 20%.')
    assert fact['relation'] == 'metric_change'
    assert fact['qualifiers'] == {'delta': '20', 'direction': 'increase',
                                  'unit': '%', 'period': '2023 году'}


def test_only_literal_observations_are_selected_once():
    sentence = 'В 2025 году чистая прибыль составила 45 млн рублей.'
    source = SourceDocument((TextBlock('a', sentence), TextBlock('b', sentence)))
    graph, evidence = prepare_evidence(source, limit=1)
    assert len(graph.edges) == 2 and len(evidence) == 1
    assert evidence[0].block_id == 'a'
    assert dict(evidence[0].edge.qualifiers)['unit'] == 'млн рублей'


def test_production_and_participation_use_the_same_named_organization():
    source = SourceDocument((TextBlock('a', (
        'ООО «Вектор» участвует в программе «Старт». '
        'В 2025 году ООО «Вектор» выпустило 25 двигателей.'
    )),))
    graph, _ = prepare_evidence(source, limit=None)
    participation, production = graph.edges
    assert production.relation == 'produces'
    assert participation.subject == production.subject
    assert graph.nodes[production.subject].name == 'ООО «Вектор»'


@pytest.mark.parametrize('separator', ['\u00a0', '\u202f', ' '])
def test_grouped_number_does_not_leak_into_unit(separator):
    fact, = facts(f'В 2024 году выручка составила 1{separator}234 млн рублей.')
    assert fact['qualifiers']['value'] == '1 234'
    assert fact['qualifiers']['unit'] == 'млн рублей'
    assert fact['quote'].endswith(f'1{separator}234 млн рублей.')


@pytest.mark.parametrize('text', [
    'В 2023 году завод выпустил 200 тыс.',
    'В 2023 году завод выпустил 200 млн.',
    'В 2023 году университет выпустил 200 инженеров.',
    'В 2023 году завод выпустил 20 метров.',
    'В 2023 году Иван выпустил 10 книг.',
    'Завод планировал выпустить 300 станков, но выпустил только 200 в 2024 году.',
    'В 2023 году выручка выросла с 90 млн рублей до 80 млн рублей.',
    'В 2023 году выручка выросла с 1 млн рублей до 2 тыс. рублей.',
    'В 2023 году выручка выросла на -5%.',
    'В 2023 году выручка могла составить 2 млн рублей.',
    'В 2023 году прибыль составила 5 млн рублей?',
    'В 2023 году объём составил не менее 4 л или 6 л.',
    'В 2023 году цех выпустил 10 или 14 двигателей.',
    'В 2023 году завод планировал выпустить 5 станков, но цех выпустил 7.',
    'В 2023 году завод выпустил 4 тыс. станков или прессов.',
    'В 2023 году цех выпустил 10 кг.',
    'В 2023 году завод выпустит 12 автобусов.',
    'В 2023 году объём составил 21 л, а в 2024 году — 2 кг.',
    'В 2023 году доля составила 20%, а в 2023 году — 28%.',
])
def test_abstain_when_context_cannot_be_preserved(text):
    assert not facts(text)
