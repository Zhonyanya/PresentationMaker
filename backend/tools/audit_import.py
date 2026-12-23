"""Offline OCR and reading-order checks on in-memory PDF and PNG fixtures."""

import json
import os
import re
import zlib
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont

from app.presentations.pdf_blocks import read_pdf_import
from app.presentations.photo_source import read_photo
from app.presentations.source_blocks import SourceDocument, source_text


def pdf(commands, image=None):
    def stream(content, spec=b""):
        return b"<< " + spec + b" /Length %d >>\nstream\n" % len(content) + content + b"\nendstream"

    xobject = b"/XObject << /Im 6 0 R >>" if image is not None else b""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Resources << /Font << /F1 4 0 R >> "
        + xobject
        + b" >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        stream(commands.encode("ascii")),
    ]
    if image is not None:
        objects.append(
            stream(
                zlib.compress(image.tobytes()),
                b"/Type /XObject /Subtype /Image /Width 1800 /Height 2400 "
                b"/ColorSpace /DeviceGray /BitsPerComponent 8 /Filter /FlateDecode",
            )
        )
    buf = BytesIO()
    buf.write(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objects, 1):
        offsets.append(buf.tell())
        buf.write(b"%d 0 obj\n" % i + obj + b"\nendobj\n")
    pos = buf.tell()
    buf.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for offset in offsets:
        buf.write(b"%010d 00000 n \n" % offset)
    buf.write(
        b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objects) + 1, pos)
    )
    buf.seek(0)
    return buf


def scan(with_table=False):
    im = Image.new("L", (1800, 2400), 255)
    draw = ImageDraw.Draw(im)
    font = ImageFont.truetype(os.getenv("AUDIT_FONT", "arial.ttf"), 52)

    def line(x, y, text):
        draw.text((x, y), text, fill=0, font=font)

    line(180, 230, "За отчётный период проведено 4275 испытаний.")
    line(180, 330, "В таблице приведены данные по филиалам.")
    if with_table:
        for x in [180, 900, 1620]:
            draw.line((x, 600, x, 1200), fill=0, width=5)
        for y in [600, 800, 1000, 1200]:
            draw.line((180, y, 1620, y), fill=0, width=5)
        for i, row in enumerate([("Город", "Объём"), ("Казань", "1290"), ("Самара", "2985")]):
            for j, value in enumerate(row):
                line(260 + 720 * j, 660 + 200 * i, value)
    line(180, 1450, "После проверки исключено 1568 испытаний.")
    line(180, 1550, "Эти данные в таблице не учитываются.")
    return im


def table_summary(doc):
    blocks = [b for b in doc.blocks if b.kind in ("text", "table")]
    rows = [b.rows for b in blocks if b.kind == "table"]
    out = source_text(doc)
    return {
        "marker_blocks": [
            [i for i, block in enumerate(blocks) if key in source_text(SourceDocument((block,)))]
            for key in ("4275", "1290", "2985", "1568")
        ],
        "unique_markers": all(out.count(key) == 1 for key in ("4275", "1290", "2985", "1568")),
        "order": [b.kind for b in blocks],
        "before_after_same_block": any(
            b.kind == "text" and "4275" in b.text and "1568" in b.text for b in blocks
        ),
        "table_markers": sum(key in str(rows) for key in ("1290", "2985")),
    }


def measure():
    draw = "q 600 0 0 800 0 0 cm /Im Do Q\n"
    results = {}
    for overlay in (False, True):
        extra = "BT /F1 12 Tf 290 20 Td (1) Tj ET" if overlay else ""
        doc, missing = read_pdf_import(pdf(draw + extra, scan()))
        out = source_text(doc)
        results["with_number" if overlay else "without_number"] = {
            "length": len(out),
            "markers": sum(k in out for k in ("4275", "1568")),
            "correct_order": out.count("4275") == out.count("1568") == 1
            and out.index("4275") < out.index("1568"),
            "unreadable_pages": list(missing),
        }
    doc, missing = read_pdf_import(pdf(draw, scan(True)))
    results["scan_table"] = dict(table_summary(doc), unreadable_pages=list(missing))
    for delta in (0, 7):
        cmds = "".join(
            f"BT /F1 12 Tf {x} {720 - 20 * i - j * delta} Td "
            f"(Column {j + 1} marker {101 + i + 4 * j}.) Tj ET\n"
            for j, x in enumerate((30, 320))
            for i in range(4)
        )
        doc, missing = read_pdf_import(pdf(cmds))
        out = source_text(doc)
        order = [int(token) - 101 for token in re.findall(r"\b10[1-8]\b", out)]
        results[f"columns_{delta}pt"] = dict(order=order, unreadable_pages=list(missing))
    stream = BytesIO()
    scan(True).save(stream, "PNG")
    doc, review = read_photo(stream.getvalue(), True)
    results["photo"] = dict(table_summary(doc), review_count=len(review))
    return results


def passes(result):
    checks = {}
    for key, case in result.items():
        if key in ("without_number", "with_number"):
            ok = case["correct_order"]
        elif key.startswith("columns_"):
            ok = case["order"] == list(range(8))
        else:
            ok = (case["order"] == ["text", "table", "text"] and case["unique_markers"]
                  and case["marker_blocks"] == [[0], [1], [1], [2]])
        checks[key] = ok and not case.get("unreadable_pages")
    return checks


if __name__ == "__main__":
    result = measure()
    print(json.dumps({"cases": result, "passed": passes(result)}, indent=2))
