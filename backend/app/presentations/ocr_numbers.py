"""Verify isolated OCR powers against ink in the same Tesseract word box."""

import re
from itertools import pairwise

import cv2
import numpy as np

from .ocr_columns import Word, column_text

_WORD = re.compile(r"(10|[кмс]?м|[kcm]?m)([23°?]|[0-9`⁻−-][23]|[0-9][−-][23]|°\?)")
_UNCERTAIN_BASE = re.compile(r"1[1-9]0?([23])")
_HEADER = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\t"
_MAX_BOXES = 128
_MAX_COMPARISONS = 256


def _digit(mask):
    """Distinguish a flat foot and diagonal from two open bowls. Reject rings."""
    h, w = mask.shape
    if h < 12 or w < 8 or not 0.4 <= w / h <= 0.85:
        return None
    if len(cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0]) != 1:
        return None
    grid = cv2.resize(mask.astype("float32"), (5, 6), interpolation=cv2.INTER_AREA)
    # A five can have a similar lower bowl, but its upper stroke crosses the gap.
    if grid[0, 1:4].mean() < 0.4 or grid[1, 3:].mean() < 0.25 or grid[1, 2] > 0.25:
        return None
    # A two descends from upper right to lower left and ends in a bar.
    if (mask[5*h//6:].sum(axis=1).max() >= 0.9 * w and grid[4, :2].mean() > 0.25
            and grid[4, 3:].max() < 0.2 and grid[3, 1:4].mean() > 0.2):
        return "²"
    # Both bowls must open on the left. The middle stroke can extend left too.
    left = mask[:, :w//3].sum(axis=1)
    if (left[h//5:h//2].min() == 0 and left[h//2:4*h//5].min() == 0
            and grid[2:4, 2].max() > 0.3
            and grid[4, 3:].mean() > 0.25 and grid[4, 1:3].mean() < 0.25
            and grid[5, 1:4].mean() > 0.35):
        return "³"
    return None


def _mask(image, box):
    left, top, width, height = box
    if not (0 <= left <= image.shape[1] - width and 0 <= top <= image.shape[0] - height
            and 16 <= height <= 180 and 16 <= width <= 5 * height):
        return None
    crop = image[top:top+height, left:left+width]
    return cv2.threshold(crop, 0, 1, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)[1]


def _regular_ten(mask, parts):
    """Extra OCR characters require a common baseline, pitch and a closed zero."""
    _, y1, _, h1, _ = parts[0]
    x, y, w, h, _ = parts[1]
    if abs(y1-y) > 0.1*h or abs(h1-h) > 0.1*h or parts[-1][3] > 0.7*h:
        return False
    centers = [left + width/2 for left, _, width, _, _ in parts]
    pitch = (centers[-1] - centers[0]) / (len(centers) - 1)
    if any(abs(b-a-pitch) > 0.25*pitch for a, b in pairwise(centers)):
        return False
    # A slashed zero can have two holes.
    contours, _ = cv2.findContours(mask[y:y+h, x:x+w], cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    return len(contours) in (2, 3)


def _power(image, box, base, suffix):
    return _read_power(_mask(image, box), base, suffix)


def _read_power(mask, base, suffix):
    if mask is None:
        return None
    height = mask.shape[0]
    stats = cv2.connectedComponentsWithStats(mask)[2][1:]
    if len(stats) not in (len(base)+1, len(base)+2):
        return None
    parts = sorted(stats.tolist())
    if any(not 0 < b[0] - a[0] - a[2] <= height * 0.4 for a, b in pairwise(parts)):
        return None
    x, y, w, h, _ = parts[-1]
    # The tops can be flush. Compare the bottoms against every base character.
    for _, by, _, bh, _ in parts[:len(base)]:
        if bh < height * 0.5 or by + bh - y - h < height * 0.25 or y > by + 1:
            return None
    negative = len(parts) == len(base) + 2
    if len(suffix) > 1:
        # Never erase a written minus or invent a missing one from spelling.
        extra_digit = len(suffix) == 2 and suffix.isdecimal()
        if base != "10" or (not negative and not extra_digit):
            return None
        if (not negative or len(suffix) > 2 or suffix == "°?") and not _regular_ten(mask, parts):
            return None
    if negative:
        _, sy, sw, sh, area = parts[-2]
        if (base != "10" or sw < 3 * sh or not 0.45*w <= sw <= 1.5*w
                or area < sw * sh * 0.75 or abs(sy + sh/2 - y - h/2) > 0.2*h):
            return None
    digit = _digit(mask[y:y+h, x:x+w])
    if not digit or (suffix[-1] in "23" and suffix[-1] != ("2" if digit == "²" else "3")):
        return None
    return base + ("⁻" if negative else "") + digit


def recognized_output(
    png: bytes, raw: str, *, tsv_only: bool, columns: bool = False,
    page_words: list[Word] | None = None,
) -> str:
    """Keep TXT whitespace and TSV coordinates. Only map exactly aligned words."""
    if not raw.startswith(_HEADER):
        if "level\tpage_num\t" in raw or re.match(r"[1-5]\t\d+\t\d+\t", raw):
            raise ValueError("Unexpected Tesseract output layout")
        return raw
    lines = raw.split("\n")
    words = []
    for index, line in enumerate(lines[1:], 1):
        fields = line.rstrip("\r").split("\t", 11)
        if len(fields) != 12 or fields[0] not in ("1", "2", "3", "4", "5"):
            break
        if fields[0] == "5":
            words.append((index, fields))
    else:
        index = len(lines)
    text = "\n".join(lines[index:])
    if re.search(r"(?m)^[1-5]\t\d+\t\d+\t\d+\t\d+\t\d+\t", text):
        raise ValueError("Malformed Tesseract word data")
    if not tsv_only and text.split() != [fields[-1] for _, fields in words]:
        return text
    candidates = [(i, match) for i, (_, fields) in enumerate(words)
                  if (match := _WORD.fullmatch(fields[-1]))]
    if 0 < len(candidates) <= _MAX_BOXES:
        _correct_numbers(png, lines, words, candidates)
    if tsv_only:
        return "\n".join(lines)
    if columns:
        try:
            boxes = [Word(f[-1], *map(int, f[6:10])) for _, f in words]
            if page_words is not None and 8 <= len(boxes) <= 1000:
                page_words.extend(boxes)
            ordered = column_text(boxes)
        except ValueError:
            ordered = None
        if ordered:
            return ordered
    if not candidates or len(candidates) > _MAX_BOXES:
        return text
    tokens = iter(fields[-1] for _, fields in words)
    return re.sub(r"\S+", lambda _: next(tokens), text)


def _correct_numbers(png, lines, words, candidates):
    try:
        image = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_GRAYSCALE)
        if image is None:
            return
        samples = {}
        for i, match in candidates:
            row, fields = words[i]
            mask = _mask(image, tuple(map(int, fields[6:10])))
            value = _read_power(mask, *match.groups())
            if value:
                # Only a plain, correctly segmented reading may serve as a reference.
                if fields[-1] in ("102", "103") and value in ("10²", "10³"):
                    samples.setdefault((value, mask.shape), []).append(mask)
                fields[-1] = value
                lines[row] = "\t".join(fields)
        if samples:
            _match_repeats(image, words, lines, samples)
    except (ValueError, cv2.error):
        return


def _match_repeats(image, words, lines, samples):
    """Compare full words only within this image. Never chain inferred readings."""
    remaining = _MAX_BOXES
    comparisons = _MAX_COMPARISONS
    for row, fields in words:
        match = _UNCERTAIN_BASE.fullmatch(fields[-1])
        if not match:
            continue
        if not remaining:
            break
        remaining -= 1
        mask = _mask(image, tuple(map(int, fields[6:10])))
        value = _read_power(mask, "10", match[1])
        if value not in ("10²", "10³"):
            continue
        references = samples.get((value, mask.shape), ())
        tolerance = np.count_nonzero(mask) * 0.01
        for other in references:
            if not comparisons:
                return
            comparisons -= 1
            if np.count_nonzero(mask != other) <= tolerance:
                fields[-1] = value
                lines[row] = "\t".join(fields)
                break
