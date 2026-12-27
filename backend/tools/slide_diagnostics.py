"""Replay archived presentation reviews locally. No provider or raw slide output."""
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from app.presentations.source_blocks import SOURCE_ADAPTER, source_text
from presentation_ml import _fit_generation_budget, _normalize, _promote_final_block
from presentation_ml.source_document import source_digest, text_blocks
from presentation_ml.verification import verify_document
from tools.graph_experiment import digest

METRICS = Path(__file__).resolve().parents[2] / 'docs' / 'metrics'
POLICIES = {
    'contradiction': {'CONTRADICTED'},
    'specific': {'CONTRADICTED', 'INSUFFICIENT_EVIDENCE'},
    'any_uncertainty': {'CONTRADICTED', 'INSUFFICIENT_EVIDENCE', 'UNVERIFIED'},
}


def read(path):
    return json.loads(path.read_bytes())


def archived(first, second):
    semantic = read(METRICS / 'semantic-extraction.json')
    generation = read(METRICS / 'coverage-trial.json')['generation']
    raw = (first / 'labels.json').read_bytes()
    if hashlib.sha256(raw).hexdigest() != semantic['protocol']['prior_source_pack_sha256']:
        raise ValueError('Different source pack')
    sources = {c['id']: text_blocks(source_text(SOURCE_ADAPTER.validate_python(c['source'])))
               for c in json.loads(raw)}
    reviews = {(d['id'], d['mode']): d for d in generation['decks']}
    for i in range(len(generation['decks'])):
        base = first / 'live2' / str(i)
        receipt = read(base.with_suffix('.end'))
        key = receipt['id'], receipt['mode']
        review = reviews.pop(key)
        if receipt['hash'] != review['hash']:
            raise ValueError('Request mismatch')
        yield key, sources[key[0]], read(base.with_suffix('.deck')), review, None
    for version, folder in [('semantic-v1', 'live'), ('semantic-v2', 'indexed')]:
        for d in semantic[version]['documents']:
            if d['reused'] or d['state'] != 'complete':
                continue
            key = d['id']
            if d['source_sha256'] != source_digest(sources[key]).hex():
                raise ValueError('Source mismatch')
            deck = read(second / folder / f'{key}.deck')
            yield (key, version), sources[key], deck, d['review'], d['checks']


def assess(slides, review, checks):
    ids = [s['id'] for s in slides]
    issues = review['issues_by_slide']
    counts = review['claims_by_slide']
    if (len(set(ids)) != len(counts) or len(ids) != len(counts)
            or set(issues) - {str(i + 1) for i in range(len(ids))}
            or sum(counts) != review['claims']
            or sum(map(len, issues.values())) != review['unsupported']):
        raise ValueError('Bad slide mapping')
    by_slide = {sid: Counter() for sid in ids}
    reasons = {sid: Counter() for sid in ids}
    for check in checks:
        by_slide[check.slide_id][check.verdict] += 1
        reasons[check.slide_id][check.reason] += 1
    return [dict(slide=i, claims=n, issues=issues.get(str(i), []), checks=by_slide[sid],
                 reasons=reasons[sid])
            for i, (sid, n) in enumerate(zip(ids, counts, strict=True), 1)]


def summarize(rows):
    policies = {}
    for name, signals in POLICIES.items():
        flagged = [r for r in rows if signals.intersection(r['checks'])]
        policies[name] = dict(flagged=len(flagged),
                              with_issues=sum(bool(r['issues']) for r in flagged),
                              issues_on_flagged=sum(len(r['issues']) for r in flagged))
    headings = [r for r in rows if 'heading_status' in r['reasons']]
    policies['heading_status'] = dict(flagged=len(headings),
                                      with_issues=sum(bool(r['issues']) for r in headings),
                                      issues_on_flagged=sum(len(r['issues']) for r in headings))
    return dict(slides=len(rows), claims=sum(r['claims'] for r in rows),
                with_issues=sum(bool(r['issues']) for r in rows),
                issues=Counter(x for r in rows for x in r['issues']),
                reasons=sum((Counter(r['reasons']) for r in rows), Counter()),
                verdicts=sum((Counter(r['checks']) for r in rows), Counter()), policies=policies)


def replay(first, second):
    decks = []
    seen = set()
    for (key, mode), source, raw, review, original in archived(first, second):
        fingerprint = digest(raw)
        if fingerprint in seen or len(raw['slides']) != 6:
            raise ValueError('Duplicate or unexpected slide count')
        seen.add(fingerprint)
        # Review labels refer to the archived positions, before automatic layout changes.
        deck = dict(raw, slides=[dict(s, id=str(i)) for i, s in enumerate(raw['slides'], 1)])
        checks = verify_document(source, deck)
        normalized = _normalize(raw, True)
        if len(normalized['slides']) > 6 and raw['slides'][-1]['layout'] != 'closing':
            normalized = _promote_final_block(normalized, None)
        final = _normalize(_fit_generation_budget(normalized, 6), True)
        final_counts = Counter(c.verdict for c in verify_document(source, final))
        if original is not None and final_counts != original:
            raise ValueError('Historical check count mismatch')
        decks.append(dict(id=key, mode=mode, deck_sha256=fingerprint,
                          historical_checks=original, normalized_checks=final_counts,
                          rows=assess(deck['slides'], review, checks)))
    return dict(summary=summarize([r for d in decks for r in d['rows']]), decks=decks)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('coverage', type=Path)
    parser.add_argument('semantic', type=Path)
    args = parser.parse_args()
    print(json.dumps(replay(args.coverage, args.semantic), indent=2))
