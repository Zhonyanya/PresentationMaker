"""Extract explicit entities and relations grounded in a single report."""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from decimal import Decimal
from itertools import pairwise
from typing import Literal
from uuid import uuid4

from .extraction.conflicts import Conflict, annotate, period_key, schedule
from .extraction.economic import annual_bullet, observations, rate_decision, statistical_levels
from .extraction.identity import OrganizationIndex, Reference
from .extraction.qualitative import Predicate as QualitativePredicate
from .extraction.qualitative import extract_qualitative
from .extraction.quantities import bound_kind, product_count
from .extraction.relations import extract_relations
from .extraction.report_relations import ReportContext, report_assertions
from .grounding import recognize_entities

_SENTENCES = re.compile(
    r'(?<=[.!?])(?<!\b[А-ЯЁA-Z]\.)(?<!\bг\.)(?<!\bим\.)\s+(?=[А-ЯЁA-Z«])',
)
_PROGRAM = re.compile(r'\bпрограмм[аеуы]\s+«([^»\n]{1,100})»', re.I)
_PARTICIPATION = re.compile(
    r'^\s+(?:(?P<planned>планирует участвовать)|(?P<denied>не участвует)|участвует)'
    r'\s+в программе «(?P<target>[^»\n]{1,100})»'
    r'(?: с (?P<since>[^.!?;]+))?[.!?]?$', re.I,
)
_RESPONSIBILITY = re.compile(
    r'^\s+(?:отвечает|назначен[аоы]? ответственн(?:ым|ой|ыми)) за реализацию'
    r' программы «(?P<target>[^»\n]{1,100})»[.!?]?$', re.I,
)
_PROGRAM_FIRST = re.compile(
    r'в программе «(?P<program>[^«»]{1,100})» '
    r'(?:(?P<actor>.+?) (?P<verb>(?:не )?участвует)|'
    r'(?P<leading>(?:не )?участвует) (?P<last>.+?))\.?', re.I,
)
_OWNER_LAST = re.compile(
    r'за реализацию программы «(?P<program>[^«»]{1,100})» отвечает (?P<actor>.+?)\.?', re.I,
)
_PERIOD = (
    r'(?:(?:[IVX]{1,5}|[1-4](?:-й|-го|-м)?) квартал[ае]? )?'
    r'\d{4}(?:/\d{2,4})? (?:учебном |учебного )?(?:год[ау]?|г\.)'
)
_LEADING_PERIOD = re.compile(rf'^(?:в|за|по итогам) (?P<period>{_PERIOD}),? ', re.I)
_TRAILING_PERIOD = rf'(?: (?:в|за|по итогам) (?P<period>{_PERIOD}))?'
_METRIC = (
    r'(?P<metric>охват|число|численность|количество|дол[яю]|уровень|средний балл|показатель)'
    r'(?P<description>(?: [а-яё]+(?:-[а-яё]+)*){0,12}?)'
)
_NUMBER = r'[+-]?(?:\d{1,3}(?: \d{3})+|\d+)(?:[.,]\d+)?'
_UNIT = (
    r'%|человек(?:а)?|балл(?:а|ов)?|тыс\.(?: (?:человек|руб\.))?'
    r'|млн(?: (?:человек|руб\.))?|руб\.'
)
_CHANGE_VALUES = (
    rf' с (?P<before>{_NUMBER})(?:\s*(?P<before_unit>{_UNIT}))?'
    rf' до (?P<after>{_NUMBER})\s*(?P<unit>{_UNIT}){_TRAILING_PERIOD}'
    r'(?: (?P<scope>в [^.!?;]+))?[.!?]?'
)
_ORG_CHANGE = re.compile(
    rf'^\s+(?P<verb>увеличил[аио]?|снизил[аио]?|сократил[аио]?) {_METRIC}{_CHANGE_VALUES}', re.I,
)
_METRIC_CHANGE = re.compile(
    rf'{_METRIC} (?P<verb>вырос(?:ла|ло|ли)?|снизил(?:ся|ась|ось|ись)|'
    rf'увеличил(?:ся|ась|ось|ись)|сократил(?:ся|ась|ось|ись)|упал[аио]?){_CHANGE_VALUES}', re.I,
)
_METRIC_OBSERVATION = re.compile(
    rf'{_METRIC} составил[аио]? (?P<value>{_NUMBER})\s*(?P<unit>{_UNIT})'
    rf'{_TRAILING_PERIOD}[.!?]?', re.I,
)
_UNREPORTED = re.compile(
    r'\b(?:не|по плану|по прогнозу|по оценке|ожидаемо|планируем\w*|прогнозируем\w*)\b', re.I,
)
_REFERENCE = r'(?:на (?:диаграмме|рисунке|графике)|в таблице)\s+(?:№\s*)?\d+'
_PRESENTED_IN = re.compile(
    rf'^(?P<topic>[А-ЯЁ][^.!?;:]{{8,159}}?)\s+представлен(?:а|о|ы)?\s+'
    rf'(?P<references>{_REFERENCE}(?:(?:,\s*| и ){_REFERENCE})*)[.!?]?$', re.I,
)
_REFERENCE_FIRST = re.compile(
    rf'(?P<references>{_REFERENCE}) (?:показан|представлен)(?:а|о|ы)? '
    r'(?P<topic>[а-яё][а-яё -]{7,158}[а-яё])\.?', re.I,
)
_REFERENCE_ITEM = re.compile(r'(диаграмме|рисунке|графике|таблице)\s+(?:№\s*)?(\d+)', re.I)
_REFERENCE_LABELS = {
    'диаграмме': 'Диаграмма', 'рисунке': 'Рисунок', 'графике': 'График', 'таблице': 'Таблица',
}
_YEAR = re.compile(r'(\d{4})(?:\s+(?:год|г\.))?', re.I)
_VALUE = re.compile(r'[+-]?(?:\d+|\d{1,3}(?: \d{3})+)(?:[.,]\d+)?(?:\s*%)?')


