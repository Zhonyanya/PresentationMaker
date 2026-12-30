"""Paired DeepSeek evaluation. Private inputs and decks; no live traffic by default."""

import argparse
import hashlib
import json
import os
import secrets
import subprocess
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

from dotenv import dotenv_values

import presentation_ml as ml
from app.presentations.pdf_blocks import read_pdf_import
from app.presentations.schemas import normalize_document
from app.presentations.source_blocks import SOURCE_ADAPTER
from presentation_ml.extraction.semantic import validate_extraction
from presentation_ml.providers import deepseek
from presentation_ml.semantic_focus import FOCUS_INSTRUCTION
from tools.graph_experiment import digest

SPEC = Path(__file__).with_suffix(".json")
PROTOCOL = "c3fb16b5a60848c861ce2767e9f33a9f8ef1712f"


def save(path, data):
    with path.open("x", encoding="utf8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)


def read(path):
    return json.loads(path.read_bytes())


def check(spec):
    for ref, files in (
        (spec["revision"], ["app", "presentation_ml", "uv.lock", "tools/graph_experiment.py"]),
        (PROTOCOL, ["tools/paired_decks.json", "../docs/PAIRED_DECK_PROTOCOL.md"]),
    ):
        subprocess.run(
            ["git", "diff", "--quiet", ref, "--", *files], cwd=SPEC.parents[1], check=True
        )
    if deepseek.MODEL != spec["model"]:
        raise ValueError("Unexpected model")


def prepare(folder, out, spec):
    files = {k: folder / (k + ".pdf") for k in spec["cases"]}
    for k, file in files.items():
        if hashlib.sha256(file.read_bytes()).hexdigest() != spec["cases"][k]["sha256"]:
            raise ValueError(f"Different PDF: {k}")
    out.mkdir(parents=True, exist_ok=False)
    orders = ["AB", "BA"] * (len(files) // 2)
    secrets.SystemRandom().shuffle(orders)
    plan = {}
    for (k, file), order in zip(files.items(), orders, strict=True):
        with file.open("rb") as stream:
            doc, missing = read_pdf_import(stream)
        data = SOURCE_ADAPTER.dump_json(doc)
        (out / (k + ".src")).write_bytes(data)
        plan[k] = dict(
            order=order,
            mask=secrets.choice(["XY", "YX"]),
            source_sha256=hashlib.sha256(data).hexdigest(),
            blocks=len(doc.blocks),
            flagged=len(missing),
        )
        print("imported", k, len(doc.blocks), len(missing), flush=True)
    save(out / "assignment.json", plan)


def fingerprint(body):
    """Compare the real wire requests, including options, schema and user payload."""
    system, user = body["messages"]
    payload = json.loads(user["content"])
    focus = payload.pop("semantic_focus", [])
    instruction = system["content"]
    if focus:
        if instruction.count(FOCUS_INSTRUCTION) != 1:
            raise ValueError("Missing or repeated focus instruction")
        instruction = instruction.replace(FOCUS_INSTRUCTION, "")
    base = dict(body, messages=[dict(system, content=instruction), dict(user, content=payload)])
    return dict(
        base=digest(base),
        wire=digest(body),
        facts=len(payload.get("source_facts", [])),
        links=sum("fact_id" in item for item in focus),
        quotes=sum("quote" in item for item in focus),
    )


def failure_stage(exc, stage):
    """Only allow fixed stage labels. A validation message may contain user data."""
    if stage != "pipeline":
        return stage
    labels = {
        ml.request_document.__code__: "provider",
        deepseek._parse.__code__: "response_json",
        ml._normalize.__code__: "normalize",
        ml._fit_generation_budget.__code__: "fit",
        ml._pack_short_generation.__code__: "short_fit",
        ml._fill_generation_closing.__code__: "closing",
    }
    trace = exc.__traceback__
    while trace:
        stage = labels.get(trace.tb_frame.f_code, stage)
        trace = trace.tb_next
    return stage


REASONS = {
    "Invalid provider JSON": "json",
    "Invalid provider choices": "choices",
    "Invalid provider message": "message",
    "Expected a JSON object": "object",
    "Invalid document": "document",
    "Invalid slide": "slide",
    "Null slide fields are not supported": "null_field",
    "Empty slide ID": "empty_id",
    "Generation requires title and closing slides": "boundaries",
    "Generated document exceeds readable slide budget": "readability",
    "Generated document exceeds requested slide budget": "overflow",
    "Generated document has no readable closing recap": "no_recap",
    "Unexpected slide count": "count",
}


def attempt(out, case, variant, label, source, slides, *, expected_wire=None):
    prefix = out / f"{case}-{variant}"
    # A network interruption can consume tokens. Never repeat an existing reservation.
    save(prefix.with_suffix(".started"), {"reserved": True})
    stats = dict(calls=[], state="failed")
    request = deepseek._send

    async def trace(body, key, timeout, limit):
        payload = json.loads(body["messages"][1]["content"])
        phase = "semantic" if "sentences" in payload else "generation"
        if phase in [c["phase"] for c in stats["calls"]] or (
            variant == "A" and phase == "semantic"
        ):
            raise AssertionError("Unexpected paid request")
        if phase == "generation":
            stats.update(fingerprint(body))
            if expected_wire is not None and stats["wire"] != expected_wire:
                raise AssertionError("Generation request changed")
        call = {"phase": phase}
        stats["calls"].append(call)
        started = perf_counter()
        try:
            response = await request(body, key, timeout, limit)
            if phase == "generation" and isinstance(response, dict):
                choices = response.get("choices")
                if isinstance(choices, list) and len(choices) == 1 and isinstance(choices[0], dict):
                    call["finished"] = choices[0].get("finish_reason") == "stop"
            usage = response.get("usage") or {}
            for field in ("prompt_tokens", "completion_tokens"):
                if type(usage.get(field)) is int:
                    call[field] = usage[field]
            return response
        finally:
            call["seconds"] = round(perf_counter() - started, 3)

    def validate(*args, **kwargs):
        result = validate_extraction(*args, **kwargs)
        stats["decisions"] = dict(Counter(d.verdict for d in result.decisions))
        stats["reasons"] = dict(Counter(d.reason for d in result.decisions))
        return result

    original_fit = ml._fit_generation_budget

    def fit(document, *args, **kwargs):
        stats["before_fit"] = len(document["slides"])
        fitted = original_fit(document, *args, **kwargs)
        stats["after_fit"] = len(fitted["slides"])
        return fitted

    start = perf_counter()
    stage = "pipeline"
    try:
        with (
            patch.dict(os.environ, PM_ML_SEMANTIC="on" if variant == "B" else "off"),
            patch.object(deepseek, "_send", trace),
            patch.object(ml, "_fit_generation_budget", fit),
            patch("presentation_ml.semantic_focus.validate_extraction", validate),
        ):
            result = ml.generate(
                source=source,
                text="",
                slideCount=slides,
                job_id="paired",
                deadline=(datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
            )
        stage = "api_normalize"
        deck = normalize_document(result, generation=True, max_bytes=8_000_000)
        stage = "exact_count"
        stats["slides"] = len(deck["slides"])
        if len(deck["slides"]) != slides:
            raise ValueError("Unexpected slide count")
        stage = "save"
        save(out / f"{case}-{label}.deck", deck)
        stats["state"] = "ok"
    except Exception as exc:
        stats["stage"] = failure_stage(exc, stage)
        if type(exc) is ValueError and len(exc.args) == 1 and isinstance(exc.args[0], str):
            stats["reason"] = REASONS.get(exc.args[0], "other")
        stats["error"] = type(exc).__name__
        if hasattr(exc, "code"):
            stats["code"] = exc.code
    finally:
        stats["seconds"] = round(perf_counter() - start, 3)
        save(prefix.with_suffix(".json"), stats)
    return stats


def live(out, spec):
    key = dotenv_values(".env", interpolate=False).get("TEAMOROUTER_API_KEY")
    if not key:
        raise ValueError("Missing key")
    plan = read(out / "assignment.json")
    with patch.dict(
        os.environ, TEAMOROUTER_API_KEY=key, PM_ML_PROVIDER="deepseek", PM_ML_PROMPT_VERSION="v4"
    ):
        for k in spec["cases"]:
            item = plan[k]
            data = (out / (k + ".src")).read_bytes()
            if hashlib.sha256(data).hexdigest() != item["source_sha256"]:
                raise ValueError("Source changed")
            source = SOURCE_ADAPTER.validate_json(data)
            states = []
            for v in item["order"]:
                receipt = out / f"{k}-{v}.json"
                result = (
                    read(receipt)
                    if receipt.exists()
                    else attempt(out, k, v, item["mask"]["AB".index(v)], source, spec["slides"])
                )
                states.append(result["state"])
                if result.get("code") in ("ML_PROVIDER_REJECTED", "ML_PROVIDER_BUSY"):
                    raise RuntimeError("Provider rejected request; inspect before continuing")
            print(k, states.count("ok"), "valid decks", flush=True)


def summarize(pairs):
    """Report attempted and complete pairs separately, retaining the control for model noise."""
    from statistics import median

    def aggregate(group):
        counts = {}
        for variant in "AB":
            rows = [p[variant] for p in group]
            calls = [c for r in rows for c in r["calls"]]
            counts[variant] = dict(
                valid=sum(r["state"] == "ok" for r in rows),
                targets=sum(r["covered"] for r in rows),
                errors=sum(r["error_slides"] for r in rows),
                calls=len(calls),
                seconds=round(sum(r["seconds"] for r in rows), 3),
                median_seconds=round(median(r["seconds"] for r in rows), 3) if rows else None,
            )
            for key in ("prompt_tokens", "completion_tokens"):
                counts[variant][key] = (
                    sum(c[key] for c in calls) if all(key in c for c in calls) else None
                )
        diff = [p["B"]["covered"] - p["A"]["covered"] for p in group]
        return dict(
            n=len(group),
            **counts,
            b_wins=sum(d > 0 for d in diff),
            ties=diff.count(0),
            a_wins=sum(d < 0 for d in diff),
        )

    complete = [p for p in pairs if p["A"]["state"] == p["B"]["state"] == "ok"]
    total = aggregate(pairs)
    a, b = total["A"], total["B"]
    return dict(
        attempted=total,
        complete=aggregate(complete),
        changed_complete=aggregate([p for p in complete if not p["identical"]]),
        unchanged_complete=aggregate([p for p in complete if p["identical"]]),
        criterion_met=(
            b["targets"] > a["targets"]
            and total["b_wins"] > total["a_wins"]
            and b["errors"] <= a["errors"]
            and b["valid"] >= a["valid"]
        ),
    )


def reveal(out, spec, labels):
    plan = read(out / "assignment.json")
    pairs = []
    for key, case in spec["cases"].items():
        item = plan[key]
        if sorted(item["mask"]) != ["X", "Y"] or sorted(item["order"]) != ["A", "B"]:
            raise ValueError("Invalid pair assignment")
        pair = dict(id=key, **item)
        for variant, label in zip("AB", item["mask"], strict=True):
            result = read(out / f"{key}-{variant}.json")
            mark = labels[key][label]
            valid = result["state"] == "ok"
            path = out / f"{key}-{label}.deck"
            if valid != (mark is not None) or valid != path.exists():
                raise ValueError("Missing or unexpected deck")
            hits = mark["targets"] if valid else [0] * len(case["targets"])
            errors = list(map(int, mark.get("errors", {}))) if valid else []
            if (
                len(hits) != len(case["targets"])
                or any(type(i) is not int or not 0 <= i <= spec["slides"] for i in hits)
                or any(not 1 <= i <= spec["slides"] for i in errors)
            ):
                raise ValueError("Invalid slide address")
            if valid:
                result["deck_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
            pair[variant] = dict(result, covered=sum(i > 0 for i in hits), error_slides=len(errors))
        if pair["A"]["base"] != pair["B"]["base"]:
            raise ValueError("Generator inputs differ beyond semantic focus")
        pair["identical"] = pair["A"]["wire"] == pair["B"]["wire"]
        if pair["identical"] != (pair["B"]["links"] + pair["B"]["quotes"] == 0):
            raise ValueError("Unexpected focus delta")
        pairs.append(pair)
    return dict(
        revision=spec["revision"],
        protocol=PROTOCOL,
        model=spec["model"],
        slides=spec["slides"],
        summary=summarize(pairs),
        pairs=pairs,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--prepare", type=Path, help="Local PDF directory")
    modes.add_argument("--send", action="store_true", help="Up to 18 paid calls")
    modes.add_argument("--score", type=Path, help="Frozen blind annotations")
    args = parser.parse_args()
    protocol = read(SPEC)
    check(protocol)
    if args.score:
        print(json.dumps(reveal(args.out, protocol, read(args.score)), indent=2))
    elif args.send:
        live(args.out, protocol)
    else:
        prepare(args.prepare, args.out, protocol)
