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
        # A normalised space can also be the thousands separator in 8 000.
        left = r'(?<!\d )' if re.match(r'\d{3}(?!\d)', term) else ''
        right = r'(?! \d{3}(?!\d))' if term[-1].isdigit() else ''
        pattern = left + r'(?<!\d)(?<!\d[.,])' + re.escape(term) + r'(?!\d|[.,]\d)' + right
        return bool(re.search(pattern, text))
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
    parts = [_norm(v) for k, v in fields.items() if k not in ('row', 'table')]
    content = _norm(' '.join([fact['subject'], fact['target'], fact.get('verb') or '', *parts]))
    return all(any(_contains(part, term) for part in parts)
               if re.fullmatch(r'\d[\d\s.,]*', term) else _contains(content, term)
               for term in target['terms'])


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


def review_precision(labels: list[bool]) -> float | None:
    if any(type(label) is not bool for label in labels):
        raise ValueError('Expected boolean review labels')
    return sum(labels) / len(labels) if labels else None


def _digest(value):
    data = json.dumps(value, sort_keys=True, separators=(',', ':')).encode()
    return hashlib.sha256(data).hexdigest()


def _review_index(case, packet, index):
    # Positional fact IDs can recur after edits or across versions.
    source_hash = _digest(case['source'])
    for fact in packet:
        key = case['id'], fact['id']
        if key in index:
            raise ValueError('Duplicate packet fact')
        targets = {t['key'] for t in case['targets'] if matches(t, fact)}
        index[key] = (_digest([source_hash, fact]), targets)


def _audit(index, reviews):
    if not isinstance(reviews, list):
        raise ValueError('Expected a list of reviews')
    labels = {}
    fields = {'document_id', 'fact_id', 'digest', 'supported'}
    for row in reviews:
        if not isinstance(row, dict) or set(row) != fields:
            raise ValueError('Invalid review fields')
        key = row['document_id'], row['fact_id']
        if (not all(isinstance(part, str) for part in key) or key not in index
                or key in labels or index[key][0] != row['digest']):
            raise ValueError('Unknown, duplicate or stale review')
        label = row['supported']
        if label is not None and type(label) is not bool:
            raise ValueError('Expected a boolean review or null')
        labels[key] = label
    done = [label for label in labels.values() if label is not None]
    result = dict(status='incomplete', reviewed=len(done), facts=len(index), supported=sum(done),
                  precision=None, confirmed_targets=None, confirmed_documents=None)
    if len(done) == len(index):
        hits = {(key[0], target) for key in index if labels[key] for target in index[key][1]}
        result.update(status='complete' if index else 'empty', precision=review_precision(done),
                      confirmed_targets=len(hits),
                      confirmed_documents=len({doc for doc, _ in hits}))
    return result


def measure(case, *, review_index=None):
    doc = SOURCE_ADAPTER.validate_python(case['source'])
    blocks = {b.id: b for b in doc.blocks}
    graph, evidence = prepare_evidence(doc, limit=12)
    payload = evidence_payload(doc, graph, evidence, include_entities=True)
    facts = payload['source_facts']
    edges = _edges(graph)
    packet = [dict(f, page=f['source'].get('page')) for f in facts]
    if review_index is not None:
        _review_index(case, packet, review_index)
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


def benchmark(cases, *, reviews=None, template=None):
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
    index = {} if reviews is not None or template is not None else None
    rows = {case['id']: measure(case, review_index=index) for case in cases}
    counts = Counter()
    reasons = Counter()
    for row in rows.values():
        counts.update(row['counts'])
        reasons.update(row['reasons'])
    report = {'total': dict(counts), 'cases': rows, 'reasons': dict(reasons)}
    if template is not None:
        template.extend(dict(document_id=doc, fact_id=fact, digest=digest, supported=None)
                        for (doc, fact), (digest, _) in index.items())
    if reviews is not None:
        report['audit'] = _audit(index, reviews)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cases', type=Path, required=True)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--output', type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--review-template', type=Path, help='Create a text-free checklist')
    mode.add_argument('--reviews', type=Path, help='Score the completed local checklist')
    args = parser.parse_args()
    files = (args.cases, args.output, args.review_template, args.reviews)
    paths = [p.resolve() for p in files if p]
    if len(set(paths)) != len(paths):
        parser.error('Use separate paths for documents, results and reviews')
    template = [] if args.review_template else None
    reviews = json.loads(args.reviews.read_bytes()) if args.reviews else None
    if args.reviews and not isinstance(reviews, list):
        parser.error('Expected a list of reviews')
    result = benchmark(load_cases(args.cases, args.sha256), reviews=reviews, template=template)
    if args.review_template:
        with args.review_template.open('x', encoding='utf8') as file:
            json.dump(template, file, indent=2)
    result['input_sha256'] = args.sha256
    args.output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf8')
    print(result['total'])


if __name__ == '__main__':
    main()
