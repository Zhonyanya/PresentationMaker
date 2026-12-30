"""Run a synthetic two-stage check in the DeepSeek worker. No customer data."""

import argparse
import json
import os
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import presentation_ml as ml
from app.ml.adapter import get_adapter
from app.ml.provider_metrics import provider_timings
from app.presentations.schemas import normalize_document
from app.presentations.source_blocks import SourceDocument, TableBlock, TextBlock
from presentation_ml.extraction.semantic import validate_extraction
from presentation_ml.providers import deepseek, provider_name

SOURCE = SourceDocument(
    (
        TextBlock(
            "intro",
            "В 2025 году чистая прибыль составила 45 млн рублей. "
            "В 2025 году выручка составила 320 млн рублей.",
            1,
        ),
        TextBlock(
            "lab",
            "В мастерской внедрили новый порядок проверки заявок. "
            "Новая методика существенно ускорила подготовку отчётов. "
            "Сотрудники собирали обратную связь каждую неделю.",
            1,
        ),
        TableBlock(
            "orders",
            (
                ("Показатель", "2025 год", None, None),
                (None, "План", "Факт", "% выполнения"),
                ("Заказы, шт.", "80", "88", "110%"),
                ("Заявки, шт.", "200", "190", "95%"),
            ),
            2,
        ),
        TextBlock(
            "limits",
            "В отчёт вошла только одна мастерская. "
            "Результаты нельзя переносить на все филиалы. "
            "В 2026 году планируется проверка в остальных подразделениях.",
            2,
        ),
    )
)


def run(receipt):
    if (
        provider_name() != "deepseek"
        or os.getenv("PM_ML_SEMANTIC") != "on"
        or ml.get_prompt_version() != "v4"
        or not os.getenv("TEAMOROUTER_API_KEY")
    ):
        raise ValueError("Expected the DeepSeek v4 worker")
    stats = dict(state="started", model=deepseek.MODEL, calls=[], times_ms={})
    with receipt.open("x", encoding="utf8") as file:
        json.dump(stats, file)
    token = provider_timings.set(stats["times_ms"])
    send = deepseek.complete

    def trace(**request):
        phase = request["phase"]
        if phase in stats["calls"]:
            raise AssertionError("Unexpected retry")
        stats["calls"].append(phase)
        payload = request["payload"]
        if phase == "semantic":
            stats["sentences"] = len(payload["sentences"])
        else:
            hints = payload.get("semantic_focus", [])
            stats.update(
                fact_links=sum("fact_id" in item for item in hints),
                passages=sum("quote" in item for item in hints),
                tables=len(payload.get("table_headers", [])),
            )
        return send(**request)

    def assess(*args, **kwargs):
        result = validate_extraction(*args, **kwargs)
        stats["verdicts"] = dict(Counter(d.verdict for d in result.decisions))
        return result

    try:
        with (
            patch.object(deepseek, "complete", trace),
            patch("presentation_ml.semantic_focus.validate_extraction", assess),
        ):
            result = get_adapter().invoke(
                "generate",
                dict(
                    source=SOURCE,
                    text="",
                    slideCount=5,
                    title="Итоги работы мастерской",
                    deadline=(datetime.now(UTC) + timedelta(minutes=4)).isoformat(),
                    job_id="smoke",
                ),
            )
        deck = normalize_document(result, generation=True, max_bytes=8_000_000)
        stats["slides"] = len(deck["slides"])
        stats["layouts"] = [s["layout"] for s in deck["slides"]]
        stats["state"] = (
            "passed"
            if stats["calls"] == ["semantic", "completion"]
            and stats["slides"] == 5
            and stats["tables"] == 1
            and stats["fact_links"] + stats["passages"]
            else "incomplete"
        )
    except Exception as exc:
        stats.update(state="failed", error=type(exc).__name__)
        if hasattr(exc, "code"):
            stats["code"] = exc.code
    finally:
        provider_timings.reset(token)
        receipt.write_text(json.dumps(stats, indent=2) + "\n", encoding="utf8")
    return stats


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--send", type=Path, required=True, help="New private receipt path")
    result = run(parser.parse_args().send)
    print(json.dumps(result))
    raise SystemExit(result["state"] != "passed")
