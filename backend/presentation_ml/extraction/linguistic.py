"""Analyze unchanged source text. Offsets are block-relative Unicode code points."""

from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

from natasha import NewsEmbedding, NewsMorphTagger, NewsSyntaxParser, Segmenter
from natasha.morph.lemma import grams_sim
from natasha.morph.vocab import OC_UD_INDEX, OC_UD_POS

from app.presentations.source_blocks import SourceDocument, TextBlock

# Bound parser memory on OCR noise without inventing sentence boundaries.
MAX_TOKENS = 256
MAX_CHARS = 4096
MAX_TOKEN_CHARS = 128
type Issue = Literal[
    'too_many_characters', 'too_many_tokens', 'token_too_long', 'invalid_tree', 'misalignment',
]


@dataclass(frozen=True, slots=True)
class Token:
    id: int
    start: int
    stop: int
    text: str
    lemma: str
    pos: str
    features: tuple[tuple[str, str], ...]
    head: int | None
    relation: str


@dataclass(frozen=True, slots=True)
class Sentence:
    block_id: str
    page: int | None
    start: int
    stop: int
    text: str
    tokens: tuple[Token, ...]
    issue: Issue | None = None


@lru_cache(maxsize=1)
def morphology():
    from pymorphy3 import MorphAnalyzer

    return MorphAnalyzer()


@lru_cache(maxsize=1)
def news_embedding():
    """Share read-only weights across Natasha taggers, never document data."""
    return NewsEmbedding()


@lru_cache(maxsize=1)
def _models():
    embedding = news_embedding()
    return NewsMorphTagger(embedding), NewsSyntaxParser(embedding), morphology()


def _lemma(vocab, word, pos, features):
    # Natasha 1.6's MorphVocab depends on pymorphy2 and removed Python APIs.
    # Rank pymorphy3 parses by agreement with the contextual Natasha analysis.
    if not any('а' <= char <= 'я' or char == 'ё' for char in word.lower()):
        return word.lower()

    def agreement(form):
        tag = form.tag
        ud = dict(OC_UD_INDEX[g] for g in tag.grammemes if g in OC_UD_INDEX)
        return grams_sim(OC_UD_POS.get(tag.POS, 'X'), ud, pos, features), form.score

    best = max(vocab.parse(word), key=agreement, default=None)
    return best.normal_form if best else word.lower()


def valid_tree(heads: tuple[int | None, ...]) -> bool:
    """Require one root and a terminating path from every one-based token."""
    if heads.count(None) != 1:
        return False
    done = set()
    for current in range(1, len(heads) + 1):
        path = set()
        while current is not None and current not in done:
            if current in path or not 1 <= current <= len(heads):
                return False
            path.add(current)
            current = heads[current - 1]
        done.update(path)
    return True


def _parse(segmenter, text: str, offset: int) -> tuple[tuple[Token, ...], Issue | None]:
    if len(text) > MAX_CHARS:
        return (), 'too_many_characters'
    spans = list(segmenter.tokenize(text))
    if len(spans) > MAX_TOKENS:
        return (), 'too_many_tokens'
    # Long OCR artifacts with repeated suffixes can exhaust the dictionary parser's stack.
    if any(len(span.text) > MAX_TOKEN_CHARS for span in spans):
        return (), 'token_too_long'
    if not spans:
        return (), 'misalignment'
    tagger, parser, vocab = _models()
    words = [span.text for span in spans]
    morph = tagger(words).tokens
    syntax = parser(words).tokens
    if ([t.text for t in morph] != words or [t.text for t in syntax] != words
            or [t.id for t in syntax] != [str(i) for i in range(1, len(words) + 1)]):
        return (), 'misalignment'
    heads = tuple(int(t.head_id) or None for t in syntax)
    if not valid_tree(heads) or any(
        (head is None) != (token.rel == 'root')
        for head, token in zip(heads, syntax, strict=True)
    ):
        return (), 'invalid_tree'
    tokens = tuple(
        Token(i, offset + span.start, offset + span.stop, span.text,
              _lemma(vocab, span.text, tag.pos, tag.feats), tag.pos,
              tuple(sorted(tag.feats.items())), head, link.rel)
        for i, (span, tag, link, head) in enumerate(
            zip(spans, morph, syntax, heads, strict=True), 1
        )
    )
    return tokens, None


def analyze_source(source: SourceDocument) -> Iterator[Sentence]:
    """Yield analyzed sentences or explicit issues, preserving source order and spans."""
    segmenter = Segmenter()
    for block in source.blocks:
        if not isinstance(block, TextBlock) or not block.text.strip():
            continue
        for sent in segmenter.sentenize(block.text):
            if not sent.text.strip():
                continue
            tokens, issue = _parse(segmenter, sent.text, sent.start)
            yield Sentence(block.id, block.page, sent.start, sent.stop, sent.text, tokens, issue)
