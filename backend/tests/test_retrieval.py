import pytest

from app.presentations.source_blocks import SourceDocument, TableBlock, TextBlock
from presentation_ml.retrieval import METHODS, EvidenceIndex
from tools.retrieval_trial import hits


@pytest.mark.parametrize('method', METHODS)
def test_offsets_and_page(method):
    quote = 'Поставки сократились на 12,5%.'
    text = 'Компания представила отчёт. ' + quote
    index = EvidenceIndex(SourceDocument((TextBlock('doc', text, 7),)))
    result = index.search(quote, method=method, limit=1)
    passage = result[0].passage
    assert (passage.block_id, passage.page) == ('doc', 7)
    assert text[passage.start:passage.stop] == passage.text == quote
    assert not index.search(' ', method=method)
    assert not index.search('Космонавтика', method=method)


def test_numbers_keep_percent_and_decimal():
    source = SourceDocument((TextBlock('amount', 'Цена составила 3,5 рубля.'),
                             TextBlock('rate', 'Темп роста составил 3,5 %.')))
    result = EvidenceIndex(source).search('3.5%', method='numbers')
    assert [h.passage.block_id for h in result] == ['rate']


def test_retrieval_can_return_contradictory_evidence():
    source = SourceDocument((TextBlock('a', 'Стоимость топлива снизилась на 8%.'),
                             TextBlock('b', 'Затраты на материалы выросли на 15%.')))
    slides = [{'title': 'Стоимость топлива выросла на 8%.', 'bullets': ['Астрономия']}]
    first, second = EvidenceIndex(source).for_slides(dict(slides=slides))
    assert first[:2] == (1, 'title')
    assert first[2][0].passage.block_id == 'a'
    assert second == (1, 'bullets[0]', [])


def test_repeated_text_keeps_distinct_addresses():
    source = SourceDocument(tuple(TextBlock(k, 'План работ утверждён.') for k in ('b', 'a')))
    result = EvidenceIndex(source).search('план', method='bm25')
    assert [h.passage.block_id for h in result] == ['b', 'a']


def test_no_table_guessing():
    index = EvidenceIndex(SourceDocument((TableBlock('t', (('План',),)),)))
    assert not index.search('План')
    with pytest.raises(ValueError):
        index.search('План', limit=0)


def test_cutoffs_exclude_missing():
    rows = [{'rank': dict.fromkeys(METHODS, r)} for r in (0, 1, 3, 5)]
    assert hits(rows)['bm25'] == [1, 2, 3]
