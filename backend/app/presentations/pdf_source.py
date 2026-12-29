"""Page-aware extraction for text-layer PDF reports."""

import re
from base64 import b64encode
from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Iterator
from contextlib import ExitStack
from dataclasses import dataclass, replace
from functools import lru_cache
from io import BytesIO
from itertools import pairwise
from statistics import median
from textwrap import TextWrapper
from threading import Lock
from typing import BinaryIO
from uuid import uuid4

import pdfplumber
from pdfplumber.display import PageImage
from pdfplumber.utils import cluster_objects, extract_text

from .ocr_columns import Word
from .pdf_equations import numbered_equations
from .pdf_vector_charts import read_vector_bar_charts
from .table_layout import table_bands

_MIN_COLUMN_GAP = 24
PDF_RENDER_LOCK = Lock()


@dataclass(frozen=True)
class SourceTable:
    bounds: tuple[float, float, float, float]
    rows: tuple[tuple[str | None, ...], ...]
    number: str | None = None
    caption: str = ''

    @property
    def has_tabular_content(self) -> bool:
        # PDF ruling lines can also surround prose. Require cells with text
        # side by side in more than one row before removing anything from prose.
        return sum(
            sum(bool(cell and cell.strip()) for cell in row) >= 2 for row in self.rows
        ) >= 2

    @property
    def fits_slide(self) -> bool:
        fits_contract = (
            self.has_complete_grid and len(self.rows) <= 10 and len(self.rows[0]) <= 8
            and all(
                len(cell.encode('utf-16-le')) <= 600
                for row in self.rows for cell in row if cell is not None
            )
        )
        if not fits_contract:
            return False

        # Match the default frontend content box and its minimum table font.
        content_width, content_height = 11.7333, 4.65  # inches
        font_size, padding = 9, 4  # points
        cell_width = content_width * 72 / len(self.rows[0]) - 2 * padding
        wrapper = TextWrapper(width=int(cell_width / (font_size * 0.53)), break_on_hyphens=False)
        row_lines = (
            max(
                sum(max(1, len(wrapper.wrap(line))) for line in (cell or '').split('\n'))
                for cell in row
            )
            for row in self.rows
        )
        height = sum(lines * font_size * 1.2 + 2 * padding for lines in row_lines)
        return height <= content_height * 72

    @property
    def has_complete_grid(self) -> bool:
        return (
            len(self.rows) >= 2
            and len(self.rows[0]) >= 2
            and all(
                len(row) == len(self.rows[0]) and all(cell is not None for cell in row)
                for row in self.rows
            )
        )

    def split_for_slides(self, limit: int) -> tuple["SourceTable", ...]:
        if self.fits_slide:
            return (self,)
        if limit < 2 or not self.has_complete_grid:
            return ()
        header, *body = self.rows
        if not all(cell and cell.strip() for cell in header):
            return ()

        parts = []
        rows = (header,)
        for row in body:
            candidate = replace(self, rows=(*rows, row))
            if candidate.fits_slide:
                rows = candidate.rows
                continue
            part = replace(self, rows=rows)
            if not part.fits_slide or len(parts) + 1 >= limit:
                return ()
            parts.append(part)
            rows = (header, row)
        last = replace(self, rows=rows)
        return (*parts, last) if last.fits_slide else ()


@dataclass(frozen=True)
class SourceFigure:
    bounds: tuple[float, float, float, float]
    reference: str
    caption: str = ''


@dataclass(frozen=True)
class SourceParagraph:
    top: float
    left: float
    text: str
    right: float | None = None
    starts_band: bool = False


@dataclass(frozen=True)
class SourcePage:
    number: int
    text: str
    tables: tuple[SourceTable, ...]
    images: tuple[tuple[float, float, float, float], ...]
    figures: tuple[SourceFigure, ...] = ()
    paragraphs: tuple[SourceParagraph, ...] = ()
    column_breaks: tuple[float, ...] = ()
    equations: tuple[tuple[str, tuple[float, float, float, float]], ...] = ()
    raster_regions: tuple[tuple[float, float, float, float], ...] = ()
    scan_body_top: float | None = None


def _contains(outer, inner):
    x0, top, x1, bottom = outer
    ix0, itop, ix1, ibottom = inner
    return x0 <= ix0 <= ix1 <= x1 and top <= itop <= ibottom <= bottom


