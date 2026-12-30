"""Conservative reading order for horizontal OCR prose, in pixel coordinates."""

import re
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from itertools import pairwise
from statistics import median

_LIST_MARKER = re.compile(r"(?:[•·–—*-]|\(?\d+[.)])")


@dataclass(frozen=True, slots=True)
class Word:
    text: str
    left: int
    top: int
    width: int
    height: int

    @property
    def right(self):
        return self.left + self.width

    @property
    def center(self):
        return self.top + self.height / 2


def visual_rows(words, height):
    rows = []
    for word in sorted(words, key=lambda w: w.center):
        if not rows or word.center - rows[-1][0].center > height * 0.55:
            rows.append([])
        rows[-1].append(word)
    for row in rows:
        row.sort(key=lambda w: w.left)
    return rows


def _gutters(rows, height):
    """Project ink onto the x-axis. A divider must cross no word in the band."""
    spaces = [(b.left - a.right, b.left) for row in rows for a, b in pairwise(row)
              if b.left > a.right]
    usual = median(width for width, _ in spaces) if spaces else height
    wide = max(0.75 * height, 1.5 * usual)
    starts = sorted(x for width, x in spaces if width >= wide)
    edge = 0
    cuts = []
    for word in sorted((w for row in rows for w in row), key=lambda w: w.left):
        gap = word.left - edge
        if edge and gap >= 0.32 * height:
            # A short line can leave a wide space before the next column even
            # when the longest line almost fills it. Require repeated evidence.
            hits = bisect_right(starts, word.left + 0.4 * height) - bisect_left(starts, word.left)
            if gap >= 1.5 * height or hits >= 2:
                cuts.append((edge + word.left) / 2)
        edge = max(edge, word.right)
    return cuts


def _prose(rows, height):
    if len(rows) < 2:
        return False
    if sum(bool(_LIST_MARKER.fullmatch(row[0].text)) for row in rows) >= 2:
        return False
    # A title can obscure just one divider on a three-column page. Never
    # accept the two remaining groups while one still contains repeated gaps.
    if sum(any(b.left - a.right >= 1.5 * height for a, b in pairwise(row))
           for row in rows) >= 2:
        return False
    # Reject ragged lists, numbers and short labels even if their edges align.
    margin = min(row[0].left for row in rows)
    aligned = sum(row[0].left - margin <= 0.75 * height for row in rows)
    narrative = sum(sum(any(c.isalpha() for c in w.text) for w in row) >= 3 for row in rows)
    endings = sum(row[-1].text.endswith((".", "!", "?", "…")) for row in rows)
    return (aligned * 3 >= 2 * len(rows) and narrative * 3 >= 2 * len(rows)
            and endings >= (2 if len(rows) == 2 else 1))


def _crosses(row, cuts, height):
    # A spanning title must actually occupy a gutter. A sparse first or last
    # row belonging to a column is not a title.
    return any(row[0].left < cut < row[-1].right and
               any(w.left - height/2 < cut < w.right + height/2 for w in row)
               for cut in cuts)


def column_order(words: list[Word]) -> list[list[list[Word]]] | None:
    """Return sections, lines and original words, or abstain on ambiguous layouts."""
    if not 12 <= len(words) <= 6000 or any(
        min(w.left, w.top) < 0 or min(w.width, w.height) <= 0 for w in words
    ):
        return None
    height = median(w.height for w in words)
    rows = visual_rows(words, height)
    for first, last in ((0, 0), (1, 0), (0, 1), (1, 1)):
        body = rows[first:len(rows)-last]
        if len(body) < 2:
            continue
        cuts = _gutters(body, height)
        if not 1 <= len(cuts) <= 2:
            continue
        if first and not _crosses(rows[0], cuts, height):
            continue
        if last and not _crosses(rows[-1], cuts, height):
            continue
        buckets = [[] for _ in range(len(cuts)+1)]
        for row in body:
            for word in row:
                buckets[bisect_right(cuts, word.left)].append(word)
        columns = [visual_rows(bucket, height) for bucket in buckets]
        if not all(_prose(column, height) for column in columns):
            continue
        if max(c[0][0].center for c in columns) >= min(c[-1][0].center for c in columns):
            continue
        sections = ([rows[:1]] if first else []) + columns + ([rows[-1:]] if last else [])
        ordered = [w for section in sections for line in section for w in line]
        if ordered == words:
            return None
        return sections
    return None


def column_text(words: list[Word]) -> str | None:
    sections = column_order(words)
    if not sections:
        return None
    return "\n\n".join("\n".join(" ".join(w.text for w in row) for row in section)
                       for section in sections)
