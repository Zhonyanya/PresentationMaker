"""Offline audit of graph evidence, fixture counts and paid call boundaries.

Run from backend with python -m tools.audit_snapshot. Only counters and synthetic
case identifiers are returned. The acceptance provider is replaced before entry.
"""

import io
import json
import sys
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import presentation_ml
from app.core.errors import AppError
from app.presentations.schemas import normalize_document
from app.presentations.slide_count import exact_slide_count
from presentation_ml.source_document import prepare_evidence, text_blocks
from presentation_ml.verification import verify_document
from tools import fact_api_probe, ml_acceptance


def graph_cases():
    results = {}

    def inspect_case(name, paragraphs, claim, limit=None):
        source = text_blocks("\n\n".join(paragraphs))
        graph, packet = prepare_evidence(source, limit=limit)
        deck = {"slides": [{"id": "test", "body": claim}]}
        checks = verify_document(source, deck, graph=graph)
        results[name] = {
            "edges": len(graph.edges),
            "conflicts": len(graph.conflicts),
            "selected": len(packet),
            "checks": [[c.verdict, c.reason, len(c.evidence)] for c in checks],
        }

    fact = "В 2023 году прибыль составила 4 млн рублей."
    other = fact.replace("4 млн", "5 млн")
    growth = fact.replace("составила", "выросла до")
    decline = growth.replace("выросла", "снизилась")
    comparison = other[:-1] + ", а в 2024 году — 6 млн рублей."
    inspect_case("control_same", [fact], fact)
    inspect_case("control_wrong_value", [fact], other)
    inspect_case("control_conflict", [fact, other], fact)
    inspect_case("negation", [fact.replace("составила", "не составила")], fact)
    inspect_case("future", [fact.replace("составила", "составит")], fact)
    inspect_case("opposite_trend", [growth], decline)
    inspect_case("invented_trend", [fact], growth)
    inspect_case("comparison_conflict", [fact, comparison], fact)
    inspect_case("pending_sentence", [fact, "Прогноз не сбылся.", other], fact)
    inspect_case("control_duplicate", [fact, fact, other], fact, limit=2)
    for label, amount in [("decimal", "4,0 млн"), ("scale", "4000 тыс.")]:
        equivalent = fact.replace("4 млн", amount)
        inspect_case("duplicate_" + label, [fact, equivalent, other], fact, limit=2)
    alternatives = [
        "4 млн",
        "4,0 млн",
        "4,00 млн",
        "4,000 млн",
        "4000 тыс.",
        "4 000 тыс.",
        "4 000 000",
        "5 млн",
        "5,0 млн",
        "5,00 млн",
        "5000 тыс.",
        "5 000 тыс.",
        "5 000 000",
    ]
    variants = [fact.replace("4 млн", amount) for amount in alternatives]
    inspect_case("duplicate_limit_12", variants, fact, limit=12)
    return results


def fixture_counts(*, expanded=False):
    path = Path(__file__).resolve().parents[1] / "app/ml/fixtures/all-layouts.json"
    raw = json.loads(path.read_bytes())
    if expanded:
        raw["slides"][-1:-1] = [
            {"id": f"extra-{i}", "layout": "text", "title": f"Extra {i}", "body": "Example"}
            for i in (1, 2)
        ]
    outcomes = {}
    for requested in (6, 7, 8, 10, 12):
        document = normalize_document(raw, generation=True, max_bytes=8_000_000)
        try:
            final = exact_slide_count(document, requested, 8_000_000)
        except AppError as exc:
            outcomes[requested] = exc.code
        else:
            outcomes[requested] = len(final["slides"])
    return outcomes


def mixed_roles():
    src = fact_api_probe.Fragment(
        "demo", None, 0, "Завод выпустил 10 насосов, а цех выпустил 20 станков."
    )
    candidate = {
        "sentence": 1,
        "relation": "produces",
        "status": "reported",
        "negated": False,
        "subject": [1, 1],
        "predicate": [2, 2],
        "value": [9, 9],
        "object": [10, 10],
    }
    try:
        return len(fact_api_probe.decode(json.dumps({"facts": [candidate]}), [src]))
    except ValueError:
        return 0


def simultaneous_acceptance():
    """Interleave two local runs after the first exists check, before its write."""
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        cases = folder / "cases.json"
        cases.write_text(
            json.dumps([{"id": "demo", "text": "Test " * 25, "slideCount": 6}]), encoding="utf-8"
        )
        output = folder / "out"
        target = output / "demo.json"
        exists = Path.exists
        second_run = False

        def interleave(path):
            nonlocal second_run
            result = exists(path)
            if path == target and not result and not second_run:
                second_run = True
                ml_acceptance.main()
            return result

        argv = ["acceptance", "--live", "--case", "demo", "--output", str(output)]
        with (
            patch.object(presentation_ml, "generate", side_effect=RuntimeError("mock")) as provider,
            patch.object(ml_acceptance, "CASES", cases),
            patch.object(sys, "argv", argv),
            patch.object(Path, "exists", interleave),
            redirect_stdout(io.StringIO()),
        ):
            try:
                ml_acceptance.main()
            except FileExistsError:
                pass
            return {"interleaved": second_run, "mock_calls": provider.call_count}


if __name__ == "__main__":
    print(
        json.dumps(
            {
                "fixture": fixture_counts(),
                "fixture_expanded": fixture_counts(expanded=True),
                "mixed_role_candidates": mixed_roles(),
                "acceptance": simultaneous_acceptance(),
                "graph": graph_cases(),
            },
            indent=2,
        )
    )
