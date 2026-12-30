"""Offline public PDF trial. Keep inputs local and report only counts and hashes."""

import argparse
import hashlib
import json
import unicodedata
from io import BytesIO
from pathlib import Path

import pypdfium2 as pdf
from pydantic import ValidationError

from app.presentations.pdf_blocks import read_pdf_import
from app.presentations.source_blocks import source_text


def norm(s):
    return "".join(unicodedata.normalize("NFKC", s or "").casefold().split())


def score(doc, expected):
    tables = [(i, block.rows) for i, block in enumerate(doc.blocks) if block.kind == "table"]
    tokens = json.dumps(sorted(source_text(doc).split())).encode()
    result = dict(tables=len(tables), words_sha256=hashlib.sha256(tokens).hexdigest())
    if not expected:
        return result
    pos, rows = tables[0] if len(tables) == 1 else (-1, ())
    widths = sorted({len(row) for row in rows})
    result.update(rows=len(rows), widths=widths, width_ok=widths == [expected["cols"]])
    hits = 0
    for i, key, j, value in expected["pairs"]:
        matches = [row for row in rows if i < len(row) and norm(row[i]) == norm(key)]
        if len(matches) == 1 and j < len(matches[0]) and norm(matches[0][j]) == norm(value):
            hits += 1
    result.update(hits=hits, pairs=len(expected["pairs"]))
    for side in ("before", "after"):
        if side in expected:
            locations = [i for i, b in enumerate(doc.blocks)
                         if b.kind == "text" and norm(expected[side]) in norm(b.text)]
            result[side] = bool(rows) and len(locations) == 1 and (
                locations[0] < pos if side == "before" else locations[0] > pos)
    return result


def page_pdf(doc, index, mode):
    stream = BytesIO()
    if mode == "scan":
        page = doc[index]
        page.render(scale=3).to_pil().convert("RGB").save(stream, "PDF", resolution=216, quality=94)
    else:
        with pdf.PdfDocument.new() as out:
            out.import_pages(doc, pages=[index])
            out.save(stream)
    stream.seek(0)
    return stream


def trial(folder):
    manifest = json.loads(Path(__file__).with_suffix(".json").read_bytes())
    report = {}
    for filename, spec in manifest.items():
        path = folder / filename
        if hashlib.sha256(path.read_bytes()).hexdigest() != spec["sha256"]:
            raise ValueError(f"Different PDF: {filename}")
        with pdf.PdfDocument(path) as doc:
            for number, expected in spec["pages"].items():
                key = f"{filename}#{number}"
                report[key] = {"expected_tables": int(bool(expected))}
                for mode in ("native", "scan"):
                    stream = page_pdf(doc, int(number)-1, mode)
                    try:
                        source, missing = read_pdf_import(stream)
                        report[key][mode] = dict(score(source, expected), flagged=bool(missing))
                    except (ValueError, ValidationError, OSError) as exc:
                        report[key][mode] = {"error": type(exc).__name__}
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    print(json.dumps(trial(parser.parse_args().folder), indent=2))
