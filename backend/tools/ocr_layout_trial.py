"""Synthetic raster layout diagnostics. No user documents or model calls."""

import argparse
import hashlib
import json
import subprocess
from collections import Counter
from io import BytesIO
from itertools import pairwise
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont
from pydantic import ValidationError

from app.presentations import pdf_ocr
from app.presentations.pdf_blocks import read_pdf_import
from app.presentations.pdf_ocr import _render_page
from app.presentations.pdf_raster_tables import raster_grids
from app.presentations.source_blocks import source_text

LINES = (
    "Красная роза цветёт.", "Синий кит плывёт.", "Зелёный лес шумит.",
    "Белый снег тает.", "Чёрный кот спит.", "Жёлтый лист падает.",
)
ROWS = (
    ("Город", "Объём", "Регион"), ("Казань", "1250", "Восток"),
    ("Самара", "3400", "Центр"), ("Москва", "5670", "Запад"),
)


def words(expected, actual):
    want, got = Counter(expected.split()), Counter(actual.split())
    return dict(found=(want & got).total(), expected=want.total(), extra=(got - want).total())


def order(lines, actual):
    text = " " + " ".join(actual.split()) + " "
    pos = []
    for line in lines:
        needle = " " + line + " "
        first = text.find(needle)
        pos.append(first if first >= 0 and first == text.rfind(needle) else None)
    pairs = sum(a is not None and b == a + len(line) + 1
                for line, (a, b) in zip(lines[:-1], pairwise(pos), strict=True))
    return dict(words=words(" ".join(lines), text), intact=len(lines)-pos.count(None),
                neighbors=pairs, pairs=len(lines)-1,
                order=[i+1 for _, i in sorted((p, i) for i, p in enumerate(pos) if p is not None)])


def cells(rows, tables, text):
    got = tables[0] if len(tables) == 1 else ()
    exact = 0
    expected = []
    for i, row in enumerate(rows):
        for j, value in enumerate(row):
            if value is not None:
                expected.append(value)
                if i < len(got) and j < len(got[i]):
                    exact += " ".join((got[i][j] or "").split()) == " ".join(value.split())
    shape = list(map(len, got))
    return dict(words=words(" ".join(expected), text), tables=len(tables), shape=shape,
                cells=exact, total=len(expected), complete=(
                    shape == list(map(len, rows)) and exact == len(expected)
                    and all(got[i][j] is None for i, row in enumerate(rows)
                            for j, v in enumerate(row) if v is None)
                ))


