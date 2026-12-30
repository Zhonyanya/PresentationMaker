"""Coverage, evidence boundaries and indivisible selection of coordinated claims."""

import pytest

from app.presentations.source_blocks import SourceDocument, TextBlock
from presentation_ml.source_document import build_source_payload, prepare_evidence, text_blocks
from presentation_ml.verification import verify_document

TWO = 'В 2024 году завод выпустил 90 насосов, а в 2025 году цех отгрузил 7 комплектов.'
SHARED = 'В 2025 году завод планировал выпустить 150 станков, но не выпустил 120 станков.'
PROGRAM = (
    'ООО «Маяк» участвует в программе «Старт», '
    'а программа «Старт» направлена на развитие спорта.'
)
LEVEL = 'Валовая прибыль увеличилась на 12%, до 8,2 млрд рублей.'
REPEAT = 'Завод выпустил 10 станков, а завод выпустил 10 станков.'
THREE = 'Завод выпустил 15 насосов; цех отгрузил 3 комплекта; фабрика выпустила 4 машины.'


def facts(text, limit=12):
    return build_source_payload(text_blocks(text), limit=limit)['source_facts']


def test_two_predicates():
    s = TWO
    items = facts(s)
    assert len(items) == 2
    values = {(x['subject'], x['qualifiers']['value']) for x in items}
    assert values == {('завод', '90'), ('цех', '7')}
    assert {x['qualifiers']['period'] for x in items} == {'2024 году', '2025 году'}
    assert all(s[x['source']['start']:x['source']['stop']] == x['quote'] for x in items)
    assert [i['quote'] for i in items] == s.split(', а ')


def test_offset_after_page_number_and_wrapped_text():
    s = '12\nВведение.  ' + TWO.replace('90 насосов', '90\nнасосов')
    doc = SourceDocument((TextBlock('page', s, page=12),))
    items = build_source_payload(doc)['source_facts']
    assert len(items) == 2
    for item in items:
        addr = item['source']
        assert addr['page'] == 12 and addr['block_id'] == 'page'
        assert s[addr['start']:addr['stop']] == item['quote']
    assert '90\nнасосов' in items[0]['quote']


def test_shared_subject_needs_original_evidence():
    plan, actual = facts(SHARED)
    assert plan['status'] == 'planned'
    assert plan['qualifiers'] == {'period': '2025 году', 'value': '150'}
    assert actual['status'] == 'reported'
    assert actual['qualifiers'] == {'period': '2025 году', 'value': '120', 'negated': 'true'}
    assert actual['subject'] == plan['subject'] == 'завод'
    assert actual['quote'] == SHARED
    assert actual['source']['start'] == 0 and actual['source']['stop'] == len(SHARED)


def test_undated_shared_subject_and_distinct_actions():
    made, sent = facts('Завод выпустил 50 насосов и отгрузил 20 насосов.')
    assert made['subject'] == sent['subject'] == 'Завод'
    assert made['qualifiers'] == dict(value='50')
    assert sent['qualifiers'] == dict(value='20', unit='насосов')


def test_program_and_goal_share_a_node():
    graph, evidence = prepare_evidence(text_blocks(PROGRAM), limit=2)
    assert len(evidence) == 2
    participation, goal = graph.edges
    assert participation.relation == 'participates_in' and goal.relation == 'aims_at'
    assert participation.target == goal.subject
    assert graph.nodes[goal.target].name == 'развитие спорта'
    assert [e.quote for e in graph.edges] == PROGRAM.split(', а ')


def test_delta_and_level_have_different_units():
    delta, level = facts(LEVEL)
    assert delta['qualifiers'] == dict(delta='12', direction='increase', unit='%')
    assert level['qualifiers'] == dict(value='8,2', unit='млрд рублей', direction='increase')


