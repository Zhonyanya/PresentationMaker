"""Evaluate the frozen public reserve. Run from the backend under test, offline by default."""

import argparse
import hashlib
import json
import os
import subprocess
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from dotenv import dotenv_values

import presentation_ml as ml
from app.presentations.source_blocks import SOURCE_ADAPTER, TextBlock
from presentation_ml.extraction.semantic import _rows, validate_extraction
from presentation_ml.providers import deepseek

SPEC = Path(__file__).with_name("proof_reserve.json")
CANDIDATE = "bde7d1dba824d44b34e05e6024deb23d38cc1934"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def stamp(data):
    return digest(json.dumps(data, sort_keys=True, ensure_ascii=False).encode())


def write(path, data):
    with path.open("x", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)


def exchange(folder, name, request, send):
    """The same saved content is mandatory for every replay."""
    path = folder / (name + ".reply")
    fingerprint = stamp({k: v for k, v in request.items() if k != "timeout"})
    if request["phase"] != "semantic":
        raise RuntimeError("Only extraction is allowed")
    if send:
        write(folder / (name + ".started"), {"input": fingerprint})
        response = deepseek.complete(**request)
        write(path, {"input": fingerprint, "raw": response})
    record = json.loads(path.read_bytes())
    if record["input"] != fingerprint:
        raise ValueError("Different semantic request")
    return record["raw"]


