"""Measure partial target coverage in frozen documents without exporting their text."""
import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

from app.presentations.source_blocks import (
    SOURCE_ADAPTER,
    SourceDocument,
    TableBlock,
    TextBlock,
    source_text,
)
from presentation_ml.extraction.linguistic import analyze_source
from presentation_ml.extraction.relations import _CANDIDATE, _PLAN_TIME, _TIME, extract_relations
from presentation_ml.extraction.report_relations import ReportContext
from presentation_ml.knowledge_graph import ReportText, _sentences, build_knowledge_graph
from presentation_ml.source_document import evidence_payload, prepare_evidence
from presentation_ml.verification import verify_document

ALERTS = {'CONTRADICTED', 'INSUFFICIENT_EVIDENCE'}


def diagnose_sentence(text: str) -> str:
    """Probe only the dated route on an isolated sentence, without graph context."""
    if not text.strip() or len(text) > 800 or '?' in text:
        return 'skipped'
    if not _CANDIDATE.search(text):
        return 'no_trigger'
    text = ' '.join(text.split())
    if not (_TIME.search(text) or _PLAN_TIME.match(text)):
        return 'no_period'
    parsed = tuple(analyze_source(SourceDocument((TextBlock('sentence', text),))))
    if len(parsed) != 1:
        return 'skipped'
    sentence, = parsed
    if sentence.issue:
        return 'invalid_tree' if sentence.issue == 'invalid_tree' else 'skipped'
    root = next(t for t in sentence.tokens if t.head is None)
    subjects = [t for t in sentence.tokens if t.head == root.id and t.relation == 'nsubj']
    if len(subjects) != 1:
        return 'ambiguous_subject'
    return 'parsed' if extract_relations(text) else 'unmatched_arguments'


def load_cases(path: Path, digest: str):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError('Document pack checksum mismatch')
    return json.loads(data)


def _norm(s):
    return ' '.join(s.casefold().replace('ё', 'е').split())


def _contains(text, term):
    term = _norm(term)
    if term[0].isdigit():
        # A marker of 8 must not match 18 or 8.5. Allow sentence-final punctuation.
        return bool(re.search(r'(?<!\d)(?<!\d[.,])' + re.escape(term) + r'(?!\d|[.,]\d)', text))
    return term in text


def matches(target, fact):
    """Necessary markers in one relation, never in the raw quotation or table context."""
    if target['status'] != fact['status'] or target['relation'] != fact['relation']:
        return False
    if target.get('page') != fact.get('page'):
        return False
    fields = fact['qualifiers']
    if (fields.get('negated') == 'true') != target.get('negated', False):
        return False
    content = _norm(' '.join([fact['subject'], fact['target'], fact.get('verb') or '',
                             *(v for k, v in fields.items() if k not in ('row', 'table'))]))
    return all(_contains(content, term) for term in target['terms'])


def verdict(states):
    for status in ('CONTRADICTED', 'INSUFFICIENT_EVIDENCE', 'UNVERIFIED', 'SUPPORTED'):
        if status in states:
            return status
    return 'UNVERIFIED'


def _address(block, fact):
    a = fact['source']
    if not block or block.page != a.get('page'):
        return False
    if isinstance(block, TableBlock):
        row = a.get('row', 0)
        return (1 <= row <= len(block.rows) and list(block.rows[row - 1]) == fact['source_row']
                and 1 <= a.get('column', 1) <= len(block.rows[row - 1]))
    quote = fact.get('quote')
    if not quote or not hasattr(block, 'text'):
        return False
    if 'start' in a:
        return (0 <= a['start'] < a['stop'] <= len(block.text)
                and block.text[a['start']:a['stop']] == quote)
    return _norm(block.text).count(_norm(quote)) == 1


def _edges(graph):
    return [dict(subject=graph.nodes[e.subject].name, target=graph.nodes[e.target].name,
                 relation=e.relation, status=e.status, page=e.page, verb=e.verb,
                 qualifiers=dict(e.qualifiers)) for e in graph.edges]


def _sentences_with_context(doc):
    context = ReportContext()
    for block in doc.blocks:
        if isinstance(block, TextBlock):
            page = ReportText(block.page, block.text, block.id)
            for _, sentence in _sentences(page):
                yield block.page, sentence, _norm(sentence), context.allows(sentence)


