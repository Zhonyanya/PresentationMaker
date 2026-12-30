"""Mark proven internal sentence omissions without copying new source material."""

import re
from collections import defaultdict
from itertools import pairwise

_QUOTE = re.compile(r'«([^«»]+)»|“([^“”]+)”|"([^"]+)"')
_BREAK = re.compile(r"(?<=[.!?])\s+(?=[А-ЯЁA-Z0-9])")
_LIMITS = {
    "title": 200,
    "body": 4000,
    "subtitle": 400,
    "caption": 200,
    "notes": 10000,
    "leftTitle": 120,
    "rightTitle": 120,
    "bullets": 1000,
    "left": 1000,
    "right": 1000,
}


def _parts(text):
    return tuple(" ".join(part.split()) for part in _BREAK.split(text))


def _index(source):
    index = defaultdict(list)
    for match in _QUOTE.finditer(source):
        value = match[match.lastindex]
        parts = _parts(value)
        if len(parts) >= 2:
            index[parts[0], parts[-1]].append(parts)
    return index


def _repair(match, index):
    quote = match[0]
    value = quote[1:-1]
    if "…" in value or "..." in value:
        return quote
    shown = _parts(value)
    originals = index.get((shown[0], shown[-1]), ())
    if len(shown) < 2 or len(originals) != 1:
        return quote
    original = originals[0]
    if len(shown) >= len(original):
        return quote
    positions = {sentence: i for i, sentence in enumerate(original)}
    if len(positions) != len(original) or any(s not in positions for s in shown):
        return quote
    order = [positions[s] for s in shown]
    if any(a >= b for a, b in pairwise(order)):
        return quote
    # Retain exact layout, punctuation and casing, including paragraph breaks.
    boundaries = [m.start() for m in _BREAK.finditer(value)]
    for i in reversed(range(len(boundaries))):
        if order[i + 1] > order[i] + 1:
            at = boundaries[i]
            value = value[:at] + " […]" + value[at:]
    return quote[0] + value + quote[-1]


def protect_quotes(document, source, slide_ids=None):
    """Only alter visible text and notes in scope. Never truncate to fit a marker."""
    index = None

    def protect(text, limit):
        nonlocal index
        if not any(sign in text for sign in '«“"'):
            return text
        if index is None:
            index = _index(source)
        result = _QUOTE.sub(lambda match: _repair(match, index), text)
        if len(result.encode("utf-16-le")) > 2 * limit:
            return text
        return result

    for slide in document["slides"]:
        if slide_ids is not None and slide["id"] not in slide_ids:
            continue
        for field, limit in _LIMITS.items():
            value = slide.get(field)
            if isinstance(value, str):
                slide[field] = protect(value, limit)
            elif isinstance(value, list):
                slide[field] = [protect(item, limit) for item in value]
