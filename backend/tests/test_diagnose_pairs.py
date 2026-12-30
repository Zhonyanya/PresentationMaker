import json
from collections import Counter
from unittest.mock import AsyncMock

import pytest

from app.presentations.source_blocks import SourceDocument, TextBlock
from tools import diagnose_pairs as diag
from tools import paired_decks as trial


@pytest.fixture
def source(monkeypatch):
    monkeypatch.setenv("PM_ML_PROVIDER", "deepseek")
    monkeypatch.setenv("TEAMOROUTER_API_KEY", "synthetic-only")
    monkeypatch.setenv("PM_ML_PROMPT_VERSION", "v4")
    return SourceDocument(
        (TextBlock("x", "В 2025 году чистая прибыль составила 45 млн рублей.", 1),)
    )


@pytest.mark.parametrize(
    "stage, reason", [("response_json", "json"), ("fit", "readability"), ("exact_count", "count")]
)
def test_safe_failure_receipt(tmp_path, monkeypatch, source, document, stage, reason):
    if stage == "exact_count":
        document["slides"].pop(2)
    if stage == "fit":
        document["slides"][1:-1] = [
            dict(layout="text", title="Тест", body="а" * 550) for _ in range(5)
        ]
    raw = "private content" if stage == "response_json" else json.dumps(document)
    wire = AsyncMock(
        return_value=dict(choices=[dict(finish_reason="stop", message=dict(content=raw))])
    )
    monkeypatch.setattr(trial.deepseek, "_send", wire)
    result = trial.attempt(tmp_path, "test", "A", "X", source, 6)
    assert (result["stage"], result["reason"]) == (stage, reason)
    assert result["error"] == "ValueError"
    assert "private" not in str(result) and "прибыль" not in str(result)
    assert wire.await_count == 1


def test_reject_different_request_before_network(tmp_path, source, monkeypatch):
    wire = AsyncMock()
    monkeypatch.setattr(trial.deepseek, "_send", wire)
    result = trial.attempt(tmp_path, "test", "A", "X", source, 6, expected_wire="other")
    assert result["state"] == "failed"
    wire.assert_not_awaited()


def test_diagnostic_no_generation_and_no_replay(tmp_path, source, monkeypatch):
    rows = [{"private-field": "private value"}]
    raw = json.dumps(dict(version="semantic-v2", facts=rows))
    wire = AsyncMock(
        return_value=dict(choices=[dict(finish_reason="stop", message=dict(content=raw))])
    )
    monkeypatch.setattr(trial.deepseek, "_send", wire)
    args = diag.inputs(source, 6)
    counts = diag.audit(*args)
    assert counts["edges"] == 1 and counts["sampled"] == 1
    wire.assert_not_awaited()
    diag.extract(tmp_path, "test", *args)
    stats = trial.read(tmp_path / "test.json")
    assert stats["reasons"] == {"schema": 1}
    assert "private" not in str(stats)
    with pytest.raises(FileExistsError):
        diag.extract(tmp_path, "test", *args)
    assert wire.await_count == 1


def test_diagnostic_summary_matches_separate_receipts():
    original = trial.read(diag.METRICS)
    diagnostic = trial.read(diag.METRICS.with_name("paired-diagnosis.json"))
    assert diagnostic["revision"] == original["revision"]
    cases = diagnostic["cases"]
    assert set(cases) == {pair["id"] for pair in original["pairs"]}
    totals = {k: Counter() for k in ("context", "offline", "reasons", "normalized_reasons")}
    for pair in original["pairs"]:
        case = cases[pair["id"]]
        assert ("generation" in case) == (pair["A"]["state"] == "failed")
        if "generation" in case:
            gen = case["generation"]
            assert gen["wire"] == pair["A"]["wire"]
            assert len(gen["calls"]) == 1 and gen["calls"][0]["finished"]
        semantic = case["semantic"]
        for field in ("reasons", "normalized_reasons"):
            assert sum(semantic[field].values()) == semantic["proposed"]
            totals[field].update(semantic[field])
        assert semantic["quotes"] <= semantic["reasons"].get("unconfirmed", 0)
        assert semantic["links"] <= case["offline"]["selected"]
        local = case["offline"]
        totals["context"].update(local["context"])
        totals["offline"].update({k: v for k, v in local.items() if isinstance(v, int)})
    assert diagnostic["summary"] == {k: dict(v) for k, v in totals.items()}
