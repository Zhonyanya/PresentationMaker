from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image

from app.presentations import pdf_ocr
from app.presentations.pdf_raster_tables import borderless_table

HEADER = ("level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\t"
          "left\ttop\twidth\theight\tconf\ttext\n")
ROWS = (("Город", "План", "Факт"), ("Нижний Новгород", "12", "21"),
        ("Омск", "0", "24"), ("Сочи", "18", "24"))


def capture(rows, xs=(10, 300, 600), top=20, step=60):
    # Column-major blocks, with no useful line numbers.
    entries = []
    for j, x in enumerate(xs):
        for i, row in enumerate(rows):
            left = x
            for token in row[j].split():
                width = len(token)*10
                y = top + step*i + j
                entries.append(f"5\t1\t1\t1\t1\t1\t{left}\t{y}\t{width}\t20\t96\t{token}\n")
                left += width+8
    return HEADER + "".join(entries)


def test_visual_rows_keep_repeats_and_multiword_names():
    assert borderless_table(capture(ROWS)) == ROWS
    budget = (("Статья", "План", "Факт", "Откл."), ("Аренда", "12%", "11%", "-1%"),
              ("Связь", "3%", "4%", "+1%"), ("Прочее", "5%", "5%", "0%"))
    assert borderless_table(capture(budget, (10, 200, 400, 600))) == budget
    stock = (("Код", "Наименование", "Ост."), ("A-01", "Болт М6", "120"),
             ("A-02", "Гайка М6", "120"), ("B-07", "Шайба", "48"))
    assert borderless_table(capture(stock)) == stock


def test_right_aligned_values_and_ambiguous_gutters():
    rows = (("Место", "Цена"), ("Омск", "123456"), ("Сочи", "0"), ("Тула", "−1,3"))
    data = capture(rows, (10, 300))
    right = data.replace("\t300\t81", "\t280\t81").replace("\t300\t141", "\t330\t141")
    assert borderless_table(right) == rows
    assert not borderless_table(capture(rows, (10, 90)))
    assert not borderless_table(data.replace("\t140\t", "\t95\t"))


@pytest.mark.parametrize("rows", [
    (("Раздел", "Страница"), ("1. Введение", "3"), ("2. Обзор", "7"), ("2.1 Метод", "9")),
    (("Первый абзац текста", "с 12"), ("Второй блок", "до 18"),
     ("Третий фрагмент", "и 24"), ("Последний абзац", "около 30")),
    (("Стол", "2"), ("Стул", "4"), ("Полка", "1"), ("Итого", "7")),
    (("Товар", "Цена", "Сумма"), ("Стол", "2", "4"), ("Стул", "1", "3"), ("Итого", "", "7")),
    (("Город", "Объем", "Зона"), ("Омск", "3", "Север"), ("Тула", "Юг", "3"), ("Сочи", "2", "Юг")),
])
def test_ambiguous_layouts_are_text(rows):
    assert not borderless_table(capture(rows, (10, 300, 600)[:len(rows[0])]))


def recognize(monkeypatch, tsv, retry=None, extra=""):
    buffer = BytesIO()
    Image.new("L", (800, 300), 255).save(buffer, "PNG")
    monkeypatch.setattr(pdf_ocr, "_render_page", lambda *_: (buffer.getvalue(), 2))
    monkeypatch.setattr(pdf_ocr, "_check_languages", lambda *_: None)
    calls = []

    def run(args, *, input, **kwargs):
        with Image.open(BytesIO(input)) as image:
            calls.append((args[args.index("--psm")+1], image.size))
        if len(calls) == 1:
            raw = tsv + " ".join(line.split("\t")[-1] for line in tsv.splitlines()[1:]) + extra
        else:
            assert retry is not None
            raw = retry
        return SimpleNamespace(stdout=raw.encode(), stderr=b"")

    monkeypatch.setattr(pdf_ocr.subprocess, "run", run)
    page = pdf_ocr.recognize_pdf_pages(BytesIO(), [1])
    tables, cleaned = pdf_ocr.recognize_pdf_tables(BytesIO(), [1], page)
    assert page[1]
    return tables, cleaned, calls


