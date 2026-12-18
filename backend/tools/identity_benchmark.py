"""Score canonical actors and conflict groups without retaining source text."""

import argparse
import json
from collections import Counter
from pathlib import Path

from presentation_ml.source_document import build_source_payload, text_blocks
from tools.extraction_acceptance import metrics


def benchmark(path):
    data = json.loads(path.read_text(encoding='utf-8'))
    result = {}
    for task, cases in data.items():
        tp = fp = fn = rejected = negatives = 0
        for case in cases:
            packet = build_source_payload(text_blocks(case['text']))
            if task == 'refs':
                expected = [case['expected']] if case['expected'] else []
                observed = [f['subject'] for f in packet['source_facts']
                            if f['target'] == 'Мост' and '«' in f['subject']]
            else:
                expected = case['expected']
                observed = [g['kind'] for g in packet.get('source_conflicts', [])]
            gold, found = Counter(expected), Counter(observed)
            tp += (gold & found).total()
            fp += (found - gold).total()
            fn += (gold - found).total()
            negatives += not expected
            rejected += not expected and not observed
        result[task] = dict(cases=len(cases), tp=tp, fp=fp, fn=fn, negatives=negatives,
                            correct_rejections=rejected, **metrics(tp, fp, fn))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    scores = benchmark(Path('tests/fixtures/holdout/identity-v1.json'))
    args.output.write_text(json.dumps(scores, indent=2) + '\\n', encoding='utf-8')
    print(scores)
