"""Offline, paired coverage trial. Keep case files and review decisions local."""
import argparse
import hashlib
import json
import re
from collections import Counter
from itertools import combinations
from pathlib import Path
from statistics import median
from time import perf_counter
from urllib.parse import urlsplit

from app.presentations.source_blocks import SOURCE_ADAPTER, source_text
from presentation_ml.source_document import evidence_payload, prepare_evidence, text_blocks
from tools.document_benchmark import _address, _audit, _review_index, benchmark, load_cases
from tools.graph_experiment import MODES, digest, requests_for


def fingerprint(root):
    """Cover the engine, contract code and common evaluation scripts, not caches."""
    files = [p for name in ('app', 'presentation_ml', 'tools') for p in (root / name).rglob('*')
             if p.suffix in {'.py', '.txt', '.json'} and '__pycache__' not in p.parts]
    if not files:
        raise ValueError('Missing source tree')
    return digest({p.relative_to(root).as_posix(): hashlib.sha256(
        p.read_bytes().replace(b'\r\n', b'\n')).hexdigest() for p in files})


def _url(raw):
    url = urlsplit(raw)
    if not url.hostname or url.scheme not in ('http', 'https'):
        raise ValueError('Invalid source URL')
    return url.hostname.removeprefix('www.'), url.path.rstrip('/')


def _shingles(doc):
    text = source_text(SOURCE_ADAPTER.validate_python(doc['source']))
    words = re.findall(r'\w+', text.casefold().replace('ё', 'е'))
    if len(words) < 5:
        raise ValueError('Not enough text to check for reuse')
    return set(zip(*(words[i:] for i in range(5)), strict=False))


def check_split(cases, known):
    """Check all new-new and new-known pairs before running either version."""
    if len(cases) != 12 or any(len(c['targets']) != 3 for c in cases):
        raise ValueError('Expected 12 complete documents and three targets each')
    seen = [(_url(c['url']), c['sha256'], _shingles(c)) for c in known]
    maximum = 0.
    for case in cases:
        key, raw, grams = _url(case['url']), case['sha256'], _shingles(case)
        for url, checksum, previous in seen:
            overlap = len(grams & previous) / min(len(grams), len(previous))
            if url == key or raw == checksum or overlap >= .5:
                raise ValueError('Reused document or possible reprint')
            maximum = max(maximum, overlap)
        seen.append((key, raw, grams))
    return maximum


def measure(cases, reviews=None):
    """Report counts and anonymous review IDs. Never serialize source text or prompts."""
    result = benchmark(cases)
    comparisons = Counter()
    timings = []
    index = {}
    requested = {}
    before = text_blocks('В 2020 году доход составил 10 млн рублей.')
    prepare_evidence(before, limit=12)
    for case in cases:
        doc = SOURCE_ADAPTER.validate_python(case['source'])
        start = perf_counter()
        graph, packet = prepare_evidence(doc, limit=12)
        payload = evidence_payload(doc, graph, packet, include_entities=True)
        timings.append(round(1000 * (perf_counter() - start), 1))
        facts = [dict(f, page=f['source'].get('page')) for f in payload['source_facts']]
        _review_index(case, facts, index)
        prompt = requests_for({'text': source_text(doc), 'title': case['title']}, slides=6)
        hashes = {mode: digest(prompt[mode]) for mode in MODES}
        for a, b in combinations(MODES, 2):
            comparisons[f'{a}/{b}'] += hashes[a] == hashes[b]
        requested[case['id']] = hashes
        flat = text_blocks(source_text(doc))
        blocks = {b.id: b for b in flat.blocks}
        sent = prompt['graph']['payload'].get('source_facts', [])
        result['cases'][case['id']]['prompt_addressed'] = sum(
            _address(blocks.get(f['source']['block_id']), f) for f in sent
        )
        _review_index(dict(case, id='prompt-' + case['id'], source=SOURCE_ADAPTER.dump_python(
            flat, mode='json'), targets=[]), sent, index)
    result['equal_requests'] = dict(comparisons)
    result['request_hashes'] = requested
    result['milliseconds'] = dict(median=median(timings), maximum=max(timings), total=sum(timings))
    result['reviews'] = {}
    for channel, prefix in [('packet', False), ('prompt', True)]:
        subset = {k: v for k, v in index.items() if k[0].startswith('prompt-') == prefix}
        labels = [r for r in reviews or [] if r['document_id'].startswith('prompt-') == prefix]
        result['reviews'][channel] = _audit(subset, labels)
    checklist = [dict(document_id=k[0], fact_id=k[1], digest=v[0], supported=None)
                 for k, v in index.items()]
    return result, checklist


def release(before, after):
    """Return all gates, including the abstention safeguards. Empty is never a pass."""
    base, candidate = [r['reviews']['packet'] for r in (before, after)]
    total = after['total']
    n = total['documents']
    if (before['input_sha256'] != after['input_sha256'] or n != 12 or total['targets'] != 36
            or any(r.get('max_overlap') is None or r['max_overlap'] >= .5 for r in (before, after))
            or any(r['reviews'][name]['status'] not in {'empty', 'complete'}
                   for r in (before, after) for name in ('packet', 'prompt'))):
        raise ValueError('Unmatched or incomplete acceptance trial')
    return {
        'growth': candidate['confirmed_targets'] > base['confirmed_targets'],
        'precision': candidate['precision'] is not None and candidate['precision'] >= .9,
        'no_false_support': total['changes_supported'] == 0,
        'no_more_false_alarms': total['false_alarms'] <= before['total']['false_alarms'],
        'resolved_pairs': 2 * total['pairs_resolved'] >= n,
        'documents': 2 * candidate['confirmed_documents'] >= n,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cases', type=Path, required=True)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--code', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--known', type=Path, action='append', default=[])
    parser.add_argument('--reviews', type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    if fingerprint(root) != args.code:
        parser.error('Code changed since freeze')
    cases = load_cases(args.cases, args.sha256)
    known = [c for path in args.known for c in json.loads(path.read_bytes())]
    if known and len(known) != 22:
        parser.error('Pass both development sets for acceptance')
    overlap = check_split(cases, known) if known else None
    reviews = json.loads(args.reviews.read_bytes()) if args.reviews else None
    result, checklist = measure(cases, reviews)
    result.update(input_sha256=args.sha256, code=args.code, max_overlap=overlap)
    if reviews is None:
        result['checklist'] = checklist
    with args.output.open('x', encoding='utf8') as stream:
        json.dump(result, stream, indent=2)
    print(result['total'])


if __name__ == '__main__':
    main()