@dataclass(frozen=True)
class EntityNode:
    id: int
    kind: str
    name: str
    aliases: tuple[str, ...]


@dataclass(frozen=True)
class ReportText:
    page: int | None
    text: str
    block_id: str | None = None


@dataclass(frozen=True)
class EntityMention:
    kind: str
    spelling: str
    page: int | None
    block_id: str | None


@dataclass(frozen=True)
class RelationEdge:
    subject: int
    relation: Literal[
        'participates_in', 'responsible_for', 'metric_change', 'metric_comparison',
        'illustrated_by', 'tabulated_in', 'metric_observation', 'produces',
        'scheduled_for', 'event_budget', 'rate_decision',
    ] | QualitativePredicate
    target: int
    status: Literal['reported', 'planned', 'denied', 'forecast', 'proposed']
    page: int | None
    quote: str | None
    qualifiers: tuple[tuple[str, str], ...] = ()
    table_row: tuple[str | None, ...] | None = None
    block_id: str | None = None
    entity_count: int = 0
    span: tuple[int, int] | None = None
    verb: str | None = None
    reference: Reference | None = None
    conflict: Conflict | None = None
    paragraph: int = 0  # Internal coverage unit within a pasted block.
    table_column: int | None = None
    output_group: tuple | None = None
    product_lemma: str | None = None

    @property
    def is_output(self) -> bool:
        return self.relation == 'produces' or self.output_group is not None

    @property
    def assertion_key(self) -> tuple:
        if self.product_lemma:
            fields = dict(self.qualifiers)
            return (self.subject, 'produces' if self.is_output else self.relation,
                    self.product_lemma, self.status, period_key(fields['period']),
                    product_count(fields, self.relation), bound_kind(fields),
                    fields.get('recipient'), fields.get('negated'))
        return (self.subject, self.relation, self.target, self.status,
                self.qualifiers, self.verb)


@dataclass(frozen=True)
class ReportTable:
    page: int | None
    number: str
    rows: tuple[tuple[str | None, ...], ...]


@dataclass(frozen=True)
class KnowledgeGraph:
    nodes: tuple[EntityNode, ...]
    edges: tuple[RelationEdge, ...]
    mentions: tuple[EntityMention, ...] = ()

    @property
    def conflicts(self) -> tuple[Conflict, ...]:
        return tuple(dict.fromkeys(e.conflict for e in self.edges if e.conflict))

    def select_edges(
        self, *, limit: int, relations: frozenset[str] | None = None,
    ) -> tuple[RelationEdge, ...]:
        """Select distinct assertions in source order, retaining their evidence."""
        if limit < 1:
            raise ValueError('Relation limit must be positive')
        selected = {}
        for edge in self.edges:
            if relations is not None and edge.relation not in relations:
                continue
            selected.setdefault(edge.assertion_key, edge)
            if len(selected) == limit:
                break
        return tuple(selected.values())


def _key(name: str) -> str:
    return ' '.join(name.casefold().split())


