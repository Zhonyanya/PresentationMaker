"""One-off diagnostic on the frozen public pairs. No network without --send."""

import argparse
import hashlib
import os
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from dotenv import dotenv_values
from pydantic import ValidationError

import presentation_ml as ml
from app.presentations.source_blocks import SOURCE_ADAPTER, TableBlock, TextBlock
from presentation_ml.extraction import relations, semantic
from presentation_ml.semantic_focus import _hints, sample
from presentation_ml.source_document import prepare_evidence
from tools import paired_decks as paired

METRICS = paired.SPEC.parents[2] / "docs" / "metrics" / "paired-decks.json"


def context_counts(source):
    ctx = semantic.ReportContext()
    counts = Counter()
    for block in source.blocks:
        if not isinstance(block, TextBlock):
            continue
        page = semantic.ReportText(block.page, block.text, block.id)
        for _, text in semantic._sentences(page):
            inside = ctx.quoted or ctx.ascii_quote
            if not ctx.allows(text):
                if inside or ctx.quoted or ctx.ascii_quote:
                    counts["quote"] += 1
                elif ctx.pending:
                    counts["pending"] += 1
                else:
                    counts["other_context"] += 1
            elif "?" in text or len(text) > 1500:
                counts["ineligible"] += 1
            else:
                counts["eligible"] += 1
    return dict(counts)


def inputs(source, slides):
    class Captured(Exception):
        pass

    with (
        patch.object(ml, "semantic_focus", side_effect=Captured) as focus,
        patch.object(ml, "request_document", side_effect=AssertionError),
    ):
        try:
            ml.generate(
                source=source,
                text="",
                slideCount=slides,
                job_id="diagnosis",
                deadline=(datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
            )
        except Captured:
            return focus.call_args.args
    raise AssertionError("Unexpected generation path")


def audit(source, graph, selected, refs):
    # This counterfactual graph is discarded here. Never use it to generate or validate.
    with patch.object(semantic.ReportContext, "allows", return_value=True):
        unrestricted, _ = prepare_evidence(source, limit=None)
    items, _ = sample(source, refs)
    measurements = [item["text"] for item in items if any(semantic.amount_matches(item["text"]))]
    triggers = [q for q in measurements if relations._CANDIDATE.search(q)]
    dated = [q for q in triggers if relations._TIME.search(q) or relations._PLAN_TIME.match(q)]
    return dict(
        tables=sum(isinstance(block, TableBlock) for block in source.blocks),
        measurements=len(measurements),
        triggers=len(triggers),
        dated=len(dated),
        context=context_counts(source),
        sampled=len(items),
        nodes=len(graph.nodes),
        edges=len(graph.edges),
        selected=len(selected),
        edges_without_context=len(unrestricted.edges),
    )


def inspect_rows(source, graph, selected, sent, items, raw):
    rows = semantic._rows(raw, indexed=True)
    strict = semantic.validate_extraction(source, raw, indexed=True, graph=graph)
    normalized = semantic._validate(source, raw, indexed=True, normalize_fields=True, graph=graph)
    transmitted = {item["id"] for item in items}
    schema_fields = Counter()
    unseen = 0
    for row in rows:
        try:
            claim = semantic.IndexedFact.model_validate(row)
        except ValidationError as exc:
            fields = semantic.IndexedFact.model_fields
            for error in exc.errors(include_input=False, include_context=False):
                loc = error["loc"]
                field = loc[0] if loc and loc[0] in fields else "other"
                schema_fields[field] += 1
        else:
            unseen += claim.sentence not in transmitted
    hints = _hints(strict, selected, sent)
    return dict(
        proposed=len(rows),
        reasons=dict(Counter(d.reason for d in strict.decisions)),
        normalized_reasons=dict(Counter(d.reason for d in normalized.decisions)),
        schema_fields=dict(schema_fields),
        unseen_ids=unseen,
        links=sum("fact_id" in item for item in hints),
        quotes=sum("quote" in item for item in hints),
    )


def extract(folder, name, source, graph, selected, refs):
    items, sent = sample(source, refs)
    request = semantic.indexed_request(items)
    paired.save(folder / (name + ".started"), {"phase": "semantic"})
    phase = "provider"
    try:
        raw = paired.deepseek.complete(**request, timeout=30, phase="semantic")
        phase = "validation"
        result = inspect_rows(source, graph, selected, sent, items, raw)
    except Exception as exc:
        paired.save(folder / (name + ".json"), dict(stage=phase, error=type(exc).__name__))
        raise RuntimeError("Inspect failed semantic diagnostic before continuing") from None
    paired.save(folder / (name + ".json"), result)


def run(original, folder, send=False):
    spec = paired.read(paired.SPEC)
    paired.check(spec)
    records = paired.read(METRICS)["pairs"]
    if len(records) != 6 or {p["id"] for p in records} != set(spec["cases"]):
        raise ValueError("Unexpected diagnostic corpus")
    failed = [p for p in records if p["A"].get("error") == "ValueError"]
    if {p["id"] for p in failed} != {"rates", "space"}:
        raise ValueError("Unexpected baseline")
    sources = {}
    for pair in records:
        name = pair["id"]
        data = (original / (name + ".src")).read_bytes()
        if hashlib.sha256(data).hexdigest() != pair["source_sha256"]:
            raise ValueError("Input changed")
        sources[name] = SOURCE_ADAPTER.validate_json(data)
    settings = dict(PM_ML_PROVIDER="deepseek", PM_ML_PROMPT_VERSION="v4")
    if send:
        key = dotenv_values(".env", interpolate=False).get("TEAMOROUTER_API_KEY")
        if not key:
            raise ValueError("Missing key")
        settings["TEAMOROUTER_API_KEY"] = key
    folder.mkdir(exist_ok=False)
    slides = spec["slides"]
    with patch.dict(os.environ, settings):
        if send:
            for pair in failed:
                name = pair["id"]
                rec = paired.attempt(
                    folder,
                    name,
                    "A",
                    "diagnostic",
                    sources[name],
                    slides,
                    expected_wire=pair["A"]["wire"],
                )
                print(name, rec.get("stage", "ok"), flush=True)
                if not rec["calls"] or rec.get("code") in (
                    "ML_PROVIDER_REJECTED",
                    "ML_PROVIDER_BUSY",
                ):
                    raise RuntimeError("Inspect diagnostic before continuing")
        for name, source in sources.items():
            args = inputs(source, slides)
            if send:
                extract(folder, name, *args)
            else:
                paired.save(folder / (name + ".json"), audit(*args))
            print(name, "done", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--send", action="store_true", help="2 generations and 6 extractions, paid")
    args = parser.parse_args()
    run(args.original, args.folder, args.send)
