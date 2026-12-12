import pytest

from app.core.errors import AppError
from app.presentations.schemas import normalize_document
from app.presentations.slide_count import exact_slide_count


def test_seven_to_eight_preserves_order_and_ids():
    raw = {"title": "Report", "slides": [
        {"layout": "title", "title": "Report"},
        {"layout": "bullets", "title": "Results", "bullets": ["A", "B", "C"]},
        *[{"layout": "text", "title": str(i), "body": "Fact"} for i in range(4)],
        {"layout": "closing", "title": "End"},
    ]}
    doc = normalize_document(raw, generation=True, max_bytes=100000)
    assert exact_slide_count(doc, 7, 100000) is doc
    slides = exact_slide_count(doc, 8, 100000)["slides"]
    assert len(slides) == len({s["id"] for s in slides}) == 8
    assert slides[1]["bullets"] + slides[2]["bullets"] == ["A", "B", "C"]
    assert slides[3:] == doc["slides"][2:]
    doc["slides"][1]["notes"] = "Keep together"
    with pytest.raises(AppError) as error:
        exact_slide_count(doc, 8, 100000)
    assert '7 слайдов вместо 8' in error.value.message
