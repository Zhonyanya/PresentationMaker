from PIL import Image, ImageDraw

from app.presentations.pdf_raster_tables import (
    paragraphs_outside_tables,
    raster_cells,
    raster_grids,
)


def test_closed_rules_form_two_grids_with_the_same_column_boundaries():
    image = Image.new("L", (320, 260), 255)
    draw = ImageDraw.Draw(image)
    for ys in ((20, 45, 70), (120, 145, 170)):
        for y in ys:
            draw.line((20, y, 299, y), fill=0)
        for x in (20, 219, 299):
            draw.line((x, ys[0], x, ys[-1]), fill=0)
    grids = raster_grids(image)
    assert grids == [((20, 219, 299), (20, 45, 70)), ((20, 219, 299), (120, 145, 170))]
    assert raster_grids(Image.new("L", image.size, 255)) == []


def test_words_map_to_cells_only_when_all_cells_are_populated():
    header = "level\tleft\ttop\twidth\theight\ttext"
    words = ["5\t8\t5\t20\t8\tДоля", "5\t62\t5\t25\t8\t%",
             "5\t8\t30\t20\t8\tСПО", "5\t62\t30\t25\t8\t82,2"]
    grid = ((0, 60, 100), (0, 25, 50))
    assert raster_cells("\n".join([header, *words]), grid) == (("Доля", "%"), ("СПО", "82,2"))
    assert not raster_cells("\n".join([header, *words[:-1]]), grid)


def test_table_filter_keeps_repeated_number_and_caption_outside_grid():
    tsv = (
        "level\tleft\ttop\twidth\theight\tblock_num\tpar_num\tline_num\ttext\n"
        "5\t10\t2\t15\t7\t1\t1\t1\tТаблица\n"
        "5\t30\t2\t10\t7\t1\t1\t1\t1\n"
        "5\t30\t30\t10\t7\t2\t1\t1\t82,2\n"
        "5\t30\t65\t10\t7\t3\t1\t1\t82,2"
    )
    parts = paragraphs_outside_tables(tsv, [(10, 20, 70, 50)], 2)
    assert [(p.top, p.left, p.text) for p in parts] == [(1, 5, "Таблица 1"), (32.5, 15, "82,2")]
    assert paragraphs_outside_tables("", [], 1) is None
    assert paragraphs_outside_tables(tsv, [(0, 0, 80, 90)], 1) == ()


def test_order_around_multiple_tables_even_when_page_ocr_skipped_cells():
    tsv = (
        "level\tleft\ttop\twidth\theight\tblock_num\tpar_num\tline_num\ttext\n"
        "5\t10\t160\t15\t7\t1\t1\t1\tПосле\n"
        "5\t10\t2\t15\t7\t2\t1\t1\tДо\n"
        "5\t10\t75\t15\t7\t3\t1\t1\tМежду"
    )
    parts = paragraphs_outside_tables(tsv, [(0, 90, 50, 140), (0, 20, 50, 50)], 1)
    assert [p.text for p in parts] == ["До", "Между", "После"]

def test_ocr_quotes_are_literal_even_when_split_across_words():
    tsv = (
        "level\tleft\ttop\twidth\theight\ttext\n"
        '5\t5\t5\t12\t8\t"ООО\n'
        '5\t22\t5\t25\t8\tРека"\n'
        "5\t62\t5\t25\t8\t82,2\n"
        '5\t5\t30\t25\t8\t"Итог"\n'
        "5\t62\t30\t25\t8\t100"
    )
    grid = ((0, 60, 100), (0, 25, 50))
    assert raster_cells(tsv, grid) == (('"ООО Река"', "82,2"), ('"Итог"', "100"))


def test_thick_rules_are_single_boundaries():
    image = Image.new("L", (600, 450), 255)
    draw = ImageDraw.Draw(image)
    for x in (100, 300, 500):
        draw.line((x, 50, x, 350), fill=0, width=8)
    for y in (50, 150, 250, 350):
        draw.line((100, y, 500, y), fill=0, width=8)
    grid, = raster_grids(image)
    assert len(grid[0]) == 3
    # Intersections extend the outer rules by half the stroke width.
    assert len(grid[1]) == 4
    assert all(abs(y - center) <= 2 for y, center in zip(grid[1], (50, 150, 250, 350), strict=True))


def test_blank_cell_requires_blank_pixels():
    grid = ((0, 60, 120), (0, 25, 50, 75))
    image = Image.new("L", (120, 75), 255)
    tsv = "level\tleft\ttop\twidth\theight\ttext\n" + "\n".join(
        f"5\t{x}\t{y}\t12\t8\t{value}"
        for x, y, value in [(8, 5, "City"), (68, 5, "Count"), (8, 30, "A"),
                            (8, 55, "B"), (68, 55, "0")]
    )
    assert raster_cells(tsv, grid, image) == (("City", "Count"), ("A", None), ("B", "0"))
    image.putpixel((72, 35), 0)
    assert not raster_cells(tsv, grid, image)


def test_borderless_table_needs_alignment_and_numbers():
    from app.presentations.pdf_raster_tables import borderless_table

    rows = (("City", "Count"), ("A", "15"), ("B", "0"), ("C", "12"))
    tsv = "level\tleft\ttop\twidth\theight\ttext\n" + "\n".join(
        f"5\t{x}\t{y*25}\t30\t12\t{value}"
        for y, row in enumerate(rows) for x, value in zip((10, 160), row, strict=True)
    )
    assert borderless_table(tsv) == rows
    assert not borderless_table(tsv.replace("160\t25", "80\t25"))
    assert not borderless_table(tsv.replace("\t15\n", "\twords\n"))