def _bounds(obj):
    return tuple(obj[key] for key in ('x0', 'top', 'x1', 'bottom'))


_CAPTION = re.compile(
    r'^[ \t]*((?:диаграмма|рисунок|рис\.|схема|график)[ \t]*(?:№[ \t]*)?\d+)\b[^\n]*',
    re.I | re.M,
)
_INDEX_CAPTION = re.compile(
    r'^[ \t]*[^\[\]\n]{3,96}\[[A-Z]{2,8}\d{3,8}(?:,\s*[A-Z]{2,8}\d{3,8}){0,3}\]',
    re.M,
)
_TABLE_CAPTION = re.compile(r'^[ \t]*таблица[ \t]*(?:№[ \t]*)?(\d+(?:\.\d+)*)\b', re.I | re.M)
_RULED_TABLE_CAPTION = re.compile(r'\b(?:таблица|table)\s*(?:№\s*)?(\d+)\s*:', re.I)
_SUPERSCRIPT = str.maketrans('0123456789+-−', '⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻')
_SUBSCRIPT = str.maketrans('0123456789+-−', '₀₁₂₃₄₅₆₇₈₉₊₋₋')
_LIST_ITEM = re.compile(r'^(?:[•●▪◦‣]|[-–—]|\d{1,3}[.)])\s+')


def _table_number(page, bounds):
    _, top, _, _ = bounds
    left, page_top, right, _ = page.bbox
    above = max(page_top, top - 60)
    if above >= top:
        return None
    matches = page.crop((left, above, right, top)).search(_TABLE_CAPTION, return_chars=False)
    return _TABLE_CAPTION.match(matches[-1]['text'])[1] if matches else None


def _ruled_cell(glyphs):
    if not glyphs:
        return ''
    size = max(glyph['size'] for glyph in glyphs)
    baseline = median(glyph['bottom'] for glyph in glyphs if glyph['size'] >= size * 0.9)
    chars = []
    for glyph in glyphs:
        value = glyph['text']
        offset = glyph['bottom'] - baseline
        if glyph['size'] < size * 0.85 and abs(offset) > 1:
            value = value.translate(_SUPERSCRIPT if offset < 0 else _SUBSCRIPT)
        chars.append(dict(glyph, text=value, doctop=0))
    value = extract_text(chars, x_tolerance=1.5).strip()
    if re.fullmatch(r'[×+−-]?\s*\d+[.,]\s+\d+%?', value):
        return value.replace(' ', '')
    return value


def _ruled_table_rows(page, bounds, header_bottom):
    left, top, right, bottom = bounds
    glyphs = [char for char in page.chars if char['upright'] and char['text'].strip()
              and _contains(bounds, _bounds(char))]
    if not glyphs:
        return ()
    font = median(char['size'] for char in glyphs)
    # A column separator must be empty across the full header and all rows.
    spans = []
    for start, stop in sorted((char['x0'], char['x1']) for char in glyphs):
        if spans and start <= spans[-1][1]:
            spans[-1][1] = max(stop, spans[-1][1])
        else:
            spans.append([start, stop])
    cuts = [(end + start) / 2 for (_, end), (start, _) in pairwise(spans)
            if start - end >= max(4, font * 0.46)]
    if not 1 <= len(cuts) <= 20:
        return ()
    main = [char for char in glyphs if char['top'] >= header_bottom and char['size'] >= font * 0.85]
    baselines = [median(char['bottom'] for char in row)
                 for row in cluster_objects(main, 'bottom', font * 0.42)]
    if not 2 <= len(baselines) <= 60:
        return ()
    cells = [[[] for _ in range(len(cuts) + 1)] for _ in range(len(baselines) + 1)]
    for char in glyphs:
        row = 0 if char['top'] < header_bottom else 1 + min(
            range(len(baselines)), key=lambda index: abs(baselines[index] - char['bottom']),
        )
        cells[row][bisect_right(cuts, char['x0'])].append(char)
    rows = tuple(tuple(_ruled_cell(cell) for cell in row) for row in cells)
    return rows if all(all(row) for row in rows) else ()


