import json

from app.presentations.source_blocks import SourceDocument, TextBlock
from tools.input_audit import audit_source, boundary_case, mixed_pages


def test_small_source_markers_reach_payload(monkeypatch):
    def offline():
        raise AssertionError("Should never instantiate a provider")

    monkeypatch.setattr("presentation_ml.transport.get_provider", offline)
    result = boundary_case(3, full=True)
    assert result["starts_in_payload"] == result["ends_in_payload"] == 3
    assert result["full_pages"] == 3
    assert result["anchors_only"] == result["unseen_in_text_and_anchors"] == 0


def test_source_metrics_do_not_include_text_or_ids():
    source = SourceDocument((TextBlock("private-id", "Закрытый текст документа.", 1),))
    metrics = audit_source(source)
    assert all(type(count) is int for count in metrics.values())
    assert metrics["input_blocks"] == metrics["planned_blocks"] == 1
    assert metrics["anchors"] == 1
    assert "private-id" not in json.dumps(metrics)


def test_one_transcript_per_attempt_for_simulated_success():
    result = mixed_pages(2)
    assert result == {"regions": 2, "attempts": 2, "transcripts": 2, "pages_flagged": 0}


def test_long_pages_are_accounted_without_calling_excerpts_full_pages():
    result = boundary_case(200)
    assert result["unseen_in_text_and_anchors"] == 0
    assert 0 < result["partial_pages"] < result["pages"]
    assert (result["full_pages"] + result["partial_pages"] + result["anchors_only"]
            + result["unseen_in_text_and_anchors"]) == result["pages"]
