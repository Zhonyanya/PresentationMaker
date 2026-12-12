"""Enforce the requested count only for newly generated presentations."""

from app.core.errors import AppError
from app.presentations.schemas import normalize_document


def exact_slide_count(document, requested, max_bytes):
    slides = list(document["slides"])
    if len(slides) == requested:
        return document
    # Split standalone lists only. Keep notes and source evidence intact.
    candidates = sorted(
        (i for i, slide in enumerate(slides)
         if slide["layout"] == "bullets" and len(slide["bullets"]) >= 2
         and not any(value for key, value in slide.items()
                     if key not in {"layout", "title", "id", "bullets"})),
        key=lambda i: len(slides[i]["bullets"]), reverse=True,
    )
    missing = requested - len(slides)
    if not 0 < missing <= len(candidates):
        raise AppError(
            502, "INVALID_ML_RESPONSE",
            f"Получилось {len(slides)} слайдов вместо {requested}. "
            "Попробуйте уточнить исходный текст или изменить число слайдов.",
        )
    for i in sorted(candidates[:missing], reverse=True):
        slide = slides[i]
        items = slide["bullets"]
        cut = (len(items) + 1) // 2
        second = dict(slide, bullets=items[cut:])
        second.pop("id", None)
        slides[i:i + 1] = [dict(slide, bullets=items[:cut]), second]
    return normalize_document(dict(document, slides=slides), generation=True, max_bytes=max_bytes)