def _captioned_ruled_tables(page, grid_tables):
    """Recognize captioned tables with top, header and bottom rules but no vertical grid."""
    rules = defaultdict(list)
    for edge in page.horizontal_edges:
        if edge['x1'] - edge['x0'] >= 65:
            rules[(round(edge['x0'], 1), round(edge['x1'], 1))].append(edge)
    if not any(len(edges) >= 3 for edges in rules.values()):
        return ()
    captions = page.search(_RULED_TABLE_CAPTION, return_chars=False)
    tables = []
    for edges in rules.values():
        edges.sort(key=lambda edge: edge['top'])
        last_bottom = page.bbox[1]
        for first, header, last in zip(edges, edges[1:], edges[2:], strict=False):
            left, top, right, _ = _bounds(first)
            header_bottom, bottom = header['top'], last['top']
            if (
                top < last_bottom
                or not 8 <= header_bottom - top <= 28
                or bottom - header_bottom < 12
            ):
                continue
            right = min(right, page.bbox[2])
            bounds = left, top, right, bottom
            if any(_contains(bounds, table.bounds) or _contains(table.bounds, bounds)
                   for table in grid_tables):
                continue
            nearby = [caption for caption in captions
                      if abs(caption['x0'] - left) <= 24 and 0 <= top - caption['bottom'] <= 60]
            if not nearby:
                continue
            caption = max(nearby, key=lambda item: item['bottom'])
            if rows := _ruled_table_rows(page, bounds, header_bottom):
                tables.append(SourceTable(bounds, rows, caption['groups'][0]))
                last_bottom = bottom
    return tuple(tables)


def _captioned_figure(page, frame):
    x0, top, x1, bottom = frame
    px0, ptop, px1, pbottom = page.bbox
    left, right = max(px0, x0 - 12), min(px1, x1 + 12)
    above = max(ptop, top - 85)
    if above < top:
        matches = page.crop((left, above, right, top)).search(_CAPTION, return_chars=False)
        if matches:
            caption = matches[-1]
            return SourceFigure(
                (left, caption['top'], right, min(pbottom, bottom + 3)),
                _CAPTION.match(caption['text'])[1],
                caption['text'].strip(),
            )
    below = min(pbottom, bottom + 36)
    if bottom < below:
        matches = page.crop((left, bottom, right, below)).search(_CAPTION, return_chars=False)
        if matches:
            caption = matches[0]
            return SourceFigure(
                (left, max(ptop, top - 3), right, caption['bottom']),
                _CAPTION.match(caption['text'])[1],
                caption['text'].strip(),
            )
    return None


def _framed_figures(page):
    """Find captioned figures, including charts composed of raster layers."""
    figures = {}
    for rect in page.rects:
        if rect['width'] < 160 or rect['height'] < 60:
            continue
        frame = _bounds(rect)
        has_vectors = sum(_contains(frame, _bounds(curve)) for curve in page.curves) >= 8
        has_raster = any(
            image['width'] * image['height'] >= rect['width'] * rect['height'] / 4
            and _contains(frame, _bounds(image))
            for image in page.images
        )
        if not (has_vectors or has_raster):
            continue
        figure = _captioned_figure(page, frame)
        if figure:
            figures[tuple(round(value, 1) for value in figure.bounds)] = figure
    return tuple(figures.values())


def _indexed_raster_figure(page, bounds):
    left, top, right, bottom = bounds
    if right - left < 96 or bottom - top < 70:
        return None
    page_left, page_top, page_right, _ = page.bbox
    search_top = max(page_top, top - 40)
    if search_top >= top:
        return None
    nearby = page.crop((max(page_left, left - 6), search_top, min(page_right, right + 6), top))
    matches = [line for line in nearby.search(_INDEX_CAPTION, return_chars=False)
               if abs(left - line['x0']) <= 12]
    if len(matches) != 1:
        return None
    caption = matches[0]
    title = caption['text'].split('[', 1)[0].strip()
    return SourceFigure((min(left, caption['x0']), caption['top'], right, bottom),
                        title, caption['text'].strip())


def _page_illustrations(page, seen_images):
    figures = list(_framed_figures(page))
    images = []
    for image in page.images:
        bounds = _bounds(image)
        if min(image['width'], image['height']) < 32:
            continue
        if not _contains(page.bbox, bounds) or any(
            _contains(figure.bounds, bounds) for figure in figures
        ):
            continue
        figure = _captioned_figure(page, bounds) or _indexed_raster_figure(page, bounds)
        if figure:
            figures.append(figure)
            continue
        object_id = image['stream'].objid
        if object_id is None or object_id not in seen_images:
            images.append(bounds)
            if object_id is not None:
                seen_images.add(object_id)
    return tuple(figures), tuple(images)


