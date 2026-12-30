"""Trace delivery and check a partial reference set. Never export report text."""

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

from app.presentations.source_blocks import TextBlock
from presentation_ml.extraction.relations import _CANDIDATE, _TIME
from presentation_ml.knowledge_graph import ReportText, _sentences
from presentation_ml.source_document import build_source_payload, prepare_evidence, text_blocks


def _key(block, subject, target, relation, status, fields):
    return (block, subject.casefold(), target.casefold(), relation, status,
            tuple(sorted(fields.items())))


def measure(case, reference):
    source = text_blocks(case['text'])
    blocks = {b.id: b for b in source.blocks if isinstance(b, TextBlock)}
    phrases = [' '.join(s.split()) for b in blocks.values()
               for _, s in _sentences(ReportText(b.page, b.text, b.id))]
    candidates = [s for s in phrases if _CANDIDATE.search(s)]
    graph, evidence = prepare_evidence(source, limit=None)
    facts = build_source_payload(source, include_entities=True)['source_facts']
    expected = Counter(_key(b, m, m, r, status, q) for b, m, r, status, q in reference)
    observed = Counter()
    invalid = 0
    for fact in facts:
        address = fact['source']
        block = blocks.get(address['block_id'])
        start, stop = address.get('start'), address.get('stop')
        if not (block and isinstance(start, int) and isinstance(stop, int)
                and 0 <= start < stop <= len(block.text)
                and block.text[start:stop] == fact.get('quote')):
            invalid += 1
            continue
        observed[_key(block.id, fact['subject'], fact['target'], fact['relation'],
                      fact['status'], fact['qualifiers'])] += 1
    return {
        'phrases': len(phrases), 'numeric': sum(bool(re.search(r'\d', s)) for s in phrases),
        'stage4_candidates': len(candidates),
        'stage4_numeric': sum(bool(re.search(r'\d', s)) for s in candidates),
        'stage4_with_period': sum(bool(_TIME.search(s)) for s in candidates),
        'edges': len(graph.edges), 'addressable': len(evidence), 'facts': len(facts),
        'covered': int(bool(facts)), 'targets': expected.total(),
        'matched': (expected & observed).total(),
        'outside_reference': (observed - expected).total(),
        'invalid_spans': invalid,
    }


def benchmark(fixtures: Path):
    cases = json.loads((fixtures / 'ml_quality_cases.json').read_text(encoding='utf-8'))
    gold = json.loads((fixtures / 'holdout/report-facts-v1.json').read_text(encoding='utf-8'))
    digest = hashlib.sha256(json.dumps(cases, ensure_ascii=False, sort_keys=True).encode())
    if digest.hexdigest() != gold['input_sha256']:
        raise ValueError('The benchmark inputs changed. Review the labels first.')
    rows = {c['id']: measure(c, gold['facts'].get(c['id'], [])) for c in cases}
    if set(gold['facts']) - rows.keys() or len(rows) != len(cases):
        raise ValueError('Unknown or duplicate report ID')
    return {'reports': rows, 'total': {k: sum(row[k] for row in rows.values())
                                       for k in next(iter(rows.values()))}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fixtures', type=Path, default=Path('tests/fixtures'))
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = benchmark(args.fixtures)
    args.output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(result['total'])


if __name__ == '__main__':
    main()
