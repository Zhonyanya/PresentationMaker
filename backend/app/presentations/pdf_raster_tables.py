"""Detect closed raster table grids before assigning OCR words to cells."""

from bisect import bisect_right
from collections import defaultdict
from csv import QUOTE_NONE, DictReader
from itertools import groupby, pairwise

from PIL import Image

Grid = tuple[tuple[int, ...], tuple[int, ...]]


def _words(tsv):
    for word in DictReader(tsv.splitlines(), delimiter="\t", quoting=QUOTE_NONE):
        text = (word.get("text") or "").strip()
        if text and word["level"] == "5":
            x = int(word["left"]) + int(word["width"]) / 2
            y = int(word["top"]) + int(word["height"]) / 2
            yield word, text, x, y


def text_outside_tables(tsv, bounds):
    """Keep OCR lines outside accepted grids. Return None if no overlap was found."""
    lines = defaultdict(list)
    removed = False
    for word, text, x, y in _words(tsv):
        if any(left < x < right and top < y < bottom for left, top, right, bottom in bounds):
            removed = True
        else:
            line = (word["block_num"], word["par_num"], word["line_num"])
            lines[line].append(text)
    if removed:
        return "\n".join(" ".join(words) for words in lines.values())
    return None


def _runs(values):
    offset = 0
    for value, group in groupby(values):
        size = sum(1 for _ in group)
        if value:
            yield offset, offset + size
        offset += size


def raster_grids(image: Image.Image) -> list[Grid]:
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
    for (left, right), lines in rules.items():
        ys = []
        for y in lines:
            if not ys or y - previous > 3:
                first = y
                ys.append(y)
            previous = y
            ys[-1] = (first + y) // 2
        start = None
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
                if (not 3 <= len(xs) <= 9 or xs[0] - left > 6 or right - xs[-1] > 7
                        or any(b - a < 12 for a, b in pairwise(xs))):
                    xs = ()
            if xs != columns:
                if start is not None and index - start >= 2:
                    grids.append((columns, tuple(ys[start:index + 1])))
                start = index if xs else None
                columns = xs
        if start is not None and len(ys) - start >= 3:
            grids.append((columns, tuple(ys[start:])))

    return [
        (tuple(round(x * image.width / width) for x in xs),
         tuple(round(y * image.height / height) for y in ys))
        for xs, ys in grids
    ]


def raster_cells(tsv: str, grid: Grid) -> tuple[tuple[str, ...], ...]:
    """Assign words to cells using their centers and reject incomplete readings."""
    xs, ys = grid
    cells = [[[] for _ in xs[1:]] for _ in ys[1:]]
    for _, text, x, y in _words(tsv):
        column, row = bisect_right(xs, x) - 1, bisect_right(ys, y) - 1
        if 0 <= row < len(cells) and 0 <= column < len(cells[row]):
            cells[row][column].append(text)
    if any(not cell for row in cells for cell in row):
        return ()
    return tuple(tuple(" ".join(cell) for cell in row) for row in cells)
