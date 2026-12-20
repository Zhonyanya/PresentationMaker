import hashlib
import json
from copy import deepcopy

import pytest

from tools.document_benchmark import benchmark, load_cases, matches, verdict


def sample():
    text = 'В 2024 году выручка составила 8 млн рублей.'
    return {
        'id': 'demo', 'sha256': 'd' * 64,
        'source': {'blocks': [{'kind': 'text', 'text': text, 'id': 't'}]},
        'targets': [dict(key='sales', relation='metric_observation', status='reported',
                         terms=['выручк', '8', 'млн'], markers=['выручка', '8'])],
        'control': text, 'claim': text.replace('8', '9'), 'expected': 'CONTRADICTED',
    }


def test_full_document_metrics_do_not_export_inputs(tmp_path):
    path = tmp_path / 'fixture.json'
    path.write_text(json.dumps([sample()]), encoding='utf8')
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    result = benchmark(load_cases(path, digest))
    counts = result['total']
    for key in ('targets', 'visible', 'together', 'allowed', 'isolated_hits',
                'numeric_candidate', 'dated_candidate', 'pairs_resolved',
                'graph_hits', 'packet_hits', 'addressed',
                'controls_supported', 'changes_detected', 'correct_diagnoses'):
        assert counts[key] == 1
    assert 'выручка' not in json.dumps(result, ensure_ascii=False)
    path.write_bytes(path.read_bytes() + b' ')
    with pytest.raises(ValueError):
        load_cases(path, digest)


@pytest.mark.parametrize('bad', ['id', 'sha256', 'control', 'targets'])
def test_bad_cases_fail_before_measurement(bad):
    a = sample()
    b = deepcopy(a)
    b.update(id='b', sha256='e' * 64)
    if bad == 'control':
        b['control'] = b['claim']
    elif bad == 'targets':
        b['targets'] *= 2
    else:
        b[bad] = a[bad]
    with pytest.raises(ValueError):
        benchmark([a, b])


def test_presence_in_quote_alone_is_not_structured_recall():
    target = sample()['targets'][0]
    fact = dict(subject='Выручка', target='Выручка', status='reported',
                relation='metric_observation', quote=sample()['control'],
                qualifiers=dict(value='18', unit='млн рублей'))
    assert not matches(target, fact)
    fact['qualifiers']['value'] = '8,5'
    assert not matches(target, fact)
    fact['qualifiers']['value'] = '8'
    assert matches(target, fact)
    assert not matches(dict(target, page=2), fact)
    assert not matches(dict(target, status='forecast'), fact)
    assert not matches(dict(target, relation='produces'), fact)
    fact['qualifiers']['negated'] = 'true'
    assert not matches(target, fact)


def test_no_automatic_credit_for_uncertain_or_missing_checks():
    assert verdict([]) == 'UNVERIFIED'
    assert verdict(['SUPPORTED', 'UNVERIFIED']) == 'UNVERIFIED'
    assert verdict(['UNVERIFIED', 'CONTRADICTED']) == 'CONTRADICTED'


def test_distinguish_scattered_markers_from_a_complete_assertion():
    case = sample()
    case['source']['blocks'][0]['text'] = 'Выручка компании. Цена составила 8 млн рублей.'
    row = benchmark([case])['total']
    assert row['visible'] == 1
    assert row['together'] == row['isolated_hits'] == row['packet_hits'] == 0


def test_isolated_measurement_does_not_promote_example_to_evidence():
    case = sample()
    case['source']['blocks'].insert(0, dict(id='h', kind='text', text='Примеры'))
    row = benchmark([case])['total']
    assert row['together'] == row['isolated_hits'] == 1
    assert row['allowed'] == row['packet_hits'] == 0
