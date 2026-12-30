"""Run python -m tools.table_benchmark OUT_DIR to check full scanned PDF imports."""
import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from app.presentations.pdf_blocks import read_pdf_import


def render(rows, font, ruled=True):
    image = Image.new("RGB", (1600, 1100), "white")
    draw = ImageDraw.Draw(image)
    if ruled:
        for i in range(len(rows) + 1):
            y = 150 + 150*i
            draw.line((200, y, 1400, y), fill="black", width=2)
        for x in (200, 800, 1400):
            top = 300 if x == 800 and len(rows[0]) == 1 else 150
            draw.line((x, top, x, 150 + 150*len(rows)), fill="black", width=2)
    for i, row in enumerate(rows):
        for j, value in enumerate(row):
            if value:
                draw.text((300+600*j, 200+150*i), value, font=font, fill="black")
    return image


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--font", default="arial.ttf")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    font = ImageFont.truetype(args.font, 38)
    header = ["Город", "Объём"]
    rows = [["Москва", "1250"], ["Казань", "420"], ["Омск", "310"]]
    cases = {
        "empty": [[header, rows[0], ["Казань", None], rows[2]]],
        "merged": [[["Продажи"], *rows]],
        "borderless": [[header, *rows]],
        "continued": [[header, *rows], [header, ["Самара", "650"], ["Тула", "210"]]],
    }
    results = {}
    for name, pages in cases.items():
        images = [render(page, font, name != "borderless") for page in pages]
        path = args.out / (name + ".pdf")
        images[0].save(path, resolution=216, quality=94, save_all=True, append_images=images[1:])
        with path.open("rb") as stream:
            doc, missing = read_pdf_import(stream)
        found = [(b.page, [list(r) for r in b.rows]) for b in doc.blocks if b.kind == "table"]
        expected = list(enumerate(pages, 1))
        def folded(data):
            return [(page, [[v.casefold() if v else v for v in row] for row in grid])
                    for page, grid in data]

        results[name] = dict(expected=expected, actual=found, missing=missing,
                             case_insensitive=folded(found) == folded(expected) and not missing,
                             exact=found == expected and not missing,
                             text=[b.text for b in doc.blocks if b.kind == "text"])
        print(name, results[name]["exact"], found)
    (args.out / "metrics.json").write_text(json.dumps(results, ensure_ascii=False, indent=2),
                                            encoding="utf8")


if __name__ == "__main__":
    main()
