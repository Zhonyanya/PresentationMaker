"""Conservative coordination boundaries for a single, unchanged source sentence."""

import re
from dataclasses import dataclass
from itertools import pairwise

from app.presentations.source_blocks import SourceDocument, TextBlock
from presentation_ml.extraction.linguistic import MAX_CHARS, Sentence, Token, analyze_source

_PAIRS = {
    '(': ')', '[': ']', '{': '}', '«': '»', '„': '“', '“': '”', '"': '"',
    "'": "'", '‘': '’', '‹': '›',
}
_SEPARATOR = re.compile(r';|(?:,\s*|\s+)(?P<word>а|но|прич[её]м|и)(?=\s)', re.I)
# A conjunct can be attached to the main verb even inside a subordinate clause.
_DEPENDENT = re.compile(
    r'\b(?:если|бы|чтобы|что|котор[а-яё]+|поскольку|когда|пока|ибо|'
    r'(?:так|потому)\s+как|ведь|при|в\s+случае|из-за\s+того|не\s+только|а\s+также)\b', re.I,
)


@dataclass(frozen=True, slots=True)
class Clause:
    text: str
    start: int
    stop: int
    connector: str | None


def _outside(text: str) -> str | None:
    """Mask protected ranges without moving offsets or creating whitespace."""
    stack = []
    chars = list(text)
    for i, char in enumerate(text):
        if (char in "'’" and 0 < i < len(text) - 1
                and text[i-1].isalpha() and text[i+1].isalpha()):
            continue
        if stack and char == stack[-1]:
            stack.pop()
        elif char in _PAIRS:
            stack.append(_PAIRS[char])
        elif char in _PAIRS.values():
            return None
        elif not stack:
            continue
        chars[i] = '#'
    return None if stack else ''.join(chars)


def _analyze(text: str) -> Sentence | None:
    sentences = analyze_source(SourceDocument((TextBlock('clause', text),)))
    first = next(sentences, None)
    if first is None or next(sentences, None) is not None:
        return None
    return first


def _predicate(token: Token) -> bool:
    features = dict(token.features)
    return token.pos == 'VERB' and (
        features.get('VerbForm') == 'Fin'
        or (features.get('VerbForm') == 'Part' and features.get('Variant') == 'Short')
    )


def _independent(text: str) -> bool:
    sentence = _analyze(text)
    if not sentence or sentence.issue:
        return False
    root = next(t for t in sentence.tokens if t.head is None)
    subjects = [t for t in sentence.tokens
                if t.head == root.id and t.relation in {'nsubj', 'nsubj:pass'}]
    if not _predicate(root) or len(subjects) != 1 or subjects[0].pos not in {'NOUN', 'PROPN'}:
        return False
    return not any(t.head == subjects[0].id and t.relation == 'conj' for t in sentence.tokens)


def _main_predicate(token: Token, tokens: tuple[Token, ...], mask: str) -> bool:
    while True:
        if not _predicate(token) or mask[token.start] == '#':
            return False
        if token.head is None:
            return True
        if token.relation not in {'conj', 'parataxis'}:
            return False
        token = tokens[token.head - 1]


def _boundaries(tokens: tuple[Token, ...], candidates: list[re.Match[str]], mask: str):
    predicates = (t for t in tokens if _main_predicate(t, tokens, mask))
    by_start = {t.start: t for t in tokens}
    for left, right in pairwise(predicates):
        between = []
        for match in candidates:
            if not left.stop <= match.start() < match.end() <= right.start:
                continue
            # A list can contain a separate «и» before the actual boundary.
            if (match.group('word') or '').lower() == 'и':
                cc = by_start.get(match.start('word'))
                if not cc or cc.relation != 'cc' or cc.head != right.id:
                    continue
            between.append(match)
        if len(between) == 1:
            yield between[0]


def _pieces(text: str, start: int, cuts: list[re.Match[str]]) -> tuple[Clause, ...]:
    out = []
    pos, connector = 0, None
    for cut in [*cuts, None]:
        stop = cut.start() if cut else len(text)
        span = text[pos:stop]
        body = span.strip()
        if not body:
            return ()
        offset = start + pos + len(span) - len(span.lstrip())
        out.append(Clause(body, offset, offset + len(body), connector))
        if cut:
            pos = cut.end()
            connector = (cut.group('word') or ';').lower()
    return tuple(out)


def split_clauses(text: str, *, start: int) -> tuple[Clause, ...]:
    """Return original block slices. Empty means the sentence was rejected."""
    if start < 0 or len(text) > MAX_CHARS or '?' in text or not text.strip():
        return ()
    mask = _outside(text)
    if mask is None:
        return ()
    sentence = _analyze(text)
    if not sentence or sentence.issue not in (None, 'invalid_tree'):
        return ()
    candidates = [] if _DEPENDENT.search(mask) else list(_SEPARATOR.finditer(mask))
    if sentence.issue == 'invalid_tree':
        # No recursion or guesses about a shared subject after a failed parse.
        cuts = [m for m in candidates if m[0].startswith((',', ';'))]
        if not cuts:
            return ()
        parts = _pieces(text, start, cuts)
        return parts if all(_independent(c.text) for c in parts) else ()
    cuts = list(_boundaries(sentence.tokens, candidates, mask)) if candidates else []
    return _pieces(text, start, cuts)
