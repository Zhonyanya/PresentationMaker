"""Read-only diagnostics on the final deck. Never promote a quotation to proof by itself."""

import logging
import re
from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from dataclasses import field as data_field
from datetime import UTC, datetime
from decimal import Decimal
from time import monotonic
from typing import Literal

from app.presentations.source_blocks import SourceDocument, TextBlock

from .extraction.conflicts import _amount, _day, observation_points, period_key
from .extraction.context import allows_period, period_anchors
from .extraction.quantities import bound_kind, disjoint_bounds, product_count
from .extraction.report_relations import _HEADING, pending_heading, results_heading
from .knowledge_graph import (
    KnowledgeGraph,
    RelationEdge,
    ReportText,
    _sentences,
    build_knowledge_graph,
)
from .source_document import prepare_evidence, source_digest

type Verdict = Literal['SUPPORTED', 'CONTRADICTED', 'INSUFFICIENT_EVIDENCE', 'UNVERIFIED']


@dataclass(frozen=True)
class Address:
    block_id: str
    page: int | None
    start: int | None = None
    stop: int | None = None
    row: int | None = None
    column: int | None = None
    role: Literal['fact', 'reference', 'period_source'] = 'fact'
    quote: str | None = data_field(default=None, repr=False)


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
    bound: str
    direction: str | None


def _assertion(graph: KnowledgeGraph, edge: RelationEdge) -> _Assertion:
    def endpoint(index):
        node = graph.nodes[index]
        return node.kind, _key(node.name)

    relation = (endpoint(edge.subject), edge.relation, endpoint(edge.target), edge.verb)
    fields = dict(edge.qualifiers)
    direction = fields.pop('direction', None) if edge.relation == 'metric_observation' else None
    bound = bound_kind(fields)
    fields.pop('bound', None)
    values = {}
    if edge.product_lemma:
        values['value'] = product_count(fields, edge.relation)
        fields.pop('value')
        fields.pop('scale', None)
        # A standalone slide can describe the same series with a production verb.
        if edge.is_output:
            fields.pop('unit', None)
            relation = (endpoint(edge.subject), 'produces', ('product', edge.product_lemma),
                        edge.verb)
        else:
            fields['unit'] = edge.product_lemma
    status = 'reported' if edge.status == 'denied' else edge.status
    negative = fields.pop('negated', '') == 'true' or edge.status == 'denied'
    if edge.table_column is not None:
        fields.pop('table')
        fields.pop('row')
    if edge.relation == 'rate_decision':
        fields['period'] = _day(fields['period'])
        values['decision'] = fields.pop('decision')
        values['change'] = int(fields.pop('change'))
    if edge.relation == 'scheduled_for':
        month, day, year = _day(fields.pop('value'))
        fields['event_year'] = str(year or '')
        values['value'] = (month, day)
    if isinstance(fields.get('period'), str):
        fields['period'] = period_key(fields['period'])
    # Opposite deltas are competing values, even when no year was available
    # to form a dated conflict group in the document graph.
    if edge.relation == 'metric_change' and 'delta' in fields and 'direction' in fields:
        values['direction'] = fields.pop('direction')
    unit = fields.get('unit')
    for name in ('value', 'before', 'after', 'first_value', 'second_value', 'delta'):
        if name in fields:
            raw = fields.pop(name)
            if unit and (quantity := _amount({'value': raw, 'unit': unit})):
                fields['unit'], values[name] = quantity
            elif re.fullmatch(r'[+-]?\d[\d ]*(?:[.,]\d+)?', raw):
                values[name] = Decimal(raw.replace(' ', '').replace(',', '.'))
            else:
                values[name] = raw
    context = (status, tuple(sorted(fields.items())))
    return _Assertion(relation, context, tuple(sorted(values.items())), negative,
                      bool(edge.conflict), bound, direction)


def _expired(until):
    return until is not None and monotonic() >= until


