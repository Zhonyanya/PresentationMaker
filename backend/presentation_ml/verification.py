"""Read-only diagnostics on the final deck. Never promote a quotation to proof by itself."""

import logging
import re
from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from time import monotonic
from typing import Literal

from app.presentations.source_blocks import SourceDocument, TextBlock

from .extraction.conflicts import _amount
from .knowledge_graph import (
    KnowledgeGraph,
    RelationEdge,
    ReportText,
    _sentences,
    build_knowledge_graph,
)
from .source_document import prepare_evidence

type Verdict = Literal['SUPPORTED', 'CONTRADICTED', 'INSUFFICIENT_EVIDENCE', 'UNVERIFIED']


@dataclass(frozen=True)
class Address:
    block_id: str
    page: int | None
    start: int | None = None
    stop: int | None = None
    row: int | None = None


@dataclass(frozen=True)
class Check:
    slide_id: str
    field: str
    start: int
    stop: int
    part: int
    verdict: Verdict
    reason: str
    evidence: tuple[Address, ...] = ()


_collector = ContextVar('slide_checks', default=None)


@contextmanager
def capture_checks():
    """Collect diagnostics locally without changing the generation/revision contract."""
    items = []
    token = _collector.set(items)
    try:
        yield items
    finally:
        _collector.reset(token)


def _key(text):
    return ' '.join(text.casefold().split())


@dataclass(frozen=True)
class _Assertion:
    relation: tuple
    context: tuple
    values: tuple
    negative: bool
    disputed: bool


def _assertion(graph: KnowledgeGraph, edge: RelationEdge) -> _Assertion:
    def endpoint(index):
        node = graph.nodes[index]
        return node.kind, _key(node.name)

    relation = (endpoint(edge.subject), edge.relation, endpoint(edge.target), edge.verb)
    fields = dict(edge.qualifiers)
    status = 'reported' if edge.status == 'denied' else edge.status
    negative = fields.pop('negated', '') == 'true' or edge.status == 'denied'
    values = {}
    if 'value' in fields and 'unit' in fields and (quantity := _amount(fields)):
        fields['unit'], values['value'] = quantity
        del fields['value']
    for name in ('value', 'before', 'after', 'first_value', 'second_value', 'delta'):
        if name in fields:
            values[name] = fields.pop(name)
    context = (status, tuple(sorted(fields.items())))
    return _Assertion(relation, context, tuple(sorted(values.items())), negative,
                      bool(edge.conflict))


class _Index:
    def __init__(self, source, graph):
        self.by_relation = defaultdict(list)
        self.sentences = defaultdict(list)
        self.tables = defaultdict(list)
        for block in source.blocks:
            if isinstance(block, TextBlock):
                for start, text in _sentences(ReportText(block.page, block.text, block.id)):
                    self.sentences[' '.join(text.split())].append(
                        Address(block.id, block.page, start, start + len(text)))
        for edge in graph.edges:
            if edge.table_row is not None:
                fields = dict(edge.qualifiers)
                if edge.relation == 'metric_comparison':
                    key = (_key(graph.nodes[edge.target].name),
                           _key(graph.nodes[edge.subject].name),
                           fields['first_period'], fields['second_period'])
                    pair = fields['first_value'], fields['second_value']
                    address = Address(fields['table'], edge.page, row=int(fields['row']))
                    self.tables[key].append((pair, address))
                continue
            if edge.span is not None:
                address = Address(edge.block_id, edge.page, *edge.span)
            else:
                address = next((a for a in self.sentences.get(edge.quote, ())
                                if a.block_id == edge.block_id), None)
            if not address:
                continue
            addresses = [address]
            if edge.reference:
                anchor = edge.reference.anchor
                addresses.append(Address(anchor.block_id, anchor.page, anchor.start,
                                         anchor.start + len(anchor.quote)))
            claim = _assertion(graph, edge)
            self.by_relation[claim.relation].append((claim, addresses))

    def resolve(self, claim):
        related = self.by_relation.get(claim.relation, ())
        matches = [(s, a) for s, a in related if s.context == claim.context]
        if not matches:
            return 'INSUFFICIENT_EVIDENCE', 'context' if related else 'relation', ()
        evidence = tuple(dict.fromkeys(a for _, addresses in matches for a in addresses))
        outcomes = set()
        for source, _ in matches:
            if source.disputed:
                return 'INSUFFICIENT_EVIDENCE', 'source_conflict', evidence
            if source.values == claim.values:
                outcomes.add('polarity' if source.negative != claim.negative else 'match')
            elif not source.negative and not claim.negative:
                outcomes.add('value')
        if not outcomes:
            return 'INSUFFICIENT_EVIDENCE', 'other_negative', evidence
        if len(outcomes) > 1:
            return 'INSUFFICIENT_EVIDENCE', 'source_conflict', evidence
        reason, = outcomes
        return ('SUPPORTED' if reason == 'match' else 'CONTRADICTED'), reason, evidence

    def table(self, title, body):
        # The renderer in source_reply emits exactly one comparison per body.
        lines = body.splitlines()
        if len(lines) != 3:
            return None
        pattern = r'(\d{4}) — ([+-]?\d[\d ]*(?:[.,]\d+)?%?)'
        a, b = [re.fullmatch(pattern, line) for line in lines[1:]]
        if not a or not b:
            return None
        return self.comparison(title, lines[0], a[1], b[1], (a[2], b[2]))

    def comparison(self, title, group, first, second, observed):
        rows = self.tables.get((_key(title), _key(group), first, second), ())
        if not rows:
            return 'INSUFFICIENT_EVIDENCE', 'table_context', ()
        addresses = tuple(address for _, address in rows)

        def normalized(pair):
            return tuple((Decimal(''.join(v.split()).rstrip('%').replace(',', '.')),
                          v.endswith('%')) for v in pair)

        values = {normalized(pair) for pair, _ in rows}
        if len(values) != 1:
            return 'INSUFFICIENT_EVIDENCE', 'source_conflict', addresses
        if normalized(observed) not in values:
            return 'CONTRADICTED', 'table_value', addresses
        return 'SUPPORTED', 'table_row', addresses


