"""Synthetic numeric regression cases, no model calls or user files."""

import argparse
import json
import re
from io import BytesIO
from itertools import pairwise
from pathlib import Path
from statistics import median

from PIL import Image, ImageDraw, ImageFont
from pydantic import ValidationError

from app.presentations.pdf_blocks import read_pdf_import
from app.presentations.source_blocks import source_text
from tools.ocr_benchmark import distance

CASES = {
    "original": (
        "Размер -12,5 мм", "Объём +0,75 л", "Диаметр 3/4 дюйма", "Масштаб 1:50000",
        "Температура −8,3 °C", "Расстояние 2,4 × 10³ км",
    ),
    "temperature": (
        "Мороз −40 °C", "Нагрев 103 °C", "Комфорт 22 °C", "Кипение 100 °C", "Плавка 1064 °C",
    ),
    "powers": (
        "Частота 6,02 × 10² Гц", "Заряд 1,6 × 10⁻³ Кл", "Масштаб 10³",
        "Микроскоп 10⁻³ м", "Степень 10²",
    ),
    "area": (
        "Площадь 10² м²", "Участок 12,5 м²", "Площадка 103 м²", "Покрытие 0,75 км²",
        "Зеркало 10³ мм²",
    ),
    "controls": (
        "Длина 10 m", "Ширина 10 м", "Наклон 10°", "Высота -102 м", "Баланс −10 %",
        "Размеры 2,4 × 103 км", "Толщина 2,4 × 102 мм", "Поворот 2,4 × 10°",
    ),
}


def render(rows, font):
    image = Image.new("RGB", (1400, 1050), "white")
    draw = ImageDraw.Draw(image)
    for i, line in enumerate(rows):
        draw.text((90, 80 + i * min(145, 950 // len(rows))), line, font=font, fill="black")
    data = BytesIO()
    image.save(data, "PDF", resolution=216, quality=94)
    data.seek(0)
    return data


def comparable(line):
    # Equivalent typography only. Preserve signs, case, decimal marks and powers.
    return re.sub(r"(?<=\d) [хx] (?=\d)", " × ", line.replace("°С", "°C").replace("−", "-"))


def score(rows, text):
    lines = [" ".join(line.split()) for line in text.splitlines() if line.strip()]
    labels = [line.split()[0] for line in lines]
    expected = [line.split()[0] for line in rows]
    positions = [labels.index(k) if labels.count(k) == 1 else None for k in expected]
    pairs = sum(a is not None and b == a + 1 for a, b in pairwise(positions))
    correct = [
        i is not None and comparable(lines[i]) == comparable(row)
        for i, row in zip(positions, rows, strict=True)
    ]
    reference = " ".join(rows)
    return {
        "rows": len(rows),
        "exact": sum(i is not None and lines[i] == r for i, r in zip(positions, rows, strict=True)),
        "matched": sum(correct),
        "missed": [i for i, ok in enumerate(correct, 1) if not ok],
        "adjacent": pairs,
        "pairs": len(rows) - 1,
        "cer": round(distance(reference, " ".join(lines)) / len(reference), 5),
    }


def benchmark(font_path, control=False):
    cases = CASES
    sizes = (36, 48)
    if control:
        rows = json.loads(Path(__file__).with_name("ocr_control.json").read_bytes())
        cases = {"powers": rows[:8], "units": rows[8:16], "controls": rows[16:]}
        sizes = (42,)
    pages = {}
    for size in sizes:
        font = ImageFont.truetype(str(font_path), size)
        missing = bytes(font.getmask(chr(0xFFFF)))
        for symbol in set("".join(line for rows in cases.values() for line in rows)):
            if bytes(font.getmask(symbol)) == missing:
                raise ValueError(f"Missing test glyph U+{ord(symbol):04X}")
        for group, rows in cases.items():
            try:
                source, missing = read_pdf_import(render(rows, font))
                text = "" if missing else source_text(source)
            except ValidationError as error:
                if error.errors()[0]["type"] != "too_short":
                    raise
                text = ""
            pages[f"{group}_{size}"] = score(rows, text)
    totals = {
        k: sum(page[k] for page in pages.values())
        for k in ("rows", "exact", "matched", "adjacent", "pairs")
    }
    totals["median_cer"] = round(median(page["cer"] for page in pages.values()), 6)
    return {"totals": totals, "pages": pages}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--font", type=Path, required=True)
    parser.add_argument("--control", action="store_true")
    args = parser.parse_args()
    print(json.dumps(benchmark(args.font, args.control), indent=2))