def measure(case):
    doc = SOURCE_ADAPTER.validate_python(case['source'])
    blocks = {b.id: b for b in doc.blocks}
    graph, evidence = prepare_evidence(doc, limit=12)
    payload = evidence_payload(doc, graph, evidence, include_entities=True)
    facts = payload['source_facts']
    edges = _edges(graph)
    packet = [dict(f, page=f['source'].get('page')) for f in facts]
    results = {}
    sentences = list(_sentences_with_context(doc))
    # One occurrence may contain several targets. Equal text at two addresses
    # still represents two occurrences.
    probes = {}
    by_target = {}
    for target in case['targets']:
        view = SourceDocument(tuple(b for b in doc.blocks if b.page == target.get('page')))
        text = _norm(source_text(view))
        together = []
        reasons = Counter()
        for i, (page, raw, norm, allowed) in enumerate(sentences):
            if page != target.get('page') or not all(
                _contains(norm, marker) for marker in target['markers']
            ):
                continue
            together.append((page, raw, allowed))
            if allowed:
                if i not in probes:
                    probes[i] = diagnose_sentence(' '.join(raw.split()))
                reasons[probes[i]] += 1
        by_target[target['key']] = dict(reasons)
        # Probe just the dated numeric route. Other extraction paths bypass both gates.
        numeric = [' '.join(raw.split()) for _, raw, allowed in together
                   if allowed and len(' '.join(raw.split())) <= 800 and '?' not in raw
                   and _CANDIDATE.search(raw)]
        # A diagnostic only. Never feed an isolated quote back into the document graph.
        isolated = (build_knowledge_graph([ReportText(page, raw, 'probe')])
                    for page, raw, _ in together)
        results[target['key']] = {
            'visible': all(_contains(text, marker) for marker in target['markers']),
            'together': bool(together),
            'allowed': any(allowed for _, _, allowed in together),
            'numeric_candidate': bool(numeric),
            'dated_candidate': any(_TIME.search(s) or _PLAN_TIME.match(s) for s in numeric),
            'isolated_hits': any(matches(target, f) for g in isolated for f in _edges(g)),
            'graph_hits': any(matches(target, f) for f in edges),
            'packet_hits': any(matches(target, f) for f in packet),
        }

    def check(field):
        slide = {'id': 'case', 'body': case[field]}
        checks = verify_document(doc, {'slides': [slide]}, graph=graph)
        return verdict([c.verdict for c in checks])

    control, change = check('control'), check('claim')
    counts = dict(
        documents=1, blocks=len(blocks), characters=len(source_text(doc)),
        mentions=len(graph.mentions), entity_hints=len(payload.get('source_entities', [])),
        edges=len(edges), facts=len(facts), with_facts=int(bool(facts)),
        addressed=sum(_address(blocks.get(f['source']['block_id']), f) for f in facts),
        with_hits=int(any(t['packet_hits'] for t in results.values())),
        targets=len(results), controls_supported=int(control == 'SUPPORTED'),
        false_alarms=int(control in ALERTS), changes_detected=int(change in ALERTS),
        changes_supported=int(change == 'SUPPORTED'),
        pairs_resolved=int(control == 'SUPPORTED' and change == case['expected']),
        correct_diagnoses=int(change == case['expected']),
        unverified_controls=int(control == 'UNVERIFIED'),
        unverified_changes=int(change == 'UNVERIFIED'),
    )
    for field in next(iter(results.values())):
        counts[field] = sum(t[field] for t in results.values())
    return dict(counts=counts, targets=results, control=control, change=change,
                reasons=dict(Counter(probes.values())), reasons_by_target=by_target,
                relations=dict(Counter(f['relation'] for f in facts)))


def benchmark(cases):
    if not cases or any(len({c[k] for c in cases}) != len(cases) for k in ('id', 'sha256')):
        raise ValueError('Expected unique document IDs and hashes')
    for case in cases:
        keys = [t['key'] for t in case['targets']]
        if (not keys or len(keys) != len(set(keys)) or case['control'] == case['claim']
                or case['expected'] not in ALERTS
                or any(not re.fullmatch('[a-z0-9_-]{1,48}', k) for k in [case['id'], *keys])
                or any(not t[name] or not all(v.strip() for v in t[name])
                       for t in case['targets'] for name in ('terms', 'markers'))):
            raise ValueError('Invalid targets or paired claims')
    rows = {case['id']: measure(case) for case in cases}
    counts = Counter()
    reasons = Counter()
    for row in rows.values():
        counts.update(row['counts'])
        reasons.update(row['reasons'])
    return {'total': dict(counts), 'cases': rows, 'reasons': dict(reasons)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cases', type=Path, required=True)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = benchmark(load_cases(args.cases, args.sha256))
    result['input_sha256'] = args.sha256
    args.output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf8')
    print(result['total'])


if __name__ == '__main__':
    main()
