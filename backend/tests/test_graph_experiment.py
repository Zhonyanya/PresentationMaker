from copy import deepcopy

import pytest

from tools.graph_experiment import MODES, digest, evaluate, requests_for, summarize

CASE = {'id': 'case', 'topic': 'Развитие', 'blocks': [
    'ООО «Мир» участвует в программе «Обмен». В 2025 году прибыль составила 4 млн рублей.',
], 'gold': ['Обмен']}


def test_only_hints_change_between_the_four_requests():
    requests = requests_for(CASE, slides=5)
    assert tuple(requests) == MODES
    base = requests['text']
    assert 'source_entities' not in base['payload']
    for mode, request in requests.items():
        assert request['system'] == base['system'] and request['schema'] == base['schema']
        assert request['payload']['slideCount'] == 5
        plain = {k: v for k, v in request['payload'].items()
                 if k not in ('source_facts', 'source_entities', 'source_conflicts')}
        assert plain == base['payload']
        assert ('source_facts' in request['payload']) == (mode == 'graph')
        assert ('source_entities' in request['payload']) == (mode != 'text')
    assert summarize([CASE], slides=5)['cases'] == 1


def test_existing_report_format_keeps_anchors_outside_request():
    report = {'id': 'a', 'title': 'Test', 'text': 'Sample', 'anchors': ['SECRET_LABEL']}
    packets = requests_for(report, slides=6)
    assert all('SECRET_LABEL' not in str(packet) for packet in packets.values())
    assert packets['text']['payload']['text'] == 'Sample'


def attempts():
    packets = requests_for(CASE, slides=5)
    return [{'id': 'case', 'repeat': 1, 'mode': mode, 'model': 'offline', 'profile': 'v4',
             'request_hash': digest(packets[mode]),
             'gold_hash': digest(CASE['gold']),
             'slides': 5, 'seconds': 1., 'tokens': 100, 'failed': False,
             'claims': [{'supported': True, 'targets': [0]}, {'supported': False, 'targets': []}]}
            for mode in MODES]


def test_empty_and_failed_decks_cannot_win_by_omission():
    rows = attempts()
    rows[0]['claims'] = []
    summary = evaluate([CASE], rows)
    assert summary['text']['support_rate'] is None
    assert summary['text']['target_recall'] == 0
    assert summary['graph']['support_rate'] == .5 and summary['graph']['target_recall'] == 1
    rows[0].update(failed=True, claims=[])
    summary = evaluate([CASE], rows)
    assert summary['text']['failed'] == 1 and summary['graph']['paired_attempts'] == 0


def test_reject_relabelled_cases_even_if_number_of_targets_is_unchanged():
    with pytest.raises(ValueError):
        evaluate([dict(CASE, gold=['Другое'])], attempts())


@pytest.mark.parametrize('bad', [
    {'mode': 'text'}, {'model': 'another'}, {'slides': 7}, {'repeat': 3}, {'request_hash': '0'},
    {'claims': [{'supported': True, 'targets': [1]}]},
    {'claims': [{'supported': False, 'targets': [0]}]},
])
def test_reject_unpaired_or_mislabelled_runs(bad):
    rows = deepcopy(attempts())
    rows[-1].update(bad)
    with pytest.raises(ValueError):
        evaluate([CASE], rows)
