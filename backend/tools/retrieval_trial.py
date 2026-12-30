"""Replay preassigned source sentence targets for reviewed slide fields."""
import argparse
import json
from pathlib import Path

from presentation_ml.retrieval import METHODS, EvidenceIndex
from presentation_ml.verification import _fields
from tools.graph_experiment import digest
from tools.slide_diagnostics import METRICS, archived, read

# Archived deck, one-based slide, full field, one-based source segment, review codes.
EXPENSES = ('expense_exclusions_current', 'expense_exclusions_prior')
DEBT = ('debt_without_net',)
FORECAST = ('forecast_growth_as_observation', 'forecast_level_as_observation')
HOLDING = ('future_holding_without_status',)
LEGAL = ('future_legal_separation_without_status', 'future_management_without_status')
CASES = (
    ('r2', 'natasha', 5, 'body', 12, EXPENSES),
    ('r2', 'natasha', 6, 'body', 16, DEBT),
    ('r2', 'graph', 3, 'bullets[3]', 12, EXPENSES),
    ('r2', 'semantic-v1', 4, 'subtitle', 12, EXPENSES),
    ('r2', 'semantic-v1', 5, 'subtitle', 16, DEBT),
    ('r2', 'semantic-v2', 5, 'body', 12, EXPENSES),
    ('r2', 'semantic-v2', 6, 'body', 16, DEBT),
    ('r8', 'graph', 5, 'bullets[1]', 5, FORECAST),
    ('r8', 'graph', 6, 'bullets[2]', 10, HOLDING),
    ('r8', 'graph', 6, 'bullets[2]', 11, LEGAL),
    ('r8', 'semantic-v1', 6, 'bullets[0]', 10, HOLDING),
    ('r8', 'semantic-v1', 6, 'bullets[1]', 11, LEGAL),
    ('r12', 'graph', 5, 'bullets[3]', 16, ('construction_vs_launch_date',)),
    ('r2', 'graph', 3, 'bullets[0]', 4, ()),
    ('r5', 'natasha', 3, 'body', 3, ()),
    ('r7', 'natasha', 3, 'bullets[2]', 5, ()),
    ('r8', 'graph', 6, 'bullets[0]', 8, ()),
    ('r12', 'graph', 5, 'bullets[0]', 14, ()),
)


def hits(rows):
    return {m: [sum(0 < r['rank'][m] <= k for r in rows) for k in (1, 3, 5)] for m in METHODS}


def evaluate(first, second):
    manifest = read(METRICS / 'slide-diagnostics.json')['decks']
    hashes = {(d['id'], d['mode']): d['deck_sha256'] for d in manifest}
    decks, indexes, answers = {}, {}, {}
    pending = set()
    for key, source, deck, review, _ in archived(first, second):
        if digest(deck) != hashes[key]:
            raise ValueError('Different archived slides')
        decks[key] = deck
        if key[0] not in indexes:
            indexes[key[0]] = EvidenceIndex(source)
        for slide, issues in review['issues_by_slide'].items():
            pending.update((key, int(slide), issue) for issue in issues)
    full = {}
    for key, deck in decks.items():
        for n, name, candidates in indexes[key[0]].for_slides(deck):
            full[key, n, name] = [hit.passage for hit in candidates]
    rows = []
    for doc, mode, slide, field, target, issues in CASES:
        key = doc, mode
        for issue in issues:
            pending.remove((key, slide, issue))
        index = indexes[doc]
        text = dict(_fields(decks[key]['slides'][slide - 1]))[field]
        address = key, slide, field
        if address not in answers:
            answers[address] = {
                m: [index.passages.index(h.passage) + 1 for h in index.search(text, method=m)]
                for m in METHODS
            }
        ranks = {m: ids.index(target) + 1 if target in ids else 0
                 for m, ids in answers[address].items()}
        found = index.passages[target - 1] in full[address]
        if found != (0 < ranks['natasha'] <= 3):
            raise ValueError('Full replay and individual query disagree')
        rows.append(dict(doc=doc, mode=mode, slide=slide, field=field, target=target,
                         source_sha256=digest(index.passages[target - 1].text),
                         issues=issues, rank=ranks))
    if pending:
        raise ValueError('Missing review codes')
    archive = dict(decks=len(decks), slides=sum(len(d['slides']) for d in decks.values()),
                   fields=len(full), with_candidates=sum(map(bool, full.values())))
    return dict(archive=archive, fields=len(answers), issues=hits([r for r in rows if r['issues']]),
                controls=hits([r for r in rows if not r['issues']]), rows=rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('coverage', type=Path)
    parser.add_argument('semantic', type=Path)
    args = parser.parse_args()
    print(json.dumps(evaluate(args.coverage, args.semantic), indent=2))
