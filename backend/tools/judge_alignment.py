"""Score original and revised prompts without sending labels to the provider."""
import argparse
import json
from collections import Counter
from pathlib import Path

from tools.graph_experiment import digest
from tools.retrieval_trial import CASES
from tools.slide_judge import (
    DECOMPOSE,
    METRICS,
    PROMPT,
    make_batch,
    read,
    request,
    samples,
    validate,
)

# One or more distinguishing spans per annotation in the frozen, shuffled batch.
# Each tuple is (reason, zero-based half-open spans) in CASES issue order.
LABELS = {
    2: [('scope', [(38, 42)]), ('scope', [(62, 66)])],
    3: [('event', [(45, 51)])],
    4: [('scope', [(143, 147)]), ('scope', [(162, 166)])],
    5: [('metric', [(202, 205), (206, 209)])],
    6: [('metric', [(183, 186), (187, 190)])],
    7: [('status', [(12, 19)])],
    8: [('status', [(33, 39)]), ('status', [(40, 55)])],
    9: [('status', [(27, 34)]), ('status', [(58, 64)]), ('status', [(65, 80)])],
    12: [('metric', [(179, 182), (183, 186)])],
    13: [('status', [(15, 18)]), ('status', [(26, 29)])],
    15: [('scope', [(227, 231)]), ('scope', [(246, 250)])],
    17: [('scope', [(108, 112)]), ('scope', [(132, 136)])],
}


def aligned(text, issue, reason, spans, source):
    start = text.find(issue.fragment)
    if start < 0 or text.find(issue.fragment, start + 1) >= 0:
        return False
    return (issue.reason == reason and issue.source == source
            and all(start <= a < b <= start + len(issue.fragment) for a, b in spans))


def score(data, folder, prompt, split=False):
    targets = read(METRICS / 'retrieval-trial.json')['rows']
    baseline = read(METRICS / 'slide-judge.json')['calls']
    counts = Counter()
    details = []
    for start in range(0, len(data), 4):
        meta = read(folder / f'{start}.json')
        base, _ = make_batch(data, start)
        batch, positions = make_batch(data, start, split)
        original = baseline[start // 4]
        if (digest(request(meta['model'], base, PROMPT)) != original['request']
                or digest(request(meta['model'], batch, prompt)) != meta['request']
                or meta['state'] != 'complete'):
            raise ValueError('Different model, request or incomplete batch')
        counts.update(meta['usage'])
        raw = (folder / f'{start}.private').read_bytes()
        grouped = {x['id']: [] for x in base}
        counts['inputs'] += len(batch)
        for row in validate(raw, batch):
            i, offset = positions[row.id]
            grouped[i].extend((issue, offset) for issue in row.issues)
        for i, flags in grouped.items():
            key, text, quotes = data[i - 1]
            gold = []
            for j, case in enumerate(CASES):
                if case[:4] == key:
                    rank = targets[j]['rank']['natasha']
                    if digest(quotes[rank - 1]) != targets[j]['source_sha256']:
                        raise ValueError('Source mismatch')
                    gold.extend((code, rank) for code in case[-1])
            matched = []
            labels = zip(gold, LABELS.get(i, []), strict=True)
            for (code, rank), (reason, spans) in labels:
                if any(aligned(text, issue, reason, spans, rank) and
                       text.find(issue.fragment) >= offset for issue, offset in flags):
                    matched.append(code)
            counts['aligned_labels'] += len(matched)
            counts['aligned_fields'] += bool(matched)
            counts['flagged_problem' if gold else 'flagged_control'] += bool(flags)
            details.append(dict(id=i, field=key, expected=[c for c, _ in gold],
                                matched=matched, flags=[f.model_dump(exclude={'fragment'})
                                                        for f, _ in flags]))
    return dict(prompt=digest(prompt), counts=dict(counts), rows=details)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('coverage', 'semantic', 'original', 'revised', 'split'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    data = samples(args.coverage, args.semantic)
    print(json.dumps(dict(original=score(data, args.original, PROMPT),
                          revised=score(data, args.revised, DECOMPOSE),
                          split=score(data, args.split, DECOMPOSE, True)), indent=2))
