"""Summarize offline analysis of an extraction corpus without printing source text."""

import argparse
import json
from collections import Counter
from pathlib import Path

from app.presentations.source_blocks import SOURCE_ADAPTER, TextBlock
from presentation_ml.extraction.linguistic import analyze_source


def summarize(cases):
    if not isinstance(cases, list) or not cases or any(
        not isinstance(case, dict) or not isinstance(case.get('id'), str)
        or not case['id'].strip() or ('source' in case) == ('pages' in case)
        for case in cases
    ):
        raise ValueError('Each case requires an ID and either pages or a source')
    if len({case['id'] for case in cases}) != len(cases):
        raise ValueError('Expected a nonempty corpus with unique case IDs')
    issues = Counter()
    blocks = analyzed = tokens = 0
    for case in cases:
        if 'source' in case:
            raw = case['source']
        else:
            if not isinstance(case['pages'], list):
                raise ValueError('Expected a list of pages')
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
    try:
        report = summarize(json.loads(args.cases.read_text(encoding='utf-8-sig')))
    except (OSError, ValueError, RecursionError):
        # Pydantic error details can include the original source or a private path.
        parser.error('Invalid or unreadable corpus')
    print(json.dumps(report))


if __name__ == '__main__':
    main()
