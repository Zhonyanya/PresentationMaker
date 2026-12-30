"""Replay a synthetic control and previously used OCR power rows without an LLM."""

import argparse
import json
from decimal import Decimal
from pathlib import Path

from PIL import ImageFont

from app.presentations.pdf_blocks import read_pdf_import
from app.presentations.source_blocks import SourceDocument, TextBlock, source_text
from presentation_ml.extraction.quantities import extract_quantities
from tools.ocr_numbers import render


def parse(text):
    return list(extract_quantities(SourceDocument((TextBlock('q', text, 1),))))


def control(rows):
    counts = dict(positive=0, correct=0, negative=0, rejected=0, errors=[])
    for index, (raw, value, unit) in enumerate(rows, 1):
        text = f'Измерение — {raw}.'
        hits = parse(text)
        if value:
            counts['positive'] += 1
            ok = len(hits) == 1 and (
                hits[0].kind, hits[0].value, hits[0].unit, hits[0].text,
                text[hits[0].start:hits[0].stop],
            ) == ('exact', Decimal(value), unit, raw, raw)
            counts['correct'] += int(ok)
        else:
            counts['negative'] += 1
            ok = not hits
            counts['rejected'] += int(ok)
        if not ok:
            counts['errors'].append(index)
    return counts


def scan(rows, font):
    doc, missing = read_pdf_import(render(rows, ImageFont.truetype(str(font), 42)))
    return [] if missing else [line for line in source_text(doc).splitlines() if line.strip()]


def scanned(rows, lines):
    # First page of the pre-existing OCR control. Include unsupported units.
    expected = ('100', '1000', '0.01', '0.001', '200', '3000', '0.04', '0.005')
    result = {'rows': len(rows), 'correct': 0, 'wrong': 0, 'absent': 0}
    for row, value in zip(rows, expected, strict=True):
        label, unit = row.split()[0], row.split()[-1]
        hits = [q for line in lines if line.startswith(label + ' ') for q in parse(line)]
        if not hits:
            result['absent'] += 1
        elif len(hits) == 1 and (hits[0].value, hits[0].unit, hits[0].kind) == (
            Decimal(value), unit, 'exact',
        ):
            result['correct'] += 1
        else:
            result['wrong'] += 1
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fonts', nargs='+', type=Path)
    args = parser.parse_args()
    base = Path(__file__).parent
    rows = json.loads((base / 'scientific_control.json').read_bytes())
    original = json.loads((base / 'ocr_control.json').read_bytes())[:8]
    saved = json.loads((base / 'scientific_scans.json').read_bytes())
    print(json.dumps({
        'control': control(rows),
        'frozen_ocr': {name: scanned(original, lines) for name, lines in saved.items()},
        'fresh_ocr': {f.name: scanned(original, scan(original, f)) for f in args.fonts or []},
    }, indent=2))
