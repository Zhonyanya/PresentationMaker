"""Assign OCR words to ruled grids or isolated, consistently aligned tables."""

import re
from bisect import bisect_right
from collections import defaultdict
from csv import QUOTE_NONE, DictReader
from itertools import groupby, pairwise
from statistics import median

from PIL import Image

from .ocr_columns import Word, column_text, visual_rows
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


_NUMBER = re.compile(r"[+−-]?\d+(?:[.,]\d+)?%?")


def _word_box(fields, text, offset=0):
    return Word(text, int(fields["left"])+offset, int(fields["top"]),
                int(fields["width"]), int(fields["height"]))


def borderless_table(tsv):
    return aligned_table([_word_box(f, text) for f, text, _, _ in _words(tsv)])


def _row_cells(line, height):
    """Keep normal spaces in labels. Reject gaps of ambiguous width."""
    cells = []
    for word in line:
        if not cells or word.left - cells[-1].right >= 2*height:
            cells.append(word)
            continue
        old = cells[-1]
        if not 0 <= word.left - old.right <= height or old.text.count(" ") >= 3:
            return []
        cells[-1] = Word(f"{old.text} {word.text}", old.left, old.top,
                         word.right-old.left, old.height)
    return cells


def _aligned(column, height):
    left = [c.left for c in column]
    right = [c.right for c in column]
    return min(max(left)-min(left), max(right)-min(right)) <= height


def _label(text, *, header=False):
    if header:
        text = text.removesuffix(".")
    return (text[:1].isalpha() and all(c.isalnum() or c in " -‑–" for c in text)
            and not any(part.isdecimal() for part in text.split()))


def _missing_column(rows, height, read_strip):
    """Probe only a single empty interior column in an otherwise complete table."""
    head, *body = rows
    if not all(len(row) == len(head)-1 for row in body):
        return None
    for j in range(1, len(head)-1):
        remaining = head[:j] + head[j+1:]
        if not all(_aligned(col, height) for col in zip(remaining, *body, strict=True)):
            continue
        if not all(_NUMBER.fullmatch(row[j].text) for row in body):
            return None
        anchor = head[j]
        left = max(head[j-1].right, *(r[j-1].right for r in body))
        right = min(head[j+1].left, *(r[j].left for r in body))
        if min(anchor.left-left, right-anchor.right) < 2*height:
            return None
        start, end = (left+anchor.left)//2, (right+anchor.right)//2
        found = []
        for f, text, _, _ in _words(read_strip(start, end)):
            if not 80 <= float(f.get("conf", -1)) <= 100:
                return None
            box = _word_box(f, text, start)
            if not start < box.left < box.right < end or box.height <= 0:
                return None
            found.append(box)
        found.sort(key=lambda w: w.center)
        if (len(found) != len(rows) or found[0].text != anchor.text
                or abs(found[0].left-anchor.left) > height/2):
            return None
        if any(abs(w.center-row[0].center) > height/2
               for w, row in zip(found, rows, strict=True)):
            return None
        if not all(_NUMBER.fullmatch(w.text) for w in found[1:]):
            return None
        return [head, *(row[:j] + [w] + row[j:] for row, w in zip(body, found[1:], strict=True))]
    return None


def aligned_table(words: list[Word], read_strip=None):
    """Consume the entire page or abstain. Never pad, truncate or infer a value."""
    if not 8 <= len(words) <= 1000 or any(
        min(w.left, w.top) < 0 or min(w.width, w.height) <= 0 for w in words
    ):
        return ()
    height = median(w.height for w in words)
    rows = [_row_cells(line, height) for line in visual_rows(words, height)]
    if len(rows) < 4 or not all(rows) or not 2 <= len(rows[0]) <= 5:
        return ()
    if any(b[0].center-a[0].center < height for a, b in pairwise(rows)):
        return ()
    if not all(_label(c.text, header=True) for c in rows[0]):
        return ()
    if not all(_label(row[0].text) for row in rows[1:]):
        return ()
    if any(len(row) != len(rows[0]) for row in rows):
        if not read_strip or not (rows := _missing_column(rows, height, read_strip)):
            return ()
    numeric = False
    previous = None
    for column in zip(*rows, strict=True):
        if not _aligned(column, height):
            return ()
        if previous is not None and min(c.left for c in column)-previous < height:
            return ()
        previous = max(c.right for c in column)
        if all(_NUMBER.fullmatch(c.text) for c in column[1:]):
            numeric = True
        elif not all(_label(c.text) for c in column[1:]):
            return ()
    return tuple(tuple(c.text for c in row) for row in rows) if numeric else ()
