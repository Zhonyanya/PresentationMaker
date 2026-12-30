"""Paired offline controls and corruptions. Never print claims or reports."""
import argparse
import json
import re
from collections import Counter
from pathlib import Path


def numbers(text):
    return set(re.findall(r'\d+(?:[.,]\d+)?', text))


def measure(cases, *, baseline=False):
    if not baseline:
        from presentation_ml.source_document import text_blocks
        from presentation_ml.verification import verify_document

    counts = Counter()
    rows = {}
    for case in cases:
        row = {}
        for role in ('control', 'claim'):
            text = case[role]
            if baseline:
                outcome = ('PASS' if numbers(text) <= numbers(case['source']) else 'FLAG')
            else:
                deck = {'slides': [{'id': 'case', 'body': text}]}
                results = verify_document(text_blocks(case['source']), deck)
                states = {item.verdict for item in results}
                outcome = next((v for v in ('CONTRADICTED', 'INSUFFICIENT_EVIDENCE',
                                             'UNVERIFIED', 'SUPPORTED') if v in states),
                               'UNVERIFIED')
            row[role] = outcome
            alarm = outcome in {'FLAG', 'CONTRADICTED', 'INSUFFICIENT_EVIDENCE'}
            counts['false_alarms' if role == 'control' else 'detected'] += alarm
            if not baseline:
                counts['supported_controls'] += role == 'control' and outcome == 'SUPPORTED'
                counts['correct_diagnoses'] += role == 'claim' and outcome == case['expected']
        rows[case['id']] = row
    if not rows or len(rows) != len(cases):
        raise ValueError('Expected unique pairs')
    return {'pairs': len(rows), 'total': dict(counts), 'cases': rows}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', action='store_true')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    path = Path('tests/fixtures/holdout/verification-v1.json')
    result = measure(json.loads(path.read_text(encoding='utf-8')), baseline=args.baseline)
    args.output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(result['total'])
