"""Replay single-pass Tesseract output on synthetic PDFs and stress extra digits."""

import argparse
import json
from collections import Counter
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageFont

from app.presentations import pdf_ocr
from app.presentations.ocr_numbers import _WORD, _power, recognized_output
from tools.ocr_numbers import render
from tools.ocr_power_stress import variants
from tools.scientific_trial import scanned

# An extra OCR digit should never turn ordinary numbers, ranges or other
# superscripts into a power. Exercise the same misleading suffix on every crop.
NEGATIVE = (
    "1000", "1002", "1030", "1063", "1083", "1093", "107-2", "108-3",
    "102", "103", "10-3", "100–2", "10°", "10¹", "10⁴", "10⁵", "10¹⁰",
    "10³⁰", "10⁺²", "10⁺³", "10⁻⁵", "10⁻⁸", "10²³", "10⁻²³",
)
POSITIVE = {"10²": "1082", "10³": "1053", "10⁻²": "106-2", "10⁻³": "101-3"}

# Unique non-targets from a separate QA batch, opened after the algorithm was frozen.
DISTRACTORS = (
    "1024", "132", "1,2", "12–13", "1-2", "12²", "13²", "14²", "15²", "16²", "17²",
    "18²", "19²", "11²", "112", "122", "142", "152", "10^2", "1,02", "12.3", "1 2",
)


def repeats(font_path):
    """Force an uncertain OCR base beside a correctly segmented reference."""
    counts = Counter(positive=0, correct=0, negative=0, false_positive=0)
    header = ("level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\t"
              "left\ttop\twidth\theight\tconf\ttext\n")
    for size in (32, 42, 52):
        font = ImageFont.truetype(str(font_path), size)
        for word in (*DISTRACTORS, "10²"):
            for ref, test in zip(variants("10²", font), variants(word, font), strict=True):
                image = Image.new("L", (640, 320), 255)
                raw = header
                for index, (pixels, (x, y, w, h)), token in ((1, ref, "102"), (2, test, "192")):
                    offset = (index-1)*320
                    image.paste(Image.fromarray(pixels), (offset, 0))
                    raw += f"5\t1\t1\t1\t1\t{index}\t{x+offset}\t{y}\t{w}\t{h}\t90\t{token}\n"
                stream = BytesIO()
                image.save(stream, format="PNG")
                output = recognized_output(stream.getvalue(), raw + "102 192\n", tsv_only=False)
                changed = output.split()[1] != "192"
                if word == "10²":
                    counts["positive"] += 1
                    counts["correct"] += int(output.split()[1] == "10²")
                else:
                    counts["negative"] += 1
                    counts["false_positive"] += int(changed)
    return dict(counts)


def stress(font_path):
    result = Counter(positive=0, correct=0, wrong=0, negative=0, false_positive=0)
    for size in (32, 42, 52):
        font = ImageFont.truetype(str(font_path), size)
        missing = bytes(font.getmask(chr(0xFFFF)))
        for word in (*NEGATIVE, *POSITIVE):
            if any(bytes(font.getmask(c)) == missing for c in word):
                raise ValueError(f"Missing test glyph in {word}")
            for image, box in variants(word, font):
                readings = [POSITIVE[word]] if word in POSITIVE else POSITIVE.values()
                changes = set()
                for reading in readings:
                    match = _WORD.fullmatch(reading)
                    if match and (value := _power(image, box, *match.groups())):
                        changes.add(value)
                if word in POSITIVE:
                    result["positive"] += 1
                    result["correct"] += int(changes == {word})
                    result["wrong"] += int(bool(changes - {word}))
                else:
                    result["negative"] += 1
                    result["false_positive"] += int(bool(changes))
    return dict(result)


def trial(font, folder, capture):
    rows = json.loads(Path(__file__).with_name("ocr_control.json").read_bytes())[:8]
    image_path = folder / (font.name + ".png")
    words_path = folder / (font.name + ".txt")
    if capture:
        folder.mkdir(parents=True, exist_ok=True)
        png, _ = pdf_ocr._render_page(render(rows, ImageFont.truetype(str(font), 42)), 1)
        # Keep raw word coordinates and text together before any geometric edits.
        with patch.object(pdf_ocr, "recognized_output", lambda _, raw, **kw: raw):
            raw = pdf_ocr._run_tesseract(png, "1", 12, "-c", "preserve_interword_spaces=1")
        image_path.write_bytes(png)
        words_path.write_bytes(raw.encode())
    png, raw = image_path.read_bytes(), words_path.read_bytes().decode()
    text = recognized_output(png, raw, tsv_only=False)
    lines = pdf_ocr._page_reading_order(text).splitlines()
    return {"scan": scanned(rows, lines), "stress": stress(font), "repeats": repeats(font)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("fonts", nargs="+", type=Path)
    parser.add_argument("--capture", action="store_true")
    args = parser.parse_args()
    print(json.dumps({f.name: trial(f, args.folder, args.capture) for f in args.fonts}, indent=2))
