import json
from unittest.mock import AsyncMock

import pytest

from app.presentations.source_blocks import SourceDocument, TextBlock
from tools import paired_decks as trial


def response(payload):
    return dict(
        choices=[dict(finish_reason="stop", message=dict(content=json.dumps(payload)))],
        usage=dict(prompt_tokens=10, completion_tokens=5),
    )


@pytest.mark.parametrize("match", [False, True])
def test_wire_is_identical_apart_from_focus_and_no_replay(tmp_path, monkeypatch, document, match):
    monkeypatch.setenv("PM_ML_PROVIDER", "deepseek")
    monkeypatch.setenv("TEAMOROUTER_API_KEY", "synthetic-only")
    monkeypatch.setenv("PM_ML_PROMPT_VERSION", "v4")
    source = SourceDocument(
        (TextBlock("x", "В 2025 году чистая прибыль составила 45 млн рублей.", 1),)
    )
    fact = dict(
        sentence=1,
        subject="чистая прибыль",
        relation="metric_observation",
        target=None,
        value="45",
        unit="млн рублей",
        status="reported",
        period="2025 году",
        comparison_period=None,
        direction=None,
        negated=False,
        bound=None,
    )
    wire = AsyncMock(
        side_effect=[
            response(document),
            response(dict(version="semantic-v2", facts=[fact] if match else [])),
            response(document),
        ]
    )
    monkeypatch.setattr(trial.deepseek, "_send", wire)
    a = trial.attempt(tmp_path, "private-label", "A", "Y", source, 6)
    b = trial.attempt(tmp_path, "private-label", "B", "X", source, 6)
    assert a["state"] == b["state"] == "ok"
    assert a["base"] == b["base"]
    assert (a["wire"] != b["wire"]) == match
    assert a["links"] == 0 and b["links"] == int(match)
    assert [len(s["calls"]) for s in (a, b)] == [1, 2]
    assert all("private-label" not in str(c.args[0]) for c in wire.call_args_list)
    assert all(c["prompt_tokens"] == 10 for c in b["calls"])
    with pytest.raises(FileExistsError):
        trial.attempt(tmp_path, "private-label", "B", "X", source, 6)
    assert wire.await_count == 3


def test_missing_deck_does_not_inflate_quality_on_complete_pairs():
    def row(points, errors=0, state="ok"):
        return dict(
            state=state,
            covered=points,
            calls=[{"phase": "generation"}],
            seconds=1,
            error_slides=errors,
        )

    pairs = [
        dict(A=row(0, state="failed"), B=row(4, 2), identical=False),
        dict(A=row(3), B=row(3), identical=False),
        dict(A=row(4, 1), B=row(4), identical=True),
    ]
    totals = trial.summarize(pairs)
    assert totals["attempted"]["B"]["targets"] == 11
    assert totals["attempted"]["A"]["valid"] == 2
    assert totals["attempted"]["A"]["prompt_tokens"] is None
    assert totals["complete"]["ties"] == 2
    assert totals["changed_complete"]["B"]["targets"] == 3
    assert totals["unchanged_complete"]["A"]["errors"] == 1
    assert not totals["criterion_met"]


def test_published_counts_follow_blind_labels_and_equal_base_requests():
    metrics = trial.SPEC.parents[2] / "docs" / "metrics"
    labels = trial.read(metrics / "paired-blind.json")
    report = trial.read(metrics / "paired-decks.json")
    assert trial.summarize(report["pairs"]) == report["summary"]
    assert len(report["pairs"]) == len(labels) == 6
    assert sum(pair["order"] == "AB" for pair in report["pairs"]) == 3
    for pair in report["pairs"]:
        assert pair["A"]["base"] == pair["B"]["base"]
        assert pair["identical"] == (pair["A"]["wire"] == pair["B"]["wire"])
        for variant, mark in zip("AB", pair["mask"], strict=True):
            entry = pair[variant]
            annotation = labels[pair["id"]][mark]
            assert (annotation is not None) == (entry["state"] == "ok")
            assert entry["covered"] == sum(bool(x) for x in (annotation or {}).get("targets", []))
            assert entry["error_slides"] == len((annotation or {}).get("errors", {}))
            assert [call["phase"] for call in entry["calls"]] == (
                ["generation"] if variant == "A" else ["semantic", "generation"]
            )