@lru_cache(maxsize=1)
def _russian_dictionary():
    from pymorphy3 import MorphAnalyzer

    return MorphAnalyzer()


def _wrapped_text(group):
    parts = []
    for line in group:
        text = line['text']
        if parts:
            left = re.search(r'\b([А-Яа-яЁё]+)([-\u00ad])$', parts[-1])
            right = re.match(r'[а-яё]+\b', text)
            if left and right:
                # Only collapse a printed hyphen for a known unhyphenated word.
                word = left[1] + right[0]
                if left[2] == '\u00ad' or (
                    len(word) <= 64 and _russian_dictionary().word_is_known(word.lower())
                ):
                    parts[-1] = parts[-1][:-1]
            else:
                parts.append(' ')
        parts.append(text)
    return ''.join(parts)


def _prose_paragraphs(lines) -> tuple[SourceParagraph, ...]:
    """Join visual line wraps while retaining spacing and type-size breaks."""
    paragraphs = []
    group = []
    for line in lines:
        if group:
            previous = group[-1]
            heights = [line['bottom'] - line['top'], previous['bottom'] - previous['top']]
            height = max(heights)
            likely_wrap = (not previous['text'].endswith(('.', '!', '?'))
                           and line['x0'] <= previous['x0'] + 0.3 * height
                           and previous['x1'] - previous['x0'] >= 11 * height)
            if (line['top'] - previous['top'] > (1.95 if likely_wrap else 1.65) * height
                    or abs(heights[0] - heights[1]) > 0.22 * height
                    or _LIST_ITEM.match(line['text'])):
                paragraphs.append(group)
                group = []
        group.append(line)
    if group:
        paragraphs.append(group)
    return tuple(SourceParagraph(
        group[0]['top'], min(line['x0'] for line in group),
        _wrapped_text(group), max(line['x1'] for line in group),
        group[0].get('starts_band', False),
    ) for group in paragraphs)


def _line_gaps(line, *, min_glyphs=4, narrow=False):
    chars = line['chars']
    if any(not char['upright'] for char in chars):
        return []
    glyphs = [(index, char) for index, char in enumerate(chars) if char['text'].strip()]
    if len(glyphs) < 2 * min_glyphs:
        return []
    height = median(char['height'] for _, char in glyphs)
    min_gap = max(8, 0.85 * height) if narrow else max(_MIN_COLUMN_GAP, 2.5 * height)
    return [
        (index, left['x1'], right['x0'])
        for position, ((_, left), (index, right)) in enumerate(pairwise(glyphs), 1)
        if min_glyphs <= position <= len(glyphs) - min_glyphs
        and right['x0'] - left['x1'] >= min_gap
    ]


def _column_breaks(gaps_by_line) -> tuple[float, ...]:
    """Find gutters supported by repeated visual gaps, favouring their common centre."""
    events = defaultdict(int)
    for gaps in gaps_by_line:
        for _, left, right in gaps:
            events[left] += 1
            events[right] -= 1
    columns = []
    overlap = 0
    best = (0, 0.0, 0.0)
    points = sorted(events.items())
    for (x, change), (end, _) in pairwise(points):
        overlap += change
        width = end - x
        if overlap >= 2:
            peak, best_width, _ = best
            if (overlap >= 3 or width >= 48) and (overlap, width) > (peak, best_width):
                best = overlap, width, (x + end) / 2
        else:
            if best[0]:
                columns.append(best[2])
            best = (0, 0.0, 0.0)
    if best[0]:
        columns.append(best[2])
    return tuple(columns)


def reading_regions[T](
    items: list[tuple[float, float, float, bool, T]], breaks: tuple[float, ...],
) -> Iterator[list[T]]:
    """Read columns left to right within each band between full-width items."""
    columns = defaultdict(list)
    for _, left, right, starts_band, item in sorted(items, key=lambda value: value[:2]):
        column = bisect_right(breaks, left)
        # A caption ending inside the gutter still belongs to its starting column.
        if starts_band or column < bisect_left(breaks, right - _MIN_COLUMN_GAP / 2):
            yield from (columns[key] for key in sorted(columns))
            columns.clear()
            yield [item]
        else:
            columns[column].append(item)
    yield from (columns[key] for key in sorted(columns))


