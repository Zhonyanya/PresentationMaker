"""Add evidence only for locally reconstructed predicates at visible addresses."""

from collections import defaultdict
from dataclasses import dataclass, replace

from app.presentations.source_blocks import TextBlock
from presentation_ml.knowledge_graph import EntityNode, RelationEdge
from presentation_ml.source_document import Evidence

from .semantic import _matches, catalog_entries
from .verified_metrics import Reading, readings


@dataclass(frozen=True)
class Candidate:
    reading: Reading
    sentence: int
    page: int | None
    quote: str


def _index(source, graph, sent):
    """Use all eligible sentences for collision detection, visible ones for support."""
    blocks = {b.id: b for b in source.blocks if isinstance(b, TextBlock)}
    existing = {n.name.casefold() for n in graph.nodes if n.kind == "metric"}
    occupied = {(edge.block_id, edge.span) for edge in graph.edges}
    sites = defaultdict(set)
    found = {}
    for number, (start, citation) in enumerate(catalog_entries(source), 1):
        block_id, quote = citation.block_id, citation.quote
        block = blocks[block_id]
        key = block_id, start, start + len(quote)
        if key not in sent or (block_id, key[1:]) in occupied:
            continue
        for reading in readings(quote):
            name = reading.name.casefold()
            if name in existing:
                continue
            found.setdefault(key, []).append(Candidate(reading, number, block.page, quote))
            sites[name].add(key)
    if not found:
        return {}
    # Inspect the rest of the catalog, including hidden sentences, for competing
    # amounts even if those sentences do not match a supported predicate.
    for start, citation in catalog_entries(source):
        text = citation.quote.casefold()
        if not any(c.isdigit() for c in text):
            continue
        for name, addresses in sites.items():
            if len(addresses) == 1 and name in text:
                addresses.add((citation.block_id, start, start + len(citation.quote)))
    return {
        key: candidates
        for key, candidates in found.items()
        if len(sites[candidates[0].reading.name.casefold()]) == 1
    }


def promote(source, assessment, selected, sent, *, limit, reserved=None):
    """Keep earlier IDs, prefer agreements, then use unclaimed source sentences."""
    graph = assessment.graph
    if graph is None or len(selected) >= limit or not sent:
        return assessment, selected
    candidates = _index(source, graph, sent)
    decisions = list(assessment.decisions)
    nodes = {}
    used = set()

    def extend(key, candidate, index=None):
        nonlocal graph, selected
        reading = candidate.reading
        if len(selected) >= limit or (key, reading.relation) in used:
            return
        name = reading.name
        node = nodes.get(name) or EntityNode(len(graph.nodes), "metric", name, ())
        edge = RelationEdge(
            node.id,
            reading.relation,
            node.id,
            "reported",
            candidate.page,
            candidate.quote,
            reading.fields,
            block_id=key[0],
            span=key[1:],
        )
        evidence = Evidence(key[0], edge)
        if index is not None:
            decision = decisions[index]
            if not _matches(decision.fact, edge, {node.id: name}):
                return
            decisions[index] = replace(
                decision, verdict="corroborated", reason="matched", evidence=evidence
            )
        if name not in nodes:
            graph = replace(graph, nodes=(*graph.nodes, node))
            nodes[name] = node
        graph = replace(graph, edges=(*graph.edges, edge))
        selected = (*selected, evidence)
        used.add((key, reading.relation))

    for i, decision in enumerate(decisions):
        if decision.reason == "unconfirmed" and decision.fact is not None:
            key = decision.fact.evidence.block_id, decision.start, decision.stop
            for candidate in candidates.get(key, ()):
                extend(key, candidate, i)
    # A rejected proposal cannot reappear as a local fact from that sentence.
    if reserved is not None:
        for key, items in candidates.items():
            for candidate in items:
                if candidate.sentence not in reserved:
                    extend(key, candidate)
    return replace(assessment, graph=graph, decisions=tuple(decisions)), selected
