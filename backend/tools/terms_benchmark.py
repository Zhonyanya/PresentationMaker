"""Evaluate the frozen Russian terms corpus. Print counts only, never source text."""

import hashlib
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

from app.presentations.source_blocks import SourceDocument, TextBlock
from presentation_ml.extraction.concepts import extract_terms, rank_concepts
from presentation_ml.extraction.quantities import extract_quantities
from tools.extraction_acceptance import metrics

CASES = Path(__file__).resolve().parents[1] / 'tests/fixtures/holdout/terms-v1.json'


def _spans(text, surfaces):
    """Resolve labels in source order without reusing identical occurrences."""
    cursors = Counter()
    for surface in surfaces:
        start = text.index(surface, cursors[surface])
        cursors[surface] = start + len(surface)
        yield start, cursors[surface]


def _counts(total, gold, predictions):
    expected, actual = Counter(gold), Counter(predictions)
    common = (expected & actual).total()
    total.update(tp=common, fp=actual.total() - common, fn=expected.total() - common)


def _hits(total, keys, concepts):
    # A concept can match at most one gold mention, even if it recurs.
    remaining = set(keys)
    hits = 0
    for concept in concepts:
        matched = next(((g.start, g.stop) for g in concept.mentions
                        if (g.start, g.stop) in remaining), None)
        if matched is not None:
            remaining.remove(matched)
            hits += 1
    total.update(tp=hits, fp=len(concepts) - hits, fn=len(remaining))


def evaluate(data):
    groups, ranked, frequency, amounts = Counter(), Counter(), Counter(), Counter()
    issues = Counter()
    for case in data['documents']:
        text = case['text']
        report = extract_terms(SourceDocument((TextBlock(case['id'], text),)), limit=3)
        issues.update(item.issue for item in report.issues)
        _counts(groups, _spans(text, case['groups']),
                [(g.start, g.stop) for g in report.groups])
        keys = list(_spans(text, case['key']))
        _hits(ranked, keys, report.concepts)
        candidates = rank_concepts(report.groups, limit=max(1, len(report.groups)))
        baseline = sorted(candidates, key=lambda c: (-len(c.mentions), c.mentions[0].start))
        _hits(frequency, keys, baseline[:3])

    for case in data['measurements']:
        text = case['text']
        spans = _spans(text, (label[0] for label in case['gold']))
        gold = [
            (*span, Decimal(value), Decimal(upper) if upper is not None else None, unit, kind)
            for span, (_, value, upper, unit, kind) in zip(spans, case['gold'], strict=True)
        ]
        observed = [
            (q.start, q.stop, q.value, q.upper, q.unit, q.kind)
            for q in extract_quantities(SourceDocument((TextBlock(case['id'], text),)))
        ]
        _counts(amounts, gold, observed)

    scores = {'groups': groups, 'concepts_at_3': ranked, 'frequency_at_3': frequency,
              'quantities': amounts}
    return {'documents': len(data['documents']), 'measurements': len(data['measurements']),
            'issues': dict(issues),
            **{name: {**counts, **metrics(**counts)} for name, counts in scores.items()}}


def main():
    data = json.loads(CASES.read_text(encoding='utf-8'))
    canonical = json.dumps(data, sort_keys=True, ensure_ascii=False).encode()
    digest = hashlib.sha256(canonical).hexdigest()
    if digest != CASES.with_suffix('.sha256').read_text(encoding='ascii').strip():
        raise SystemExit('Corpus checksum mismatch')
    print(json.dumps({'sha256': digest, **evaluate(data)}, indent=2))


if __name__ == '__main__':
    main()
