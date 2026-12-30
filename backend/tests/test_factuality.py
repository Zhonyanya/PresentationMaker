"""Regression checks for the four false confirmations and evidence selection."""

from dataclasses import replace

import pytest

from presentation_ml.extraction.conflicts import annotate
from presentation_ml.knowledge_graph import RelationEdge
from presentation_ml.source_document import build_source_payload, prepare_evidence, text_blocks
from presentation_ml.verification import verify_document
from tools.audit_snapshot import graph_cases

FACT = 'В 2023 году прибыль составила 4 млн рублей.'
OTHER = FACT.replace('4 млн', '5 млн')
NEXT = 'В 2024 году прибыль составила 6 млн рублей.'
PAIR = OTHER[:-1] + ', а в 2024 году — 6 млн рублей.'
UP = FACT.replace('составила', 'выросла до')
DOWN = FACT.replace('составила', 'снизилась до')


def check(source, claim):
    deck = {'slides': [{'id': 'test', 'body': claim}]}
    result, = verify_document(text_blocks(source), deck)
    return result


def test_audit_controls_and_regressions():
    cases = graph_cases()
    for name in ('control_same', 'control_wrong_value', 'negation', 'future',
                 'opposite_trend', 'invented_trend'):
        expected = {
            'control_same': 'SUPPORTED', 'future': 'INSUFFICIENT_EVIDENCE',
            'invented_trend': 'INSUFFICIENT_EVIDENCE',
        }.get(name, 'CONTRADICTED')
        assert cases[name]['checks'][0][0] == expected, name
    for name in ('control_conflict', 'comparison_conflict', 'pending_sentence',
                 'control_duplicate', 'duplicate_decimal', 'duplicate_scale', 'duplicate_limit_12'):
        case = cases[name]
        assert case['conflicts'] == 1 and case['selected'] == 2, name
        assert case['checks'] == [['INSUFFICIENT_EVIDENCE', 'source_conflict', case['edges']]]
    assert cases['duplicate_limit_12']['edges'] == 13


@pytest.mark.parametrize(('source', 'claim', 'verdict'), [
    (UP, UP, 'SUPPORTED'), (UP, FACT, 'SUPPORTED'), (DOWN, UP, 'CONTRADICTED'),
    (FACT, DOWN, 'INSUFFICIENT_EVIDENCE'), (UP, DOWN, 'CONTRADICTED'),
    (UP + ' ' + DOWN, UP, 'INSUFFICIENT_EVIDENCE'),
    (PAIR, OTHER, 'SUPPORTED'), (PAIR, NEXT, 'SUPPORTED'), (PAIR, FACT, 'CONTRADICTED'),
    (PAIR, PAIR, 'SUPPORTED'), (OTHER + ' ' + NEXT, PAIR, 'SUPPORTED'),
    (OTHER, PAIR, 'INSUFFICIENT_EVIDENCE'),
    (FACT + ' ' + PAIR, PAIR, 'INSUFFICIENT_EVIDENCE'),
    (FACT + ' ' + PAIR, NEXT, 'SUPPORTED'),
    (FACT + ' ' + PAIR, OTHER, 'INSUFFICIENT_EVIDENCE'),
])
def test_direction_and_each_comparison_point(source, claim, verdict):
    assert check(source, claim).verdict == verdict


def test_disputed_second_period_keeps_original_addresses():
    alternate = NEXT.replace('6 млн', '7 млн')
    doc = PAIR + '\n\n' + alternate
    result = check(doc, NEXT)
    assert result.reason == 'source_conflict'
    assert [a.block_id for a in result.evidence] == ['text-1', 'text-2']
    assert [a.stop for a in result.evidence] == [len(PAIR), len(alternate)]
    assert check(doc, OTHER).verdict == 'SUPPORTED'


def test_two_disputed_periods_share_one_atomic_packet():
    doc = text_blocks(FACT + '\n\n' + PAIR + '\n\n' + NEXT.replace('6 млн', '7 млн'))
    graph, packet = prepare_evidence(doc, limit=2)
    assert len(graph.edges) == 3 and not packet
    full = build_source_payload(doc, limit=3)
    assert len(full['source_conflicts']) == 1
    assert len(full['source_conflicts'][0]['fact_ids']) == 3


