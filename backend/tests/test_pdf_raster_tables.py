from PIL import Image, ImageDraw

from app.presentations.pdf_raster_tables import raster_cells, raster_grids, text_outside_tables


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
    assert text_outside_tables(tsv, [(10, 20, 70, 50)]) == "Таблица 1\n82,2"
    assert text_outside_tables(tsv, []) is None
