import jsonschema
import pytest

from app.presentations.source_blocks import SourceDocument, TableBlock, TextBlock
from presentation_ml.extraction import semantic

HEAD = 'АО «Кедр» опубликовало результаты за 2024 год.'
LINE = 'Выручка выросла на 8%.'
DOC = SourceDocument((TextBlock('a', HEAD, 2), TextBlock('b', LINE, 2)))
ROW = dict(sentence=2, subject='Выручка', target=None, relation='metric_change',
           direction='increase', value='8', unit='%', status='reported', negated=False,
           bound=None, period='2024 год', comparison_period=None)


def run(doc=DOC, **changes):
    return semantic.validate_arguments(doc, dict(version='semantic-v2',
                                                facts=[ROW | changes])).decisions[0]


def test_two_segments_and_offsets_are_traceable():
    row = run()
    assert row.verdict == 'review' and row.evidence is None
    blocks = {b.id: b.text for b in DOC.blocks}
    got = {p.role: blocks[p.block_id][p.start:p.stop] for p in row.arguments}
    assert got == dict(owner='АО «Кедр»', period='2024 год', subject='Выручка',
                       value='8', unit='%')
    assert all(p.page == 2 for p in row.arguments)


def test_explicit_v3_addresses_checked_against_source():
    obj = dict(version='semantic-v3', facts=[ROW | dict(owner='АО «Кедр»',
               owner_sentence=1, period_sentence=1)])
    jsonschema.validate(obj, semantic.argument_request(DOC)['schema'])
    assert semantic.validate_arguments(DOC, obj, explicit=True).decisions[0].verdict == 'review'
    for field, wrong in [('owner', 'АО «Бук»'), ('period_sentence', 2),
                         ('owner_sentence', True), ('owner_sentence', 5)]:
        invalid = dict(obj, facts=[obj['facts'][0] | {field: wrong}])
        row, = semantic.validate_arguments(DOC, invalid, explicit=True).decisions
        assert row.verdict == 'rejected' and not row.arguments


@pytest.mark.parametrize('head', [HEAD + ' За 2022 год.', 'Прогноз на 2024 год.',
                                  'АО «Кедр» и АО «Бук» за 2024 год.',
                                  'Итоги за 2024 год и 2023 год.', 'Итоги за 2023 год.'])
def test_ambiguous_context_rejected(head):
    assert run(SourceDocument((TextBlock('a', head), TextBlock('b', LINE)))).verdict == 'rejected'


@pytest.mark.parametrize('line', ['Выручка АО «Бук» выросла на 8%.',
                                  'В 2023 году выручка выросла на 8%.',
                                  'Выручка не выросла на 8%.', 'Выручка снизилась на 8%.',
                                  'Выручка выросла на 6%.', 'Выручка выросла на 8 млн рублей.'])
def test_no_cross_binding(line):
    assert run(SourceDocument((TextBlock('a', HEAD), TextBlock('b', line)))).verdict == 'rejected'


def test_page_or_table_interrupts_context():
    for blocks in [(DOC.blocks[0], TextBlock('b', LINE, 3)),
                   (DOC.blocks[0], TableBlock('t', (('x',),), 2), DOC.blocks[1])]:
        assert run(SourceDocument(blocks)).verdict == 'rejected'


def test_local_match_preserves_original_verdict():
    quote = 'В 2024 году выручка выросла на 8%.'
    row = run(SourceDocument((TextBlock('p', quote),)), sentence=1)
    assert row.verdict == 'corroborated'
    assert {p.role for p in row.arguments} == {'subject', 'value', 'unit', 'period'}


def test_owner_can_be_external_even_with_a_local_year():
    quote = 'В 2024 году выручка выросла на 8%.'
    source = SourceDocument((DOC.blocks[0], TextBlock('b', quote, 2)))
    row = ROW | dict(owner='АО «Кедр»', owner_sentence=1, period_sentence=2)
    body = dict(version='semantic-v3', facts=[row])
    result, = semantic.validate_arguments(source, body, explicit=True).decisions
    assert result.verdict == 'review'
    assert {s.role: s.block_id for s in result.arguments} == dict(
        owner='a', subject='b', value='b', unit='b', period='b')
    different = SourceDocument((TextBlock('a', HEAD.replace('2024', '2022'), 2),
                                source.blocks[1]))
    assert semantic.validate_arguments(different, body, explicit=True).decisions[0].fact is None


def test_missing_bound_cannot_be_borrowed():
    source = SourceDocument((DOC.blocks[0], TextBlock('b', LINE, 2)))
    assert run(source, bound='примерно').verdict == 'rejected'


@pytest.mark.parametrize('head,line,expected', [
    (HEAD, LINE, 'review'),
    ('2024 год.', LINE, 'review'),
    (HEAD.replace('2024', '2022'), LINE, 'rejected'),
    ('Прогноз на 2024 год.', LINE, 'rejected'),
    ('Итоги за 2024 год и 2023 год.', LINE, 'rejected'),
    (HEAD, LINE.replace('8', '6'), 'rejected'),
    (HEAD, LINE.replace('выросла', 'снизилась'), 'rejected'),
    (HEAD, LINE.replace('выросла', 'не выросла'), 'rejected'),
])
def test_paired_context(head, line, expected):
    source = SourceDocument((TextBlock('a', head, 2), TextBlock('b', line, 2)))
    body = dict(version='semantic-v2', facts=[ROW])
    before, = semantic.validate_v3(source, body).decisions
    after, = semantic.validate_arguments(source, body).decisions
    assert before.verdict == 'rejected'
    assert after.verdict == expected and after.evidence is None