class _Index:
    def __init__(self, source, graph, until):
        self.by_relation = defaultdict(list)
        self.sentences = defaultdict(list)
        self.tables = defaultdict(list)
        blocks = {}
        periods = period_anchors(source.blocks) if any(e.period_anchor for e in graph.edges) else {}
        for block in source.blocks:
            if _expired(until):
                return
            if isinstance(block, TextBlock):
                blocks[block.id] = block
                for start, text in _sentences(ReportText(block.page, block.text, block.id)):
                    self.sentences[' '.join(text.split())].append(
                        Address(block.id, block.page, start, start + len(text)))
        for edge in graph.edges:
            if _expired(until):
                return
            if edge.table_row is not None:
                fields = dict(edge.qualifiers)
                if edge.relation == 'metric_comparison':
                    key = (_key(graph.nodes[edge.target].name),
                           _key(graph.nodes[edge.subject].name),
                           fields['first_period'], fields['second_period'])
                    pair = fields['first_value'], fields['second_value']
                    address = Address(fields['table'], edge.page, row=int(fields['row']))
                    self.tables[key].append((pair, address))
                if edge.table_column is None:
                    continue
                address = Address(fields['table'], edge.page, row=int(fields['row']),
                                  column=edge.table_column)
            elif edge.span is not None:
                address = Address(edge.block_id, edge.page, *edge.span)
            else:
                address = next((a for a in self.sentences.get(edge.quote, ())
                                if a.block_id == edge.block_id), None)
            if not address:
                continue
            addresses = [address]
            if anchor := edge.period_anchor:
                # Revalidate both source slices even if a caller supplied a cached graph.
                block = blocks.get(edge.block_id)
                if (periods.get(edge.block_id) != anchor or not block or block.page != edge.page
                        or not edge.span or block.text[slice(*edge.span)] != edge.quote
                        or dict(edge.qualifiers).get('period') != anchor.name):
                    continue
                addresses.append(Address(anchor.block_id, anchor.page, anchor.start,
                                         anchor.start + len(anchor.quote),
                                         role='period_source', quote=anchor.quote))
            if edge.reference:
                anchor = edge.reference.anchor
                block = blocks.get(anchor.block_id)
                stop = anchor.start + len(anchor.quote)
                if (not block or block.page != anchor.page
                        or block.text[anchor.start:stop] != anchor.quote):
                    continue
                addresses.append(Address(anchor.block_id, anchor.page, anchor.start,
                                         stop, role='reference'))
            for point in observation_points(edge):
                claim = _assertion(graph, point)
                self.by_relation[claim.relation].append((claim, addresses))

    def resolve_edge(self, graph, edge):
        results = [self.resolve(_assertion(graph, point)) for point in observation_points(edge)]
        if len(results) == 1:
            return results[0]
        evidence = tuple(dict.fromkeys(a for _, _, addresses in results for a in addresses))
        # A match for one year cannot certify the whole comparison.
        priority = {'CONTRADICTED': 2, 'INSUFFICIENT_EVIDENCE': 1, 'SUPPORTED': 0}
        verdict, reason, _ = max(
            results, key=lambda row: (row[1] == 'source_conflict', priority[row[0]]),
        )
        return verdict, reason, evidence

    def resolve(self, claim):
        related = self.by_relation.get(claim.relation, ())
        matches = [(s, a) for s, a in related if s.context == claim.context]
        if not matches:
            return 'INSUFFICIENT_EVIDENCE', 'context' if related else 'relation', ()
        evidence = tuple(dict.fromkeys(a for _, addresses in matches for a in addresses))
        outcomes = set()
        unknown_direction = False
        for source, _ in matches:
            if source.disputed:
                return 'INSUFFICIENT_EVIDENCE', 'source_conflict', evidence
            if source.values == claim.values and source.bound == claim.bound:
                if source.negative != claim.negative:
                    outcomes.add('polarity')
                elif claim.direction and not source.direction:
                    unknown_direction = True
                elif claim.direction and source.direction != claim.direction:
                    outcomes.add('direction')
                else:
                    outcomes.add('match')
            elif not source.negative and not claim.negative:
                if source.bound != 'exact' or claim.bound != 'exact':
                    pair = [(item.bound, dict(item.values)['value']) for item in (source, claim)]
                    if not disjoint_bounds(pair):
                        continue
                outcomes.add('value')
        if not outcomes:
            if unknown_direction:
                return 'INSUFFICIENT_EVIDENCE', 'direction', evidence
            bounded = claim.bound != 'exact' or any(s.bound != 'exact' for s, _ in matches)
            return 'INSUFFICIENT_EVIDENCE', 'bound' if bounded else 'other_negative', evidence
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
    if not _expired(until) and (graph is None or graph.source_digest != source_digest(source)):
        graph, _ = prepare_evidence(source, limit=None)
    index = _Index(source, graph, until) if not _expired(until) else None
    checks = []
    cache = {}
    for slide in document['slides']:
        sid = slide['id']
        if slide_ids is not None and sid not in slide_ids:
            continue
        pending = pending_heading(slide.get('title', '').strip())
        for field, text in _fields(slide):
            if _expired(until):
                checks.append(Check(sid, field, 0, len(text), 0, 'UNVERIFIED', 'budget'))
                continue
            title = slide.get('title', '')
            if field.startswith(('left[', 'right[')):
                title = slide.get(field.split('[')[0] + 'Title') or title
            heading = None
            if field != 'title' and _HEADING.fullmatch(title.strip()):
                heading = title.strip()
            pending_title = field != 'title' and (pending or pending_heading(title.strip()))
            uncertain = pending_title
            if field == 'body' and not uncertain and (table := index.table(title, text)):
                checks.append(Check(sid, field, 0, len(text), 0, *table))
                continue
            for line in re.finditer(r'[^\r\n]+', text):
                content = line[0].strip()
                if _HEADING.fullmatch(content):
                    heading = content
                elif heading and (not allows_period(content) or not re.search(r'\d', content)):
                    heading = None
                if pending_heading(content):
                    uncertain = True
                elif results_heading(content):
                    uncertain = pending_title
                for offset, sentence in _sentences(ReportText(None, line[0])):
                    start = line.start() + offset
                    where = sid, field, start, start + len(sentence)
                    if uncertain:
                        checks.append(Check(*where, 0, 'UNVERIFIED', 'heading_status'))
                        continue
                    if _expired(until):
                        checks.append(Check(*where, 0, 'UNVERIFIED', 'budget'))
                        continue
                    key = (sentence, heading)
                    if key not in cache:
                        claims = ()
                        if len(sentence) <= 800:
                            parts = [ReportText(None, sentence, 'claim')]
                            if heading and heading != sentence:
                                parts.insert(0, ReportText(None, heading, 'heading'))
                            parsed = build_knowledge_graph(parts)
                            claims = tuple(index.resolve_edge(parsed, e)
                                           for e in parsed.edges)
                            if any(e.partial_sentence for e in parsed.edges):
                                # A matching fragment cannot confirm the rest of the slide sentence.
                                claims = tuple(
                                    ('UNVERIFIED', 'partial_sentence', addresses)
                                    if verdict == 'SUPPORTED' else (verdict, reason, addresses)
                                    for verdict, reason, addresses in claims
                                )
                        if not claims:
                            literal = index.sentences.get(' '.join(sentence.split()), ())
                            claims = (('UNVERIFIED', 'literal' if literal else 'unsupported',
                                       tuple(literal[:1])),)
                        cache[key] = claims
                    owner = re.search(r',\s+ответственн(?:ая|ый) — .+$', sentence, re.I)
                    if owner and cache[key][0][0] != 'UNVERIFIED':
                        where = sid, field, start, start + owner.start()
                    for part, result in enumerate(cache[key]):
                        checks.append(Check(*where, part, *result))
                    if owner and cache[key][0][0] != 'UNVERIFIED':
                        checks.append(Check(sid, field, start + owner.start() + 2,
                                            start + len(sentence), len(cache[key]),
                                            'UNVERIFIED', 'event_owner'))
        chart = slide.get('composition') or {}
        if chart.get('kind') == 'comparison' and (pending or _expired(until)):
            reason = 'heading_status' if pending else 'budget'
            checks.append(Check(sid, 'composition', 0, 0, 0, 'UNVERIFIED', reason))
        elif chart.get('kind') == 'comparison':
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
