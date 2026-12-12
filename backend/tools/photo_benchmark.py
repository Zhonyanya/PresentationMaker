"""Run python -m tools.photo_benchmark OUT with Tesseract rus+eng+osd."""
import argparse
import json
from pathlib import Path

import cv2 as cv
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from app.presentations.pdf_ocr import _run_tesseract
from app.presentations.photo_source import read_photo
from app.presentations.source_blocks import source_text
from tools.ocr_benchmark import distance


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--font", default="arial.ttf")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    lines = ["Сводка за первый квартал", "Продажи выросли на 12 процентов.",
             "Объём поставок составил 450 тонн.", "В апреле открыли новый склад.",
             "Срок доставки сократился до 5 дней.", "Итоги проверены 15 мая."]
    expected = " ".join(lines)
    plain = Image.new("L", (1200, 1500), 248)
    draw = ImageDraw.Draw(plain)
    font = ImageFont.truetype(args.font, 50)
    for i, line in enumerate(lines):
        draw.text((110, 180+i*185), line, font=font, fill=18)
    rng = np.random.default_rng(42)
    pixels = np.asarray(plain)
    shadow = np.clip(np.linspace(0.23, 1.15, 1200), 0, 1)
    noise = rng.normal(0, 23, pixels.shape)
    transform = cv.getPerspectiveTransform(
        np.float32([[0, 0], [1199, 0], [1199, 1499], [0, 1499]]),
        np.float32([[210, 60], [1240, 220], [1370, 1580], [50, 1510]]))
    cases = {
        "clean": plain,
        "exif": plain.transpose(Image.Transpose.ROTATE_90),
        "skew": plain.rotate(9, expand=True, fillcolor=248),
        "shadow": Image.fromarray((pixels*shadow).astype("uint8")),
        "noise": Image.fromarray(np.clip(pixels+noise, 0, 255).astype("uint8")),
        "perspective": Image.fromarray(cv.warpPerspective(pixels, transform, (1440, 1650),
                                                          borderValue=38)),
    }
    results = {}
    for name, image in cases.items():
        path = args.out / (name+".jpg")
        exif = Image.Exif()
        exif[274] = 6 if name == "exif" else 1
        image.convert("RGB").save(path, quality=87, exif=exif)
        data = path.read_bytes()
        raw = " ".join(_run_tesseract(data, "1", 15).split())
        text = " ".join(source_text(read_photo(data)).split())
        def cer(value):
            return round(distance(expected, value) / len(expected), 4)
        results[name] = dict(expected=expected, raw=raw, actual=text, before=cer(raw), after=cer(text))
        print(name, cer(raw), cer(text))
    (args.out/"metrics.json").write_text(json.dumps(results, ensure_ascii=False, indent=2),
                                         encoding="utf8")


if __name__ == "__main__":
    main()
