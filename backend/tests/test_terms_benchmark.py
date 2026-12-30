import hashlib
import json
from pathlib import Path

FIXTURE = Path(__file__).parent / 'fixtures' / 'holdout' / 'terms-v1.json'


def test_frozen_labels_and_offsets():
    data = json.loads(FIXTURE.read_text(encoding='utf-8'))
    canonical = json.dumps(data, sort_keys=True, ensure_ascii=False).encode()
    expected = FIXTURE.with_suffix('.sha256').read_text().strip()
    assert hashlib.sha256(canonical).hexdigest() == expected
    cases = data['documents'] + data['measurements']
    assert len({c['id'] for c in cases}) == len(cases)
    assert len(data['documents']) >= 10 and len(data['measurements']) >= 15
    for case in data['documents']:
        assert 1 <= len(set(case['key'])) <= 3
        assert set(case['key']) <= set(case['groups'])
        assert len(set(case['groups'])) > 3
        for group in case['groups']:
            assert case['text'].count(group) == 1
    for case in data['measurements']:
        for text, value, upper, unit, kind in case['gold']:
            assert case['text'].count(text) == 1
            assert bool(upper is not None) == (kind == 'range')
            assert value and unit


def test_scoring_requires_exact_boundaries_unit_and_modifier():
    from tools.terms_benchmark import evaluate

    data = {
        'documents': [{'id': 'doc', 'text': 'Лесной массив растёт.',
                       'groups': ['массив'], 'key': ['массив']}],
        'measurements': [
            {'id': 'mass', 'text': 'около 18 кг',
             'gold': [['около 18 кг', '18', None, 'г', 'exact']]},
            {'id': 'repeat', 'text': '4 кг и 4 кг', 'gold': [['4 кг', '4', None, 'кг', 'exact']]},
        ],
    }
    stats = evaluate(data)
    assert stats['groups']['tp'] == stats['concepts_at_3']['tp'] == 0
    assert stats['quantities']['tp'] == 1
    assert stats['quantities']['fp'] == 2
    assert stats['quantities']['fn'] == 1
    assert 'массив' not in str(stats)


def test_equal_values_are_scored_at_distinct_offsets():
    from tools.terms_benchmark import evaluate

    gold = ['7 кг', '7', None, 'кг', 'exact']
    stats = evaluate({
        'documents': [{'id': 'doc', 'text': 'Поле растёт.',
                       'groups': ['Поле'], 'key': ['Поле']}],
        'measurements': [{'id': 'two', 'text': '7 кг и 7 кг', 'gold': [gold, gold]}],
    })
    assert stats['quantities']['tp'] == 2