def _sentences(source: ReportText) -> Iterable[tuple[int, str]]:
    for _, start, sentence in _paragraph_sentences(source):
        yield start, sentence


def _paragraph_sentences(source: ReportText) -> Iterable[tuple[int, int, str]]:
    text = source.text
    if source.page is not None:
        first_line, separator, remaining = text.lstrip().partition('\n')
        if separator and re.fullmatch(r'\d{1,4}', first_line.strip()):
            text = remaining
    cursor = len(source.text) - len(text)
    for index, paragraph in enumerate(re.split(r'\n\s*\n', text)):
        for sentence in filter(None, _SENTENCES.split(paragraph.strip())):
            start = source.text.index(sentence, cursor)
            yield index, start, sentence
            cursor = start + len(sentence)


def _leading_organization(quote: str, entities: list[tuple[str, str]]) -> str | None:
    for kind, spelling in entities:
        if kind == 'organization':
            name = ' '.join(spelling.split())
            if quote.startswith(name):
                return name
    return None


def _strip_period(quote: str) -> tuple[str | None, str]:
    if match := _LEADING_PERIOD.match(quote):
        return match['period'], quote[match.end():]
    return None, quote


def _extract_relation(
    subject: int, tail: str, period: str | None, page: int | None, quote: str,
    node: Callable[[str, str], int],
) -> RelationEdge | None:
    period_fields = (('period', period),) if period else ()
    if match := _PARTICIPATION.fullmatch(tail):
        status = 'planned' if match['planned'] else 'denied' if match['denied'] else 'reported'
        qualifiers = (('since', match['since']),) if match['since'] else ()
        return RelationEdge(
            subject, 'participates_in', node('program', match['target']),
            status, page, quote, qualifiers + period_fields,
        )
    if match := _RESPONSIBILITY.fullmatch(tail):
        return RelationEdge(
            subject, 'responsible_for', node('program', match['target']), 'reported', page, quote,
            period_fields,
        )
    return None


def _fronted_program(body, entities, period, page, quote, node):
    participation = _PROGRAM_FIRST.fullmatch(body)
    match = participation or _OWNER_LAST.fullmatch(body)
    if not match:
        return None
    actor = match['actor'] or match['last']
    if not any(k == 'organization' and ' '.join(v.split()) == actor for k, v in entities):
        return None
    # Reuse the direct-order status and period rules only after consuming the
    # complete object and resolving the remaining phrase as one organization.
    program = match['program']
    if participation:
        tail = f' {match["verb"] or match["leading"]} в программе «{program}»'
    else:
        tail = f' отвечает за реализацию программы «{program}»'
    return _extract_relation(node('organization', actor), tail, period, page, quote, node)


def _metric_name(match: re.Match[str]) -> str:
    head = match['metric'].casefold()
    return ('доля' if head == 'долю' else head) + match['description']


def _metric_relation(
    sentence: str, subject: int | None, period: str | None, page: int | None, quote: str,
    node: Callable[[str, str], int],
) -> RelationEdge | None:
    change_rule = _METRIC_CHANGE if subject is None else _ORG_CHANGE
    change = change_rule.fullmatch(sentence)
    observation = _METRIC_OBSERVATION.fullmatch(sentence) if subject is None else None
    match = change or observation
    if not match or _UNREPORTED.search(match['description']) or (period and match['period']):
        return None
    period = period or match['period']
    if change:
        first_unit, unit = match['before_unit'], match['unit']
        if first_unit and first_unit.casefold() != unit.casefold():
            return None
        before, after = match['before'], match['after']
        first, second = (Decimal(value.replace(' ', '').replace(',', '.'))
                         for value in (before, after))
        increasing = match['verb'].casefold().startswith(('увелич', 'вырос'))
        if first == second or (second > first) != increasing:
            return None
        qualifiers = [('before', before), ('after', after), ('unit', unit)]
        if match['scope'] and _UNREPORTED.search(match['scope']):
            return None
        if match['scope']:
            qualifiers.append(('scope', match['scope']))
        relation = 'metric_change'
    else:
        if not period:
            return None
        qualifiers = [('value', match['value']), ('unit', match['unit'])]
        relation = 'metric_observation'
    if period:
        qualifiers.append(('period', period))
    metric = node('metric', _metric_name(match))
    return RelationEdge(
        metric if subject is None else subject, relation, metric, 'reported', page, quote,
        tuple(qualifiers),
    )


