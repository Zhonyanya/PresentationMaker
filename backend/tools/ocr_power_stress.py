"""Exercise OCR geometry alone with known boxes and simulated Tesseract mistakes."""

import argparse
import json
from collections import Counter
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

from app.presentations.ocr_numbers import _power

NEGATIVE = (
    "102", "103", "10°", "10?", "м2", "м3", "м?", "м°",
    "10⁰", "10¹", "10⁴", "10⁵", "10⁶", "10⁷", "10⁸", "10⁹", "10⁺²", "10⁺³",
)
POSITIVE = ("10²", "10³", "м²", "м³", "10⁻²", "10⁻³")


def variants(word, font):
    image = Image.new("L", (320, 160), 255)
    ImageDraw.Draw(image).text((20, 20), word, font=font, fill=0)
    image = ImageOps.expand(image.crop(ImageChops.invert(image).getbbox()), 6, 255)
    for angle in (-2, 0, 2, 90):
        rotated = image.rotate(angle, Image.Resampling.BICUBIC, expand=True, fillcolor=255)
        for sample in (rotated, rotated.filter(ImageFilter.GaussianBlur(0.8))):
            mask = sample.point(lambda p: 255 if p < 128 else 0)
            x, y, right, bottom = mask.getbbox()
            yield np.asarray(sample), (x, y, right-x, bottom-y)


def stress(path):
    counts = Counter()
    for size in (28, 36, 48, 60):
        font = ImageFont.truetype(str(path), size)
        missing = bytes(font.getmask(chr(0xFFFF)))
        for word in NEGATIVE + POSITIVE:
            if any(bytes(font.getmask(c)) == missing for c in word):
                raise ValueError(f"Missing test glyph in {word}")
            base = "10" if word.startswith("10") else "м"
            for image, box in variants(word, font):
                # Simulate ambiguous OCR on every crop, including other superscripts.
                value = _power(image, box, base, "?")
                if word in NEGATIVE:
                    counts["negative"] += 1
                    counts["false_positive"] += int(bool(value))
                else:
                    counts["positive"] += 1
                    counts["correct"] += int(value == word)
                    counts["wrong"] += int(value is not None and value != word)
    return dict(counts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fonts", nargs="+", type=Path)
    print(json.dumps({f.name: stress(f) for f in parser.parse_args().fonts}, indent=2))