def _staggered_gaps(lines):
    """Vote once per pair of nearby, disjoint lines of prose, never per word."""
    pairs = []
    previous = None
    for line in lines:
        if (len(line['text'].split()) < 2 or not any(c.isalpha() for c in line['text'])
                or not all(char['upright'] for char in line['chars'])):
            previous = None
            continue
        if previous is not None:
            left, right = sorted((previous, line), key=lambda item: item['x0'])
            height = min(item['bottom'] - item['top'] for item in (left, right))
            if (abs(left['top'] - right['top']) <= height
                    and right['x0'] - left['x1'] >= max(_MIN_COLUMN_GAP, 2.5 * height)):
                pairs.append([(0, left['x1'], right['x0'])])
                previous = None
                continue
        previous = line
    return pairs


def _narrow_gutter(lines):
    """Require repeated, aligned edges of two substantial text runs."""
    votes = defaultdict(list)
    for line in lines:
        for _, left, right in _line_gaps(line, min_glyphs=8, narrow=True):
            if (right - left < _MIN_COLUMN_GAP and left - line['x0'] >= 90
                    and line['x1'] - right >= 90):
                votes[round(right / 2)].append((left + right) / 2)
    candidates = [median(group) for group in votes.values() if len(group) >= 5]
    return candidates[0] if len(candidates) == 1 else None


def _positioned_lines(prose):
    lines = prose.extract_text_lines()
    # Text maps can attribute several letters of a ligature to one glyph.
    # Re-extraction must see that original glyph only once.
    for line in lines:
        line['chars'] = list({id(char): char for char in line['chars']}.values())
    gaps_by_line = [_line_gaps(line) for line in lines]
    breaks = _column_breaks(gaps_by_line)
    gutter = _narrow_gutter(lines) if len(breaks) <= 1 else None
    if gutter is not None:
        breaks = (gutter,)
    if not breaks:
        pairs = _staggered_gaps(lines)
        if len(pairs) >= 3:
            breaks = _column_breaks(pairs)
    if not breaks:
        return (lines,), breaks

    positioned = []
    for line in lines:
        gaps = _line_gaps(line, min_glyphs=1, narrow=gutter is not None)
        splits = [index for index, left, right in gaps if any(left < x < right for x in breaks)]
        if not splits:
            if gutter is not None and line['chars']:
                line['text'] = extract_text(line['chars'], x_tolerance_ratio=0.13).strip()
            positioned.append((line['top'], line['x0'], line['x1'], line))
            continue
        chars = line['chars']
        stops = [0, *splits, len(chars)]
        for start, end in pairwise(stops):
            segment = chars[start:end]
            visible = [char for char in segment if char['text'].strip()]
            if not visible:
                continue
            bounds = {
                'x0': min(char['x0'] for char in visible),
                'x1': max(char['x1'] for char in visible),
                'top': min(char['top'] for char in visible),
                'bottom': max(char['bottom'] for char in visible),
            }
            text = (extract_text(segment, x_tolerance_ratio=0.13) if gutter is not None
                    else extract_text(segment)).strip()
            positioned.append((bounds['top'], bounds['x0'], bounds['x1'], dict(bounds, text=text)))
    positioned.sort(key=lambda item: item[:2])
    for previous, current, following in zip(
        positioned, positioned[1:], positioned[2:], strict=False,
    ):
        _, left, right, line = current
        _, next_left, next_right, next_line = following
        height = line['bottom'] - line['top']
        next_height = next_line['bottom'] - next_line['top']
        if (
            right < breaks[0] < next_right and abs(next_left - left) <= 10
            and len(line['text']) <= 90 and not line['text'].endswith(('.', '!', '?', ';'))
            and height >= 1.15 * next_height
            and line['top'] - previous[3]['bottom'] >= 0.65 * height
            and 0 < next_line['top'] - line['bottom'] <= 2 * height
        ):
            line['starts_band'] = True
    items = [(top, left, right, line.get('starts_band', False), line)
             for top, left, right, line in positioned]
    return tuple(reading_regions(items, breaks)), breaks


def _scan_body_top(page) -> float | None:
    """A running header/footer over a page-sized raster is not a body text layer."""
    if not any(image['width'] >= 0.6 * page.width and image['height'] >= 0.6 * page.height
               for image in page.images):
        return None
    margin = 0.08 * page.height
    top = page.bbox[1] + margin
    if any(
        char['text'].strip() and top <= (char['top'] + char['bottom']) / 2 <= page.bbox[3] - margin
        for char in page.chars
    ):
        return None
    return top