def _table_relations(table: ReportTable, node: Callable[[str, str], int]) -> Iterable[RelationEdge]:
    if len(table.rows) < 3:
        return
    header, periods, *data = table.rows
    if len(header) != len(periods):
        return
    labels = [' '.join((cell or '').split()) for cell in periods]
    first = next((index for index, label in enumerate(labels) if _YEAR.fullmatch(label)), 0)
    years = [_YEAR.fullmatch(label) for label in labels[first:]]
    if first < 1 or len(years) < 2 or not all(years):
        return
    year_labels = [match[1] for match in years]
    if len(set(year_labels)) != len(year_labels):
        return
    metric = ' '.join((header[first] or '').split())
    if not metric or not header[first - 1] or any(header[first + 1:]) or len(metric) > 180:
        return
    for row_index, row in enumerate(data, 3):
        if len(row) != len(header):
            continue
        group = ' '.join((row[first - 1] or '').split())
        if not group or len(group) > 300:
            continue
        values = [' '.join((cell or '').split()) for cell in row[first:]]
        for index, (left, right) in enumerate(pairwise(values)):
            if not all(len(value) <= 24 and _VALUE.fullmatch(value) for value in (left, right)):
                continue
            if left.endswith('%') != right.endswith('%'):
                continue
            qualifiers = (
                ('table', table.number), ('row', str(row_index)),
                ('first_period', year_labels[index]), ('first_value', left),
                ('second_period', year_labels[index + 1]), ('second_value', right),
            )
            yield RelationEdge(
                node('table_group', group), 'metric_comparison', node('metric', metric),
                'reported', table.page, None, qualifiers, row,
            )


def _table_observations(
    table: ReportTable, node: Callable[[str, str], int],
) -> Iterable[RelationEdge]:
    """Read labelled statistical cells and counts with explicit period and measure headers."""
    for cell in observations(table.rows):
        metric = node('metric', cell.metric)
        fields = dict(table=table.number, row=str(cell.row), period=cell.period,
                      unit=cell.unit, value=cell.value)
        if cell.footnote:
            fields['footnote'] = cell.footnote
        yield RelationEdge(metric, 'metric_observation', metric, 'reported', table.page,
                           None, tuple(fields.items()), table.rows[cell.row - 1],
                           table_column=cell.column)
    if not table.rows or len(table.rows[0]) != 3:
        return
    header = [" ".join((cell or "").split()) for cell in table.rows[0]]
    periods = [i for i, cell in enumerate(header) if re.fullmatch(
        r'период(?: проведения| наблюдения| выполнения)?|год', cell, re.I,
    )]
    labels = [i for i, cell in enumerate(header) if cell.casefold() in {
        "этап", "проект", "группа", "регион", "мероприятие",
    }]
    measures = [i for i, cell in enumerate(header) if len(cell) <= 180
                and re.match(r'(?:количество|число)\s+\S', cell, re.I)]
    if not (len(periods) == len(labels) == len(measures) == 1):
        return
    period, = periods
    label, = labels
    measure, = measures
    for row_index, row in enumerate(table.rows[1:], 2):
        if len(row) != 3:
            continue
        group, when, value = (" ".join((row[i] or "").split()) for i in (label, period, measure))
        if not group or len(group) > 300 or len(when) > 120 or len(value) > 24:
            continue
        if not re.search(r'\b(?:19|20)\d{2}\b', when):
            continue
        if not re.fullmatch(r'\d+|\d{1,3}(?: \d{3})+', value):
            continue
        yield RelationEdge(
            node('table_group', group), 'metric_observation', node('metric', header[measure]),
            'reported', table.page, None,
            (('table', table.number), ('row', str(row_index)), ('period', when), ('value', value)),
            row,
        )


def table_comparison_slide(graph: KnowledgeGraph, edge: RelationEdge) -> dict[str, str]:
    """Format one comparison for offline inspection without inferring a trend or cause."""
    if edge.relation != 'metric_comparison' or edge.table_row is None:
        raise ValueError('A table comparison is required')
    names = {node.id: node.name for node in graph.nodes}
    data = dict(edge.qualifiers)
    row_text = ' | '.join(' '.join((cell or '').split()) for cell in edge.table_row)
    return {
        'id': str(uuid4()),
        'layout': 'text',
        'title': f'{names[edge.target]} · стр. {edge.page}',
        'body': '\n'.join((
            names[edge.subject],
            f'{data["first_period"]} — {data["first_value"]}',
            f'{data["second_period"]} — {data["second_value"]}',
        )),
        'notes': (
            f'Источник: PDF, стр. {edge.page}, таблица {data["table"]}, '
            f'строка {data["row"]}.\nЯчейки источника: {row_text}'
        ),
    }


