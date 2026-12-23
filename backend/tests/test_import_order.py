"""Regression cases for audit §2. Only the end-to-end check needs Tesseract."""
import os
import shutil
import subprocess

import pytest
from PIL import Image, ImageFont

from app.presentations import pdf_blocks
from app.presentations.pdf_source import read_pdf
from app.presentations.source_blocks import source_text
from tools.audit_import import measure, passes, pdf

SCAN = "q 600 0 0 800 0 0 cm /Im Do Q\n"
FOOTER = "BT /F1 12 Tf 290 20 Td (1) Tj ET"


def overlay(extra=""):
    return pdf(SCAN + FOOTER + extra, Image.new("L", (1800, 2400), 255))


@pytest.mark.parametrize("reply", [{}, {1: "1"}, {1: "Recovered body 4275."}])
def test_marginal_text_does_not_hide_unreadable_scan(monkeypatch, reply):
    monkeypatch.setattr(pdf_blocks, "recognize_pdf_pages", lambda *_: reply)
    monkeypatch.setattr(pdf_blocks, "recognize_pdf_tables", lambda *_: ({}, {}))
    doc, missing = pdf_blocks.read_pdf_import(overlay())
    if "4275" in reply.get(1, ""):
        assert missing == ()
        assert source_text(doc).count("4275") == 1
    else:
        assert missing == (1,)


@pytest.mark.parametrize("text", ["Body 4275.", "Report header\nBody 4275."])
def test_native_heading_is_preserved_once_above_the_scan(monkeypatch, text):
    monkeypatch.setattr(pdf_blocks, "recognize_pdf_pages", lambda *_: {1: text})
    monkeypatch.setattr(pdf_blocks, "recognize_pdf_tables", lambda *_: ({}, {}))
    scan = overlay(" BT /F1 12 Tf 40 765 Td (Report header) Tj ET")
    doc, missing = pdf_blocks.read_pdf_import(scan)
    assert not missing
    assert source_text(doc).split() == ["Report", "header", "Body", "4275."]


def test_failed_table_positioning_keeps_text_and_reports_partial_import(monkeypatch):
    from app.presentations.pdf_source import SourceTable

    table = SourceTable((30, 200, 400, 450), (("City", "Sales"), ("Moscow", "45")))
    monkeypatch.setattr(pdf_blocks, "recognize_pdf_pages", lambda *_: {1: "Body 4275."})
    monkeypatch.setattr(pdf_blocks, "recognize_pdf_tables", lambda *_: ({1: (table,)}, {}))
    doc, missing = pdf_blocks.read_pdf_import(overlay())
    assert missing == (1,)
    assert "4275" in source_text(doc) and "Moscow" in source_text(doc)


def test_native_body_over_image_and_plain_footer_do_not_trigger_ocr(monkeypatch):
    def unexpected(*args):
        pytest.fail("unnecessary OCR")

    monkeypatch.setattr(pdf_blocks, "recognize_pdf_pages", unexpected)
    monkeypatch.setattr(pdf_blocks, "recognize_pdf_regions", unexpected)
    doc, missing = pdf_blocks.read_pdf_import(overlay(" BT /F1 12 Tf 50 450 Td (4275) Tj ET"))
    assert not missing and source_text(doc).count("4275") == 1
    assert source_text(pdf_blocks.read_pdf_import(pdf(FOOTER))[0]) == "1"


@pytest.mark.parametrize("offset", [5, 7, 11, -7])
def test_staggered_prose_columns_keep_order(offset):
    lines = "".join(
        f"BT /F1 12 Tf {x} {720 - 20 * i - j * offset} Td (Column {j} row {i}.) Tj ET\n"
        for j, x in enumerate((30, 320)) for i in range(4)
    )
    (page,) = read_pdf(pdf(lines))
    assert page.text.splitlines() == [f"Column {j} row {i}." for j in range(2) for i in range(4)]


def test_staggered_label_value_rows_do_not_become_prose_columns():
    lines = "".join(
        f"BT /F1 12 Tf 30 {720 - 20*i} Td (Site name {i}) Tj ET\n"
        f"BT /F1 12 Tf 320 {713 - 20*i} Td ({1000+i}) Tj ET\n" for i in range(4)
    )
    (page,) = read_pdf(pdf(lines))
    assert not page.column_breaks
    assert page.text.splitlines() == [s for i in range(4) for s in (f"Site name {i}", str(1000+i))]


def test_import_audit_with_real_ocr(monkeypatch):
    if not shutil.which("tesseract") or not {"rus", "eng", "osd"}.issubset(
        subprocess.check_output(["tesseract", "--list-langs"], text=True, errors="replace").split()
    ):
        pytest.skip("Missing local OCR languages")
    for font in (os.getenv("AUDIT_FONT", "arial.ttf"), "DejaVuSans.ttf"):
        try:
            ImageFont.truetype(font, 52)
        except OSError:
            continue
        monkeypatch.setenv("AUDIT_FONT", font)
        break
    else:
        pytest.skip("Missing Cyrillic font")
    results = measure()
    assert all(passes(results).values()), results
    assert results["photo"]["review_count"] >= 2
