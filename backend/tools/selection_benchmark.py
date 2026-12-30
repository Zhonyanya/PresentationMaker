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


def measure(case, limit=12, *, pasted=False, without_topic=False):
    text = '\n\n'.join(case['blocks'])
    if pasted:
        from app.presentations.source_blocks import SourceDocument, TextBlock
        from presentation_ml import _planning_source

        source = _planning_source(SourceDocument((TextBlock('pasted', text),)), text)
    else:
        source = text_blocks(text)
    # The frozen baseline predates the topic argument.
    options = {'topic': case['topic']} if not without_topic and 'topic' in inspect.signature(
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


def benchmark(path, *, pasted=False, without_topic=False):
    cases = json.loads(path.read_text(encoding='utf-8'))
    rows = {case['id']: measure(case, pasted=pasted, without_topic=without_topic) for case in cases}
    if not rows or len(rows) != len(cases):
        raise ValueError('Expected unique selection scenarios')
    total = {k: sum(row[k] for row in rows.values()) for k in next(iter(rows.values()))}
    total['recall_at_12'] = total['hits'] / total['targets']
    total['complete_cases'] = sum(r['hits'] == r['targets'] for r in rows.values())
    return {'cases': rows, 'total': total}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--pasted', action='store_true', help='Use the v4 single-block web input')
    parser.add_argument('--without-topic', action='store_true', help='Ignore titles for all cases')
    args = parser.parse_args()
    scores = benchmark(Path('tests/fixtures/holdout/selection-v1.json'),
                       pasted=args.pasted, without_topic=args.without_topic)
    args.output.write_text(json.dumps(scores, indent=2) + '\n', encoding='utf-8')
    print(scores['total'])