def layouts(font):
    for name in ("closed", "merged_blank", "wrapped", "horizontal", "borderless"):
        rows = [list(row) for row in ROWS]
        image = Image.new("RGB", (1600, 1100), "white")
        draw = ImageDraw.Draw(image)
        if name == "merged_blank":
            rows.insert(0, ["Продажи"])
            rows[2][1] = None
        if name == "wrapped":
            rows[1][0] = "Нижний\nНовгород"
        bottom = 100 + 170 * len(rows)
        if name != "borderless":
            for y in range(100, bottom+1, 170):
                draw.line((140, y, 1460, y), fill="black", width=3)
        if name not in ("horizontal", "borderless"):
            for x in range(140, 1461, 440):
                merged = name == "merged_blank" and x not in (140, 1460)
                draw.line((x, 270 if merged else 100, x, bottom), fill="black", width=3)
        for i, row in enumerate(rows):
            for j, value in enumerate(row):
                if value:
                    draw.multiline_text((180+j*440, 138+i*170), value, font=font, fill="black")
        yield name, image, rows
    for name, count in (("single", 1), ("two", 2), ("narrow", 2), ("three", 3),
                        ("fixed_narrow", 2), ("staggered", 3), ("heading", 3)):
        image = Image.new("RGB", (1600, 1100), "white")
        draw = ImageDraw.Draw(image)
        per = len(LINES)//count
        if name == "heading":
            draw.text((385, 25), "Обзор природы и окружающего мира", font=font, fill="black")
        for i, line in enumerate(LINES):
            col, row = divmod(i, per)
            x = 70 + col * (1460//count)
            if name == "narrow" and col:
                x = 76 + round(draw.textlength(LINES[row], font))
            if name == "fixed_narrow" and col:
                x = 76 + round(max(draw.textlength(s, font) for s in LINES[:per]))
            offset = 12 * col if name == "staggered" else 0
            draw.text((x, 110+row*140+offset), line, font=font, fill="black")
        yield name, image, None


def embedded_trial(font):
    results = {}
    for name in ("both", "above", "below"):
        image = Image.new("RGB", (1600, 1300), "white")
        draw = ImageDraw.Draw(image)
        for i, row in enumerate(ROWS):
            for j, word in enumerate(row):
                draw.text((180+j*440, 300+i*170), word, font=font, fill="black")
        expected = [" ".join(row) for row in ROWS]
        if name != "below":
            expected.insert(0, "Данные о продажах за год.")
            draw.text((150, 90), expected[0], font=font, fill="black")
        if name != "above":
            expected.append("В отчёте представлены три города.")
            draw.text((150, 1040), expected[-1], font=font, fill="black")
        pdf = BytesIO()
        image.save(pdf, "PDF", resolution=216, quality=94)
        pdf.seek(0)
        doc, missing = read_pdf_import(pdf)
        text = source_text(doc)
        tables = [block.rows for block in doc.blocks if block.kind == "table"]
        results[name] = dict(
            cells(ROWS, tables, text), unreadable=bool(missing),
            words=words(" ".join(expected), text),
            blocks=[b.kind for b in doc.blocks if b.kind in ("text", "table")],
            exact_text=text.split() == " ".join(expected).split(),
        )
    return results


def control_pages(font):
    data = json.loads(Path(__file__).with_name("ocr_column_control.json").read_bytes())
    for name in ("two", "three", "table", "lists", "single"):
        image = Image.new("RGB", (2000, 1150), "white")
        draw = ImageDraw.Draw(image)
        if name in ("two", "three"):
            expected = data["text"]
            n = 2 if name == "two" else 3
            length = len(expected)//n
            columns = [expected[i:i+length] for i in range(0, len(expected), length)]
            rows = zip(*columns, strict=True)
        else:
            rows = [s.split("|") for s in data[name]]
            n = len(rows[0])
            expected = [" ".join(row) for row in rows]
        for i, row in enumerate(rows):
            for j, phrase in enumerate(row):
                draw.text((50+j*(1900//n), 90+i*145), phrase, font=font, fill="black")
        yield name, image, rows if name == "table" else None, expected


def trial(font, control=False):
    result = {}
    pages = control_pages(font) if control else (
        (name, image, rows, ("Обзор природы и окружающего мира", *LINES)
         if name == "heading" else LINES) for name, image, rows in layouts(font)
    )
    for name, image, rows, expected in pages:
        pdf = BytesIO()
        image.save(pdf, "PDF", resolution=216, quality=94)
        png, _ = _render_page(pdf, 1)
        with Image.open(BytesIO(png)) as rendered:
            grids = len(raster_grids(rendered))
        pdf.seek(0)
        try:
            doc, missing = read_pdf_import(pdf)
            text = source_text(doc)
            tables = [block.rows for block in doc.blocks if block.kind == "table"]
        except ValidationError as error:
            if error.errors()[0]["type"] != "too_short":
                raise
            text, tables, missing = "", [], (1,)
        score = cells(rows, tables, text) if rows else order(expected, text)
        if control and rows:
            score.update(order(expected, text))
        if not rows:
            score["tables"] = len(tables)
        tokens = json.dumps(sorted(text.split())).encode()
        result[name] = dict(score, grids=grids, unreadable=bool(missing),
                            tokens_sha256=hashlib.sha256(tokens).hexdigest())
    return result


def paired_trial(font, control, folder, capture):
    """Only substitute the OCR engine, leaving both versions' import paths intact."""
    run = pdf_ocr._run_tesseract
    if capture:
        folder.mkdir(parents=True, exist_ok=True)

    def cached(png, segmentation, timeout, *options, **kwargs):
        key = hashlib.sha256(png + str((segmentation, options)).encode()).hexdigest()
        path = folder / (key + ".txt")
        if capture:
            original = pdf_ocr.recognized_output

            def save(image, raw, **kwargs):
                path.write_bytes(raw.encode())
                return original(image, raw, **kwargs)

            with patch.object(pdf_ocr, "recognized_output", save):
                return run(png, segmentation, timeout, *options, **kwargs)
        if not path.is_file():
            raise RuntimeError(f"No matching OCR capture for {key}")
        output = subprocess.CompletedProcess([], 0, stdout=path.read_bytes(), stderr=b"")
        with (patch.object(pdf_ocr, "_check_languages"),
              patch.object(subprocess, "run", return_value=output)):
            return run(png, segmentation, timeout, *options, **kwargs)

    with patch.object(pdf_ocr, "_run_tesseract", cached):
        return trial(font, control)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--font", required=True)
    parser.add_argument("--embedded", action="store_true")
    parser.add_argument("--control", action="store_true")
    cache = parser.add_mutually_exclusive_group()
    cache.add_argument("--capture", type=Path)
    cache.add_argument("--replay", type=Path)
    args = parser.parse_args()
    font = ImageFont.truetype(args.font, 32 if args.control else 38)
    folder = args.capture or args.replay
    if args.embedded:
        if args.control or folder:
            parser.error("--embedded requires only --font")
        print(json.dumps(embedded_trial(font), indent=2))
        raise SystemExit
    report = (paired_trial(font, args.control, folder, bool(args.capture)) if folder
              else trial(font, args.control))
    print(json.dumps(report, indent=2))