def _fields(slide) -> Iterator[tuple[str, str]]:
    for name in ('title', 'subtitle', 'body', 'leftTitle', 'rightTitle', 'caption', 'notes'):
        if slide.get(name):
            yield name, slide[name]
    for name in ('bullets', 'left', 'right'):
        for index, value in enumerate(slide.get(name, ())):
            yield f'{name}[{index}]', value
    for i, item in enumerate((slide.get('composition') or {}).get('items', ())):
        for name in ('title', 'detail'):
            yield f'composition.items[{i}].{name}', item[name]


def verify_document(source: SourceDocument, document: dict, *, graph: KnowledgeGraph | None = None,
                    slide_ids=None, until: float | None = None) -> tuple[Check, ...]:
    """Offsets are Python character indices within the indicated final field and source block."""
    if graph is None:
        graph, _ = prepare_evidence(source, limit=None)
    index = _Index(source, graph)
    checks = []
    cache = {}
    for slide in document['slides']:
        sid = slide['id']
        if slide_ids is not None and sid not in slide_ids:
            continue
        for field, text in _fields(slide):
            if field == 'body' and (table := index.table(slide.get('title', ''), text)):
                checks.append(Check(sid, field, 0, len(text), 0, *table))
                continue
            for line in re.finditer(r'[^\r\n]+', text):
                for offset, sentence in _sentences(ReportText(None, line[0])):
                    start = line.start() + offset
                    where = sid, field, start, start + len(sentence)
                    if until is not None and monotonic() >= until:
                        checks.append(Check(*where, 0, 'UNVERIFIED', 'budget'))
                        continue
                    if sentence not in cache:
                        claims = ()
                        if len(sentence) <= 800:
                            parsed = build_knowledge_graph([ReportText(None, sentence, 'claim')])
                            claims = tuple(index.resolve(_assertion(parsed, e))
                                           for e in parsed.edges)
                        if not claims:
                            literal = index.sentences.get(' '.join(sentence.split()), ())
                            claims = (('UNVERIFIED', 'literal' if literal else 'unsupported',
                                       tuple(literal[:1])),)
                        cache[sentence] = claims
                    for part, result in enumerate(cache[sentence]):
                        checks.append(Check(*where, part, *result))
        chart = slide.get('composition') or {}
        if chart.get('kind') == 'comparison':
            first, second = chart['series']
            unit = chart.get('unit') or ''
            for i, group in enumerate(chart['categories']):
                pair = tuple(str(series['values'][i]) + unit for series in (first, second))
                result = index.comparison(slide['title'], group, first['label'],
                                          second['label'], pair)
                checks.append(Check(sid, 'composition', 0, 0, i, *result))
        for name in ('sourceMaterial', 'composition'):
            if slide.get(name) and slide[name].get('kind') not in ('comparison', 'caveats'):
                checks.append(Check(sid, name, 0, 0, 0, 'UNVERIFIED', 'visual'))
    return tuple(checks)


def diagnose(source, document, deadline, *, graph=None, slide_ids=None):
    """Diagnostics must not veto an otherwise valid deck or expose its text in logs."""
    logger = logging.getLogger(__name__)
    try:
        seconds = (datetime.fromisoformat(deadline) - datetime.now(UTC)).total_seconds() - 11
        if seconds <= 0:
            logger.info('slide_verification skipped=budget')
            return ()
        until = monotonic() + min(2., seconds)
        checks = verify_document(source, document, graph=graph, slide_ids=slide_ids, until=until)
        if (collector := _collector.get()) is not None:
            collector.extend(checks)
        counts = Counter(item.verdict for item in checks)
        logger.info('slide_verification supported=%d contradicted=%d insufficient=%d unverified=%d',
                    counts['SUPPORTED'], counts['CONTRADICTED'], counts['INSUFFICIENT_EVIDENCE'],
                    counts['UNVERIFIED'])
        return checks
    except Exception:
        logger.warning('slide_verification unavailable')
        return ()