def _native_bands(page):
    """Keep the text layer and let the existing prose path handle its typography."""
    if not 9 <= len(page.chars) <= 12000:
        return ()
    if sum(c["text"].isdecimal() for c in page.chars) < 3:
        return ()
    items = page.extract_words()
    if any(not item["upright"] for item in items):
        return ()
    words = [Word(item["text"], item["x0"], item["top"], item["width"], item["height"])
             for item in items]
    result = []
    for bounds, rows in table_bands(words, (page.width, page.height)):
        left, top, right, bottom = bounds
        # A ruled region is owned by the grid and caption checks above.
        if any(edge["x0"] < right and edge["x1"] > left and
               edge["top"] < bottom and edge["bottom"] > top for edge in page.edges):
            continue
        result.append(SourceTable(bounds, rows))
    return tuple(result)


def read_pdf(source: BinaryIO, *, max_pages: int = 250) -> tuple[SourcePage, ...]:
    """Extract positioned materials without flattening table cells into prose."""
    result = []
    seen_images = set()
    with pdfplumber.open(source) as pdf:
        if len(pdf.pages) > max_pages:
            raise ValueError('PDF exceeds the page limit')
        for page in pdf.pages:
            charts = tuple(SourceTable(bounds, rows, caption=caption)
                           for bounds, _, caption, rows in read_vector_bar_charts(page))
            candidates = (
                SourceTable(table.bbox, tuple(tuple(row) for row in table.extract()))
                for table in page.find_tables()
                if len(table.rows) >= 2 and len(table.columns) >= 2
                and not any(_contains(chart.bounds, table.bbox) for chart in charts)
            )
            tables = tuple(
                replace(table, number=_table_number(page, table.bounds))
                for table in candidates if table.has_tabular_content
            )
            tables = (*tables, *_captioned_ruled_tables(page, tables))
            tables = (*tables, *charts)
            figures, images = _page_illustrations(page, seen_images)
            if not tables and not figures and not page.images:
                tables = _native_bands(page)
            raster_regions = tuple(dict.fromkeys(
                bounds for image in page.images
                if min(image['width'], image['height']) >= 96
                and (bounds := _bounds(image))[2] - bounds[0] >= 72
                and bounds[3] - bounds[1] >= 36
                and _contains(page.bbox, bounds)
                and not any(
                    bounds[0] < (char['x0'] + char['x1']) / 2 < bounds[2]
                    and bounds[1] < (char['top'] + char['bottom']) / 2 < bounds[3]
                    for char in page.chars
                )
            ))
            excluded = (*[table.bounds for table in tables], *(figure.bounds for figure in figures))
            prose = page.filter(
                lambda obj, excluded=excluded: obj['object_type'] != 'char' or not any(
                    x0 <= (obj['x0'] + obj['x1']) / 2 <= x1
                    and top <= (obj['top'] + obj['bottom']) / 2 <= bottom
                    for x0, top, x1, bottom in excluded
                ),
            )
            regions, breaks = _positioned_lines(prose)
            result.append(SourcePage(
                page.page_number, '\n'.join(line['text'] for region in regions for line in region),
                tables, images, figures,
                tuple(paragraph for region in regions for paragraph in _prose_paragraphs(region)),
                breaks, tuple(numbered_equations(prose)), raster_regions,
                scan_body_top=_scan_body_top(page) if any(regions) and not tables else None,
            ))
            page.close()
    return tuple(result)


