"""Local ranking for an overflowing evidence packet. Never generate or edit claims."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache
from math import log2
from typing import TYPE_CHECKING

from .extraction.linguistic import morphology

if TYPE_CHECKING:
    from .knowledge_graph import KnowledgeGraph
    from .source_document import Evidence

_WORD = re.compile(r'\b[а-яёa-z0-9]{2,48}\b', re.I)
_STOP = frozenset('по от до за на об из для это как или про год ооо ао слайд презентация'.split())


def _matches(graph, groups, topic):
    """Match only query terms, discounting those common across the document."""
    if not topic:
        return [0.] * len(groups)

    @lru_cache(maxsize=4096)
    def lemma(word):
        if re.search('[а-яё]', word):
            return morphology().parse(word)[0].normal_form
        return word

    query = set()
    for word in _WORD.findall(topic[:2048].casefold()):
        query.add(lemma(word))
        query.difference_update(_STOP)
        if len(query) == 32:
            break
    if not query:
        return [0.] * len(groups)

    def match(text):
        return {lemma(w) for w in _WORD.findall(text.casefold())} & query

    active = {n for group in groups for i in group for n in (i.edge.subject, i.edge.target)}
    names = {node.id: match(' '.join((node.name, *node.aliases)))
             for node in graph.nodes if node.id in active}
    overlap = []
    for group in groups:
        terms = set()
        for item in group:
            edge = item.edge
            terms.update(names[edge.subject], names[edge.target])
            for key, value in edge.qualifiers:
                if key not in {'row', 'table', 'version', 'negated'}:
                    terms.update(match(value))
            if edge.verb:
                terms.update(match(edge.verb))
        overlap.append(terms)
    counts = Counter(w for terms in overlap for w in terms)
    weights = {w: 1 + log2(len(groups) / n) for w, n in sorted(counts.items())}
    total = sum(weights.values()) or 1
    return [sum(weights[w] for w in sorted(terms)) / total for terms in overlap]


@dataclass
class _Bundle:
    items: list[Evidence]
    score: float
    nodes: set[int]
    blocks: set[tuple[str, int]]
    relations: set[str]


def _features(graph, groups, topic):
    neighbors = defaultdict(set)
    support = defaultdict(set)
    for edge in graph.edges:
        if edge.block_id is not None:
            support[edge.assertion_key].add((edge.block_id, edge.paragraph))
    for group in groups:
        for item in group:
            edge = item.edge
            if edge.subject != edge.target:
                neighbors[edge.subject].add(edge.target)
                neighbors[edge.target].add(edge.subject)

    for group, relevance in zip(groups, _matches(graph, groups, topic), strict=True):
        nodes = {n for i in group for n in (i.edge.subject, i.edge.target)}
        centrality = max(min(3, log2(1 + len(neighbors[n]))) for n in nodes)
        repeats = max(len(support[i.edge.assertion_key]) for i in group)
        # Saturate weak signals. Repetition in a report is not corroboration.
        score = 10 * relevance + .4 * centrality + .4 * min(2, max(0, repeats - 1))
        if any(i.edge.conflict for i in group):
            score += 1.5
        if any(i.row or 'period' in dict(i.edge.qualifiers) for i in group):
            score += .8
        yield _Bundle(group, score, nodes, {(i.block_id, i.edge.paragraph) for i in group},
                      {i.edge.relation for i in group})


def _join_quotes(graph, groups):
    """Keep connected conflict groups and shared spans together, even across duplicates."""
    owner = {item.edge.assertion_key: i for i, group in enumerate(groups) for item in group}
    links = defaultdict(set)
    first = {}
    for edge in graph.edges:
        if edge.assertion_key not in owner:
            continue
        locations = []
        if edge.output_group is not None:
            locations.append(edge.output_group)
        if edge.table_column is not None:
            fields = dict(edge.qualifiers)
            locations.append((fields['table'], fields['row']))
        elif edge.span is not None and (edge.sentence_span or not edge.output_group):
            locations.append((edge.block_id, edge.sentence_span or edge.span))
        i = owner[edge.assertion_key]
        for location in locations:
            j = first.setdefault(location, i)
            if i != j:
                links[i].add(j)
                links[j].add(i)

    visited = set()
    for i in range(len(groups)):
        if i in visited:
            continue
        component = {i}
        stack = [i]
        while stack:
            fresh = links.get(stack.pop(), set()) - component
            component.update(fresh)
            stack.extend(fresh)
        visited.update(component)
        yield [item for index in sorted(component) for item in groups[index]]


def rank_bundles(graph: KnowledgeGraph, groups: list[list[Evidence]], limit: int,
                 topic: str | None) -> tuple[Evidence, ...]:
    """Greedily cover new blocks and predicates. Stable ties use the prior order."""
    remaining = list(_features(graph, list(_join_quotes(graph, groups)), topic))
    selected = []
    blocks, relations, nodes = set(), set(), set()

    def priority(bundle):
        return (bundle.score + 2 * bool(bundle.blocks - blocks)
                + .6 * bool(bundle.relations - relations)
                - len(bundle.nodes & nodes) / len(bundle.nodes))

    while len(selected) < limit:
        space = limit - len(selected)
        eligible = (i for i, group in enumerate(remaining) if len(group.items) <= space)
        index = max(eligible, key=lambda i: priority(remaining[i]), default=None)
        if index is None:
            break
        chosen = remaining.pop(index)
        selected.extend(chosen.items)
        blocks.update(chosen.blocks)
        relations.update(chosen.relations)
        nodes.update(chosen.nodes)
    return tuple(selected)
