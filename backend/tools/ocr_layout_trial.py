"""Synthetic raster layout diagnostics. No user documents or model calls."""

import argparse
import json
from collections import Counter
from io import BytesIO
from itertools import pairwise

from PIL import Image, ImageDraw, ImageFont
from pydantic import ValidationError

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
    for name, count in (("single", 1), ("two", 2), ("narrow", 2), ("three", 3)):
        image = Image.new("RGB", (1600, 1100), "white")
        draw = ImageDraw.Draw(image)
        per = len(LINES)//count
        for i, line in enumerate(LINES):
            col, row = divmod(i, per)
            x = 70 + col * (1460//count)
            if name == "narrow" and col:
                x = 76 + round(draw.textlength(LINES[row], font))
            draw.text((x, 110+row*140), line, font=font, fill="black")
        yield name, image, None


def trial(font):
    result = {}
    for name, image, rows in layouts(font):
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
        score = cells(rows, tables, text) if rows else order(LINES, text)
        result[name] = dict(score, grids=grids, unreadable=bool(missing))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--font", required=True)
    print(json.dumps(trial(ImageFont.truetype(parser.parse_args().font, 38)), indent=2))