@pytest.mark.parametrize(('text', 'count'), [
    (TWO, 2), (SHARED, 2), (PROGRAM, 2), (LEVEL, 2), (THREE, 3),
])
def test_keep_related_claims_together(text, count):
    assert not facts(text, limit=count - 1)
    assert len(facts(text, limit=count)) == count


def test_repeated_claim_keeps_both_addresses_but_only_one_packet_entry():
    graph, evidence = prepare_evidence(text_blocks(REPEAT), limit=1)
    assert len(graph.edges) == 2 and len(evidence) == 1
    assert graph.edges[0].span != graph.edges[1].span
    assert graph.edges[0].assertion_key == graph.edges[1].assertion_key


def test_repeated_fact_does_not_break_group_when_budget_is_tight():
    text = 'В 2024 году завод выпустил 90 насосов. ' + TWO
    assert not facts(text, limit=1)
    assert len(facts(text, limit=2)) == 2


def test_conflicting_clauses_are_annotated_before_selection():
    text = 'В 2024 году завод выпустил 90 насосов, а в 2024 году завод выпустил 7 насосов.'
    a, b = facts(text)
    assert a['conflict_id'] == b['conflict_id']
    assert not facts(text, limit=1)
    check, = verify_document(text_blocks(text), {
        'slides': [{'id': 's', 'body': 'В 2024 году завод выпустил 90 насосов.'}],
    })
    assert check.verdict == 'INSUFFICIENT_EVIDENCE'


@pytest.mark.parametrize('text', [
    'Примеры\n\n' + TWO,
    '«' + TWO + '»',
    TWO[:-1] + '?',
    'Если завод выпустит 70 насосов, цех отгрузит 3 комплекта.',
    'Завод или цех выпустил 15 насосов и отгрузил 3 комплекта.',
    'Завод планировал выпустить 90 станков, но цех выпустил 7.',
])
def test_no_unsafe_partial_claim(text):
    assert not facts(text)


def test_specialized_plan_result_has_priority():
    text = 'В 2025 году завод планировал выпустить 150 станков, но выпустил только 120.'
    graph, packet = prepare_evidence(text_blocks(text), limit=2)
    assert len(graph.edges) == len(packet) == 2
    assert all(e.quote == text for e in graph.edges)


def test_periodless_and_dated_production_do_not_collapse():
    text = 'Завод выпустил 10 станков. В 2025 году завод выпустил 10 станков.'
    assert len(facts(text)) == 2


def test_incomplete_claim_cannot_be_confirmed_by_matching_first_half():
    source = text_blocks('Завод выпустил 90 насосов.')
    claim = 'Завод выпустил 90 насосов, а склад принял 7 комплектов.'
    result = verify_document(source, {'slides': [{'id': 's', 'body': claim}]})
    assert result and all(c.verdict != 'SUPPORTED' for c in result)
    item, = facts(claim)
    assert item['quote'] == 'Завод выпустил 90 насосов'


def test_shared_plan_with_counted_object_of_infinitive():
    text = 'В 2024 году завод планировал выпустить 50 насосов, но не выпустил 50 насосов.'
    plan, actual = facts(text)
    assert (plan['target'], plan['status']) == ('насосов', 'planned')
    assert actual['qualifiers'] == dict(period='2024 году', value='50', negated='true')
    assert actual['quote'] == text


def test_independent_producers_keep_negation_and_time_separate():
    s = 'В 2024 году завод выпустил 90 насосов, а в 2025 году цех не выпустил 7 комплектов.'
    first, second = facts(s)
    assert first['subject'] == 'завод'
    assert first['qualifiers'] == dict(value='90', period='2024 году')
    assert second['subject'] == 'цех'
    assert second['qualifiers'] == dict(value='7', period='2025 году', negated='true')


def test_another_producer_does_not_inherit_period():
    s = 'В 2024 году завод выпустил 10 машин, а цех отгрузил 7 комплектов.'
    a, b = facts(s)
    assert a['qualifiers']['period'] == '2024 году'
    assert 'period' not in b['qualifiers']


