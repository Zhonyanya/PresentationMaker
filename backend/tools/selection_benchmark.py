"""Evaluate the contents of a bounded evidence packet. No model calls or report logs."""

import argparse
import inspect
import json
from pathlib import Path

from presentation_ml.source_document import build_source_payload, text_blocks


def _matches(label, fact):
    version = fact['qualifiers'].get('version', '')
    return label in (fact['subject'], fact['target'], fact.get('quote'),
                     fact['relation'] + '/' + version)


def measure(case, limit=12):
    source = text_blocks('\n\n'.join(case['blocks']))
    # The frozen baseline predates the topic argument.
    options = {'topic': case['topic']} if 'topic' in inspect.signature(
        build_source_payload,
    ).parameters else {}
    full = build_source_payload(source, limit=None)['source_facts']
    packet = build_source_payload(source, limit=limit, **options)
    facts = packet['source_facts']
    if len(full) <= limit or len(facts) > limit:
        raise ValueError(f"Invalid budget for {case['id']}")
    for label in case['gold']:
        if sum(_matches(label, f) for f in full) != 1:
            raise ValueError(f"Ambiguous or missing label in {case['id']}: {label}")
    groups = {f['conflict_id'] for f in facts if 'conflict_id' in f}
    return {
        'available': len(full), 'selected': len(facts), 'targets': len(case['gold']),
        'hits': sum(any(_matches(label, f) for f in facts) for label in case['gold']),
        'blocks': len({f['source']['block_id'] for f in facts}),
        'available_blocks': len({f['source']['block_id'] for f in full}),
        'split_groups': sum(
            sum(f.get('conflict_id') == g for f in facts)
            != sum(f.get('conflict_id') == g for f in full) for g in groups
        ),
    }


def benchmark(path):
    cases = json.loads(path.read_text(encoding='utf-8'))
    rows = {case['id']: measure(case) for case in cases}
    if not rows or len(rows) != len(cases):
        raise ValueError('Expected unique selection scenarios')
    total = {k: sum(row[k] for row in rows.values()) for k in next(iter(rows.values()))}
    total['recall_at_12'] = total['hits'] / total['targets']
    total['complete_cases'] = sum(r['hits'] == r['targets'] for r in rows.values())
    return {'cases': rows, 'total': total}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    scores = benchmark(Path('tests/fixtures/holdout/selection-v1.json'))
    args.output.write_text(json.dumps(scores, indent=2) + '\n', encoding='utf-8')
    print(scores['total'])
