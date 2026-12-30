import hashlib
import json
from copy import deepcopy

import pytest

from tools.document_benchmark import benchmark, load_cases, matches, verdict


def test_review_precision():
    from tools.document_benchmark import review_precision

    assert review_precision([]) is None
    assert review_precision([True] * 9 + [False]) == 0.9
    with pytest.raises(ValueError):
        review_precision([1])


def test_review_cli_protects_input_and_existing_labels(tmp_path, monkeypatch):
    from tools.document_benchmark import main

    cases, labels, output = (tmp_path / k for k in ('cases', 'labels', 'output'))
    cases.write_text(json.dumps([sample()]), encoding='utf8')
    args = ['benchmark', '--cases', str(cases), '--sha256',
            hashlib.sha256(cases.read_bytes()).hexdigest(), '--output']
    monkeypatch.setattr('sys.argv', args + [str(output), '--review-template', str(labels)])
    main()
    with pytest.raises(FileExistsError):
        main()
    monkeypatch.setattr('sys.argv', args + [str(output), '--reviews', str(labels)])
    main()
    assert json.loads(output.read_bytes())['audit']['status'] == 'incomplete'
    for path in (labels, cases):
        monkeypatch.setattr('sys.argv', args + [str(path), '--reviews', str(labels)])
        with pytest.raises(SystemExit):
            main()


def test_review_covers_all_facts_by_document_and_identity():
    a = sample()
    b = dict(sample(), id='b', sha256='e' * 64)
    b['targets'][0]['relation'] = 'produces'
    template = []
    report = benchmark([a, b], template=template)
    assert report['total']['packet_hits'] == 1
    assert len(template) == 2
    assert 'рублей' not in json.dumps(template, ensure_ascii=False)
    assert [r['fact_id'] for r in template] == ['fact-1', 'fact-1']
    first, second = template
    first['supported'] = True
    for labels in ([first], template, []):
        audit = benchmark([a, b], reviews=labels)['audit']
        assert audit['status'] == 'incomplete'
        assert audit['precision'] is None
    second['supported'] = False
    assert benchmark([a, b], reviews=[second, first])['audit'] == {
        'status': 'complete', 'reviewed': 2, 'facts': 2, 'supported': 1,
        'precision': 0.5, 'confirmed_targets': 1, 'confirmed_documents': 1,
    }
    for invalid in [first, dict(second, document_id='c'), dict(second, fact_id='fact-2'),
                    dict(second, supported='false'), dict(second, digest='0' * 64)]:
        with pytest.raises(ValueError):
            benchmark([a, b], reviews=[first, invalid])
    a['source']['blocks'][0]['text'] += ' Введение.'
    with pytest.raises(ValueError):
        benchmark([a, b], reviews=template)


def test_no_facts_and_rejected_target_never_get_credit():
    case = sample()
    template = []
    benchmark([case], template=template)
    template[0]['supported'] = False
    audit = benchmark([case], reviews=template)['audit']
    assert audit['confirmed_targets'] == audit['confirmed_documents'] == 0
    assert audit['precision'] == 0
    case['source']['blocks'][0]['text'] = 'Вступление.'
    audit = benchmark([case], reviews=[])['audit']
    assert audit['status'] == 'empty'
    assert audit['precision'] is None


@pytest.mark.parametrize('space', [' ', '\u00a0', '\u202f'])
def test_review_does_not_count_part_of_a_grouped_number(space):
    from tools.document_benchmark import _audit, _review_index

    case = sample()
    target, = case['targets']
    case['targets'].append(dict(target, key='whole', terms=['выручк', '8 000', 'млн']))
    fact = dict(id='fact-1', subject='Выручка', target='Выручка', status='reported',
                relation='metric_observation',
                qualifiers=dict(value=f'8{space}000', unit='млн рублей'))
    assert not matches(target, fact)
    assert not matches(dict(target, terms=['000']), fact)
    index = {}
    _review_index(case, [fact], index)
    digest, _ = index['demo', 'fact-1']
    label = dict(document_id='demo', fact_id='fact-1', supported=True, digest=digest)
    assert _audit(index, [label])['confirmed_targets'] == 1


def test_reason_codes():
    from tools.document_benchmark import diagnose_sentence

    assert diagnose_sentence('Новый корпус открылся.') == 'no_trigger'
    assert diagnose_sentence('Выручка составила 4 млн рублей.') == 'no_period'
    assert diagnose_sentence('В 2024 году выручка составила 4 млн рублей.') == 'parsed'
    assert diagnose_sentence('В 2024 году завод выпустил 4 кг.') == 'unmatched_arguments'
    assert diagnose_sentence('В 2024 году выпустили 5 машин.') == 'ambiguous_subject'
    assert diagnose_sentence('В 2024 году завод выпустил 4 станка?') == 'skipped'
    assert diagnose_sentence('В 2024 году завод выпустил ' + 'ю' * 801) == 'skipped'
    assert diagnose_sentence('В 2024 году завод выпустил ' + 'ю' * 129) == 'skipped'


def test_syntax_error_and_other_parser_failure(monkeypatch):
    from presentation_ml.extraction.linguistic import Sentence
    from tools import document_benchmark as tool

    text = sample()['control']
    for issue, reason in [('invalid_tree', 'invalid_tree'), ('misalignment', 'skipped')]:
        parsed = Sentence('t', None, 0, len(text), text, (), issue)
        monkeypatch.setattr(tool, 'analyze_source', lambda _, s=parsed: (s,))
        assert tool.diagnose_sentence(text) == reason


def test_reasons_count_occurrences_once_without_supplying_missing_evidence():
    case = sample()
    case['targets'].append(dict(case['targets'][0], key='other', relation='produces'))
    case['source']['blocks'].append(dict(case['source']['blocks'][0], id='b'))
    report = benchmark([case])
    assert report['reasons'] == {'parsed': 2}
    assert report['cases']['demo']['reasons'] == {'parsed': 2}
    assert report['total']['packet_hits'] == 1
    assert report['total']['targets'] == 2
    assert 'рублей' not in json.dumps(report, ensure_ascii=False)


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
    report = benchmark([case])
    row = report['total']
    assert report['reasons'] == {}
    assert row['together'] == row['isolated_hits'] == 1
    assert row['allowed'] == row['packet_hits'] == 0
