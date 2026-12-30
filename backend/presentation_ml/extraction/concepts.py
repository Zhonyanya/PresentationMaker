"""Document-local candidates. Co-occurrence contributes salience, not factual edges."""

from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from itertools import groupby
from math import log1p, sqrt

from app.presentations.source_blocks import SourceDocument

from .linguistic import Sentence, Token, analyze_source
from .quantities import Quantity, extract_quantities


@dataclass(frozen=True, slots=True)
class NounGroup:
    block_id: str
    page: int | None
    sentence_start: int
    start: int
    stop: int
    text: str
    lemmas: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Concept:
    lemmas: tuple[str, ...]
    mentions: tuple[NounGroup, ...]
    score: float


@dataclass(frozen=True, slots=True)
class SourceTerms:
    groups: tuple[NounGroup, ...]
    concepts: tuple[Concept, ...]
    quantities: tuple[Quantity, ...]
    issues: tuple[Sentence, ...]


_NOUNS = {'NOUN', 'PROPN'}


def _modifier(token: Token) -> bool:
    if token.relation == 'amod':
        return token.pos in {'ADJ', 'DET'}
    if token.pos not in _NOUNS:
        return False
    return (token.relation in {'flat', 'flat:name', 'compound'}
            or token.relation == 'nmod' and dict(token.features).get('Case') == 'Gen')


def noun_groups(sentence: Sentence, *, excluded: frozenset[int] = frozenset()
                ) -> Iterator[NounGroup]:
    """Maximal contiguous nominal subtrees. Never join over a preposition or verb."""
    if sentence.issue:
        return
    tokens = sentence.tokens
    components = {}
    for token in tokens:
        if token.id in excluded or token.pos not in _NOUNS | {'ADJ', 'DET'}:
            continue
        parent = token
        while parent.head and _modifier(parent):
            head = tokens[parent.head - 1]
            if head.pos not in _NOUNS or head.id in excluded:
                break
            parent = head
        if parent.pos in _NOUNS:
            components[token.id] = parent.id

    for root, members in groupby(tokens, lambda t: components.get(t.id)):
        if root is None:
            continue
        part = list(members)
        if not any(t.pos in _NOUNS for t in part):
            continue
        start, stop = part[0].start, part[-1].stop
        yield NounGroup(
            sentence.block_id, sentence.page, sentence.start, start, stop,
            sentence.text[start - sentence.start:stop - sentence.start],
            tuple(t.lemma.casefold() for t in part),
        )


def _word_ranks(groups: tuple[NounGroup, ...]) -> dict[str, float]:
    # TextRank with symmetric weighted edges, window of four nominal words.
    graph = defaultdict(Counter)
    for _, sentence in groupby(groups, lambda g: (g.block_id, g.sentence_start)):
        words = [lemma for group in sentence for lemma in group.lemmas]
        for i, word in enumerate(words):
            graph.setdefault(word, Counter())
            for other in words[i + 1:i + 4]:
                if word != other:
                    graph[word][other] += 1
                    graph[other][word] += 1
    if not graph:
        return {}
    degree = {w: sum(neighbors.values()) for w, neighbors in graph.items()}
    scores = dict.fromkeys(graph, 1.0)
    for _ in range(30):
        dangling = sum(scores[w] for w in graph if not degree[w]) / len(graph)
        updated = {
            w: 0.15 + 0.85 * (dangling + sum(
                scores[v] * weight / degree[v] for v, weight in neighbors.items()
            ))
            for w, neighbors in graph.items()
        }
        if max(abs(updated[w] - scores[w]) for w in graph) < 1e-6:
            return updated
        scores = updated
    return scores


def rank_concepts(groups: Iterable[NounGroup], *, limit: int = 12) -> tuple[Concept, ...]:
    """Rank unique lemma sequences. Stable ties follow the first source occurrence."""
    if limit < 1:
        raise ValueError('Expected a positive concept limit')
    groups = tuple(groups)
    ranks = _word_ranks(groups)
    mentions = defaultdict(list)
    for group in groups:
        mentions[group.lemmas].append(group)
    concepts = []
    for key, items in mentions.items():
        score = sum(ranks[word] for word in key) / sqrt(len(key))
        concepts.append(Concept(key, tuple(items), score * log1p(len(items))))
    return tuple(sorted(concepts, key=lambda c: -c.score)[:limit])


def extract_terms(source: SourceDocument, *, limit: int = 12) -> SourceTerms:
    """Analyze the corrected source once and preserve skipped spans for diagnostics."""
    quantities = tuple(extract_quantities(source))
    covered = defaultdict(set)
    for q in quantities:
        if q.row is None:
            covered[q.block_id].update(range(q.start, q.stop))
    groups, issues = [], []
    for sentence in analyze_source(source):
        if sentence.issue:
            issues.append(sentence)
            continue
        excluded = frozenset(
            token.id for token in sentence.tokens if token.start in covered[sentence.block_id]
        )
        groups.extend(noun_groups(sentence, excluded=excluded))
    return SourceTerms(tuple(groups), rank_concepts(groups, limit=limit), quantities, tuple(issues))
