from io import BytesIO
import shutil
import subprocess

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont
import pytest

from app.auth.service import user_required
from app.core.errors import AppError
from app.presentations import routes
from app.presentations.photo_source import prepare_photo


def encoded(image, fmt, **kwargs):
    output = BytesIO()
    image.save(output, fmt, **kwargs)
    return output.getvalue()


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
def test_photo_orientation(fmt):
    exif = Image.Exif()
    exif[274] = 6
    image = Image.new("RGB", (450, 300), "white")
    prepared = prepare_photo(encoded(image, fmt, exif=exif))
    assert prepared.size == (300, 450)


@pytest.mark.parametrize("data", [b"not an image", b"%PDF-1.7", encoded(Image.new("L", (90, 90)), "PNG")])
def test_bad_photo(data):
    with pytest.raises((ValueError, OSError)):
        prepare_photo(data)


def test_photo_endpoint_with_real_ocr():
    if not shutil.which("tesseract"):
        pytest.skip("Tesseract not installed")
    langs = subprocess.check_output(["tesseract", "--list-langs"], text=True, errors="replace").split()
    if not {"rus", "eng", "osd"}.issubset(langs):
        pytest.skip("Missing OCR languages")
    try:
        font = ImageFont.truetype("arial.ttf", 46)
    except OSError:
        font = ImageFont.load_default(size=46)
    image = Image.new("RGB", (1200, 900), "white")
    draw = ImageDraw.Draw(image)
    for index in range(5):
        draw.text((100, 100+120*index), f"Sales report for April 202{index}", font=font, fill="black")
    app = FastAPI()
    app.include_router(routes.router)
    for dependency in (user_required, routes.authenticated_csrf_guard, routes.write_limits):
        app.dependency_overrides[dependency] = lambda: True
    with TestClient(app) as client:
        url = "/presentations/photo-source"
        response = client.post(url, content=encoded(image, "JPEG"))
        assert response.status_code == 200
        assert "2024" in response.json()["blocks"][0]["text"]
        with pytest.raises(AppError) as error:
            client.post(url, content=b"broken")
        assert error.value.code == "INVALID_PHOTO"