def test_examples_are_excluded_even_for_existing_rules():
    assert not facts('Примеры\n\n' + PROGRAM)
    assert not facts('Примеры\n\nВ 2025 году доля составила 5%.')


def test_competing_actors_do_not_share_a_result():
    text = 'Завод и цех планировали выпустить 12 станков, но не выпустили 5 станков.'
    assert not facts(text)


def test_each_named_producer_uses_its_own_clause():
    text = ('В 2024 году ООО «Вектор» выпустило 25 двигателей, '
            'а в 2025 году ООО «Маяк» выпустило 3 станка.')
    a, b = facts(text)
    assert (a['subject'], a['target']) == ('ООО «Вектор»', 'двигателей')
    assert (b['subject'], b['target']) == ('ООО «Маяк»', 'станка')
    assert [a['quote'], b['quote']] == text.split(', а ')


def test_denial_is_local_to_participation():
    s = 'Университет не участвует в программе «Старт», а программа направлена на развитие спорта.'
    graph, _ = prepare_evidence(text_blocks(s), limit=2)
    assert [(e.relation, e.status) for e in graph.edges] == [
        ('participates_in', 'denied'), ('aims_at', 'reported'),
    ]


def test_partial_slide_claim_still_reports_a_contradiction():
    source = text_blocks('Завод выпустил 90 насосов.')
    claim = 'Завод выпустил 80 насосов, а склад принял 7 комплектов.'
    result = verify_document(source, {'slides': [{'id': 's', 'body': claim}]})
    assert any(c.verdict == 'CONTRADICTED' for c in result)


@pytest.mark.parametrize('lead', [
    'Допустим,', 'Например,', 'Вероятно,', 'По предварительной оценке', 'Предположим,',
])
def test_introductory_scope_cannot_be_bypassed_by_second_clause(lead):
    source = f'{lead} завод выпустил 50 насосов, а цех выпустил 20 насосов.'
    assert not facts(source)


@pytest.mark.parametrize('verb', ['отгрузила', 'отгрузили'])
def test_incompatible_verb_cannot_borrow_subject(verb):
    text = f'Завод выпустил 50 насосов и {verb} 20 насосов.'
    assert all(f['target'] != 'отгрузка' for f in facts(text))
    result = verify_document(text_blocks(text), {
        'slides': [{'id': 's', 'body': 'Завод отгрузил 20 насосов.'}],
    })
    assert result and all(c.verdict != 'SUPPORTED' for c in result)


def test_opposing_changes_for_same_period_are_disputed():
    left = 'В 2024 году выручка выросла на 10%'
    text = left + ', а в 2024 году выручка снизилась на 10%.'
    a, b = facts(text)
    assert a['conflict_id'] == b['conflict_id']
    result = verify_document(text_blocks(text), {'slides': [{'id': 's', 'body': left + '.'}]})
    assert result and all(c.verdict != 'SUPPORTED' for c in result)


@pytest.mark.parametrize('right', [
    'В 2025 году выручка снизилась на 10%.',
    'В 2024 году прибыль снизилась на 10%.',
    'В 2024 году выручка снизилась на 10 млн рублей.',
    'В 2024 году выручка выросла на 10,0%.',
])
def test_different_scopes_or_equivalent_values_are_not_disputed(right):
    source = text_blocks('В 2024 году выручка выросла на 10%. ' + right)
    graph, _ = prepare_evidence(source, limit=2)
    assert len(graph.edges) == 2 and not graph.conflicts


def test_distinct_comparison_months_do_not_conflict():
    s = ('Цены в июне 2025 года выросли на 2% к маю. '
         'Цены в июне 2025 года снизились на 2% к марту.')
    graph, _ = prepare_evidence(text_blocks(s), limit=2)
    assert len(graph.edges) == 2 and not graph.conflicts
