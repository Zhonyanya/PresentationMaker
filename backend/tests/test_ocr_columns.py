from types import SimpleNamespace

import pytest
from PIL import Image

from app.presentations import pdf_ocr
from app.presentations.ocr_numbers import recognized_output
from app.presentations.pdf_raster_tables import paragraphs_outside_tables
from app.presentations.photo_review import review_items
from app.presentations.source_blocks import SourceDocument, TextBlock

HEADER = ("level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\t"
          "left\ttop\twidth\theight\tconf\ttext\n")


def page(lines):
    tsv = HEADER
    text = []
    for i, row in enumerate(lines, 1):
        phrases = []
        for left, y, phrase in row:
            phrases.append(phrase)
            for j, word in enumerate(phrase.split(), 1):
                width = len(word) * 10
                tsv += f"5\t1\t1\t1\t{i}\t{j}\t{left}\t{y}\t{width}\t20\t95\t{word}\n"
                left += width + 10
        text.append(" ".join(phrases))
    return tsv, "\n".join(text)


def read(lines):
    tsv, text = page(lines)
    return recognized_output(b"", tsv + text, tsv_only=False, columns=True)


def columns(count=3, rows=2, offset=0):
    return [[(10+300*j, 100+i*50+j*offset, f"Текст {chr(65+j)} строка {i}.")
             for j in range(count)] for i in range(rows)]


@pytest.mark.parametrize(("count", "offset"), [(2, 0), (3, 0), (3, 12)])
def test_column_major_and_no_dropped_words(count, offset):
    lines = columns(count, offset=offset)
    expected = "\n\n".join("\n".join(p for _, _, p in col) for col in zip(*lines, strict=True))
    assert read(lines) == expected


def test_overall_title_and_footer_stay_outside_columns():
    lines = columns(2, 3)
    title = "Заголовок исследования занимает всю ширину"
    footer = "Результаты исследования приводятся в приложении"
    result = read([[(0, 20, title)], *lines, [(0, 290, footer)]])
    assert result.startswith(title)
    assert result.endswith(footer)
    assert result.index("A строка 2.") < result.index("B строка 0.")


def test_title_can_cover_only_one_of_two_gutters():
    title = "Заголовок исследования занимает всю ширину"
    text = read([[(0, 20, title)], *columns(3, 4)])
    assert text.startswith(title)
    assert text.index("A строка 3.") < text.index("B строка 0.")
    assert text.index("B строка 3.") < text.index("C строка 0.")


def test_numbered_lists_must_keep_pairing():
    lines = [[(10, i*50, f"{i}. Новый срок поставки."),
              (400, i*50, f"{i}. Прежний срок поставки.")] for i in range(3)]
    assert read(lines) == page(lines)[1]


@pytest.mark.parametrize("scale", [1, 2, 4])
def test_ragged_columns_preserve_tokens_at_different_scales(scale):
    lines = columns(2, 4)
    lines[-1].pop()
    tsv, text = page(lines)
    scaled = [HEADER.rstrip()]
    for row in tsv.splitlines()[1:]:
        fields = row.split("\t")
        fields[6:10] = [str(int(v)*scale) for v in fields[6:10]]
        scaled.append("\t".join(fields))
    raw = "\n".join(scaled) + "\n" + text
    result = recognized_output(b"", raw, tsv_only=False, columns=True)
    assert result.index("A строка 3.") < result.index("B строка 0.")
    assert sorted(text.split()) == sorted(result.split())


def test_narrow_shared_gutter_not_two_sentences_with_ordinary_spaces():
    left = ["Первое длинное предложение.", "Второе чуть короче.", "Третье тоже короче."]
    lines = [[(10, i*60, s), (288, i*60, "Ещё одна фраза.")] for i, s in enumerate(left)]
    assert read(lines).startswith("\n".join(left))
    ambiguous = [[(x, y, s), (x+len(s)*10+10, y, "Ещё одна фраза.")]
                 for (x, y, s), _ in lines]
    assert read(ambiguous) == page(ambiguous)[1]


def test_tables_and_lists_keep_row_order():
    for right in ("28 400 кг", "Склад", "План за год"):
        lines = [[(10, i*50, "Товар для склада."), (400, i*50, right)] for i in range(3)]
        assert read(lines) == page(lines)[1]


def test_dont_mix_different_vertical_sections_or_reformat_ordered_text():
    lines = columns(2)
    separate = [[lines[0][0]], [lines[1][0]], [(310, 700, "Иная часть текста.")],
                [(310, 750, "Другая часть текста.")]]
    assert read(separate) == page(separate)[1]
    ordered = [[v] for c in zip(*lines, strict=True) for v in c]
    assert read(ordered) == page(ordered)[1]


def test_unaligned_or_invalid_boxes_preserve_text():
    tsv, text = page(columns())
    for bad in (tsv.replace("Текст", "Слово", 1), tsv.replace("\t10\t100", "\tbad\t100", 1)):
        assert recognized_output(b"", bad + text, tsv_only=False, columns=True) == text


def test_single_pass_and_unmodified_table_tsv(monkeypatch):
    tsv, text = page(columns())
    calls = []

    def fake(cmd, **kwargs):
        calls.append(cmd)
        return SimpleNamespace(stdout=(tsv + text).encode(), stderr=b"")

    monkeypatch.setattr(pdf_ocr, "_check_languages", lambda _: None)
    monkeypatch.setattr(pdf_ocr.subprocess, "run", fake)
    result = pdf_ocr._recognize([1], lambda _: b"", 5, 1, "1")[1]
    assert result.index("A строка 1.") < result.index("B строка 0.")
    assert len(calls) == 1
    assert recognized_output(b"", tsv, tsv_only=True) == tsv


def test_table_is_a_boundary_between_two_column_regions():
    lines = columns(2) + [[(10, 250, "Ячейка")]] + [
        [(x, y+250, s) for x, y, s in row] for row in columns(2)
    ]
    blocks = paragraphs_outside_tables(page(lines)[0], [(0, 220, 500, 300)], 1)
    assert len(blocks) == 2
    for block in blocks:
        assert "Ячейка" not in block.text
        assert block.text.index("A строка 1.") < block.text.index("B строка 0.")


def test_review_repeated_values_keep_their_own_crop():
    lines = columns(2)
    tsv, _ = page(lines)
    tsv = tsv.replace("\t95\t0.", "\t50\t0.", 1).replace("\t95\t1.", "\t60\t1.", 1)
    doc = SourceDocument((TextBlock("a", read(lines)),))
    items = review_items(doc, Image.new("L", (640, 250), 255), tsv)
    assert [(item["word"], item["confidence"]) for item in items] == [
        ("0.", 50), ("1.", 60), ("0.", 95), ("1.", 95),
    ]
