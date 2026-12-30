from app.presentations.source_blocks import SourceDocument, TableBlock, TextBlock
from presentation_ml.deck_plan import LARGE_SOURCE_PROMPT_LIMIT, plan_evidence
from tools.input_audit import synthetic_source


def test_citing_a_selected_table_does_not_consume_the_prose_reservation():
    from presentation_ml.context_selection import select_fragments
    from presentation_ml.deck_plan import EvidenceAddress

    candidates = [
        (EvidenceAddress("a", "a", 1), "table", "a" * 300),
        (EvidenceAddress("b", "b", 2), "table", "b" * 100),
        (EvidenceAddress("c", "c", 3), "table", "c" * 200),
        (EvidenceAddress("d", "d", 4), "text", "Важная оговорка. " * 28),
    ]
    for facts in ([], [{"id": "fact-1", "source": {"block_id": "a"}}]):
        selected, _ = select_fragments(candidates, [300, 100, 200, 500], 1000, facts, set(), set())
        assert selected == {0, 2, 3}


def test_anchor_stops_at_a_word_and_addresses_only_visible_text():
    intro = 'Наблюдения проводились зимой. '
    value = '  ' + intro * 8 + 'Длительность исследования ограничена двумя месяцами.'
    source = SourceDocument((TextBlock('n', value, 1),))
    _, anchors, refs, _ = plan_evidence(source, [])
    anchor, = anchors
    addr = anchor['source']
    assert anchor['truncated'] is True
    assert len(anchor['excerpt']) <= 280
    assert anchor['excerpt'].endswith('.')
    assert value[addr['start']:addr['end']] == anchor['excerpt']
    assert refs['block-1'].end == len(value)


def test_overlong_identifier_is_never_cut_for_an_anchor():
    source = SourceDocument((TextBlock('x', 'я' * 1310, 2),))
    text, anchors, _, _ = plan_evidence(source, [])
    assert not anchors
    assert 'я' * 1310 in text


def test_excerpt_limits_utf16_and_restores_whitespace_in_original_coordinates():
    value = '  '.join(['🌍'] * 140)
    source = SourceDocument((TextBlock('x', value, 2),))
    _, anchors, _, _ = plan_evidence(source, [])
    anchor, = anchors
    addr = anchor['source']
    assert len(anchor['excerpt'].encode('utf-16-le')) // 2 <= 280
    assert ' '.join(value[addr['start']:addr['end']].split()) == anchor['excerpt']
    assert anchor['truncated']


def test_references_without_visible_support_cannot_be_used_in_plan():
    import pytest

    from presentation_ml.deck_plan import read_intents

    coverage = []
    # These unsplittable tokens cannot be shortened to cover every page.
    source = SourceDocument(tuple(TextBlock(str(i), 'я'*990, i) for i in range(1, 201)))
    _, _, refs, verbatim = plan_evidence(source, [], coverage=coverage)
    hidden = next(row.fragment for row in coverage if row.status == 'omitted')
    intent = {'goal': 'Проверка', 'takeaway': 'Тезис', 'visual_intent': 'Пример',
              'visual_kind': 'text', 'evidence_ids': [hidden]}
    with pytest.raises(ValueError, match='Unknown or duplicate'):
        read_intents({'slides': [{'layout': 'text'}], 'plan': [intent]}, refs, verbatim)


def test_omitted_regions_are_not_citable_and_anchors_add_distinct_coverage():
    source = synthetic_source(200)
    report = []
    text, anchors, refs, _ = plan_evidence(source, [], coverage=report)
    assert len(anchors) == 32
    assert all(f"[{a['id']}]\n" not in text for a in anchors)
    for i in range(32):
        index = i * 199 // 31
        opening = source.blocks[index].text.split()[0]
        assert opening in text or any(a['excerpt'].startswith(opening) for a in anchors)
    for row in report:
        if row.status == 'omitted':
            assert row.fragment not in refs
    for anchor in anchors:
        ref = refs[anchor['id']]
        value = source.blocks[ref.page - 1].text
        assert value[ref.start:ref.end] == anchor['excerpt']


