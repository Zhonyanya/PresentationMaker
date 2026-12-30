"""Exercise the same selection and handoff as v4 without a network call."""

import json
from unittest.mock import patch

import pytest

from app.presentations.source_blocks import SourceDocument, TextBlock
from presentation_ml.semantic_focus import semantic_focus
from presentation_ml.source_document import prepare_evidence

TEXT = "В первом квартале 2024 года выручка выросла на 15% до 92 млн рублей."
ROW = dict(
    sentence=1,
    relation="metric_observation",
    subject="выручка",
    target=None,
    status="reported",
    value="92",
    unit="млн рублей",
    period="первом квартале 2024 года",
    comparison_period=None,
    negated=False,
    bound=None,
    direction=None,
)


def run(*texts, rows=(ROW,)):
    doc = SourceDocument(tuple(TextBlock(str(i), t, i + 1) for i, t in enumerate(texts)))
    graph, selected = prepare_evidence(doc, limit=12)
    with (
        patch.dict(
            "os.environ", PM_ML_PROVIDER="deepseek", PM_ML_SEMANTIC="on", TEAMOROUTER_API_KEY="test"
        ),
        patch(
            "presentation_ml.providers.deepseek.complete",
            return_value=json.dumps(dict(version="semantic-v2", facts=rows)),
        ),
    ):
        hints, new, result = semantic_focus(doc, graph, selected, None, remaining=lambda: 120)
    assert graph.edges == new.edges[: len(graph.edges)]
    assert result[: len(selected)] == selected
    for evidence in result[len(selected) :]:
        edge = evidence.edge
        start, stop = edge.span
        assert doc.blocks[int(edge.block_id)].text[start:stop] == edge.quote
    return hints, result[len(selected) :]


def test_two_independent_assertions_on_one_sentence():
    delta = ROW | dict(relation="metric_change", value="15", unit="%", direction="increase")
    hints, added = run(
        "Результаты. " + TEXT, rows=[ROW | dict(sentence=2), delta | dict(sentence=2)]
    )
    assert [h["fact_id"] for h in hints] == ["fact-1", "fact-2"]
    assert [e.edge.relation for e in added] == ["metric_observation", "metric_change"]
    assert dict(added[1].edge.qualifiers)["delta"] == "15"


@pytest.mark.parametrize(
    "changes",
    [
        dict(value="15", unit="%"),
        dict(subject="квартале"),
        dict(period=None),
        dict(relation="metric_change", value="15", unit="%", direction="decrease"),
        dict(status="forecast"),
        dict(negated=True),
        dict(value="92", unit="млрд рублей"),
    ],
)
def test_bad_proposal_never_reenters_as_local_fact(changes):
    assert not run(TEXT, rows=[ROW | changes])[1]


@pytest.mark.parametrize("prefix", ["По прогнозу, ", "Если ", "План. ", "Возможно, ", "Не "])
def test_do_not_turn_predictions_into_reported_facts(prefix):
    assert not run(prefix + TEXT)[1]


def test_local_backfill_and_conflicting_unproposed_value():
    other = "Чистая прибыль достигла 8 млн рублей, увеличившись на 9% год к году."
    hints, items = run(TEXT, other)
    assert len(items) == 2 and hints == [{"fact_id": "fact-1"}]
    assert dict(items[1].edge.qualifiers) == {"value": "8", "unit": "млн рублей"}
    assert not run(TEXT, TEXT.replace("92", "99"))[1]


def test_no_hidden_or_invalid_anchors():
    from presentation_ml.extraction.promote import promote
    from presentation_ml.extraction.semantic import validate_extraction

    doc = SourceDocument((TextBlock("x", TEXT, 3),))
    graph, selected = prepare_evidence(doc, limit=12)
    assessment = validate_extraction(
        doc, dict(version="semantic-v2", facts=[ROW]), graph=graph, indexed=True
    )
    for sent, limit in [({}, 12), ({("x", 0, len(TEXT)): None}, 0)]:
        assert promote(doc, assessment, selected, sent, limit=limit)[1] == selected


def test_decision_limit_truncates_only_new_facts_not_the_first_match():
    from presentation_ml.extraction.promote import promote
    from presentation_ml.extraction.semantic import validate_extraction
    from presentation_ml.semantic_focus import sample

    doc = SourceDocument(
        (
            TextBlock(
                "a", "Чистая прибыль достигла 8 млн рублей, увеличившись на 9% год к году.", 1
            ),
            TextBlock("b", TEXT, 2),
        )
    )
    graph, selected = prepare_evidence(doc, limit=12)
    assessment = validate_extraction(
        doc, dict(version="semantic-v2", facts=[ROW | dict(sentence=2)]), indexed=True, graph=graph
    )
    _, sent = sample(doc, None)
    result, chosen = promote(doc, assessment, selected, sent, limit=1, reserved={2})
    assert len(chosen) == 1 and chosen[0].block_id == "b"
    assert graph.edges == () and len(result.graph.edges) == 1


@pytest.mark.parametrize(
    "text",
    [
        "Выручка за 2024 год — не более 54 млн рублей.",
        "Выручка достигла 10 млн рублей при условии роста продаж.",
        "Выручка составила 4–12 млн рублей.",
        "Выручка не выросла на 3% до 8 млн рублей.",
        "По итогам 2023 года выручка за 2024 год составила 15 млн рублей.",
        "Выручка в 2024 году выросла на 5% до 12 млн рублей, а прибыль упала на 5%.",
        "Выручка в 2024 году выросла на 12% до 16 п. п.",
    ],
)
def test_incomplete_or_ambiguous_clauses(text):
    from presentation_ml.extraction.verified_metrics import readings

    assert not readings(text)


def test_distinguish_difference_in_points_and_final_rate():
    from presentation_ml.extraction.verified_metrics import readings

    level, delta = readings("За 2023 год маржа снизилась на 3 п. п. до 14%.")
    assert dict(level.fields) == dict(value="14", unit="%", period="2023 год")
    assert dict(delta.fields) == dict(
        delta="3", unit="п. п.", period="2023 год", direction="decrease"
    )
