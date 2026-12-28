"""Adapt extracted PDF pages to the common source document."""

from base64 import b64encode
from dataclasses import replace
from io import BytesIO
from typing import BinaryIO

from PIL import Image

from app.presentations.source_blocks import (
    SOURCE_ADAPTER,
    IllustrationBlock,
    SourceDocument,
    TableBlock,
    TextBlock,
)

from .pdf_ocr import (
    OCR_PAGE_LIMIT,
    OCRUnavailable,
    recognize_pdf_pages,
    recognize_pdf_regions,
    recognize_pdf_tables,
)
from .pdf_source import (
    PdfRegionRenderer,
    SourcePage,
    SourceParagraph,
    _contains,
    read_pdf,
    reading_regions,
    render_pdf_region,
)
from .pdf_vector_charts import chart_caption_number
from .prose_tables import with_parallel_tables


def _fit_png(png: bytes, limit: int) -> str | None:
    prefix = 'data:image/png;base64,'
    if len(png) <= (limit - len(prefix)) // 4 * 3:
        return prefix + b64encode(png).decode('ascii')
    with Image.open(BytesIO(png)) as source:
        image = source.convert('RGB')
    for scale in (1, 0.8, 0.65, 0.5, 0.35, 0.25):
        size = tuple(max(1, round(dimension * scale)) for dimension in image.size)
        resized = image.resize(size, Image.Resampling.LANCZOS) if scale < 1 else image
        output = BytesIO()
        resized.quantize(colors=256).save(output, format='PNG', optimize=True)
        if output.tell() <= (limit - len(prefix)) // 4 * 3:
            return prefix + b64encode(output.getvalue()).decode('ascii')
    return None


def read_pdf_source(source: BinaryIO) -> SourceDocument:
    return _build_pdf_source(source, read_pdf(source))


def read_pdf_import(source: BinaryIO) -> tuple[SourceDocument, tuple[int, ...]]:
    document, missing, _ = read_pdf_report(source)
    return document, missing


def read_pdf_report(source: BinaryIO) -> tuple[SourceDocument, tuple[int, ...], list[dict]]:
    """Keep OCR accounting out of the source sent to generation."""
    pages = read_pdf(source)
    unreadable = tuple(
        page.number for page in pages
        if (page.scan_body_top is not None or not page.text.strip()) and not any(
            cell and cell.strip() for table in page.tables for row in table.rows for cell in row
        )
    )
    recovered = recognize_pdf_pages(source, unreadable) if unreadable else {}
    failures = getattr(recovered, "failures", {})
    for page in pages:
        if page.scan_body_top is not None and page.number in recovered:
            margins = {line.strip() for line in page.text.splitlines()}
            if all(line.strip() in margins for line in recovered[page.number].splitlines()
                   if line.strip()):
                # Reading just the native footer a second time is not a recovery.
                del recovered[page.number]
                failures[page.number] = "margin_only"
    unavailable = any(code in {"missing_language", "unavailable"} for code in failures.values())
    if unavailable and not recovered and len(unreadable) == len(pages):
        raise OCRUnavailable()
    scanned = tuple(page for page in pages if page.number in unreadable[:OCR_PAGE_LIMIT])
    raster_tables, cleaned = (
        recognize_pdf_tables(source, (page.number for page in scanned), recovered)
        if scanned and not unavailable else ({}, {})
    )
    regions = tuple(
        (page.number, bounds)
        for page in pages if page.number not in unreadable
        for bounds in page.raster_regions
    )
    regional_text = recognize_pdf_regions(source, regions) if regions else {}
    region_failures = getattr(regional_text, "failures", {})
    report = []
    missing = []
    for page in pages:
        number = page.number
        if number in unreadable:
            status = failures.get(number, "no_text")
            if number in recovered:
                status = "recognized"
                if number in raster_tables and number not in cleaned:
                    status = "table_overlap"
            elif number in raster_tables:
                status = "recognized" if cleaned.get(number) else "table_only"
            # These images were part of the full-page pass, not separate OCR jobs.
            outcomes = ["page_ocr"] * len(page.raster_regions)
        else:
            status = "native"
            outcomes = [
                "recognized" if (number, box) in regional_text
                else region_failures.get((number, box), "no_text")
                for box in page.raster_regions
            ]
        report.append({"page": number, "status": status, "regions": outcomes})
        if status not in {"native", "recognized", "table_only"} or any(
            code not in {"recognized", "no_text", "page_ocr"} for code in outcomes
        ):
            missing.append(number)

    def restore(page: SourcePage) -> SourcePage:
        number = page.number
        if number not in recovered and number not in raster_tables:
            return page
        paragraphs = cleaned.get(number, ())
        text = ("\n".join(part.text for part in paragraphs) if number in cleaned
                else recovered.get(number, ""))
        if page.scan_body_top is not None:
            # Keep native headings missed by OCR without reintroducing a lone page number.
            if text and not paragraphs:
                paragraphs = (SourceParagraph(page.scan_body_top, 0, text),)
            normalized = " ".join(text.split())
            margins = [p for p in page.paragraphs if not p.text.strip().isdigit()
                       and " ".join(p.text.split()) not in normalized]
            paragraphs = tuple(sorted((*margins, *paragraphs), key=lambda p: p.top))
            text = "\n".join(p.text for p in paragraphs)
        return replace(page, text=text, paragraphs=paragraphs, column_breaks=(),
                       tables=raster_tables.get(number, ()))

    pages = tuple(restore(page) for page in pages)
    scan_images = tuple(
        (page.number, bounds) for page in scanned
        if page.number in recovered or page.number in raster_tables
        for bounds in page.raster_regions
    )
    return (
        _build_pdf_source(source, pages, (*regions, *scan_images), regional_text),
        tuple(missing), report,
    )


