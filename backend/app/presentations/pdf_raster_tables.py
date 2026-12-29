"""Detect closed raster table grids before assigning OCR words to cells."""

import re
from bisect import bisect_right
from collections import defaultdict
from csv import QUOTE_NONE, DictReader
from itertools import groupby, pairwise

from PIL import Image

from .ocr_columns import Word, column_text
from .pdf_source import SourceParagraph

Grid = tuple[tuple[int, ...], tuple[int, ...]]


def _words(tsv):
    for word in DictReader(tsv.splitlines(), delimiter="\t", quoting=QUOTE_NONE):
        text = (word.get("text") or "").strip()
        if text and word["level"] == "5":
            x = int(word["left"]) + int(word["width"]) / 2
            y = int(word["top"]) + int(word["height"]) / 2
            yield word, text, x, y


def paragraphs_outside_tables(tsv, bounds, scale):
    """Keep OCR reading order within each band, with positions in PDF points."""
    starts = sorted(top for _, top, _, _ in bounds)
    bands = defaultdict(list)
    seen = False
    for word, text, x, y in _words(tsv):
        seen = True
        if any(left < x < right and top < y < bottom for left, top, right, bottom in bounds):
            continue
        line = (word["block_num"], word["par_num"], word["line_num"])
        left = int(word["left"])
        bands[bisect_right(starts, y)].append(
            (line, text, left, int(word["top"]), left + int(word["width"]), int(word["height"]))
        )
    if not seen:
        return None  # Missing coordinates must not erase the first OCR pass.
    paragraphs = []
    for band, words in sorted(bands.items()):
        lines = defaultdict(list)
        for line, text, *_ in words:
            lines[line].append(text)
        ordered = column_text([Word(s, x, y, right-x, h) for _, s, x, y, right, h in words])
        top = min(w[3] for w in words)
        if band:
            top = max(top, starts[band - 1])
        paragraphs.append(SourceParagraph(
            top / scale, min(w[2] for w in words) / scale,
            ordered or "\n".join(" ".join(parts) for parts in lines.values()),
            max(w[4] for w in words) / scale,
        ))
    return tuple(paragraphs)


def _runs(values):
    offset = 0
    for value, group in groupby(values):
        size = sum(1 for _ in group)
        if value:
            yield offset, offset + size
        offset += size


def raster_grids(image: Image.Image, headers: dict[Grid, int] | None = None) -> list[Grid]:
    """Return column and row boundaries for rectangular grids with continuous rules."""
    binary = image.convert("L")
    binary.thumbnail((1200, 1200))
    width, height = binary.size
    pixels = binary.point(lambda value: int(value < 140)).tobytes()
    rules = {}
    for y in range(height):
        for left, right in _runs(pixels[y * width:(y + 1) * width]):
            if right - left < max(75, width // 5):
                continue
            # A few pixels of variation are common after resampling.
            key = next((key for key in rules if abs(key[0] - left) <= 3
                        and abs(key[1] - right) <= 3), (left, right))
            rules.setdefault(key, []).append(y)

    grids = []
    header_tops = {}
    def scaled(xs, ys):
        return (tuple(round(x * image.width / width) for x in xs),
                tuple(round(y * image.height / height) for y in ys))

    for (left, right), lines in rules.items():
        ys = []
        previous = None
        for y in lines:
            if previous is None or y - previous > 3:
                first = y
                ys.append(y)
            previous = y
            ys[-1] = (first + y) // 2
        start = None
        full_width = set()
        columns = ()
        for index, (top, bottom) in enumerate(pairwise(ys)):
            span = bottom - top
            xs = ()
            if 9 <= span <= height // 3:
                vertical = (
                    sum(pixels[y * width + x] for y in range(top, bottom)) >= span * 0.88
                    for x in range(left, right)
                )
                xs = tuple(left + (a + b) // 2 for a, b in _runs(vertical))
                if len(xs) == 2 and xs[0] - left <= 6 and right - xs[-1] <= 7:
                    full_width.add(index)
                if (not 3 <= len(xs) <= 9 or xs[0] - left > 6 or right - xs[-1] > 7
                        or any(b - a < 12 for a, b in pairwise(xs))):
                    xs = ()
            if xs != columns:
                if start is not None and index - start >= 2:
                    grids.append((columns, tuple(ys[start:index + 1])))
                start = index if xs else None
                columns = xs
                if xs and index - 1 in full_width:
                    header_tops[xs, top] = ys[index - 1]
        if start is not None and len(ys) - start >= 3:
            grids.append((columns, tuple(ys[start:])))

    result = []
    for xs, ys in grids:
        grid = scaled(xs, ys)
        result.append(grid)
        if headers is not None and (xs, ys[0]) in header_tops:
            headers[grid] = round(header_tops[xs, ys[0]] * image.height / height)
    return result


def raster_cells(tsv: str, grid: Grid, image=None, merged=False):
    """Use None only for visibly blank cells. Reject missed ink and empty rows."""
    xs, ys = grid
    cells = [[[] for _ in xs[1:]] for _ in ys[1:]]
    if merged:
        cells[0] = [[]]
    for _, text, x, y in _words(tsv):
        column, row = bisect_right(xs, x) - 1, bisect_right(ys, y) - 1
        if merged and row == 0 and xs[0] <= x < xs[-1]:
            column = 0
        if 0 <= row < len(cells) and 0 <= column < len(cells[row]):
            cells[row][column].append(text)
    if any(not any(row) for row in cells):
        return ()
    if image is not None and sum(sum(bool(c) for c in r) >= 2 for r in cells) < 2:
        return ()
    for i, row in enumerate(cells):
        for j, cell in enumerate(row):
            if cell:
                continue
            if image is None:
                return ()
            box = (xs[j]+5, ys[i]+5, xs[j+1]-5, ys[i+1]-5)
            if box[2] <= box[0] or box[3] <= box[1] or image.crop(box).getextrema()[0] < 210:
                return ()
    return tuple(tuple(" ".join(cell) or None for cell in row) for row in cells)


def borderless_table(tsv):
    """Accept an isolated aligned label/value table with a textual header."""
    words = sorted(_words(tsv), key=lambda item: item[3])
    if len(words) < 8 or len(words) % 2:
        return ()
    rows = []
    for left, right in zip(words[::2], words[1::2], strict=True):
        a, b = sorted((left, right), key=lambda item: item[2])
        h = max(int(w[0]["height"]) for w in (a, b))
        x, y = int(a[0]["left"]), int(b[0]["left"])
        if abs(a[3]-b[3]) > h/2 or y-x-int(a[0]["width"]) < 2*h:
            return ()
        if not rows:
            anchors = x, y
            if not b[1].isalpha():
                return ()
        elif (abs(x-anchors[0]) > h or abs(y-anchors[1]) > h
              or not re.fullmatch(r"[+−-]?\d+(?:[.,]\d+)?%?", b[1])):
            return ()
        if not a[1].isalpha():
            return ()
        rows.append((a[1], b[1]))
    return tuple(rows)
