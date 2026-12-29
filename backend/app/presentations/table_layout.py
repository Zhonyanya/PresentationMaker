"""Geometry shared by native PDF words and aligned words from a scan."""

import re
from itertools import groupby, pairwise
from statistics import median

from .ocr_columns import Word, visual_rows

NUMBER = re.compile(r"[+−-]?\d+(?:[.,]\d+)?%?")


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


def aligned_edges(column, height):
    left = [c.left for c in column]
    right = [c.right for c in column]
    return min(max(left)-min(left), max(right)-min(right)) <= height


def _label(text, *, header=False):
    if header:
        text = text.removesuffix(".")
    return (text[:1].isalpha() and all(c.isalnum() or c in " -‑–" for c in text)
            and not any(part.isdecimal() for part in text.split()))


def aligned_table(words: list[Word], repair=None):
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
    if not _label(rows[0][0].text, header=True):
        return ()
    labels = [c.text for c in rows[0][1:]]
    years = len(set(labels)) >= 2 and all(re.fullmatch(r"(?:19|20)\d{2}", s) for s in labels)
    if not years and not all(_label(s, header=True) for s in labels):
        return ()
    if not all(_label(row[0].text) for row in rows[1:]):
        return ()
    if any(len(row) != len(rows[0]) for row in rows):
        if not repair or not (rows := repair(rows, height)):
            return ()
    numeric = False
    previous = None
    for column in zip(*rows, strict=True):
        if not aligned_edges(column, height):
            return ()
        if previous is not None and min(c.left for c in column)-previous < height:
            return ()
        previous = max(c.right for c in column)
        if all(NUMBER.fullmatch(c.text) for c in column[1:]):
            numeric = True
        elif not all(_label(c.text) for c in column[1:]):
            return ()
    return tuple(tuple(c.text for c in row) for row in rows) if numeric else ()


def _separate(line, edge, height):
    """A short label or value on the next baseline may be an incomplete row."""
    upper, lower = sorted((line, edge), key=lambda row: row[0].center)
    if max(w.top+w.height for w in upper) > min(w.top for w in lower):
        return False
    if all(NUMBER.fullmatch(w.text) for w in line):
        return False
    if abs(line[0].center-edge[0].center) >= 3*height:
        return True
    return len(line) >= 5 or line[-1].text.endswith((".", "!", "?", ":"))


def table_bands(words: list[Word], size):
    """Partition a page once. Never search for a valid subset of a broken band."""
    if not 9 <= len(words) <= 1000 or any(
        min(w.left, w.top) < 0 or min(w.width, w.height) <= 0
        or w.right > size[0] or w.top+w.height > size[1] for w in words
    ):
        return
    height = median(w.height for w in words)
    lines = visual_rows(words, height)

    def has_gutter(index):
        return any(b.left-a.right >= 2*height for a, b in pairwise(lines[index]))

    for wide, indices in groupby(range(len(lines)), key=has_gutter):
        if not wide:
            continue
        band = list(indices)
        if len(band) < 4 or len(band) == len(lines):
            continue
        start, stop = band[0], band[-1]+1
        if start and not _separate(lines[start-1], lines[start], height):
            continue
        if stop < len(lines) and not _separate(lines[stop], lines[stop-1], height):
            continue
        boxes = [w for i in band for w in lines[i]]
        rows = aligned_table(boxes)
        if not rows:
            continue
        bounds = (min(w.left for w in boxes), min(w.top for w in boxes),
                  max(w.right for w in boxes), max(w.top+w.height for w in boxes))
        if start and max(w.center for w in lines[start-1]) >= bounds[1]:
            continue
        if stop < len(lines) and min(w.center for w in lines[stop]) <= bounds[3]:
            continue
        yield bounds, rows
