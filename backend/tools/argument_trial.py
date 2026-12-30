"""Offline paired evaluation. Grades are supplied separately from validator output."""
import re
from collections import Counter

from presentation_ml.extraction.semantic import argument_request, validate_arguments, validate_v3
from tools.graph_experiment import digest


def score(source, body, grades):
    catalog = {s['id']: s['text'] for s in argument_request(source)['payload']['sentences']}
    legacy = dict(version='semantic-v2', facts=[
        {k: v for k, v in row.items() if k not in ('owner', 'owner_sentence', 'period_sentence')}
        for row in body['facts']
    ])
    baseline = validate_v3(source, legacy)
    current = validate_arguments(source, body, explicit=True)
    stats = Counter()
    rows = []
    for row, grade, old, new in zip(body['facts'], grades, baseline.decisions,
                                    current.decisions, strict=True):
        if grade not in {'D', 'C', 'P', 'W'}:
            raise ValueError('unknown grade')
        good = grade in ('D', 'C')
        stats['candidates'] += 1
        stats['supported'] += int(good)
        stats['sentence_in_catalog'] += int(row['sentence'] in catalog)
        if row['value']:
            stats['with_number'] += 1
            number = re.search(r'\d+(?:[.,]\d+)?', row['value'])
            numbers = re.findall(r'\d+(?:[.,]\d+)?', catalog.get(row['sentence'], ''))
            if number and number[0].replace(',', '.') in [n.replace(',', '.') for n in numbers]:
                stats['number_in_sentence'] += 1
        for field in ('period', 'owner'):
            if not row[field]:
                continue
            stats[field] += 1
            pointer = row[field + '_sentence']
            if pointer in catalog:
                stats[field + '_addressed'] += 1
                stats[field + '_literal'] += int(row[field] in catalog[pointer])
                stats[field + '_local'] += int(pointer == row['sentence'])
        for prefix, decision in [('without_links_', old), ('', new)]:
            stats[prefix + decision.verdict] += 1
            if good:
                stats[prefix + 'supported_' + decision.verdict] += 1
        stats['reason_' + new.reason] += 1
        rows.append(dict(candidate_sha256=digest(row), grade=grade, reason=new.reason,
                         verdict=new.verdict, without_links=old.verdict))
    return dict(counts=dict(stats), rows=rows)