@pytest.mark.parametrize('relation', ['metric_observation', 'metric_comparison'])
def test_relation_filter_cannot_keep_only_one_side_of_a_dispute(relation):
    source = text_blocks(FACT + '\n\n' + PAIR)
    graph, packet = prepare_evidence(source, limit=12, relations=frozenset({relation}))
    assert len(graph.conflicts) == 1
    assert not packet


def test_overlapping_comparisons_share_only_the_disputed_year():
    later = NEXT.replace('6 млн', '7 млн')[:-1] + ', а в 2025 году — 8 млн рублей.'
    doc = PAIR + '\n\n' + later
    assert check(doc, OTHER).verdict == 'SUPPORTED'
    assert check(doc, NEXT).reason == 'source_conflict'
    assert check(doc, NEXT.replace('2024', '2025').replace('6 млн', '8 млн')).verdict == 'SUPPORTED'
    assert check(doc, later).reason == 'source_conflict'


def test_results_heading_ends_forecast_section_in_slide_body():
    body = 'Прогноз\n' + FACT + '\nРезультаты\n' + OTHER
    results = verify_document(text_blocks(OTHER), {'slides': [{'id': 's', 'body': body}]})
    assert results[1].verdict == 'UNVERIFIED'
    assert results[-1].verdict == 'SUPPORTED'


def test_same_comparison_in_another_scale_is_one_packet_entry():
    equivalent = PAIR.replace('5 млн', '5000 тыс.').replace('6 млн', '6000 тыс.')
    graph, packet = prepare_evidence(text_blocks(PAIR + '\n\n' + equivalent), limit=12)
    assert len(graph.edges) == 2
    assert len(packet) == 1 and packet[0].edge.quote == PAIR
    assert not graph.conflicts


def test_distinct_owners_and_plans_do_not_cross_comparison_points():
    pair = RelationEdge(0, 'metric_comparison', 1, 'reported', None, PAIR, (
        ('first_period', '2023'), ('second_period', '2024'), ('unit', 'млн рублей'),
        ('first_value', '5'), ('second_value', '6'),
    ))
    other = replace(pair, relation='metric_observation',
                    qualifiers=(('period', '2023 году'), ('value', '4'), ('unit', 'млн рублей')))
    for edge in (replace(other, subject=2), replace(other, status='planned'),
                 replace(other, status='forecast'), replace(other, target=3)):
        assert not any(e.conflict for e in annotate((pair, edge)))
    assert all(e.conflict for e in annotate((pair, other)))


@pytest.mark.parametrize('word', ['Прогноз не сбылся.', 'Прогноз изменился!', 'План выполнен.'])
def test_sentence_does_not_start_a_section(word):
    assert check(f'{FACT}\n\n{word}\n\n{OTHER}', FACT).reason == 'source_conflict'


def test_forecast_header_ends_at_results_heading_only():
    doc = f'Прогноз на 2023 год\n\n{FACT}\n\nПрогноз не сбылся.\n\n{FACT}\n\nИтоги\n\n{OTHER}'
    graph, _ = prepare_evidence(text_blocks(doc), limit=None)
    assert [e.quote for e in graph.edges] == [OTHER]


def test_equivalent_forms_keep_both_alternatives_and_all_addresses():
    text = '\n\n'.join(FACT.replace('4 млн', s) for s in ('4 млн', '4000 тыс.', '5 млн'))
    graph, packet = prepare_evidence(text_blocks(text), limit=2)
    assert len(graph.edges) == 3
    assert {item.edge.quote for item in packet} == {FACT, OTHER}
    assert len(check(text, FACT).evidence) == 3
    assert not prepare_evidence(text_blocks(text), limit=1)[1]


def test_currency_percent_and_points_are_distinct():
    def key(unit):
        return RelationEdge(0, 'metric_observation', 0, 'reported', None, None,
                            (('value', '4'), ('unit', unit))).assertion_key

    assert len({key(unit) for unit in ('рублей', 'евро', 'USD', '%', 'п. п.')}) == 5
    assert key('рублей') == key('руб.')
