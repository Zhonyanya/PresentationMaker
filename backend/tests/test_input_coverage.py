from base64 import b64decode
from io import BytesIO
from subprocess import TimeoutExpired
from types import SimpleNamespace

import pytest

from app.presentations import pdf_blocks, pdf_ocr
from app.presentations.pdf_source import SourcePage, SourceTable
from app.presentations.source_blocks import IllustrationBlock, SourceDocument, TextBlock
from presentation_ml.deck_plan import plan_evidence
from tools.input_audit import mixed_pages, synthetic_source


def test_seventh_region_is_not_silently_discarded():
    assert mixed_pages(6)["pages_flagged"] == 0
    assert mixed_pages(7) == {
        "regions": 7, "attempts": 6, "transcripts": 6, "pages_flagged": 1,
    }


def test_full_page_limit_preserves_page_identity(monkeypatch):
    pages = tuple(SourcePage(i, "", (), ()) for i in range(1, 14))
    monkeypatch.setattr(pdf_blocks, "read_pdf", lambda _: pages)
    monkeypatch.setattr(pdf_blocks, "recognize_pdf_tables", lambda *_: ({}, {}))
    monkeypatch.setattr(pdf_ocr, "_render_page", lambda *_: (b"png", 1))
    monkeypatch.setattr(pdf_ocr, "_run_tesseract", lambda *_, **kw: "private text")
    doc, missing, report = pdf_blocks.read_pdf_report(BytesIO())
    assert len(doc.blocks) == 12
    assert missing == (13,)
    assert [row["page"] for row in report] == list(range(1, 14))
    assert [row["status"] for row in report] == ["recognized"] * 12 + ["limit"]
    assert "private" not in repr(report)


@pytest.mark.parametrize(("response", "code", "missing"), [
    ("", "no_text", ()),
    (TimeoutExpired("ocr", 10), "timeout", (4,)),
    (FileNotFoundError(), "unavailable", (4,)),
    (ValueError(), "failed", (4,)),
])
def test_mixed_page_outcomes(monkeypatch, response, code, missing):
    page = SourcePage(4, "Native", (), (), raster_regions=((20, 50, 180, 130),))
    monkeypatch.setattr(pdf_blocks, "read_pdf", lambda _: (page,))
    monkeypatch.setattr(pdf_ocr, "render_pdf_region", lambda *_: b"img")
    png = b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jR1sAAAAASUVORK5CYII="
    )
    monkeypatch.setattr(pdf_blocks, "render_pdf_region", lambda *_: png)

    def read(*_, **kwargs):
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(pdf_ocr, "_run_tesseract", read)
    doc, flagged, report = pdf_blocks.read_pdf_report(BytesIO())
    assert flagged == missing
    assert report == [{"page": 4, "status": "native", "regions": [code]}]
    assert doc.blocks[0].text == "Native"


def test_deadline_after_render_marks_all_remaining_targets(monkeypatch):
    clock = iter([0, 0, 26])
    monkeypatch.setattr(pdf_ocr, "monotonic", lambda: next(clock))
    result = pdf_ocr._recognize([7, 9], lambda _: b"img", 25, 6, "3")
    assert not result
    assert result.failures == {7: "timeout", 9: "timeout"}


def test_missing_language_is_explicit_and_native_text_survives(monkeypatch):
    native = SourcePage(1, "Native", (), ())
    scan = SourcePage(2, "", (), ())
    monkeypatch.setattr(pdf_blocks, "read_pdf", lambda _: (native, scan))
    monkeypatch.setattr(pdf_ocr, "_render_page", lambda *_: (b"png", 1))
    monkeypatch.setenv("TESSDATA_PREFIX", "test-missing")

    def list_languages(command, **_):
        assert command == ["tesseract", "--list-langs"]
        return SimpleNamespace(stdout=b"eng\nosd\n")

    monkeypatch.setattr(pdf_ocr.subprocess, "run", list_languages)
    doc, missing, report = pdf_blocks.read_pdf_report(BytesIO())
    assert doc.blocks == (TextBlock("p1-text", "Native", 1),)
    assert missing == (2,)
    assert report[1]["status"] == "missing_language"
    monkeypatch.setattr(pdf_blocks, "read_pdf", lambda _: (scan,))
    with pytest.raises(pdf_ocr.OCRUnavailable):
        pdf_blocks.read_pdf_report(BytesIO())


def test_tesseract_success_with_broken_language_is_not_trusted(monkeypatch):
    monkeypatch.setenv("TESSDATA_PREFIX", "test-broken")
    monkeypatch.setattr(pdf_ocr.subprocess, "run", lambda *_a, **_kw: SimpleNamespace(
        stdout=b"rus\neng\n", stderr=b"Failed loading language 'rus'",
    ))
    with pytest.raises(pdf_ocr.OCRUnavailable):
        pdf_ocr._run_tesseract(b"png", "1", 10)


def test_table_only_is_distinct_from_empty_page(monkeypatch):
    table = SourceTable((30, 200, 400, 450), (("City", "Sales"), ("Moscow", "45")))
    monkeypatch.setattr(pdf_blocks, "read_pdf", lambda _: (SourcePage(1, "", (), ()),))
    monkeypatch.setattr(pdf_blocks, "recognize_pdf_pages", lambda *_: {})
    monkeypatch.setattr(pdf_blocks, "recognize_pdf_tables", lambda *_: ({1: (table,)}, {}))
    doc, missing, report = pdf_blocks.read_pdf_report(BytesIO())
    assert not missing and doc.blocks[0].rows == table.rows
    assert report == [{"page": 1, "status": "table_only", "regions": []}]


@pytest.mark.parametrize("count", [119, 120, 200])
def test_fragment_map_matches_real_selection_without_changing_request(count):
    source = synthetic_source(count)
    coverage = []
    packet = plan_evidence(source, [], coverage=coverage)
    assert packet == plan_evidence(source, [])
    text, anchors, refs, _ = packet
    assert [item.page for item in coverage] == list(range(1, count + 1))
    for item in coverage:
        included = f"[{item.fragment}]\n" in text
        sampled = any(anchor["id"] == item.fragment for anchor in anchors)
        if included:
            ref = refs[item.fragment]
            full = (ref.start, ref.end) == (item.start, item.end)
            assert item.status == ("full" if full else "partial")
        else:
            assert item.status == ("anchor_only" if sampled else "omitted")
        assert item.reason == (None if item.status == "full" else "budget")


def test_coverage_never_copies_source_strings_or_misses_an_empty_block():
    coverage = []
    source = SourceDocument((
        TextBlock("private-id", "private " * 200, 1),
        TextBlock("private-empty", "", 2),
        IllustrationBlock("private-image", "private-location", page=2),
    ))
    plan_evidence(source, [], coverage=coverage)
    assert "private" not in repr(coverage)
    assert [item.status for item in coverage] == ["full", "full", "empty", "empty"]
    assert coverage[0].end == coverage[1].start
    assert coverage[-1].reason == "no_text"
