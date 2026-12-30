"""Optional review evidence for photo imports, never sent to the generator."""
import re
import subprocess
from base64 import b64encode
from collections import Counter
from io import BytesIO

from PIL import Image

from .ocr_columns import Word, column_order
from .pdf_ocr import _render_page, _run_tesseract
from .pdf_raster_tables import _words


def tokens(source):
    for i, block in enumerate(source.blocks):
        if block.kind == "text":
            yield from ((f"{i}.{n}", word) for n, word in enumerate(block.text.split()))
        elif block.kind == "table":
            for r, row in enumerate(block.rows):
                for c, cell in enumerate(row):
                    for n, word in enumerate((cell or "").split()):
                        yield f"{i}.{r}.{c}.{n}", word


def review_items(source, image, tsv):
    fields = list(tokens(source))
    words = [(word, text) for word, text, _, _ in _words(tsv)]
    expected = [text for _, text in fields]
    aligned = expected == [text for _, text in words]
    if not aligned and len(fields) == len(words) and all(b.kind == "text" for b in source.blocks):
        boxes = [Word(text, *(int(item[k]) for k in ("left", "top", "width", "height")))
                 for item, text in words]
        # Repeated strings are safe only if the entire reordered sequence aligns.
        by_box = dict(zip(boxes, words, strict=True))
        if len(by_box) == len(words) and (sections := column_order(boxes)):
            ordered = [by_box[w] for section in sections for row in section for w in row]
            if expected == [text for _, text in ordered]:
                words, aligned = ordered, True
    counts = Counter(text for _, text in words)
    unique = {text: word for word, text in words if counts[text] == 1}
    occurrences = Counter(text for _, text in fields)
    items = []
    remaining = 400_000
    for i, (key, text) in enumerate(fields):
        word = words[i][0] if aligned else unique.get(text) if occurrences[text] == 1 else None
        if not word:
            continue
        score = float(word["conf"])
        if not 0 <= score <= 100 or (score >= 80 and not re.search(r"[0-9%‰]", text)):
            continue
        item = {"key": key, "word": text, "confidence": int(score)}
        if remaining > 0:
            x, y, w, h = (int(word[k]) for k in ("left", "top", "width", "height"))
            crop = image.crop((max(0, x-h), max(0, y-h//2),
                               min(image.width, x+w+h), min(image.height, y+h+h//2)))
            crop.thumbnail((460, 110))
            with BytesIO() as data:
                crop.convert("L").save(data, "JPEG", quality=88)
                url = "data:image/jpeg;base64," + b64encode(data.getvalue()).decode("ascii")
            if len(url) <= remaining:
                item["crop"] = url
                remaining -= len(url)
        items.append(item)
        if len(items) >= 1000:
            break
    return items


def photo_review(source, stream):
    try:
        png, _ = _render_page(stream, 1)
        tsv = _run_tesseract(png, "1", 10, "tsv")
        with Image.open(BytesIO(png)) as image:
            return review_items(source, image, tsv)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        # A failed optional recognition pass must not discard a readable page.
        return []
