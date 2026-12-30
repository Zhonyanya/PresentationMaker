"""Verify isolated reported observations before extending a per-request graph."""

import re
from dataclasses import replace

from app.presentations.source_blocks import TextBlock, source_text
from presentation_ml.knowledge_graph import EntityNode, RelationEdge
from presentation_ml.source_document import Evidence

from .semantic import _matches

# A closed vocabulary prevents treating e.g. "Прогноз выручки" as a reported metric.
_LABEL = re.compile(
    r"(?P<subject>Выручка|Чистая прибыль|Операционная прибыль|Прибыль|Расходы|Доходы)"
    r" за (?P<period>(?:19|20)[0-9]{2} год)(?: — |: )"
    r"(?P<value>[0-9]+(?:,[0-9]+)?) (?P<unit>(?:(?:тыс\.|млн|млрд) )?рублей)\.?"
)


def promote(source, assessment, selected, sent, *, limit):
    """Only consume validated decisions from this request, never raw model rows."""
    graph = assessment.graph
    if graph is None or len(selected) >= limit:
        return assessment, selected
    blocks = {b.id: b for b in source.blocks if isinstance(b, TextBlock)}
    decisions = list(assessment.decisions)
    original = None
    for i, decision in enumerate(decisions):
        if len(selected) >= limit:
            break
        if decision.reason != "unconfirmed" or decision.fact is None:
            continue
        citation = decision.fact.evidence
        key = citation.block_id, decision.start, decision.stop
        if key not in sent or blocks[citation.block_id].text.strip() != citation.quote:
            continue
        match = _LABEL.fullmatch(citation.quote)
        if not match:
            continue
        name = match["subject"]
        if original is None:
            original = source_text(source).casefold()
        # Abstain even when another mention is outside the model's sample.
        if original.count(name.casefold()) != 1 or any(
            n.kind == "metric" and n.name.casefold() == name.casefold() for n in graph.nodes
        ):
            continue
        node = EntityNode(len(graph.nodes), "metric", name, ())
        edge = RelationEdge(
            node.id,
            "metric_observation",
            node.id,
            "reported",
            decision.page,
            citation.quote,
            tuple((k, match[k]) for k in ("value", "unit", "period")),
            block_id=citation.block_id,
            span=(decision.start, decision.stop),
        )
        if not _matches(decision.fact, edge, {node.id: name}):
            continue
        evidence = Evidence(citation.block_id, edge)
        graph = replace(graph, nodes=(*graph.nodes, node), edges=(*graph.edges, edge))
        selected = (*selected, evidence)
        decisions[i] = replace(
            decision, verdict="corroborated", reason="matched", evidence=evidence
        )
    return replace(assessment, graph=graph, decisions=tuple(decisions)), selected
