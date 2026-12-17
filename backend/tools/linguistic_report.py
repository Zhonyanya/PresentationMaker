"""Summarize offline analysis of an extraction corpus without printing source text."""

import argparse
import json
from collections import Counter
from pathlib import Path

from app.presentations.source_blocks import SOURCE_ADAPTER, TextBlock
from presentation_ml.extraction.linguistic import analyze_source


def summarize(cases):
    if not cases or len({case['id'] for case in cases}) != len(cases):
        raise ValueError('Expected a nonempty corpus with unique case IDs')
    issues = Counter()
    blocks = analyzed = tokens = 0
    for case in cases:
        raw = case.get('source')
        if raw is None:
            raw = {'blocks': [
                {'id': f'p{n}', 'kind': 'text', 'text': text, 'page': n}
                for n, text in enumerate(case['pages'], 1)
            ]}
        source = SOURCE_ADAPTER.validate_python(raw)
        blocks += sum(isinstance(b, TextBlock) for b in source.blocks)
        for sent in analyze_source(source):
            if sent.issue:
                issues[sent.issue] += 1
            else:
                analyzed += 1
                tokens += len(sent.tokens)
    return {'cases': len(cases), 'text_blocks': blocks, 'analyzed': analyzed,
            'tokens': tokens, 'issues': dict(issues)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cases', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(summarize(json.loads(args.cases.read_text(encoding='utf-8-sig')))))


if __name__ == '__main__':
    main()
