"""Bounded local text recognition for PDF pages lacking usable native text."""

import os
import re
import subprocess
from collections.abc import Iterable
from functools import lru_cache
from io import BytesIO
from time import monotonic
from typing import BinaryIO

from PIL import Image, ImageOps
from pypdfium2 import PdfDocument, PdfiumError

from .ocr_columns import Word
from .ocr_numbers import recognized_output
from .pdf_raster_tables import (
    borderless_table,
    embedded_tables,
    isolated_table,
    paragraphs_outside_tables,
    raster_cells,
    raster_grids,
)
from .pdf_source import PDF_RENDER_LOCK, SourceParagraph, SourceTable, render_pdf_region

OCR_PAGE_LIMIT = 12
OCR_REGION_LIMIT = 6

PdfRegion = tuple[int, tuple[float, float, float, float]]


class OCRUnavailable(OSError):
    """Local recognition cannot be trusted with the installed language data."""


class Recognition[K](dict[K, str]):
    """Keep the text mapping usable by the table pass, with reasons kept separately."""

    def __init__(self):
        super().__init__()
        self.failures: dict[K, str] = {}
        self.page_words: dict[K, list[Word]] = {}


def _render_page(source: BinaryIO, number: int) -> tuple[bytes, float]:
    source.seek(0)
    with PDF_RENDER_LOCK, PdfDocument(source) as pdf, BytesIO() as image:
        page = pdf[number - 1]
        scale = min(3, 2500 / max(page.get_size()))
        page.render(scale=scale).to_pil().save(image, format="PNG")
        return image.getvalue(), scale


def recognize_pdf_pages(source: BinaryIO, numbers: Iterable[int]) -> dict[int, str]:
    """Return recognized page text without changing page identities or source order."""
    return _recognize(
        numbers, lambda number: _render_page(source, number)[0], 55, OCR_PAGE_LIMIT, "1"
    )


def recognize_pdf_regions(source: BinaryIO, regions: Iterable[PdfRegion]) -> dict[PdfRegion, str]:
    def render(region):
        source.seek(0)
        return render_pdf_region(source, *region)

    return _recognize(regions, render, 25, OCR_REGION_LIMIT, "3")


def recognize_pdf_tables(
    source: BinaryIO, numbers: Iterable[int], page_text: dict[int, str] | None = None,
) -> tuple[dict[int, tuple[SourceTable, ...]], dict[int, tuple[SourceParagraph, ...]]]:
    """Prefer ruled grids, then isolated tables, then complete bands inside text."""
    deadline = monotonic() + 25
    recovered = {}
    cleaned = {}
    coordinates = page_text.page_words if isinstance(page_text, Recognition) else {}
    for number in numbers:
        if monotonic() >= deadline:
            break
        try:
            png, scale = _render_page(source, number)
            with Image.open(BytesIO(png)) as image:
                tables = _recognize_grids(image, deadline, scale)
                if tables is None:
                    text = (page_text or {}).get(number, "")
                    words = coordinates.get(number) if text else None
                    rows = _isolated_rows(image, deadline, words, text)
                    if rows:
                        bounds = (0, 0, image.width/scale, image.height/scale)
                        recovered[number] = (SourceTable(bounds, rows),)
                        cleaned[number] = ()
                    elif words and (parts := embedded_tables(words, scale, image.size)):
                        recovered[number], cleaned[number] = parts
                    continue
        except (FileNotFoundError, OCRUnavailable):
            break
        except (PdfiumError, OSError, subprocess.SubprocessError, ValueError):
            continue
        if tables:
            recovered[number] = tables
            remaining = deadline - monotonic()
            if remaining <= 0:
                break
            try:
                tsv = _run_tesseract(png, "1", min(remaining, 12), "tsv")
                bounds = [tuple(coord * scale for coord in table.bounds) for table in tables]
                paragraphs = paragraphs_outside_tables(tsv, bounds, scale)
            except (OSError, subprocess.SubprocessError, ValueError, KeyError):
                continue
            if paragraphs is not None:
                cleaned[number] = paragraphs
    return recovered, cleaned


def _recognize_grids(image, deadline, scale):
    tables = []
    headers = {}
    spans = {}
    grids = raster_grids(image, headers, spans)
    if not grids:
        return None
    for xs, ys in grids:
        header = headers.get((xs, ys))
        owners = spans.get((xs, ys))
        if header is not None:
            ys = (header, *ys)
        remaining = deadline - monotonic()
        if remaining <= 0:
            break
        left, top, right, bottom = xs[0], ys[0], xs[-1], ys[-1]
        crop = image.crop((left, top, right + 1, bottom + 1)).convert("L")
        if owners:
            _erase_segments(crop, xs, ys, owners)
        else:
            for x in xs:
                column = x - left
                start = ys[1] - top if header is not None and x not in (left, right) else 0
                crop.paste(255, (max(0, column-4), start, min(crop.width, column+5), crop.height))
            for y in ys:
                row = y - top
                crop.paste(255, (0, max(0, row-4), crop.width, min(crop.height, row+5)))
        with BytesIO() as buffer:
            padded = ImageOps.expand(crop, border=10, fill=255)
            padded.save(buffer, format="PNG")
            tsv = _run_tesseract(buffer.getvalue(), "6", min(remaining, 8), "tsv")
        grid = (tuple(x - left + 10 for x in xs), tuple(y - top + 10 for y in ys))
        if rows := raster_cells(tsv, grid, padded, header is not None, owners):
            bounds = (left / scale, top / scale, right / scale, bottom / scale)
            tables.append(SourceTable(bounds, rows))
    return tuple(tables)


