from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from app.presentations import pdf_ocr
from app.presentations.ocr_numbers import recognized_output
from tools.ocr_numbers import score

HEADER = ("level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\t"
          "left\ttop\twidth\theight\tconf\ttext\n")
TWO = ["  ######  ", " #########", "####   ###", "###    ###", "       ###",
       "       ###", "      ### ", "    ####  ", "   ####   ", "  ###     ",
       " ###      ", "##########", "##########"]
THREE = ["  ######  ", " ######## ", "###   ####", "###    ###", "      ### ",
         "    ####  ", "    ##### ", "       ###", "        ##", "##     ###",
         "###   ####", " ######## ", "  ######  "]


def sample(shape, negative=False, unit=False, baseline=False):
    image = Image.new("L", (100, 50), 255)
    draw = ImageDraw.Draw(image)
    if unit:
        draw.rectangle((24, 17, 40, 35), fill=0)
    else:
        draw.rectangle((10, 10, 14, 35), fill=0)
        draw.ellipse((24, 10, 40, 35), outline=0, width=3)
    x = 56 if negative else 44
    if negative:
        draw.rectangle((44, 16, 52, 17), fill=0)
    if shape:
        for i, row in enumerate(shape):
            for j, char in enumerate(row):
                if char == "#":
                    draw.point((x+j, (23 if baseline else 10)+i), 0)
    else:
        draw.ellipse((44, 10, 53, 19), outline=0, width=2)
    stream = BytesIO()
    image.save(stream, format="PNG")
    return stream.getvalue()


def read(monkeypatch, png, word, *, plain=None, tsv_only=False):
    tsv = HEADER + f"5\t1\t1\t1\t1\t1\t10\t10\t56\t26\t90\t{word}\n"
    if not tsv_only:
        tsv += (plain if plain is not None else word) + "\n"
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        return SimpleNamespace(stdout=tsv.replace("\n", "\r\n").encode(), stderr=b"")

    monkeypatch.setattr(pdf_ocr, "_check_languages", lambda _: None)
    monkeypatch.setattr(pdf_ocr.subprocess, "run", run)
    options = ("tsv",) if tsv_only else ()
    text = pdf_ocr._run_tesseract(png, "1", 10, *options)
    assert len(calls) == 1
    return text.strip()


@pytest.mark.parametrize(("word", "shape", "result"), [
    ("103", THREE, "10³"), ("10°", THREE, "10³"), ("10?", TWO, "10²"),
    ("102", TWO, "10²"), ("м?", TWO, "м²"), ("м3", THREE, "м³"),
])
def test_power_depends_on_pixels(monkeypatch, word, shape, result):
    png = sample(shape, unit=word.startswith("м"))
    assert read(monkeypatch, png, word) == result
    assert read(monkeypatch, png, word, tsv_only=True).endswith("\t90\t" + result)


def test_minus_must_be_visible(monkeypatch):
    assert read(monkeypatch, sample(THREE, negative=True), "103") == "10⁻³"
    assert read(monkeypatch, sample(THREE), "10-3") == "10-3"


@pytest.mark.parametrize(("word", "shape", "negative", "expected"), [
    ("1093", THREE, False, "10³"), ("1082", TWO, False, "10²"),
    ("107-2", TWO, True, "10⁻²"), ("101-3", THREE, True, "10⁻³"),
    ("10°?", TWO, True, "10⁻²"), ("107-2", TWO, False, "107-2"),
    ("1093", TWO, False, "1093"), ("1093", None, False, "1093"),
    ("10°?", THREE, False, "10°?"), ("1093", THREE, True, "10⁻³"),
])
def test_extra_character_needs_visible_evidence(monkeypatch, word, shape, negative, expected):
    assert read(monkeypatch, sample(shape, negative), word) == expected


def test_uncertain_base_requires_same_complete_image_in_same_pass():
    raw = (HEADER + "5\t1\t1\t1\t1\t1\t10\t10\t56\t26\t90\t192\n"
           "5\t1\t1\t1\t1\t2\t110\t10\t56\t26\t90\t102\n192 102\n")

    def pair(shape, damage=False, tsv_only=False):
        image = Image.new("L", (200, 50), 255)
        image.paste(Image.open(BytesIO(sample(shape))))
        image.paste(Image.open(BytesIO(sample(TWO))), (100, 0))
        if damage:
            ImageDraw.Draw(image).rectangle((27, 16, 29, 22), fill=0)
        out = BytesIO()
        image.save(out, format="PNG")
        data = raw.split("192 102")[0] if tsv_only else raw
        return recognized_output(out.getvalue(), data, tsv_only=tsv_only)

    assert pair(TWO) == "10² 10²\n"
    assert pair(THREE) == "192 10²\n"
    assert pair(None) == "192 10²\n"
    assert pair(TWO, damage=True) == "192 10²\n"
    assert pair(TWO, tsv_only=True).count("\t10²\n") == 2


def test_repeated_words_use_own_boxes_and_preserve_column_gap():
    raw = (HEADER + "5\t1\t1\t1\t1\t1\t10\t10\t56\t26\t90\t103\n"
           "5\t1\t1\t1\t1\t2\t70\t10\t25\t26\t90\t103\n103       103\n")
    assert recognized_output(sample(THREE), raw, tsv_only=False) == "10³       103\n"


def test_unexpected_renderer_order_does_not_expose_coordinates():
    with pytest.raises(ValueError):
        recognized_output(b"", "word\n" + HEADER, tsv_only=False)


def test_empty_page_is_not_tsv_header():
    raw = HEADER + "1\t1\t0\t0\t0\t0\t0\t0\t100\t100\t-1\t\n"
    assert not recognized_output(b"", raw, tsv_only=False)


@pytest.mark.parametrize(("word", "png"), [
    ("10°", sample(None)), ("103", sample(THREE, baseline=True)),
    ("102", sample(TWO, baseline=True)), ("м2", sample(TWO, unit=True, baseline=True)),
    ("A103", sample(THREE)), ("103%", sample(THREE)), ("102", sample(THREE)),
    ("103", sample(THREE[:6] + ["          "] + THREE[7:])),
    ("10?", sample(THREE[:2] + ["  ####### ", "  ####### "] + THREE[4:])),
    ("103", sample(["##########"] * 13)),
    ("10?", b"invalid"),
    ("192", sample(TWO)), ("1903", sample(THREE)), ("1093", sample(THREE, baseline=True)),
])
def test_do_not_guess(monkeypatch, word, png):
    assert read(monkeypatch, png, word) == word


def test_unaligned_text_retains_spacing_and_never_leaks_tsv(monkeypatch):
    plain = "103       103\n\n103"
    text = read(monkeypatch, sample(THREE), "103", plain=plain)
    assert text.splitlines() == plain.splitlines()


def test_benchmark_rejects_swaps_duplicates_and_missing_pages():
    rows = ("Длина 103 м", "Угол 10°")
    for text in ("Длина 10°\nУгол 103 м", "", "Длина 103 м\nДлина 103 м"):
        assert score(rows, text)["matched"] == 0
    assert score(rows, "Длина 10³ м\nУгол 10°")["matched"] == 1
    assert score(rows, "Угол 10°\nДлина 103 м")["adjacent"] == 0
