import hashlib
import json
from pathlib import Path

FIXTURE = Path(__file__).parent / 'fixtures' / 'holdout' / 'terms-v1.json'


def test_frozen_labels_and_offsets():
    data = json.loads(FIXTURE.read_text(encoding='utf-8'))
    canonical = json.dumps(data, sort_keys=True, ensure_ascii=False).encode()
    assert hashlib.sha256(canonical).hexdigest() == FIXTURE.with_suffix('.sha256').read_text().strip()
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
