"""Local preprocessing of one photographed document, without storing the original."""
from io import BytesIO

import cv2 as cv
import numpy as np
from PIL import Image, ImageOps

from .pdf_blocks import read_pdf_import

cv.setNumThreads(1)


def flatten_page(gray):
    h, w = gray.shape
    scale = min(1.0, 900 / max(h, w))
    small = cv.resize(gray, None, fx=scale, fy=scale, interpolation=cv.INTER_AREA)
    blurred = cv.GaussianBlur(small, (7, 7), 0)
    mask = cv.threshold(blurred, 0, 255, cv.THRESH_BINARY + cv.THRESH_OTSU)[1]
    contours, _ = cv.findContours(mask, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)
    for outline in sorted(contours, key=cv.contourArea, reverse=True)[:3]:
        area = cv.contourArea(outline) / small.size
        if not 0.4 < area < 0.97:
            continue
        quad = cv.approxPolyDP(outline, 0.02 * cv.arcLength(outline, True), True)
        if len(quad) != 4 or not cv.isContourConvex(quad):
            continue
        points = quad.reshape(4, 2).astype(np.float32) / scale
        left, right = np.split(points[points[:, 0].argsort()], 2)
        tl, bl = left[left[:, 1].argsort()]
        tr, br = right[right[:, 1].argsort()]
        width = round(max(np.linalg.norm(tl-tr), np.linalg.norm(bl-br)))
        height = round(max(np.linalg.norm(tl-bl), np.linalg.norm(tr-br)))
        if min(width, height) < 200 or width * height > 1.4 * w * h:
            continue
        transform = cv.getPerspectiveTransform(
            np.float32([tl, tr, br, bl]),
            np.float32([[0, 0], [width-1, 0], [width-1, height-1], [0, height-1]]),
        )
        return cv.warpPerspective(gray, transform, (width, height), borderValue=255)
    return gray


def deskew(gray):
    h, w = gray.shape
    ink = cv.threshold(gray, 0, 255, cv.THRESH_BINARY_INV + cv.THRESH_OTSU)[1]
    bands = cv.morphologyEx(ink, cv.MORPH_CLOSE, np.ones((3, max(12, w//30)), np.uint8))
    angles = []
    for contour in cv.findContours(bands, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)[0]:
        _, (a, b), angle = cv.minAreaRect(contour)
        if max(a, b) < w/6 or max(a, b) < 4*min(a, b):
            continue
        angle = angle if a > b else angle - 90
        if abs(angle) <= 15:
            angles.append(angle)
    if len(angles) < 3:
        return gray
    angle = float(np.median(angles))
    if abs(angle) < 0.35 or np.median(np.abs(np.array(angles)-angle)) > 2:
        return gray
    matrix = cv.getRotationMatrix2D((w/2, h/2), angle, 1)
    nw, nh = np.ceil(np.abs(matrix[:, :2]) @ [w, h]).astype(int)
    matrix[:, 2] += [(nw-w)/2, (nh-h)/2]
    return cv.warpAffine(gray, matrix, (int(nw), int(nh)), borderValue=255)


def prepare_photo(data: bytes):
    with Image.open(BytesIO(data), formats=["JPEG", "PNG", "WEBP"]) as image:
        if (
            image.width * image.height > 25_000_000
            or min(image.size) < 100
            or getattr(image, "is_animated", False)
        ):
            raise ValueError("Unsupported dimensions or animation")
        image.draft("RGB", (1800, 1800))
        image.thumbnail((2400, 2400))
        oriented = ImageOps.exif_transpose(image)
        if oriented.has_transparency_data:
            rgba = oriented.convert("RGBA")
            oriented = Image.new("RGB", rgba.size, "white")
            oriented.paste(rgba, mask=rgba.getchannel("A"))
        gray = flatten_page(np.asarray(oriented.convert("L")))
    gray = cv.medianBlur(gray, 3)
    # Estimate local paper brightness on a small copy to suppress uneven lighting.
    h, w = gray.shape
    small = cv.resize(gray, (max(1, w//6), max(1, h//6)), interpolation=cv.INTER_AREA)
    paper = cv.morphologyEx(small, cv.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    paper = cv.GaussianBlur(paper, (15, 15), 0)
    corrected = cv.divide(gray, np.maximum(cv.resize(paper, (w, h)), 20), scale=250)
    return Image.fromarray(deskew(corrected))


def read_photo(data, review=False):
    prepared = prepare_photo(data)
    with BytesIO() as stream:
        prepared.convert("RGB").save(stream, "PDF", resolution=216, quality=95)
        stream.seek(0)
        source, missing = read_pdf_import(stream)
        if review:
            from .photo_review import photo_review
            items = photo_review(source, stream)
    if missing or not any(b.kind in ("text", "table") for b in source.blocks):
        raise ValueError("No readable content")
    return (source, items) if review else source
