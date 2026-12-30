"""Offline: freeze four matched requests or score human annotations of saved decks."""

import argparse
import hashlib
import json
import math
from collections import defaultdict
from copy import deepcopy
from itertools import combinations
from pathlib import Path

from app.presentations.source_blocks import TextBlock
from presentation_ml import SOURCE_FACTS_INSTRUCTION, _schema
from presentation_ml.grounding import recognize_entities
from presentation_ml.knowledge_graph import EntityMention, KnowledgeGraph, ReportText, _sentences
from presentation_ml.prompts import build_generation_prompt, get_prompt_version
from presentation_ml.source_document import build_source_payload, evidence_payload, text_blocks

MODES = ('text', 'rules', 'natasha', 'graph')


def digest(request):
    data = json.dumps(request, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(data.encode()).hexdigest()


def requests_for(case, slides):
    """Fixed text-only protocol. No plan, provider, generated result or reference labels."""
    if get_prompt_version() != 'v4' or type(slides) is not int or not 3 <= slides <= 20:
        raise ValueError('Expected v4 and 3 to 20 slides')
    text = case['text'] if 'text' in case else '\n\n'.join(case['blocks'])
    topic = case.get('topic', case.get('title'))
    report = text_blocks(text)
    mentions = tuple(
        EntityMention(kind, spelling, block.page, block.id)
        for block in report.blocks if isinstance(block, TextBlock)
        for _, line in _sentences(ReportText(block.page, block.text, block.id))
        for kind, spelling in recognize_entities(line, use_ner=False)
    )
    rules = evidence_payload(report, KnowledgeGraph((), (), mentions), (), include_entities=True)
    full = build_source_payload(report, include_entities=True, topic=topic)
    schema = _schema()
    schema['properties']['slides'].update(minItems=slides, maxItems=slides)
    system = build_generation_prompt(planned=False) + SOURCE_FACTS_INSTRUCTION
    requests = {}
    for mode in MODES:
        payload = {'operation': 'generate', 'text': text, 'slideCount': slides}
        if topic:
            payload['title'] = topic
        if mode != 'text':
            entities = (rules if mode == 'rules' else full).get('source_entities')
            if entities:
                payload['source_entities'] = deepcopy(entities)
        if mode == 'graph':
            payload.update({k: v for k, v in full.items() if v})
        requests[mode] = {'system': system, 'schema': deepcopy(schema), 'payload': payload}
    return requests


def _gold(case):
    return case['gold'] if 'gold' in case else case['anchors']


def summarize(cases, slides):
    entries = {}
    identical = {a + '/' + b: 0 for a, b in combinations(MODES, 2)}
    for case in cases:
        packets = requests_for(case, slides)
        hashes = {k: digest(v) for k, v in packets.items()}
        for a, b in combinations(MODES, 2):
            identical[a + '/' + b] += hashes[a] == hashes[b]
        entries[case['id']] = hashes
    if not cases or len(entries) != len(cases):
        raise ValueError('Expected distinct case IDs')
    return {'cases': len(cases), 'profile': 'v4', 'slides': slides,
            'labels': {case['id']: digest(_gold(case)) for case in cases},
            'identical_requests': identical, 'requests': entries}


def _validate(row, n, request_hash):
    if (row['request_hash'] != request_hash or type(row['failed']) is not bool
            or type(row['tokens']) is not int or row['tokens'] < 0
            or type(row['seconds']) not in (int, float) or not math.isfinite(row['seconds'])
            or row['seconds'] < 0 or not isinstance(row['claims'], list)
            or (row['failed'] and row['claims'])):
        raise ValueError('Invalid attempt or mismatched request')
    for claim in row['claims']:
        targets = claim['targets']
        if (type(claim['supported']) is not bool or not isinstance(targets, list)
                or (targets and not claim['supported'])
                or any(type(i) is not int or not 0 <= i < n for i in targets)):
            raise ValueError('Invalid claim annotation')


def evaluate(cases, attempts):
    """Score only complete matched repeats, excluding a failed quartet from all quality rates."""
    if not attempts:
        raise ValueError('Missing attempts')
    first = attempts[0]
    manifest = summarize(cases, first['slides'])
    counts = {c['id']: len(_gold(c)) for c in cases}
    groups = defaultdict(dict)
    for row in attempts:
        case, mode, repeat = row['id'], row['mode'], row['repeat']
        if (case not in counts or mode not in MODES or type(repeat) is not int or repeat < 1
                or not isinstance(row['model'], str) or not row['model'].strip()
                or row['gold_hash'] != manifest['labels'][case]
                or row['model'] != first['model'] or row['profile'] != 'v4'
                or row['slides'] != first['slides'] or mode in groups[case, repeat]):
            raise ValueError('Invalid or duplicate experiment row')
        _validate(row, counts[case], manifest['requests'][case][mode])
        groups[case, repeat][mode] = row
    if ({case for case, _ in groups} != set(counts)
            or any(set(g) != set(MODES) for g in groups.values())
            or len(groups) != len(counts) * len({repeat for _, repeat in groups})):
        raise ValueError('Missing mode, case or repeat')
    complete = [g for g in groups.values() if not any(r['failed'] for r in g.values())]
    scores = {}
    for mode in MODES:
        all_rows = [g[mode] for g in groups.values()]
        rows = [g[mode] for g in complete]
        claims = [claim for row in rows for claim in row['claims']]
        hits = sum(len({i for c in row['claims'] for i in c['targets']}) for row in rows)
        targets = sum(counts[row['id']] for row in rows)
        supported = sum(c['supported'] for c in claims)
        scores[mode] = {
            'attempts': len(all_rows), 'failed': sum(r['failed'] for r in all_rows),
            'seconds': sum(r['seconds'] for r in all_rows),
            'tokens': sum(r['tokens'] for r in all_rows),
            'paired_attempts': len(rows), 'empty': sum(not r['claims'] for r in rows),
            'supported': supported, 'claims': len(claims), 'hits': hits, 'targets': targets,
            'support_rate': supported / len(claims) if claims else None,
            'target_recall': hits / targets if targets else None,
        }
    return scores


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cases', type=Path,
                        default=Path('tests/fixtures/holdout/selection-v1.json'))
    parser.add_argument('--slides', type=int, default=6)
    parser.add_argument('--attempts', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    cases = json.loads(args.cases.read_text(encoding='utf-8'))
    result = summarize(cases, args.slides)
    if args.attempts:
        attempts = json.loads(args.attempts.read_text(encoding='utf-8'))
        if not attempts or attempts[0]['slides'] != args.slides:
            parser.error('Expected attempts matching --slides')
        result['scores'] = evaluate(cases, attempts)
        result['model'] = attempts[0]['model']
        result['repeats'] = sorted({row['repeat'] for row in attempts})
    args.output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(result['cases'], result['identical_requests'])
