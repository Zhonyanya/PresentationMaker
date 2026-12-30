import json
from pathlib import Path

import pytest

from presentation_ml.source_document import build_source_payload, prepare_evidence, text_blocks


def packet(text, **kwargs):
    return build_source_payload(text_blocks(text), **kwargs)


def test_reference_preserves_both_quotes_and_links_one_organization():
    text = ('ООО «Маяк» реализует проект «Парк». '
            'Компания участвует в программе «Сад».')
    graph, _ = prepare_evidence(text_blocks(text), limit=None)
    first, second = graph.edges
    assert first.subject == second.subject
    fact = next(f for f in packet(text)['source_facts'] if f['target'] == 'Сад')
    assert fact['subject'] == 'ООО «Маяк»'
    assert fact['quote'].startswith('Компания')
    ref = fact['reference']
    assert ref['mention'] == 'Компания'
    assert text[ref['start']:ref['stop']] == ref['quote'] == text.split('. ')[0] + '.'
    assert ref['block_id'] == 'text-1'


def test_alias_is_usable_across_blocks_for_qualitative_edges():
    text = ('АО «Сфера» (далее — «Подрядчик») участвует в программе «А».'
            '\n\n«Подрядчик» реализует проект «Б».')
    fact = next(f for f in packet(text)['source_facts'] if f['target'] == 'Б')
    assert fact['subject'] == 'АО «Сфера»'
    assert fact['reference']['block_id'] == 'text-1'
    assert fact['source']['block_id'] == 'text-2'


@pytest.mark.parametrize('lead', [
    'АО «Юг» и ООО «Север» обсудили сотрудничество. ',
    'ООО «Север» участвует в программе «А».\n\n',
    'ООО «Север» участвует в программе «А». Прошла неделя. ',
    'ООО «Север» и Мария Белова согласовали встречу. ',
])
def test_do_not_guess_an_organization(lead):
    assert not any(f['target'] == 'Б' for f in packet(
        lead + 'Компания участвует в программе «Б».',
    )['source_facts'])


def test_polarity_is_not_lost_by_deduplication():
    result = packet('ООО «Пульс» участвует в программе «Рост». '
                    '«Пульс» не участвует в программе «Рост».')
    group, = result['source_conflicts']
    assert group['kind'] == 'polarity'
    assert set(group['fact_ids']) == {f['id'] for f in result['source_facts']}
    assert {f['status'] for f in result['source_facts']} == {'reported', 'denied'}


def test_groups_are_atomic_at_prompt_boundary_and_repetitions_do_not_vote():
    a = 'В 2024 году выручка составила 1 млн рублей.'
    b = 'В 2024 году выручка составила 3 млн рублей.'
    text = ' '.join((a, a, b))
    assert not packet(text, limit=1)['source_facts']
    result = packet(text, limit=2)
    assert len(result['source_facts']) == 2
    assert result['source_conflicts'][0]['kind'] == 'value'
    graph, _ = prepare_evidence(text_blocks(text), limit=None)
    assert len(graph.edges) == 3 and len(graph.conflicts) == 1


@pytest.mark.parametrize('other', [
    'В 2024 году прибыль составила 1 000 тыс. рублей.',
    'В 2023 году прибыль составила 9 млн рублей.',
    'По прогнозу, в 2024 году прибыль составит 5 млн рублей.',
    'В 2024 году прибыль составила 5 млн евро.',
    'В 2024 году прибыль не достигла 8 млн рублей.',
])
def test_distinct_or_equivalent_values_are_not_conflicts(other):
    assert not packet('В 2024 году прибыль составила 1 млн рублей. ' + other).get(
        'source_conflicts',
    )


def test_protocol_preserves_alternatives_and_dates_of_versions():
    cases = json.loads((Path(__file__).parent / 'fixtures/ml_quality_cases.json').read_text(
        encoding='utf-8',
    ))
    text = next(c['text'] for c in cases if c['id'] == 'protocol-disagreement')
    result = packet(text)
    groups = {c['kind']: c['fact_ids'] for c in result['source_conflicts']}
    assert set(groups) == {'date', 'budget'}
    facts = {f['id']: f for f in result['source_facts']}
    assert len(facts) == 4
    for kind, values in [('date', {'18 ноября', '25 ноября'}), ('budget', {'480', '520'})]:
        members = [facts[i] for i in groups[kind]]
        assert {f['qualifiers']['value'] for f in members} == values
        assert {f['qualifiers']['version'] for f in members} == {'А', 'Б'}
        for f in members:
            assert f['status'] == 'planned'
            assert f['qualifiers']['version_date'] in f['quote']
            assert f['qualifiers']['value'] in f['quote']


def test_invalid_dates_and_unapproved_questions_abstain():
    for text in ['Встреча «Сад» запланирована на 31 февраля 2027 года.',
                 'В протоколе А указано: переезд запланирован на 2 марта?']:
        assert not packet(text)['source_facts']


def test_recurring_events_do_not_share_a_budget():
    result = packet('Встреча «Сад» запланирована на 3 июня 2025 года, '
                    'предусмотрено 20 тыс. рублей. Встреча «Сад» запланирована '
                    'на 4 июня 2026 года, предусмотрено 30 тыс. рублей.')
    assert len(result['source_facts']) == 4
    assert not result.get('source_conflicts')


def test_reference_does_not_cross_a_question():
    result = packet('АО «Мир» участвует в программе «А». Компания участвует '
                    'в программе «В»? Она участвует в программе «С».')
    assert len(result['source_facts']) == 1


def test_nearest_name_supplies_the_exact_evidence():
    result = packet('АО «Мир» участвует в программе «А».\n\n'
                    'АО «Мир» участвует в программе «Б». «Мир» участвует в программе «В».')
    last = next(f for f in result['source_facts'] if f['target'] == 'В')
    assert last['reference']['block_id'] == 'text-2'


def test_ambiguous_named_subject_does_not_license_a_short_name():
    result = packet('ООО «Мир» сообщило, что АО «Мир» закрылось. '
                    '«Мир» участвует в программе «Курс».')
    assert not result['source_facts']


def test_forecast_does_not_leak_into_legacy_alias_path():
    result = packet('ООО «Мир» реализует проект «Парк». '
                    'Компания не участвует в программе «План»?')
    assert len(result['source_facts']) == 1


def test_approval_and_denial_of_one_project_conflict_but_not_its_plan():
    text = ('ООО «Мир» реализует проект «Парк». '
            'ООО «Мир» не реализует проект «Парк». '
            'ООО «Мир» планирует реализовать проект «Парк».')
    result = packet(text)
    group, = result['source_conflicts']
    assert len(group['fact_ids']) == 2
    assert all(f['status'] == 'reported' for f in result['source_facts']
               if f['id'] in group['fact_ids'])


def test_limit_does_not_expose_a_single_disputed_budget_through_the_date_quote():
    text = ('В протоколе А указано: открытие запланировано на 4 мая, '
            'предусмотрено 90 тыс. рублей. В протоколе Б указано: открытие '
            'запланировано на 4 мая, предусмотрено 96 тыс. рублей.')
    assert not packet(text, limit=1)['source_facts']
    assert len(packet(text, limit=4)['source_facts']) == 4


def test_declared_alias_preserves_assignment_verb():
    result = packet('ООО «Маяк» (далее — «Подрядчик») участвует в программе «А». '
                    '«Подрядчик» назначен ответственным за реализацию программы «Б».')
    assert {f['relation'] for f in result['source_facts']} == {'participates_in', 'responsible_for'}
