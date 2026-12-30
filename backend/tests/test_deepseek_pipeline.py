"""DeepSeek-only application path. No network, even on provider failure."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

import presentation_ml as ml
from app.core.errors import AppError
from app.presentations.source_blocks import SourceDocument, TableBlock, TextBlock

QUOTE = "В 2025 году чистая прибыль составила 45 млн рублей."
OTHER = "Новая методика существенно ускорила подготовку отчётов."
SOURCE = SourceDocument((TextBlock("a", QUOTE, 4), TextBlock("b", OTHER, 5)))
FACT = dict(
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
NOVEL = FACT | dict(
    sentence=2,
    subject="подготовку отчётов",
    target="Новая методика",
    relation="caused_by",
    value=None,
    unit=None,
    period=None,
)


def reply(data, finish="stop"):
    content = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
    return httpx.Response(
        200, json={"choices": [{"finish_reason": finish, "message": {"content": content}}]}
    )


@pytest.fixture
def wire(monkeypatch, document):
    monkeypatch.delenv("PM_ML_PROVIDER", raising=False)
    monkeypatch.setenv("PM_ML_PROMPT_VERSION", "v4")
    monkeypatch.setenv("PM_ML_SEMANTIC", "on")
    monkeypatch.setenv("TEAMOROUTER_API_KEY", "synthetic-only")
    calls = []
    answers = []
    client = httpx.AsyncClient

    def send(request):
        assert request.url == "https://api.teamorouter.com/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer synthetic-only"
        body = json.loads(request.content)
        assert body["model"] == "deepseek-flash-1214"
        assert body["response_format"] == {"type": "json_object"}
        calls.append(json.loads(body["messages"][1]["content"]))
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: client(**kw, transport=httpx.MockTransport(send))
    )
    return calls, answers, document


def generate(source=SOURCE, seconds=300):
    deadline = datetime.now(UTC) + timedelta(seconds=seconds)
    return ml.generate(
        text=QUOTE if source is None else "",
        source=source,
        slideCount=6,
        deadline=deadline.isoformat(),
        job_id="test",
    )


def test_two_calls_preserve_graph_and_use_original_sentences_only(wire, monkeypatch):
    calls, answers, document = wire
    rows = [FACT, NOVEL, FACT, FACT | {"value": "77777"}, FACT | {"subject": "fabricated"}]
    answers.extend([reply(dict(version="semantic-v2", facts=rows)), reply(document)])
    generate()
    first, second = calls
    assert first == {"sentences": [{"id": 1, "text": QUOTE}, {"id": 2, "text": OTHER}]}
    (fact,) = second["source_facts"]
    assert second["semantic_focus"] == [
        {"fact_id": fact["id"], "fragment": "block-1"},
        {
            "quote": OTHER,
            "fragment": "block-2",
            "source": {"block_id": "b", "page": 5, "start": 0, "stop": len(OTHER)},
        },
    ]
    assert "77777" not in str(second) and "fabricated" not in str(second)
    monkeypatch.setenv("PM_ML_SEMANTIC", "off")
    answers.append(reply(document))
    generate()
    assert {k: v for k, v in second.items() if k != "semantic_focus"} == calls[2]


@pytest.mark.parametrize(
    "bad",
    [
        httpx.ReadTimeout("private"),
        httpx.Response(429),
        httpx.Response(503),
        httpx.Response(307, headers={"Location": "https://invalid.example"}),
        reply({}, "length"),
        reply("not JSON"),
        reply('{"version":"semantic-v2","facts":[],"facts":[]}'),
        reply(dict(version="semantic-v2", facts=[FACT | {"sentence": 99}])),
        reply(dict(version="semantic-v2", facts=[FACT | {"value": "999"}])),
    ],
)
def test_bad_extraction_keeps_generation_and_never_retries(wire, bad):
    calls, answers, document = wire
    answers.extend([bad, reply(document)])
    generate()
    assert len(calls) == 2 and "semantic_focus" not in calls[-1]
    assert calls[-1]["source_facts"]


@pytest.mark.parametrize("separator", [" — ", ": "])
def test_new_observation_becomes_addressable_without_initial_edge(wire, separator):
    from presentation_ml.source_document import prepare_evidence

    text = "Выручка за 2024 год" + separator + "45 млн рублей."
    source = SourceDocument((TextBlock("x", text, 7),))
    assert not prepare_evidence(source, limit=12)[0].edges
    row = FACT | dict(subject="Выручка", period="2024 год")
    calls, answers, document = wire
    answers.extend([reply(dict(version="semantic-v2", facts=[row, row])), reply(document)])
    generate(source)
    (fact,) = calls[1]["source_facts"]
    assert fact["source"] == dict(block_id="x", page=7, start=0, stop=len(text))
    assert fact["quote"] == text and fact["subject"] == "Выручка"
    assert fact["qualifiers"] == dict(value="45", unit="млн рублей", period="2024 год")
    assert calls[1]["semantic_focus"][0]["fact_id"] == fact["id"]


@pytest.mark.parametrize(
    "change",
    [
        {"negated": True},
        {"period": None},
        {"status": "forecast"},
        {"unit": "млрд рублей"},
        {"value": "44"},
        {"direction": "increase"},
    ],
)
def test_unproven_proposal_cannot_create_graph_edge(wire, change):
    calls, answers, document = wire
    row = FACT | dict(subject="Выручка", period="2024 год") | change
    answers.extend([reply(dict(version="semantic-v2", facts=[row])), reply(document)])
    generate(SourceDocument((TextBlock("x", "Выручка за 2024 год — 45 млн рублей.", 1),)))
    assert not calls[1].get("source_facts")


def test_conflicting_second_value_even_if_model_omits_it(wire):
    calls, answers, document = wire
    row = FACT | dict(subject="Выручка", period="2024 год")
    answers.extend([reply(dict(version="semantic-v2", facts=[row])), reply(document)])
    generate(
        SourceDocument(
            (
                TextBlock("x", "Выручка за 2024 год — 45 млн рублей.", 1),
                TextBlock("y", "Выручка за 2024 год — 50 млн рублей.", 2),
            )
        )
    )
    assert not calls[1].get("source_facts")


def test_new_evidence_distinguishes_matches_from_local_readings(wire):
    calls, answers, document = wire
    phrase = "В первом квартале 2024 года выручка выросла на 15% до 92 млн рублей."
    other = "Чистая прибыль достигла 8 млн рублей, увеличившись на 9% год к году."
    row = FACT | dict(subject="выручка", period="первом квартале 2024 года", value="92")
    answers.extend([reply(dict(version="semantic-v2", facts=[row])), reply(document)])
    generate(SourceDocument((TextBlock("x", phrase, 1), TextBlock("y", other, 2))))
    assert len(calls) == 2
    first, second = calls[1]["source_facts"]
    assert first["verification"] == "matched" and first["quote"] == phrase
    assert second["verification"] == "source_only" and second["quote"] == other
    assert calls[1]["semantic_focus"] == [{"fact_id": first["id"], "fragment": "block-1"}]


@pytest.mark.parametrize("configured", [True, False])
def test_local_uses_one_generation_preserves_old_ids_and_adds_verified_facts(
    wire, monkeypatch, configured
):
    calls, answers, document = wire
    phrase = "В первом квартале 2024 года выручка выросла на 15% до 92 млн рублей."
    source = SourceDocument((TextBlock("x", QUOTE, 1), TextBlock("y", phrase, 2)))
    answers.extend([reply(document), reply(document)])
    monkeypatch.setenv("PM_ML_SEMANTIC", "off")
    generate(source)
    if configured:
        monkeypatch.setenv("PM_ML_SEMANTIC", "local")
    else:
        monkeypatch.delenv("PM_ML_SEMANTIC")
    generate(source)
    assert len(calls) == 2 and all(r["operation"] == "generate" for r in calls)
    before, after = calls
    assert "semantic_focus" not in after
    original, level, change = after["source_facts"]
    assert [original] == before["source_facts"]
    assert level["qualifiers"]["value"] == "92" and change["qualifiers"]["delta"] == "15"
    assert [level["id"], change["id"]] == ["fact-2", "fact-3"]
    for fact in (level, change):
        assert fact["verification"] == "source_only"
        assert fact["source"] == dict(block_id="y", page=2, start=0, stop=len(phrase))
    assert {k: v for k, v in after.items() if k != "source_facts"} == {
        k: v for k, v in before.items() if k != "source_facts"
    }


def test_local_enriches_empty_graph_without_model_or_key(monkeypatch):
    from presentation_ml.semantic_focus import semantic_focus
    from presentation_ml.source_document import prepare_evidence

    monkeypatch.setenv("PM_ML_PROVIDER", "deepseek")
    monkeypatch.setenv("PM_ML_SEMANTIC", "local")
    monkeypatch.delenv("TEAMOROUTER_API_KEY", raising=False)
    source = SourceDocument((TextBlock("x", "Выручка за 2024 год — 45 млн рублей.", 1),))
    graph, selected = prepare_evidence(source, limit=12)
    assert not graph.edges
    hints, enriched, facts = semantic_focus(source, graph, selected, None, remaining=lambda: 30)
    assert not hints and len(facts) == len(enriched.edges) == 1
    assert not graph.edges and graph.source_digest == enriched.source_digest
    assert semantic_focus(source, graph, selected, {}, remaining=lambda: 30) == (
        [],
        graph,
        selected,
    )


def test_offline_handoff_cannot_reach_the_provider(wire):
    from tools.local_handoff import generation_payload

    payload = generation_payload(SOURCE)
    assert not wire[0]
    assert payload["source_facts"][0]["quote"] == QUOTE


def test_plain_text_without_graph_still_gets_literal_passage(wire):
    calls, answers, document = wire
    answers.extend(
        [reply(dict(version="semantic-v2", facts=[NOVEL | {"sentence": 1}])), reply(document)]
    )
    ml.generate(
        text=OTHER,
        slideCount=6,
        job_id="t",
        deadline=(datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
    )
    assert not calls[-1].get("source_facts")
    (hint,) = calls[-1]["semantic_focus"]
    assert hint["quote"] == OTHER and "fact_id" not in hint


def test_no_extraction_for_tables_short_deadline_or_other_prompt_versions(wire, monkeypatch):
    calls, answers, document = wire
    answers.extend([reply(document) for _ in range(3)])
    generate(SourceDocument((TableBlock("t", (("Название", "Цена"), ("Товар", "12")), 3),)))
    generate(seconds=35)
    monkeypatch.setenv("PM_ML_PROMPT_VERSION", "v1")
    generate(None)
    assert [c["operation"] for c in calls] == ["generate"] * 3


@pytest.mark.parametrize(
    ("problem", "code"),
    [
        (httpx.ConnectTimeout("private"), "ML_PROVIDER_TIMEOUT"),
        (httpx.Response(429), "ML_PROVIDER_BUSY"),
        (httpx.Response(401), "ML_PROVIDER_REJECTED"),
        (httpx.Response(500), "ML_PROVIDER_UNAVAILABLE"),
        (reply({}, "length"), "ML_PROVIDER_INCOMPLETE"),
    ],
)
def test_generation_failure_has_no_fallback_or_key_disclosure(wire, problem, code):
    calls, answers, _ = wire
    answers.extend([reply(dict(version="semantic-v2", facts=[])), problem])
    with pytest.raises(AppError) as error:
        generate()
    assert len(calls) == 2 and error.value.code == code
    assert not any(s in error.value.message for s in ("private", "synthetic-only", "GigaChat"))


def test_revision_uses_deepseek_once_without_semantic_pass(wire):
    calls, answers, document = wire
    answers.append(reply(dict(status="applied", document=document)))
    result = ml.revise(
        document=document,
        instruction="Проверь заголовок",
        text=QUOTE,
        slideCount=len(document["slides"]),
        job_id="r",
        deadline=(datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
        target_slide_ids=None,
        target_slide_numbers=None,
    )
    assert [s["id"] for s in result["slides"]] == [s["id"] for s in document["slides"]]
    assert [c["operation"] for c in calls] == ["revise"]


def test_sample_excludes_hidden_or_partial_sentences_preserving_original_ids():
    from presentation_ml.deck_plan import EvidenceAddress
    from presentation_ml.semantic_focus import sample

    refs = {
        "one": EvidenceAddress("one", "a", start=1, end=len(QUOTE)),
        "two": EvidenceAddress("two", "b", start=0, end=len(OTHER)),
    }
    items, sent = sample(SOURCE, refs)
    assert items == [{"id": 2, "text": OTHER}]
    assert sent == {("b", 0, len(OTHER)): "two"}
    assert sample(SOURCE, {}) == ([], {})


def test_unsent_catalog_id_cannot_be_promoted(wire, monkeypatch):
    from importlib import import_module

    focus = import_module("presentation_ml.semantic_focus")
    monkeypatch.setattr(focus, "MAX_SENTENCES", 1)
    calls, answers, document = wire
    answers.extend([reply(dict(version="semantic-v2", facts=[NOVEL])), reply(document)])
    generate()
    assert calls[0]["sentences"] == [{"id": 1, "text": QUOTE}]
    assert "semantic_focus" not in calls[-1]


def test_long_sample_is_bounded_and_includes_document_end():
    from presentation_ml.semantic_focus import MAX_CHARS, MAX_SENTENCES, sample

    blocks = tuple(TextBlock(str(i), f"Страница {i}. " + "Текст " * 25) for i in range(600))
    items, _ = sample(SourceDocument(blocks), None)
    assert len(items) <= MAX_SENTENCES
    assert sum(len(s["text"]) for s in items) <= MAX_CHARS
    assert items[0]["id"] == 1 and items[-1]["id"] >= 600


def test_graph_reuse_is_bound_to_original_document():
    from presentation_ml.extraction.semantic import validate_extraction
    from presentation_ml.source_document import prepare_evidence

    graph, _ = prepare_evidence(SOURCE, limit=12)
    with pytest.raises(ValueError, match="does not match"):
        validate_extraction(
            SourceDocument(tuple(reversed(SOURCE.blocks))),
            dict(version="semantic-v2", facts=[FACT]),
            indexed=True,
            graph=graph,
        )


def test_missing_key_fails_before_network_without_switching_provider(wire, monkeypatch):
    calls, _, _ = wire
    monkeypatch.delenv("TEAMOROUTER_API_KEY")
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "must-not-be-used")
    with pytest.raises(AppError) as error:
        generate()
    assert error.value.code == "ML_UNAVAILABLE" and not calls


def test_audit_never_spends_tokens_even_with_enabled_extraction(wire):
    from tools.input_audit import capture

    payload, _ = capture(SOURCE)
    assert not wire[0] and "semantic_focus" not in payload


def test_extraction_respects_overall_budget_and_skips_overlong_replies(wire, monkeypatch):
    from presentation_ml.providers import deepseek

    calls, answers, document = wire
    original = deepseek.complete
    budgets = {}

    def trace(**request):
        budgets[request["phase"]] = request["timeout"]
        return original(**request)

    monkeypatch.setattr(deepseek, "complete", trace)
    answers.extend([reply("x" * 520_000), reply(document)])
    generate(seconds=85)
    assert 0 < budgets["semantic"] <= 15
    assert 60 < budgets["completion"] <= 75
    assert len(calls) == 2 and "semantic_focus" not in calls[-1]


@pytest.mark.parametrize("data", ['{"slides":[],"slides":[]}', '{"slides":[NaN]}', "[]"])
def test_bad_generation_json_never_triggers_a_repair_request(wire, data):
    calls, answers, _ = wire
    answers.extend([reply(dict(version="semantic-v2", facts=[])), reply(data)])
    with pytest.raises(ValueError):
        generate()
    assert len(calls) == 2


def test_live_probe_requires_a_fresh_receipt(wire, tmp_path):
    from tools.deepseek_smoke import run

    path = tmp_path / "receipt.json"
    path.write_text("already started", encoding="utf8")
    with pytest.raises(FileExistsError):
        run(path)
    assert not wire[0] and path.read_text(encoding="utf8") == "already started"
