import hashlib
import json
from pathlib import Path

from app.presentations.source_blocks import SourceDocument, TextBlock
from presentation_ml.source_document import build_source_payload, text_blocks


def test_frozen_selection_scenarios():
    path = Path(__file__).parent / 'fixtures' / 'holdout' / 'selection-v1.json'
    cases = json.loads(path.read_text(encoding='utf-8'))
    canonical = json.dumps(cases, ensure_ascii=False, sort_keys=True).encode()
    assert hashlib.sha256(canonical).hexdigest() == path.with_suffix('.sha256').read_text().strip()
    assert len({c['id'] for c in cases}) == 16


def packet(text, topic=None, limit=2):
    return build_source_payload(text_blocks(text), topic=topic, limit=limit)


def program(owner, title):
    return f'ООО «{owner}» участвует в программе «{title}».'


def test_topic_changes_selection_without_rewriting_evidence():
    text = ' '.join([program('Сад', 'Посадки'), program('Луч', 'Стажировка'),
                     'В 2024 году выручка составила 3 млн рублей.'])
    revenue, = packet(text, 'Динамика выручки', 1)['source_facts']
    training, = packet(text, 'Итоги стажировки', 1)['source_facts']
    assert revenue['target'] == 'выручка' and training['target'] == 'Стажировка'
    assert revenue['quote'] in text and training['quote'] in text
    assert revenue['qualifiers']['value'] == '3'
    assert packet(text, 'Итоги стажировки', 1)['source_facts'] == [training]


def test_short_and_unlimited_packets_keep_order_and_ids():
    text = ' '.join([program('Сад', 'Посадки'), program('Луч', 'Стажировка')])
    original = build_source_payload(text_blocks(text))
    assert packet(text, 'Стажировка') == packet(text, 'Стажировка', None) == original


def test_different_blocks_and_different_nodes_break_a_repeating_series():
    text = ' '.join(program('Сад', f'Секция {i}') for i in range(8))
    text += '\n\n' + program('Колледж', 'Робототехника')
    facts = packet(text)['source_facts']
    assert len({f['source']['block_id'] for f in facts}) == 2


def test_shared_program_beats_unconnected_names_when_no_topic_is_given():
    text = ' '.join([program('Сад', 'Посадки'), program('Луч', 'Обмен'),
                     program('Школа', 'Обмен')])
    assert packet(text, limit=1)['source_facts'][0]['target'] == 'Обмен'


def test_pasted_text_covers_paragraphs_without_renaming_its_single_block():
    text = ' '.join([program('Сад', 'Посадки'), program('Луч', 'Обмен')])
    text += '\n\n' + program('Колледж', 'Робототехника')
    source = SourceDocument((TextBlock('pasted', text),))
    facts = build_source_payload(source, limit=2)['source_facts']
    assert [f['target'] for f in facts] == ['Посадки', 'Робототехника']
    assert all(f['source'] == {'block_id': 'pasted'} for f in facts)


def test_repeated_support_is_bounded_and_first_address_is_retained():
    first = program('Сад', 'Посадки')
    second = program('Луч', 'Обмен')
    text = '\n\n'.join([first, second, second])
    fact, = packet(text, limit=1)['source_facts']
    assert fact['target'] == 'Обмен' and fact['source']['block_id'] == 'text-2'
    text += ('\n\n' + second) * 15
    assert packet(text, 'Посадки', 1)['source_facts'][0]['target'] == 'Посадки'


def test_conflicting_versions_outrank_unrelated_facts_and_never_split():
    text = ' '.join([program('Сад', 'Посадки'), program('Луч', 'Обмен'),
                     'В 2024 году прибыль составила 5 млн рублей.',
                     'В 2024 году прибыль составила 9 млн рублей.'])
    both = packet(text, 'Прибыль')
    assert [f['qualifiers']['value'] for f in both['source_facts']] == ['5', '9']
    assert both['source_conflicts'][0]['fact_ids'] == ['fact-1', 'fact-2']
    short = packet(text, 'Прибыль', 1)
    assert 'source_conflicts' not in short
    assert len(short['source_facts']) == 1
    assert short['source_facts'][0]['relation'] == 'participates_in'


def test_one_slot_does_not_separate_plan_from_actual_in_same_quote():
    text = ('В 2025 году завод планировал выпустить 150 станков, но выпустил только 120. '
            'Выручка составила 1 млн рублей.')
    only, = packet(text, 'Выпуск станков', 1)['source_facts']
    assert only['target'].lower() == 'выручка'
    pair = packet(text, 'Выпуск станков')['source_facts']
    assert {f['status'] for f in pair} == {'planned', 'reported'}


def test_shared_median_quote_cannot_leak_one_disputed_percentile():
    text = '\n\n'.join(
        'Результаты за 2023 год\nМедианное время доставки составило 8 минут, '
        f'95-й процентиль — {v} минут.' for v in (20, 30)
    )
    full = packet(text, limit=None)
    assert len(full['source_facts']) == 3 and len(full['source_conflicts']) == 1
    assert not packet(text, limit=1)['source_facts']
    assert not packet(text, limit=2)['source_facts']


def test_table_is_eligible_even_after_many_organization_mentions():
    text = ' '.join(program('Сад', f'Секция {i}') for i in range(8))
    text += ('\n\n| Регион | Число участников | Год |\n| --- | --- | --- |\n'
             '| Север | 24 | 2024 |')
    item, = packet(text, 'Число участников', 1)['source_facts']
    assert item['source']['row'] == 2 and item['source_row'][0] == 'Север'