class PdfRegionRenderer(ExitStack):
    """Lazy, import-local PDF handle and at most one rasterized page."""

    def __init__(self, source: BinaryIO):
        super().__init__()
        self.source = source
        self.pdf = None
        self.cached = None

    def render(self, page_number, bounds):
        if self.pdf is None:
            self.source.seek(0)
            self.pdf = self.enter_context(pdfplumber.open(self.source))
        pdf = self.pdf
        if not 1 <= page_number <= len(pdf.pages):
            raise ValueError('PDF page does not exist')
        page = pdf.pages[page_number - 1]
        x0, top, x1, bottom = bounds
        px0, ptop, px1, pbottom = page.bbox
        if not (px0 <= x0 < x1 <= px1 and ptop <= top < bottom <= pbottom):
            raise ValueError('PDF region is outside the page')
        resolution = min(144, 72 * 1800 / max(page.width, page.height))
        crop = page.crop(bounds)
        if page.bbox != page.cropbox:
            # A shifted crop box needs pdfplumber's original coordinate transform.
            with PDF_RENDER_LOCK:
                image = crop.to_image(resolution=resolution)
        else:
            if self.cached is None or self.cached.page is not page:
                self.cached = None
                with PDF_RENDER_LOCK:
                    self.cached = page.to_image(resolution=resolution)
            image = PageImage(crop, original=self.cached.original, resolution=resolution)
        output = BytesIO()
        image.save(output, format='PNG', quantize=False)
        return output.getvalue()


def render_pdf_region(
    source: BinaryIO | PdfRegionRenderer,
    page_number: int,
    bounds: tuple[float, float, float, float],
) -> bytes:
    """Render a source area as PNG, preserving its appearance for slide placement."""
    if isinstance(source, PdfRegionRenderer):
        return source.render(page_number, bounds)
    with PdfRegionRenderer(source) as renderer:
        return renderer.render(page_number, bounds)


def source_material_slide(
    source: BinaryIO, page: SourcePage, *, table_index: int | None = None,
    image_index: int | None = None, figure_index: int | None = None,
) -> dict:
    """Build a source slide, retaining native cells where the grid fits."""
    if sum(index is not None for index in (table_index, image_index, figure_index)) != 1:
        raise ValueError('Select one source material')
    body = ''
    if table_index is not None:
        table = page.tables[table_index]
        rows = table.rows
        if table.fits_slide:
            material = {'kind': 'table', 'rows': [list(row) for row in rows]}
        else:
            material = _image_material(source, page.number, table.bounds)
        title = f'Таблица · стр. {page.number}'
    elif figure_index is not None:
        figure = page.figures[figure_index]
        material = _image_material(source, page.number, figure.bounds)
        title = f'{figure.reference} · стр. {page.number}'
        prose = re.sub(rf'^\s*{page.number}[ \t]*\r?\n', '', page.text)
        body = _figure_context(prose, figure.reference)
    else:
        material = _image_material(source, page.number, page.images[image_index])
        title = f'Иллюстрация · стр. {page.number}'
    return {
        'id': str(uuid4()), 'layout': 'text', 'title': title, 'body': body,
        'sourceMaterial': {**material, 'page': page.number},
    }


def _figure_context(text: str, reference: str) -> str:
    match = re.fullmatch(r'(.+?)[ \t]*(?:№[ \t]*)?(\d+)', reference)
    if not match:
        return ''
    kind, number = match.groups()
    variants = {
        'диаграмма': r'диаграмм[а-яё]*', 'рисунок': r'рисун(?:ок|к[а-яё]*)|рис\.',
        'рис.': r'рисун(?:ок|к[а-яё]*)|рис\.', 'схема': r'схем[а-яё]*', 'график': r'график[а-яё]*',
    }
    if (variant := variants.get(kind.casefold())) is None:
        return ''
    mention = re.compile(rf'\b(?:{variant})\s*(?:№\s*)?{number}\b', re.I)
    sentences = re.split(r'(?<!\bрис)(?<=[.!?]) (?=[А-ЯЁA-Z])', ' '.join(text.split()))
    return next((sentence for sentence in sentences if 25 <= len(sentence) <= 160
                 and mention.search(sentence)), '')


def source_table_slides(
    source: BinaryIO, page: SourcePage, table_index: int, limit: int,
) -> list[dict]:
    parts = page.tables[table_index].split_for_slides(limit)
    if len(parts) < 2:
        return [source_material_slide(source, page, table_index=table_index)]
    split_page = replace(page, tables=parts)
    slides = []
    for index in range(len(parts)):
        slide = source_material_slide(source, split_page, table_index=index)
        slide['title'] += f' · {index + 1}/{len(parts)}'
        slides.append(slide)
    return slides


def _image_material(source, page_number, bounds):
    source.seek(0)
    png = render_pdf_region(source, page_number, bounds)
    if len(png) > 1_124_985:
        raise ValueError('Source image exceeds the slide size limit')
    return {'kind': 'image', 'png': 'data:image/png;base64,' + b64encode(png).decode('ascii')}