def build_knowledge_graph(
    pages: Iterable[ReportText | tuple[int | None, str]], *, tables: Iterable[ReportTable] = (),
) -> KnowledgeGraph:
    """Extract literal relations from a narrow set of explicit Russian constructions."""
    texts = (item if isinstance(item, ReportText) else ReportText(*item) for item in pages)
    sources = [
        (source, paragraph, start, sentence, ' '.join(sentence.split()),
         recognize_entities(sentence))
        for source in texts for paragraph, start, sentence in _paragraph_sentences(source)
    ]
    index = OrganizationIndex()
    for _, _, _, _, quote, entities in sources:
        _, body = _strip_period(quote)
        org = index.leading(body, _leading_organization(body, entities))
        index.register(body, org, entities)

    nodes = {}
    edges = []
    mentions = []

    def node(kind: str, name: str) -> int:
        key = kind, _key(name)
        if key not in nodes:
            spellings = index.aliases(key[1]) if kind == 'organization' else ()
            nodes[key] = EntityNode(len(nodes), kind, name, spellings)
        return nodes[key].id

    context = ReportContext()
    declared_outputs = set()
    for source, paragraph, start, sentence, quote, entities in sources:
        allowed = context.allows(sentence)
        page = source.page
        period, body = _strip_period(quote)
        org = index.leading(body, _leading_organization(body, entities))
        actor = index.resolve(source, start, sentence, body, org, entities, allowed)
        reference = actor.reference if actor else None
        for kind, name in entities:
            node(kind, name)
            mentions.append(EntityMention(kind, name, page, source.block_id))
        for program in _PROGRAM.finditer(quote):
            node('program', program[1])
        if allowed and '\n' in sentence:
            for name, fields, end in annual_bullet(sentence):
                metric = node('metric', name)
                edges.append(RelationEdge(
                    metric, 'metric_observation', metric, 'reported', page, sentence[:end],
                    tuple(fields.items()), block_id=source.block_id, paragraph=paragraph,
                    span=(start, start + end), entity_count=len(entities),
                ))
        if len(quote) > 800:
            if allowed and '\n' in sentence:
                _append_report_edges(edges, node, source, start, sentence, paragraph)
            continue
        if quote.endswith('?'):
            continue
        if allowed and (program_edge := _fronted_program(body, entities, period, page,
                                                        sentence, node)):
            edges.append(replace(
                program_edge, block_id=source.block_id, entity_count=len(entities),
                span=(start, start + len(sentence)), paragraph=paragraph,
            ))
            continue
        fronted = _REFERENCE_FIRST.fullmatch(quote) if allowed else None
        if fronted and re.search(r'\b(?:не|если|либо|или|но|возможно|якобы)\b',
                                  fronted['topic'], re.I):
            continue
        if presented := fronted or _PRESENTED_IN.fullmatch(quote):
            subject = node('topic', presented['topic'])
            for item in _REFERENCE_ITEM.finditer(presented['references']):
                kind = item[1].casefold()
                label = f'{_REFERENCE_LABELS[kind]} {item[2]}'
                is_table = kind == 'таблице'
                target = node('table_reference' if is_table else 'figure_reference', label)
                edges.append(RelationEdge(
                    subject, 'tabulated_in' if is_table else 'illustrated_by',
                    target, 'reported', page, sentence if fronted else quote,
                    block_id=source.block_id,
                    span=(start, start + len(sentence)) if fronted else None,
                    entity_count=len(entities), paragraph=paragraph,
                ))
            continue
        if allowed:
            if levels := tuple(statistical_levels(quote)):
                for name, fields in levels:
                    metric = node('metric', name)
                    edges.append(RelationEdge(
                        metric, 'metric_observation', metric, 'reported', page, sentence,
                        tuple(fields.items()), block_id=source.block_id, paragraph=paragraph,
                        span=(start, start + len(sentence)), entity_count=len(entities),
                    ))
                continue
            if decision := rate_decision(quote):
                authority, rate, fields = decision
                edges.append(RelationEdge(
                    node('organization', authority), 'rate_decision', node('metric', rate),
                    'reported', page, sentence, tuple(fields.items()), block_id=source.block_id,
                    span=(start, start + len(sentence)), entity_count=len(entities),
                    paragraph=paragraph,
                ))
                continue
            for event, relation, label, values in schedule(quote):
                edges.append(RelationEdge(
                    node('event', event), relation, node('property', label), 'planned',
                    page, sentence, tuple(values.items()), block_id=source.block_id,
                    span=(start, start + len(sentence)), entity_count=len(entities),
                    paragraph=paragraph,
                ))
        if edge := _metric_relation(body, None, period, page, quote, node):
            edges.append(replace(edge, block_id=source.block_id, entity_count=len(entities),
                                 paragraph=paragraph))
            continue
        organizations = tuple(' '.join(name.split()) for kind, name in entities
                              if kind == 'organization')
        parsed_body = actor.name + actor.tail if actor else body
        parsed_sentence = quote[:len(quote) - len(body)] + parsed_body
        if re.search(r'тонно-[ \t]*\r?\n[ \t]*километр', sentence):
            parsed_sentence = parsed_sentence.replace('тонно- километр', 'тонно-километр')
        if actor and parsed_body != body:
            organizations = (actor.name,)
        if allowed and (assertions := extract_relations(
            parsed_sentence, organizations=organizations,
        )):
            for assertion in assertions:
                production = assertion.relation == 'produces'
                subject_kind = 'organization' if assertion.product_lemma else 'metric'
                edge = RelationEdge(
                    node(subject_kind, assertion.subject),
                    assertion.relation,
                    node('product' if production else 'metric', assertion.target),
                    assertion.status, page, sentence, assertion.qualifiers,
                    block_id=source.block_id, entity_count=len(entities),
                    span=(start, start + len(sentence)), reference=reference,
                    paragraph=paragraph, product_lemma=assertion.product_lemma,
                )
                if assertion.named_output:
                    edge = replace(edge, output_group=_output_key(edge))
                    declared_outputs.add(edge.output_group)
                edges.append(edge)
            continue
        if allowed and _append_report_edges(edges, node, source, start, sentence, paragraph):
            continue
        if allowed and (link := extract_qualitative(parsed_body, organizations)):
            fields = link.qualifiers + ((('period', period),) if period else ())
            edges.append(RelationEdge(
                node(*link.source), link.relation, node(*link.target), link.status, page,
                sentence, fields, block_id=source.block_id, entity_count=len(entities),
                span=(start, start + len(sentence)), verb=link.verb, reference=reference,
                paragraph=paragraph,
            ))
            continue
        if not actor:
            continue
        subject = node('organization', actor.name)
        tail = actor.tail
        edge = (_extract_relation(subject, tail, period, page, quote, node)
                or _metric_relation(tail, subject, period, page, quote, node))
        if edge is not None:
            edges.append(replace(
                edge, block_id=source.block_id, entity_count=len(entities), reference=reference,
                quote=sentence if reference else quote,
                span=(start, start + len(sentence)) if reference else None,
                paragraph=paragraph,
            ))
    tables = tuple(tables)
    for table in tables:
        edges.extend(_table_relations(table, node))
    for table in tables:
        edges.extend(_table_observations(table, node))
    # Detect conflicts in the original product representation before aligning
    # any explicit output series. Each result still has exactly one edge.
    annotated = annotate(edges)
    if declared_outputs:
        names = {n.id: n.name for n in nodes.values()}
        annotated = tuple(
            replace(e, relation='metric_observation', target=node('metric', 'выпуск'),
                    qualifiers=_output_fields(e, names[e.target]), output_group=key)
            if e.relation == 'produces' and (e.output_group or e.status == 'reported')
            and (key := _output_key(e)) in declared_outputs
            else e for e in annotated
        )
    return KnowledgeGraph(tuple(nodes.values()), annotated, tuple(mentions))


def _output_fields(edge, product):
    fields = dict(edge.qualifiers)
    if 'unit' in fields:
        fields['scale'] = fields.pop('unit')
    fields['unit'] = product
    return tuple(fields.items())


def _output_key(edge):
    return (edge.block_id, edge.page, edge.paragraph, edge.subject, edge.product_lemma,
            period_key(dict(edge.qualifiers)['period']))


def _append_report_edges(edges, node, source, start, sentence, paragraph) -> bool:
    previous = len(edges)
    for offset, quote, assertion in report_assertions(sentence):
        metric = node('metric', assertion.subject)
        first = start + offset
        edges.append(RelationEdge(
            metric, assertion.relation, metric, assertion.status, source.page,
            quote, assertion.qualifiers, block_id=source.block_id,
            span=(first, first + len(quote)),
            paragraph=paragraph,
        ))
    return len(edges) > previous