def _erase_segments(crop, xs, ys, owners):
    """Do not erase text where an internal line stops at a merged cell."""
    for i, j in owners:
        x, y = xs[j]-xs[0], ys[i]-ys[0]
        right, bottom = xs[j+1]-xs[0], ys[i+1]-ys[0]
        if owners[i, j] != owners.get((i-1, j)):
            crop.paste(255, (x, max(0, y-2), right+1, y+3))
        if owners[i, j] != owners.get((i, j-1)):
            crop.paste(255, (max(0, x-2), y, x+3, bottom+1))
    crop.paste(255, (0, crop.height-3, crop.width, crop.height))
    crop.paste(255, (crop.width-3, 0, crop.width, crop.height))


def _isolated_rows(image, deadline, boxes, text):
    def read_strip(left, right):
        remaining = deadline - monotonic()
        if remaining <= 0:
            return ""
        with BytesIO() as buffer:
            image.crop((left, 0, right, image.height)).save(buffer, format="PNG")
            return _run_tesseract(buffer.getvalue(), "6", min(remaining, 8), "tsv")

    if boxes:
        if any(w.right > image.width or w.top+w.height > image.height for w in boxes):
            return ()
        return isolated_table(boxes, read_strip)
    # Older text-only renderers can still supply an exact two-column match.
    words = text.split()
    if (8 <= len(words) <= 1000 and len(words) % 2 == 0
            and all(any(c.isdigit() for c in value) for value in words[3::2])):
        rows = borderless_table(read_strip(0, image.width))
        if rows and len(rows[0]) == 2 and [cell for row in rows for cell in row] == words:
            return rows
    return ()


def _page_reading_order(text: str) -> str:
    """Only reorder consistent pairs of prose lines separated by a wide gutter."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    pairs = [re.split(r" {6,}", line) for line in lines]
    if (len(pairs) >= 3 and all(len(pair) == 2 for pair in pairs)
            and all(len(part.split()) >= 3 for pair in pairs for part in pair)
            and all(sum(part.endswith((".", "!", "?")) for part in column) >= 2
                    for column in zip(*pairs, strict=True))):
        return "\n\n".join("\n".join(column) for column in zip(*pairs, strict=True))
    return re.sub(r" {2,}", " ", text)


def _recognize(targets, render, seconds, limit, segmentation):
    recognized = Recognition()
    deadline = monotonic() + seconds
    stopped = None
    for index, target in enumerate(targets):
        if stopped or index >= limit:
            recognized.failures[target] = stopped or "limit"
            continue
        if monotonic() >= deadline:
            recognized.failures[target] = stopped = "timeout"
            continue
        try:
            png = render(target)
            remaining = deadline - monotonic()
            if remaining <= 0:
                recognized.failures[target] = stopped = "timeout"
                continue
            options = ("-c", "preserve_interword_spaces=1") if segmentation == "1" else ()
            boxes = []
            text = _run_tesseract(
                png, segmentation, min(remaining, 12), *options, page_words=boxes,
            ).strip()
            if boxes:
                recognized.page_words[target] = boxes
            if options:
                # Do not retry rejected geometric splits based only on spaces.
                text = re.sub(r" {2,}", " ", text)
        except OCRUnavailable:
            recognized.failures[target] = stopped = "missing_language"
            continue
        except FileNotFoundError:
            recognized.failures[target] = stopped = "unavailable"
            continue
        except subprocess.TimeoutExpired:
            recognized.failures[target] = "timeout"
            continue
        except (PdfiumError, OSError, subprocess.SubprocessError, ValueError):
            recognized.failures[target] = "failed"
            continue
        if text:
            recognized[target] = text
        else:
            recognized.failures[target] = "no_text"
    return recognized


@lru_cache(maxsize=4)
def _check_languages(data_dir: str | None):
    """Cache successful checks per TESSDATA_PREFIX. Do not cache failures."""
    result = subprocess.run(
        ["tesseract", "--list-langs"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        timeout=3, check=True,
    )
    if not {b"rus", b"eng"} <= set(result.stdout.split()):
        raise OCRUnavailable()


def _run_tesseract(png, segmentation, timeout, *options, page_words=None):
    _check_languages(os.getenv("TESSDATA_PREFIX"))
    tsv_only = "tsv" in options
    if not tsv_only:
        # Tesseract 5 writes TSV then TXT on stdout in a single recognition pass.
        options += ("-c", "tessedit_create_tsv=1", "-c", "tessedit_create_txt=1")
    result = subprocess.run(
        ["tesseract", "stdin", "stdout", "-l", "rus+eng", "--psm", segmentation, *options],
        input=png,
        capture_output=True,
        timeout=timeout,
        env={**os.environ, "OMP_THREAD_LIMIT": "1"},
        check=True,
    )
    # Tesseract can exit successfully after loading only one of two languages.
    if b"Failed loading language" in result.stderr or b"Error opening data file" in result.stderr:
        raise OCRUnavailable()
    raw = result.stdout.decode("utf-8", errors="replace")
    if not tsv_only and segmentation == "1" and "level\tpage_num\t" not in raw:
        # Older renderers may supply only plain text without word coordinates.
        return _page_reading_order(recognized_output(png, raw, tsv_only=False))
    return recognized_output(
        png, raw, tsv_only=tsv_only, columns=segmentation == "1", page_words=page_words,
    )