def test_fact_with_owner_period_and_limitation_survives_table_pressure():
    tables = [TableBlock(f't{i}', ((str(i), 'я' * 1000),), 1) for i in range(125)]
    source = SourceDocument((*tables, TextBlock('org', 'Лаборатория севера', 2),
                             TextBlock('year', 'Отчёт за 2025 год', 2),
                             TextBlock('n', 'Всего принято 28 заявок.', 2),
                             TextBlock('limits', 'Повторные заявки не учитывались.', 2)))
    fact = {'id': 'fact-1', 'source': {'block_id': 'n'},
            'reference': {'block_id': 'org'}, 'period_source': {'block_id': 'year'}}
    text, _, refs, _ = plan_evidence(source, [fact], limitations={source.blocks[-1].text})
    assert len(text.encode('utf-16-le')) // 2 <= LARGE_SOURCE_PROMPT_LIMIT
    assert all(block.text in text for block in source.blocks[-4:])
    assert 'fact-1' in refs
    assert 'я' * 1000 in text
    assert text == plan_evidence(source, [fact], limitations={source.blocks[-1].text})[0]


def test_page_excerpts_are_bounded_and_only_visible_spans_can_be_cited():
    source = synthetic_source(200)
    coverage = []
    text, anchors, refs, verbatim = plan_evidence(source, [], coverage=coverage)
    assert len(text.encode("utf-16-le")) // 2 <= LARGE_SOURCE_PROMPT_LIMIT
    assert len(anchors) <= 32
    assert {ref.page for ref in refs.values()} == set(range(1, 201))
    partial = [c for c in coverage if c.status == "partial"]
    assert partial
    for item in partial:
        ref = refs[item.fragment]
        assert item.fragment not in verbatim
        raw = source.blocks[ref.page-1].text
        shown = text.split(f"[{item.fragment}]\n", 1)[1].split("\n\n", 1)[0]
        assert shown.strip("… ") == raw[ref.start:ref.end]
        assert ref.start == 0 or raw[ref.start-1].isspace()
        assert ref.end == len(raw) or raw[ref.end].isspace()
        assert ref.end-ref.start < len(raw)


def test_unrenderable_document_cannot_prompt_generation_without_evidence():
    import pytest

    source = SourceDocument((TextBlock('huge', 'x' * 125000, 1),))
    with pytest.raises(ValueError, match='context budget'):
        plan_evidence(source, [])


def test_shortened_blocks_keep_utf16_budget_and_source_offsets():
    blocks = tuple(TextBlock(str(i), f"Тема{chr(1040+i%20)}.  " + "🌿 итог " * 120, i)
                   for i in range(1, 200))
    report = []
    text, anchors, refs, _ = plan_evidence(SourceDocument(blocks), [], coverage=report)
    assert len(text.encode("utf-16-le")) // 2 <= LARGE_SOURCE_PROMPT_LIMIT
    shortened = [c for c in report if c.status == "partial"]
    assert shortened
    for item in shortened:
        ref = refs[item.fragment]
        assert not any(a["id"] == item.fragment for a in anchors)
        span = blocks[item.page-1].text[ref.start:ref.end]
        assert " ".join(span.split()) in text.split(f"[{item.fragment}]\n")[1].split("\n\n")[0]


def test_qualifier_or_unfinished_amount_is_not_used_as_a_page_preview():
    phrases = ("Расходы не включают НДС. ", "Только для частных клиентов. ", "Сумма 45 млн ")
    source = SourceDocument(tuple(
        TextBlock(str(i), (phrases[i % 3] * 100)[:1000], i) for i in range(1, 201)
    ))
    report = []
    plan_evidence(source, [], coverage=report)
    assert not any(item.status == "partial" for item in report)


def test_page_summaries_do_not_displace_protected_facts_or_limitations():
    source = synthetic_source(200)
    fact = {"id": "fact-1", "source": {"block_id": "p57"},
            "period_source": {"block_id": "p61"}, "reference": {"block_id": "p62"}}
    limitation = source.blocks[187].text
    text, _, refs, _ = plan_evidence(source, [fact], limitations={limitation})
    for page in (57, 61, 62, 188):
        body = source.blocks[page-1].text
        assert body in text
        assert refs[f"block-{page}"].end == len(body)


def test_qualified_context_trial_is_reproducible():
    import json

    from tools.context_trial import CASES, measure

    results = measure(json.loads(CASES.read_text(encoding="utf-8")))
    for data in results.values():
        assert data["size_utf16"] <= LARGE_SOURCE_PROMPT_LIMIT
        assert data["complete_text"] == data["targets"] == 3


def test_anchor_source_is_a_literal_span_even_when_only_a_suffix_is_visible():
    from presentation_ml.context_selection import excerpt

    value = 'Заголовок. ' * 45 + 'Измерено 42,75 мг.  Только для контрольной группы.'
    quote, start, end, truncated = excerpt(value, tail=True)
    assert truncated and start > 0
    assert ' '.join(value[start:end].split()) == quote
    assert quote.endswith('Измерено 42,75 мг. Только для контрольной группы.')
