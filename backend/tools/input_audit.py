"""Audit v4 locally. Stop at the provider boundary and emit counts, never user text."""
import argparse
import json
import os
from base64 import b64decode
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import presentation_ml as ml
from app.presentations import pdf_blocks, pdf_ocr
from app.presentations.pdf_blocks import read_pdf_import, read_pdf_report
from app.presentations.pdf_source import SourcePage
from app.presentations.source_blocks import (
    SOURCE_ADAPTER,
    SourceDocument,
    TextBlock,
    source_text,
)
from presentation_ml.deck_plan import plan_evidence


def synthetic_source(count: int) -> SourceDocument:
    """One unique marker at each end of a synthetic page, including its conclusion."""
    blocks = []
    for i in range(1, count + 1):
        head = f"Начало{i:03d} "
        tail = f" Вывод{i:03d}."
        body = ("Материалы исследования " * 50)[:990 - len(head) - len(tail)]
        blocks.append(TextBlock(f"p{i}", head + body + tail, i))
    return SOURCE_ADAPTER.validate_python(SourceDocument(tuple(blocks)))


def boundary_case(count: int, *, full: bool = False) -> dict:
    source = synthetic_source(count)
    blocks = source.blocks
    coverage = []
    text, anchors, _, _ = plan_evidence(source, [], coverage=coverage)
    # Hidden references are no longer citable. Count against the source itself.
    expected = {f"block-{i}" for i in range(1, count + 1)}
    visible = {ref for ref in expected if f"[{ref}]\n" in text}
    sampled = {a["id"] for a in anchors}
    result = {
        "pages": count,
        "input_chars": len(source_text(source)),
        "plan_chars": len(text),
        "full_pages": sum(b.text in text for b in blocks),
        "partial_pages": sum(item.status == "partial" for item in coverage),
        "anchors_only": len(sampled - visible),
        "unseen_in_text_and_anchors": len(expected - visible - sampled),
        "conclusions_in_text": sum(f"Вывод{i:03d}." in text for i in range(1, count + 1)),
        "accounted": len(coverage),
        "reported_budget_exclusions": sum(item.reason == "budget" for item in coverage),
    }
    if full:
        payload, _ = capture(source)
        serialized = json.dumps(payload, ensure_ascii=False)
        result.update(
            starts_in_payload=sum(f"Начало{i:03d}" in serialized for i in range(1, count + 1)),
            ends_in_payload=sum(f"Вывод{i:03d}." in serialized for i in range(1, count + 1)),
        )
    return result


def mixed_pages(count: int) -> dict:
    """Isolate routing and limits from OCR quality with one raster per mixed page."""
    pages = tuple(
        SourcePage(i, f"Section {i}", (), (), raster_regions=((20, 50, 180, 160),))
        for i in range(1, count + 1)
    )
    pixel = b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jR1sAAAAASUVORK5CYII="
    )
    with (
        patch.object(pdf_blocks, "read_pdf", return_value=pages),
        patch.object(pdf_blocks, "render_pdf_region", return_value=pixel),
        patch.object(pdf_ocr, "render_pdf_region", return_value=pixel),
        patch.object(pdf_ocr, "_run_tesseract", return_value="Raster evidence") as ocr,
    ):
        source, missing = read_pdf_import(BytesIO())
    return {
        "regions": count,
        "attempts": ocr.call_count,
        "transcripts": source_text(source).count("Raster evidence"),
        "pages_flagged": len(missing),
    }


def capture(source: SourceDocument, coverage=None):
    """Exercise the default structured-document path, including real selection."""
    class StopBeforeNetwork(Exception):
        pass

    with (
        patch.dict(os.environ, {"PM_ML_PROMPT_VERSION": "v4", "PM_ML_SEMANTIC": "off"}),
        patch.object(ml, "plan_evidence", wraps=ml.plan_evidence) as plan,
        patch.object(ml, "evidence_payload", wraps=ml.evidence_payload) as serialize,
        patch.object(ml, "request_document", side_effect=StopBeforeNetwork) as send,
    ):
        try:
            ml.generate(
                source=source, text="", slideCount=8, job_id="offline",
                deadline=(datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
            )
        except StopBeforeNetwork:
            pass
    send.assert_called_once()
    if coverage is not None:
        coverage.extend(plan.call_args.kwargs["coverage"])
    return send.call_args.kwargs["payload"], serialize.call_args.args


def audit_source(source: SourceDocument, coverage=None) -> dict:
    if coverage is None:
        coverage = []
    payload, (planned, graph, selected) = capture(source, coverage)
    facts = payload.get("source_facts", [])
    anchors = payload["source_anchors"]
    by_id = {b.id: b for b in planned.blocks}
    tables = {f"block-{index}" for index, block in enumerate(planned.blocks, 1)
              if block.kind == "table"}
    cut_words = 0
    address_mismatches = 0
    for anchor in anchors:
        addr = anchor["source"]
        block = by_id[addr["block_id"]]
        if isinstance(block, TextBlock):
            start, stop = addr["start"], addr["end"]
            fragment = " ".join(block.text[start:stop].split())
            address_mismatches += fragment != anchor["excerpt"]
            end = len(anchor["excerpt"])
            if (0 < end < len(fragment) and fragment[end - 1:end + 1].isalpha()) or any(
                0 < i < len(block.text) and block.text[i - 1:i + 1].isalpha()
                for i in (start, stop)
            ):
                cut_words += 1
    return {
        "input_blocks": len(source.blocks),
        "planned_blocks": len(planned.blocks),
        "input_chars": len(source_text(source)),
        "plan_chars": len(payload["text"]),
        "plan_utf16": len(payload["text"].encode("utf-16-le")) // 2,
        "full_tables": sum(item.fragment in tables and item.status == "full"
                           for item in coverage),
        "anchors": len(anchors),
        "anchors_cut_inside_word": cut_words,
        "text_anchor_address_mismatches": address_mismatches,
        "verbatim_options": len(payload.get("verbatim_blocks", [])),
        "entities": len(payload.get("source_entities", [])),
        "graph_edges": len(graph.edges),
        "selected": len(selected),
        "facts": len(facts),
        "facts_with_known_block": sum(f["source"]["block_id"] in by_id for f in facts),
        "conflict_groups": len(payload.get("source_conflicts", [])),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", type=Path)
    parser.add_argument("--details", action="store_true", help="Include local PDF loss map")
    parser.add_argument("--full", action="store_true", help="Check all synthetic payload fields")
    args = parser.parse_args()
    control = (
        "В 2024 году выручка составила 1 млн рублей. "
        "В 2024 году выручка составила 3 млн рублей."
    )
    result = {
        "synthetic_plan": [boundary_case(n, full=args.full) for n in (119, 120, 200)],
        "simulated_regions": [mixed_pages(n) for n in (6, 7)],
        "conflict_control": audit_source(SourceDocument((TextBlock("control", control),))),
    }
    if args.pdf:
        with args.pdf.open("rb") as stream:
            source, missing, pages = read_pdf_report(stream)
        coverage = []
        result["pdf"] = {**audit_source(source, coverage), "unreadable_pages": len(missing)}
        if args.details:
            result["pages"] = pages
            result["fragments"] = [asdict(item) for item in coverage]
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
