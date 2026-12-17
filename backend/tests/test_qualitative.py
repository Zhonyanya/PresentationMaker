import hashlib
import json
from pathlib import Path

import pytest

from app.presentations.source_blocks import SourceDocument, TextBlock
from presentation_ml.source_document import build_source_payload, prepare_evidence, text_blocks


def facts(text):
    source = SourceDocument((TextBlock('excerpt', text, page=3),))
    items = build_source_payload(source)['source_facts']
    for fact in items:
        address = fact['source']
        assert address['block_id'] == 'excerpt' and address['page'] == 3
        assert text[address['start']:address['stop']] == fact['quote']
    return items


def test_program_and_actor_connect_to_existing_nodes():
    source = text_blocks('ООО «Маяк» участвует в программе «Школа». '
                         'ООО «Маяк» реализует программу «Школа». '
                         'Программа «Школа» направлена на развитие навыков.')
    graph, _ = prepare_evidence(source, limit=None)
    participation, implementation, aim = graph.edges
    assert (participation.subject, participation.target) == (
        implementation.subject, implementation.target,
    )
    assert implementation.target == aim.subject
    assert [implementation.relation, aim.relation] == ['implements', 'aims_at']


def test_plan_keeps_period_and_original_spacing():
    text = 'Введение.\n\nВ 2027 году школа  планирует реализовать проект «Сад».'
    item, = facts(text)
    assert (item['subject'], item['target'], item['status']) == ('школа', 'Сад', 'planned')
    assert item['qualifiers'] == {'period': '2027 году'}
    assert item['source']['start'] == text.index('В 2027')


def test_causal_direction_and_polarity_are_not_collapsed():
    positive, negative = facts('Сбой вызван отказом оборудования. '
                               'Сбой не вызван отказом оборудования.')
    assert (positive['subject'], positive['relation'], positive['target']) == (
        'Сбой', 'caused_by', 'отказом оборудования',
    )
    assert positive['qualifiers'] == {}
    assert negative['qualifiers'] == {'negated': 'true'}


def test_decision_is_always_directed_towards_actor_and_preserves_verb():
    active, passive = facts('Совет утвердил план ремонта. Решение принято комиссией.')
    rows = [(f['subject'], f['relation'], f['target'], f['qualifiers']) for f in (active, passive)]
    assert rows == [
        ('план ремонта', 'decision_by', 'Совет', {'action': 'утвердил'}),
        ('Решение', 'decision_by', 'комиссией', {'action': 'принято'}),
    ]


def test_proposal_never_becomes_a_decision_or_a_result():
    proposal, = facts('Комитет предложил обновить экспозицию. Решение пока не принято.')
    assert (proposal['subject'], proposal['relation'], proposal['target'], proposal['status']) == (
        'Комитет', 'proposes', 'обновить экспозицию', 'proposed',
    )


def test_use_and_role_are_not_interchangeable():
    use, role = facts('Камера используется для контроля доступа. '
                      'Реестр стал источником информации о поставках.')
    assert (use['relation'], use['target']) == ('used_for', 'контроля доступа')
    assert (role['relation'], role['target']) == ('serves_as', 'источником информации о поставках')


def test_name_with_conjunction_is_one_program():
    item, = facts('Университет реализует программу «Наука и жизнь».')
    assert item['target'] == 'Наука и жизнь'


def test_decision_maker_can_be_a_person_role():
    graph, _ = prepare_evidence(text_blocks('Директор утвердил график отпусков.'), limit=None)
    edge, = graph.edges
    assert graph.nodes[edge.target].kind == 'person_role'


def test_approved_plan_is_not_a_forecast_header():
    plan, cause = facts('План утверждён советом. Сбой вызван отказом оборудования.')
    assert (plan['relation'], plan['target']) == ('decision_by', 'советом')
    assert cause['relation'] == 'caused_by'


def test_distinguish_ongoing_and_completed_implementation():
    current, past = facts('Организация реализует проект «План». '
                          'Организация реализовала проект «План».')
    assert [current['verb'], past['verb']] == ['реализует', 'реализовала']


def test_repeated_qualitative_claim_keeps_first_evidence():
    text = 'Организация реализует проект «Волна».'
    only, = facts(text + ' ' + text)
    assert only['source']['start'] == 0


@pytest.mark.parametrize('text', [
    'Падение продаж произошло после смены поставщика.',
    'Ошибка, возможно, вызвана перегрузкой.',
    'Ошибка вызвана перегрузкой или сбоем сети.',
    'Дежурный вызван врачом.',
    'Врач направлен на обучение.',
    'Документ направлен на согласование.',
    'Проект направлен на экспертизу.',
    'Проект направлен на рассмотрение комиссии.',
    'Работа направлена на конкурс.',
    'Возможный сбой вызван отказом оборудования.',
    'Вероятная задержка вызвана ремонтом.',
    'Сбой вызван возможным отказом оборудования.',
    'Планируемый рост вызван изменением цен.',
    'Комиссия приняла документ.',
    'Заявка принята комиссией.',
    'Директор принял заявку.',
    'Совет предложил отменить план в случае отказа.',
    'Технология применяется для анализа данных, но только в лаборатории.',
    'При условии согласования фонд реализует проект «Город».',
    'Система может использоваться для мониторинга.',
    'Система используется не для контроля доступа.',
    'Предлагается считать, что комиссия утвердила план.',
    'Совет предложил не менять график.',
    'Вопрос: «Сбой вызван поломкой насоса?»',
    'Цитата из образца: «Введение. Сбой вызван поломкой насоса. Конец».',
    'Инженер принял участие в обсуждении.',
    'Директор принял посетителя.',
    'Датчик используется для контроля давления при перегрузке.',
    'Он утвердил план ремонта.',
    'Проект направлен на развитие навыков и открытие школ.',
    'Сбой вызван поломкой насоса?',
])
def test_abstain_when_meaning_is_not_established(text):
    assert facts(text) == []


def test_forecast_header_suppresses_statement_in_next_block():
    source = text_blocks('Прогноз на осень\n\nСнижение вызвано оттоком клиентов.')
    assert not build_source_payload(source)['source_facts']


def test_qualitative_fixture_is_frozen():
    path = Path(__file__).parent / 'fixtures/holdout/qualitative-v1.json'
    cases = json.loads(path.read_text(encoding='utf-8'))
    canonical = json.dumps(cases, ensure_ascii=False, sort_keys=True).encode()
    assert hashlib.sha256(canonical).hexdigest() == path.with_suffix('.sha256').read_text().strip()
    assert len(cases) == len({case['id'] for case in cases}) == 40
    assert sum(not case['relations'] for case in cases) == 18
