"""Freeze independent inputs, not the extractor's current predictions."""

import hashlib
import json
from pathlib import Path

from app.presentations.source_blocks import SOURCE_ADAPTER, source_text

FIXTURES = Path(__file__).parent / 'fixtures'
HOLDOUT = FIXTURES / 'holdout' / 'ru-v1.json'


def _text(case):
    if 'source' in case:
        return source_text(SOURCE_ADAPTER.validate_python(case['source']))
    return '\n'.join(case['pages']) if 'pages' in case else case['text']


def _key(text):
    return ''.join(char for char in text.casefold() if char.isalnum())


def test_frozen_relation_scenarios():
    path = HOLDOUT.with_name('relations-v1.json')
    cases = json.loads(path.read_text(encoding='utf-8'))
    canonical = json.dumps(cases, ensure_ascii=False, sort_keys=True).encode()
    assert hashlib.sha256(canonical).hexdigest() == path.with_suffix('.sha256').read_text().strip()
    assert len({c['id'] for c in cases}) == len(cases)
    original = json.loads(HOLDOUT.read_text(encoding='utf-8'))
    assert not {_key(_text(c)) for c in cases} & {_key(_text(c)) for c in original}


def test_independent_inputs_and_frozen_labels():
    cases = json.loads(HOLDOUT.read_text(encoding='utf-8'))
    prior = [
        item for path in FIXTURES.glob('*.json')
        if path.name.startswith('extraction_acceptance') or path.name == 'ml_quality_cases.json'
        for item in json.loads(path.read_text(encoding='utf-8'))
    ]
    assert len(cases) == len({c['id'] for c in cases}) >= 30
    assert not {c['id'] for c in cases} & {c['id'] for c in prior}
    texts = {_key(_text(c)) for c in cases}
    assert len(texts) == len(cases)
    assert not texts & {_key(_text(c)) for c in prior}
    assert len({c['source_url'] for c in cases if 'source_url' in c}) >= 5
    assert sum(not c['relations'] for c in cases) >= 5
    assert any('source' in c for c in cases)
    assert any(len(c.get('pages', [])) > 1 for c in cases)
    for case in cases:
        assert case['domain'] and _text(case).strip()
        pages = case.get('pages') or [_text(case)]
        for page, kind, spelling in case['entities']:
            assert kind in {'organization', 'person', 'date'}
            assert 1 <= page <= len(pages) and spelling in pages[page - 1]
        for subject, predicate, target, status, page, *extras in case['relations']:
            assert subject and predicate and target and status
            assert 1 <= page <= len(pages)
            assert len(extras) <= 1
            if extras:
                assert all(isinstance(v, str) and v for v in extras[0].values())
    canonical = json.dumps(cases, ensure_ascii=False, sort_keys=True).encode()
    expected = HOLDOUT.with_suffix('.sha256').read_text().strip()
    assert hashlib.sha256(canonical).hexdigest() == expected