def _build_pdf_source(source: BinaryIO, pages: tuple[SourcePage, ...],
                      regions=(), regional_text=None) -> SourceDocument:
    with PdfRegionRenderer(source) as renderer:
        images = _render_images(renderer, pages, regions)
    document = with_parallel_tables(pdf_blocks(pages, images, regional_text))
    return SOURCE_ADAPTER.validate_python(document)


def _render_images(renderer, pages, regions):
    images = {}
    remaining = 512_000
    # Give equations first use of the image budget. Figures with extracted data
    # stay available as tables and do not compete for space with raster figures.
    equations = ((page.number, bounds) for page in pages for _, bounds in page.equations)
    figures = (
        (page.number, figure.bounds) for page in pages for figure in page.figures
        if figure.caption and not any(
            chart_caption_number(table.caption)
            and (_contains(table.bounds, figure.bounds) or _contains(figure.bounds, table.bounds))
            for table in page.tables
        )
    )
    seen = set()
    for targets in (equations, figures, regions):
        for page_number, bounds in targets:
            if remaining < 1_000:
                break
            if (page_number, bounds) in seen:
                continue
            seen.add((page_number, bounds))
            try:
                data = _fit_png(
                    render_pdf_region(renderer, page_number, bounds), min(120_000, remaining)
                )
            except (ValueError, OSError):
                continue
            if data is not None:
                images[page_number, bounds] = data
                remaining -= len(data)
    return images


def pdf_blocks(pages: tuple[SourcePage, ...], images=None, regional_text=None) -> SourceDocument:
    blocks = []
    for page in pages:
        prefix = f'p{page.number}'
        positioned = []
        paragraphs = page.paragraphs or ((SourceParagraph(0, 0, page.text),) if page.text else ())
        for index, paragraph in enumerate(paragraphs, 1):
            identifier = f'{prefix}-text' if index == 1 else f'{prefix}-text-{index}'
            positioned.append((paragraph.top, paragraph.left, paragraph.right or paragraph.left,
                               paragraph.starts_band,
                               TextBlock(identifier, paragraph.text, page.number)))
        for index, table in enumerate(page.tables, 1):
            positioned.append((table.bounds[1], table.bounds[0], table.bounds[2], False, TableBlock(
                f'{prefix}-table-{index}', table.rows, page.number, table.number,
                caption=table.caption,
            )))
        illustrations = [
            (figure.bounds, figure.caption or figure.reference) for figure in page.figures
        ]
        illustrations.extend((bounds, '') for bounds in page.images)
        illustrations.extend(
            (bounds, '') for bounds in page.raster_regions
            if (page.number, bounds) in (images or {})
            and bounds not in page.images
            and not any(_contains(figure.bounds, bounds) for figure in page.figures)
        )
        for index, (bounds, caption) in enumerate(illustrations, 1):
            locator = ','.join(str(value) for value in bounds)
            positioned.append((bounds[1], bounds[0], bounds[2], False, IllustrationBlock(
                f'{prefix}-figure-{index}', locator, caption, page.number,
                png=(images or {}).get((page.number, bounds)),
            )))
        for index, bounds in enumerate(page.raster_regions, 1):
            text = (regional_text or {}).get((page.number, bounds))
            if text:
                positioned.append((bounds[1], bounds[0], bounds[2], False, TextBlock(
                    f'{prefix}-raster-text-{index}', text, page.number,
                )))
        for index, (number, bounds) in enumerate(page.equations, 1):
            png = (images or {}).get((page.number, bounds))
            locator = ','.join(str(value) for value in bounds)
            positioned.append((bounds[1], bounds[0], bounds[2], False, IllustrationBlock(
                f'{prefix}-equation-{index}', locator, f'Формула ({number})', page.number, png=png,
            )))
        blocks.extend(block for region in reading_regions(positioned, page.column_breaks)
                      for block in region)
    return SourceDocument(tuple(blocks))