def measure(source, folder, name, send=False):
    from importlib import import_module

    focus = import_module("presentation_ml.semantic_focus")
    original = deepseek.complete
    stats = {}
    captured = {}

    class Stop(Exception):
        pass

    def extract(**request):
        if stats or request["phase"] != "semantic":
            raise RuntimeError("Unexpected call")
        stats["sentences"] = len(request["payload"]["sentences"])
        with patch.object(deepseek, "complete", original):
            raw = exchange(folder, name, request, send)
        stats["response"] = digest(raw.encode())
        stats["proposed"] = len(_rows(raw, indexed=True))
        return raw

    def validate(*args, **kwargs):
        result = validate_extraction(*args, **kwargs)
        stats["decisions"] = dict(Counter(d.reason for d in result.decisions))
        return result

    def stop(**kwargs):
        captured.update(kwargs["payload"])
        raise Stop

    with (
        patch.object(deepseek, "complete", extract),
        patch.object(focus, "validate_extraction", validate),
        patch.object(ml, "request_document", stop),
        patch.object(ml, "evidence_payload", wraps=ml.evidence_payload) as build,
    ):
        try:
            ml.generate(
                source=source,
                text="",
                slideCount=6,
                job_id="proof",
                deadline=(datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
            )
        except Stop:
            pass
    if "decisions" not in stats or not captured:
        raise ValueError("Missing or invalid extraction")
    doc, graph, selected = build.call_args_list[0].args
    existing = ml.evidence_payload(doc, graph, selected, include_entities=True)["source_facts"]
    facts = captured.get("source_facts", [])
    hints = captured.get("semantic_focus", [])
    linked = {h["fact_id"] for h in hints if "fact_id" in h}
    if facts[: len(existing)] != existing or len(facts) > 12:
        raise ValueError("Original evidence changed")
    if not linked <= {fact["id"] for fact in facts}:
        raise ValueError("Broken fact reference")
    additions = facts[len(existing) :]
    blocks = {b.id: b for b in doc.blocks if isinstance(b, TextBlock)}
    for fact in additions:
        addr = fact["source"]
        block = blocks[addr["block_id"]]
        if (
            block.page != addr.get("page")
            or block.text[addr["start"] : addr["stop"]] != fact["quote"]
        ):
            raise ValueError("Invalid address")
        if fact.get("verification", "matched") != (
            "matched" if fact["id"] in linked else "source_only"
        ):
            raise ValueError("Invalid provenance")
    stats.update(
        existing=len(existing),
        original=stamp(existing),
        total=len(facts),
        links=len(linked),
        quotes=sum("quote" in h for h in hints),
        matched=sum(f["id"] in linked for f in additions),
        local=sum(f["id"] not in linked for f in additions),
    )
    return stats, additions


def compare(folder, name, source):
    """Reconstruct counts and a source-only counterfactual, never invoke a provider."""
    from presentation_ml.extraction.promote import promote
    from presentation_ml.extraction.quantities import amount_matches
    from presentation_ml.extraction.semantic import Assessment, _validate
    from presentation_ml.extraction.verified_metrics import readings
    from presentation_ml.semantic_focus import sample
    from tools.diagnose_pairs import inputs

    before, after = (
        json.loads((folder / f"{name}.{version}").read_bytes())
        for version in ("baseline", "candidate")
    )
    a, b = before["stats"], after["stats"]
    common = ("sentences", "proposed", "decisions", "response", "existing", "original")
    if any(a[k] != b[k] for k in common):
        raise ValueError("Not a paired comparison")
    raw = json.loads((folder / (name + ".reply")).read_bytes())["raw"]
    if digest(raw.encode()) != b["response"]:
        raise ValueError("Response changed")
    doc, graph, selected, refs = inputs(source, 6)
    _, sent = sample(doc, refs)
    control, chosen = promote(
        doc,
        Assessment(graph.source_digest.hex(), (), graph),
        selected,
        sent,
        limit=12,
        reserved=set(),
    )
    packet = ml.evidence_payload(doc, control.graph, chosen, include_entities=True)
    additions = packet["source_facts"][len(selected) :]
    without_tags = [{k: v for k, v in f.items() if k != "verification"} for f in after["additions"]]
    strict = validate_extraction(doc, raw, indexed=True, graph=graph)
    normalized = _validate(doc, raw, indexed=True, normalize_fields=True, graph=graph)
    unconfirmed = [d.fact.evidence.quote for d in strict.decisions if d.reason == "unconfirmed"]
    result = {k: b[k] for k in common}
    for version, data in (("before", a), ("after", b)):
        result[version] = {k: data[k] for k in ("total", "matched", "local", "quotes", "links")}
    result["control"] = dict(added=len(additions), identical=additions == without_tags)
    result["normalized"] = dict(Counter(d.reason for d in normalized.decisions))
    result["multiple"] = sum(len(list(amount_matches(q))) > 1 for q in unconfirmed)
    result["parsed"] = sum(bool(readings(q)) for q in unconfirmed)
    return result


def run(folder, variant, send):
    spec = json.loads(SPEC.read_bytes())
    revision = spec["baseline"] if variant == "baseline" else CANDIDATE
    if deepseek.MODEL != spec["model"] or len(spec["cases"]) != 6:
        raise ValueError("Unexpected model or reserve")
    subprocess.run(
        ["git", "diff", "--quiet", revision, "--", "app", "presentation_ml", "uv.lock"], check=True
    )
    sources = {}
    for name, case in spec["cases"].items():
        raw = (folder / (name + ".src")).read_bytes()
        if (
            digest(raw) != case["source_sha256"]
            or digest((folder / (name + ".pdf")).read_bytes()) != case["sha256"]
        ):
            raise ValueError("Input changed")
        sources[name] = SOURCE_ADAPTER.validate_json(raw)
    if send and variant != "candidate":
        raise ValueError("Baseline is always offline")
    if variant == "compare":
        results = {name: compare(folder, name, src) for name, src in sources.items()}
        print(
            json.dumps(
                dict(baseline=spec["baseline"], candidate=CANDIDATE, cases=results), indent=2
            )
        )
        return
    key = dotenv_values(".env", interpolate=False).get("TEAMOROUTER_API_KEY") if send else "offline"
    if not key:
        raise ValueError("Missing key")
    if send:
        write(folder / "reserve.started", dict(revision=revision))
    with patch.dict(
        os.environ,
        PM_ML_PROVIDER="deepseek",
        PM_ML_PROMPT_VERSION="v4",
        PM_ML_SEMANTIC="on",
        TEAMOROUTER_API_KEY=key,
    ):
        for name, source in sources.items():
            stats, additions = measure(source, folder, name, send)
            result = {"stats": stats, "additions": additions}
            path = folder / (name + "." + variant)
            if path.exists():
                if json.loads(path.read_bytes()) != result:
                    raise ValueError("Replay drift")
            else:
                write(path, result)
            print(name, stats["proposed"], stats["matched"], stats["local"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("variant", choices=["candidate", "baseline", "compare"])
    parser.add_argument("--send", action="store_true")
    args = parser.parse_args()
    run(args.folder, args.variant, args.send)