def test_reuse_one_pass_only_with_complete_alignment(monkeypatch):
    tables, cleaned, calls = recognize(monkeypatch, capture(ROWS))
    assert tables[1][0].rows == ROWS
    assert cleaned == {1: ()}
    assert len(calls) == 1
    tables, cleaned, _ = recognize(monkeypatch, capture(ROWS), extra=" пропуск")
    assert not tables and not cleaned


def line(text, y, x=10):
    result = ""
    for token in text.split():
        width = 8*len(token)
        result += f"5\t1\t1\t1\t1\t1\t{x}\t{y}\t{width}\t20\t96\t{token}\n"
        x += width+6
    return result


def middle():
    return capture(ROWS, top=50, step=55)


@pytest.mark.parametrize(("above", "below"), [(True, True), (True, False), (False, True)])
def test_embedded_keeps_prose_once_and_preserves_page_positions(monkeypatch, above, below):
    before = "План и факт за 2024 год."
    after = "В отчёте повторяется число 24."
    raw = middle() + (line(before, 0) if above else "") + (line(after, 270) if below else "")
    tables, cleaned, calls = recognize(monkeypatch, raw)
    table, = tables[1]
    assert table.rows == ROWS
    assert table.bounds == (5, 25, 320, 118.5)
    assert [p.text for p in cleaned[1]] == ([before] if above else []) + ([after] if below else [])
    assert [p.top for p in cleaned[1]] == ([0] if above else []) + ([135] if below else [])
    assert len(calls) == 1


@pytest.mark.parametrize("extra", [
    line("Итого", 250) + line("18", 250, 600),
    line("34", 250, 300),
    line("Казань", 250),
    line("Текст сбоку", 105, 680),
])
def test_do_not_silently_truncate_or_consume_side_text(monkeypatch, extra):
    tables, cleaned, _ = recognize(monkeypatch, middle() + extra + line("Обзор.", 0))
    assert not tables and not cleaned


def test_no_salvage_of_table_prefix_after_damaged_last_row(monkeypatch):
    raw = middle() + line("Обзор.", 0) + line("Тула", 260) + line("4", 260, 302)
    tables, cleaned, _ = recognize(monkeypatch, raw)
    assert not tables and not cleaned


def test_two_tables_separated_by_prose():
    from app.presentations.pdf_raster_tables import embedded_tables

    boxes = []
    raw = capture(ROWS) + line("Подробности ниже.", 260)
    raw += capture(ROWS, top=330).removeprefix(HEADER)
    text = " ".join(entry.split("\t")[-1] for entry in raw.splitlines()[1:])
    pdf_ocr.recognized_output(b"", raw+text, tsv_only=False, columns=True, page_words=boxes)
    tables, prose = embedded_tables(boxes, 1, (800, 600))
    assert [t.rows for t in tables] == [ROWS, ROWS]
    assert [p.text for p in prose] == ["Подробности ниже."]


@pytest.mark.parametrize("change", [
    "", "header", "header_x", "shift", "missing", "low_confidence", "extra", "text",
])
def test_verify_missing_inner_column_against_header_and_every_row(monkeypatch, change):
    partial = (ROWS[0], *((a, "", c) for a, _, c in ROWS[1:]))
    # Crop starts halfway between the rightmost left-column word and the header.
    retry = capture([(r[1],) for r in ROWS], (71,))
    if change == "header":
        retry = retry.replace("План", "Факт")
    if change == "header_x":
        retry = retry.replace("\t71\t20", "\t114\t20")
    if change == "extra":
        retry += retry.splitlines(keepends=True)[-1]
    if change == "text":
        retry = retry.replace("\t12\n", "\tword\n")
    if change == "shift":
        retry = retry.replace("\t140\t", "\t170\t")
    if change == "missing":
        retry = retry.rsplit("\n", 2)[0] + "\n"
    if change == "low_confidence":
        retry = retry.replace("\t96\t0", "\t32\t0")
    tables, cleaned, calls = recognize(monkeypatch, capture(partial), retry)
    assert len(calls) == 2 and calls[1][0] == "6" and calls[1][1][0] < 800
    if change:
        assert not tables and not cleaned
    else:
        assert tables[1][0].rows == ROWS
        assert cleaned == {1: ()}
