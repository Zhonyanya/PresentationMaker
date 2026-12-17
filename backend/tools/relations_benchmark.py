"""Aggregate relation scores and unlabelled report coverage without saving source text."""

import argparse
import json
from pathlib import Path

from presentation_ml.source_document import build_source_payload, text_blocks
from tools.extraction_acceptance import evaluate


def benchmark(fixtures: Path) -> dict:
    def read(path):
        return json.loads(path.read_text(encoding='utf-8'))

    control = read(fixtures / 'holdout/ru-v1.json')
    suites = {
        'development': [
            case for path in sorted(fixtures.glob('extraction_acceptance*ru.json'))
            for case in read(path)
        ],
        'ru-v1': control,
        'ru-v1-public-subset': [case for case in control if 'source_url' in case],
        'relations-v1': read(fixtures / 'holdout/relations-v1.json'),
        'qualitative-v1': read(fixtures / 'holdout/qualitative-v1.json'),
    }
    results = {}
    for name, cases in suites.items():
        scores = evaluate(cases)
        strict = 'qualified_prompt_facts'
        negatives = [r for case, r in zip(cases, scores['cases'], strict=True)
                     if not case['relations']]
        results[name] = {
            'cases': len(cases),
            'micro': {key: counts for key, counts in scores['micro'].items() if key != 'entities'},
            'qualified_by_type': scores['by_type'][strict],
            'negative_cases': len(negatives),
            'negative_cases_with_predictions': sum(bool(r[strict]['fp']) for r in negatives),
        }
    sizes = [
        len(build_source_payload(text_blocks(case['text']), include_entities=True)['source_facts'])
        for case in read(fixtures / 'ml_quality_cases.json')
    ]
    results['unlabelled_reports'] = {
        'cases': len(sizes), 'with_facts': sum(bool(size) for size in sizes), 'facts': sum(sizes),
    }
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fixtures', type=Path, default=Path('tests/fixtures'))
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    report = benchmark(args.fixtures)
    data = json.dumps(report, indent=2, ensure_ascii=False)
    args.output.write_text(data + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
