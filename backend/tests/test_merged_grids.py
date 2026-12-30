from PIL import Image, ImageDraw

from app.presentations.pdf_ocr import _erase_segments
from app.presentations.pdf_raster_tables import raster_cells, raster_grids


def grouped():
    image = Image.new("L", (360, 240), 255)
    draw = ImageDraw.Draw(image)
    for x in (10, 110, 210, 310):
        draw.line((x, 65 if x == 210 else 15, x, 215), fill=0)
    for y in (15, 65, 115, 165, 215):
        draw.line((110 if y == 65 else 10, y, 310, y), fill=0)
    return image


def test_both_directions_in_one_header_and_values_remain_in_column():
    image = grouped()
    spans = {}
    grid, = raster_grids(image, spans=spans)
    owners = spans[grid]
    assert owners[1, 0] == (0, 0)
    assert owners[0, 2] == (0, 1)
    tsv = "level\tleft\ttop\twidth\theight\ttext\n" + "\n".join(
        f"5\t{x}\t{y}\t15\t10\t{s}" for x, y, s in [
            (20, 72, "Item"), (215, 25, "Sales"), (130, 72, "May"), (225, 72, "June"),
            (22, 125, "A"), (140, 125, "4"), (230, 125, "5"),
            (22, 182, "B"), (140, 182, "5"), (230, 182, "6"),
        ]
    )
    assert raster_cells(tsv, grid, image, owners=owners) == (
        ("Item", "Sales", None), (None, "May", "June"), ("A", "4", "5"), ("B", "5", "6")
    )
    image.putpixel((210, 30), 0)
    image.putpixel((50, 65), 0)
    crop = image.crop((10, 15, 311, 216))
    _erase_segments(crop, *grid, owners)
    assert crop.getpixel((200, 15)) == crop.getpixel((40, 50)) == 0
    assert crop.getpixel((200, 130)) == 255


def test_l_shaped_merge_rejects_even_the_rectangular_fragment():
    image = grouped()
    ImageDraw.Draw(image).line((112, 65, 208, 65), fill=255)
    assert not raster_grids(image)


def test_partial_line_is_not_a_merge():
    image = grouped()
    ImageDraw.Draw(image).line((110, 120, 110, 144), fill=255)
    assert not raster_grids(image)
