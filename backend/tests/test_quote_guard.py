from datetime import UTC, datetime, timedelta

import pytest

import presentation_ml as ml
from app.presentations.source_blocks import SourceDocument, TextBlock

START = "Эксперимент подошёл к концу."
MIDDLE = "Результаты требуют дополнительной проверки."
LAST = "Данные опубликованы в отчёте"
SHORT = f"«{START}\n\n{LAST}»."
FULL = f"«{START} {MIDDLE} {LAST}»."
FIXED = f"«{START} […]\n\n{LAST}»."


def test_generation_and_scoped_revision(monkeypatch, document):
    target = document["slides"][2]
    target["body"] = SHORT
    source = SourceDocument(
        tuple(TextBlock(str(i), s, 1) for i, s in enumerate(["«" + START, MIDDLE, LAST + "»."]))
    )
    deadline = (datetime.now(UTC) + timedelta(minutes=3)).isoformat()
    monkeypatch.setenv("PM_ML_PROMPT_VERSION", "v4")
    monkeypatch.setattr(ml, "request_document", lambda **kw: document)
    result = ml.generate(source=source, text="", slideCount=6, job_id="q", deadline=deadline)
    assert result["slides"][2]["body"] == FIXED
    document["slides"][1]["subtitle"] = SHORT
    monkeypatch.setattr(
        ml,
        "request_document",
        lambda **kw: dict(
            status="applied", document={"title": document["title"], "slides": [target]}
        ),
    )
    result = ml.revise(
        document=document,
        source=source,
        text="",
        slideCount=6,
        instruction="Уточни текст",
        target_slide_numbers=[3],
        target_slide_ids=[target["id"]],
        job_id="r",
        deadline=deadline,
    )
    assert result["slides"][2]["body"] == FIXED
    assert result["slides"][1]["subtitle"] == SHORT


@pytest.mark.parametrize(
    "source,shown,expected",
    [
        (FULL, SHORT, FIXED),
        (FULL, FULL, FULL),
        (FULL, FIXED, FIXED),
        (FULL + " " + SHORT, SHORT, SHORT),
        (FULL + " " + FULL.replace(MIDDLE, "Другой текст."), SHORT, SHORT),
        (
            FULL,
            SHORT.replace("опубликованы", "не опубликованы"),
            SHORT.replace("опубликованы", "не опубликованы"),
        ),
        (FULL, START + " " + LAST, START + " " + LAST),
        (FULL, SHORT.replace(START, "Начало."), SHORT.replace(START, "Начало.")),
        (
            FULL,
            SHORT.replace("«", '"').replace("»", '"'),
            FIXED.replace("«", '"').replace("»", '"'),
        ),
    ],
)
def test_mark_only_verified_gaps(source, shown, expected):
    from presentation_ml.quote_guard import protect_quotes

    slide = {"notes": shown, "bullets": [shown]}
    doc = {"slides": [slide]}
    protect_quotes(doc, source)
    protect_quotes(doc, source)
    assert slide == {"notes": expected, "bullets": [expected]}


def test_multiple_gaps_and_utf16_limit():
    from presentation_ml.quote_guard import protect_quotes

    source = "«А. Б. В. Г. Д»"
    shown = "«А. В. Д»"
    fixed = "«А. […] В. […] Д»"
    # One supplementary character takes two units in the editor.
    prefix = "😀" + "x" * (200 - len(fixed) - 1)
    slide = {"title": prefix + shown, "body": shown, "caption": prefix[1:] + shown}
    protect_quotes({"slides": [slide]}, source)
    assert slide == {"title": prefix + shown, "body": fixed, "caption": prefix[1:] + fixed}
