"""Run python -m tools.ocr_benchmark OUT_DIR with rus+eng+osd installed."""
import argparse
import json
from pathlib import Path

from pydantic import ValidationError
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from app.presentations.pdf_blocks import read_pdf_import


def distance(a, b):
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        next_row = [i]
        for j, y in enumerate(b, 1):
            next_row.append(min(row[j] + 1, next_row[-1] + 1, row[j-1] + (x != y)))
        row = next_row
    return row[-1]


def examples(font):
    lines = ["Отчёт за первый квартал", "Продажи выросли на 12 процентов.",
             "Объём поставок составил 450 тонн.", "В апреле открыли новый склад.",
             "Срок доставки сократился до 5 дней.", "Итоги проверены 15 мая."]
    for name in ("clean", "blur", "rotated", "columns", "mixed", "chart"):
        im = Image.new("RGB", (1600, 1100), "white")
        draw = ImageDraw.Draw(im)
        content = lines.copy()
        if name == "mixed":
            content += ["Project Atlas 2026", "Monthly revenue: 150 EUR"]
        if name == "chart":
            content += ["Рисунок 1. Рост продаж", "Y = 2X + 15"]
            draw.line([(950, 800), (1100, 650), (1400, 540)], fill="black", width=5)
        for i, line in enumerate(content):
            right = name == "columns" and i >= 3
            draw.text((840 if right else 60, 110 + (i-3 if right else i)*98),
                      line, font=font, fill="black")
        if name == "rotated":
            im = im.transpose(Image.Transpose.ROTATE_90)
        if name == "blur":
            im = im.resize((680, 468)).filter(ImageFilter.GaussianBlur(0.9))
        yield name, im, " ".join(content), None
    for name, width in [("table", 2), ("thick", 8), ("merged", 2)]:
        im = Image.new("RGB", (1600, 1100), "white")
        draw = ImageDraw.Draw(im)
        rows = [["Город", "Объём"], ["Москва", "1250"], ["Казань", "420"]]
        if name == "merged":
            rows[0] = ["Продажи"]
        for y in range(200, 651, 150):
            draw.line((200, y, 1400, y), fill="black", width=width)
        for x in (200, 800, 1400):
            start = 350 if name == "merged" and x == 800 else 200
            draw.line((x, start, x, 650), fill="black", width=width)
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                draw.text((300+c*600, 250+r*150), value, font=font, fill="black")
        yield name, im, " ".join(v for row in rows for v in row), rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--font", default="arial.ttf")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    results = {}
    for name, image, expected, rows in examples(ImageFont.truetype(args.font, 38)):
        path = args.out / (name + ".pdf")
        image.save(path, resolution=216, quality=94)
        with path.open("rb") as stream:
            try:
                doc, unreadable = read_pdf_import(stream)
                blocks = doc.blocks
            except ValidationError as error:
                if error.errors()[0]["type"] != "too_short":
                    raise
                blocks, unreadable = (), (1,)
            actual = " ".join(" ".join(b.text for b in blocks if b.kind == "text").split())
            result = dict(unreadable=unreadable, expected=expected, actual=actual,
                          cer=round(distance(expected, actual)/len(expected), 4))
            if rows:
                tables = [b for b in blocks if b.kind == "table"]
                found = [[list(row) for row in t.rows] for t in tables]
                result.pop("cer")
                result.update(expected_rows=rows, tables=found, outside=actual,
                              exact=found == [rows])
        print(name, result.get("cer", "-"), result.get("exact", ""))
        results[name] = result
    (args.out / "metrics.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf8")


if __name__ == "__main__":
    main()
