"""Standalone, optional Playwright smoke against running API/worker/HTTP frontend.

uv run --with playwright python tests/browser_smoke.py
Uses synthetic accounts/documents, not the five-report ML acceptance test.
"""

import json
import os
import re
import time
import zipfile
from io import BytesIO
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def check_pdf_import_controls(page):
    """A cancelled upload must leave the draft intact and allow another upload."""
    selector = 'input[type="file"][accept*=".txt"]'
    source = page.get_by_label("Текст доклада или план выступления", exact=True)
    draft = "Сохранить текст при отмене"
    source.fill(draft)
    pending = []

    def handle(route):
        if not pending:
            pending.append(route)
            return
        route.fulfill(json={
            "blocks": [{"kind": "text", "id": "p1", "page": 1, "text": draft}],
            "unreadable_pages": [2, 4],
        })

    pattern = "**/presentations/pdf-source"
    page.route(pattern, handle)
    try:
        pdf = {"name": "sample.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4"}
        with page.expect_request(pattern):
            page.locator(selector).set_input_files(pdf)
        expect(page.get_by_text("Читаем PDF", exact=False)).to_be_visible()
        create = page.get_by_role("button", name="Создать презентацию", exact=True)
        expect(create).to_be_disabled()
        page.get_by_role("button", name="Отменить загрузку").click()
        pending[0].abort()
        expect(source).to_have_value(draft)
        expect(create).to_be_enabled()
        page.locator(selector).set_input_files(pdf)
        expect(page.get_by_text("Проверьте страницы 2, 4", exact=False)).to_be_visible()
        page.get_by_role("button", name="Убрать файл", exact=True).click()
        expect(source).to_have_value(draft)
        source.fill("")
    finally:
        page.unroute(pattern, handle)


def check_live_generation(page, source_path):
    """Run one generation and inspect the downloaded PowerPoint."""
    expected = os.environ["PM_BROWSER_EXPECTED_TEXT"].casefold()
    if not expected.strip():
        raise ValueError("PM_BROWSER_EXPECTED_TEXT must contain a phrase from the report")
    source = Path(source_path)
    artifact_dir_value = os.getenv("PM_BROWSER_ARTIFACT_DIR")
    artifact_dir = Path(artifact_dir_value) if artifact_dir_value else None
    brandbook_path = os.getenv("PM_BROWSER_BRANDBOOK")
    job_id = None
    presentation_id = None
    last_status = "before_submission"

    def record_status(response):
        nonlocal job_id, presentation_id, last_status
        if response.request.method != "GET" or "/api/v1/jobs/" not in response.url:
            return
        job_id = response.url.rsplit("/", 1)[-1].split("?", 1)[0]
        if response.ok:
            status = response.json()
            presentation_id = status["presentation_id"]
            last_status = (status.get("error") or {}).get("code") or status["status"]
        else:
            last_status = f"HTTP_{response.status}"

    page.on("response", record_status)
    if brandbook_path:
        with page.expect_file_chooser() as chooser:
            page.get_by_role("button", name="Добавить брендбук", exact=True).click()
        chooser.value.set_files(brandbook_path)
        expect(page.get_by_role("button", name="Заменить брендбук", exact=True)).to_be_visible()
    if os.getenv("PM_BROWSER_UPLOAD_REPORT") == "1":
        page.locator('input[type="file"][accept*=".txt"]').set_input_files(source)
        if source.suffix.lower() in {".txt", ".md"}:
            expect(page.get_by_label(
                "Текст доклада или план выступления", exact=True
            )).to_have_value(source.read_text(encoding="utf-8-sig").strip())
    else:
        page.get_by_label(
            "Текст доклада или план выступления", exact=True
        ).fill(source.read_text(encoding="utf-8-sig"))
    create = page.get_by_role("button", name="Создать презентацию", exact=True)
    with page.expect_response(
        lambda response: response.request.method == "POST"
        and response.url.endswith("/api/v1/presentations")
    ) as accepted:
        create.click()
    assert accepted.value.ok, f"Submission HTTP {accepted.value.status}"
    job_id = accepted.value.json()["job_id"]
    require_media = os.getenv("PM_BROWSER_REQUIRE_SOURCE_MEDIA") == "1"
    if artifact_dir:
        artifact_dir.mkdir(parents=True, exist_ok=True)
        (artifact_dir / "job.json").write_text(
            json.dumps({"job_id": job_id}) + "\n", encoding="utf-8"
        )
        if require_media:
            request_source = accepted.value.request.post_data_json.get("source")
            assert request_source, "The browser did not send a structured source"
            source_dir = artifact_dir / "source"
            source_dir.mkdir(exist_ok=True)
            (source_dir / "website.json").write_text(
                json.dumps(request_source, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
    try:
        page.wait_for_function(
            """() => Array.from(document.querySelectorAll('h2, [role="alert"]')).some(
                node => node.textContent.trim() === 'Правка командой' ||
                        node.textContent.includes('ID задания:')
            )""",
            timeout=int(os.getenv("PM_BROWSER_TIMEOUT_MS", "180000")),
        )
        if last_status != "succeeded":
            raise AssertionError("Generation did not succeed")
        page.get_by_role("button", name="Скачать PPTX", exact=True).click()
        with page.expect_download() as downloaded:
            page.get_by_role("dialog").get_by_role(
                "button", name="Скачать PPTX", exact=True
            ).click()
        if artifact_dir or brandbook_path:
            response = page.request.get(f"/api/v1/presentations/{presentation_id}")
            assert response.ok, "Cannot read generated document"
            presentation = response.json()
            document = presentation["document"]
            assert document, "Generated document is missing"
            if brandbook_path:
                assert document.get("brandbook"), "Imported brandbook was lost"
            if artifact_dir:
                downloaded.value.save_as(artifact_dir / "website.pptx")
                (artifact_dir / "website.json").write_text(
                    json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                )
                case = {
                    "id": "website", "slideCount": presentation["requested_slide_count"],
                    "slide_count_mode": "maximum", "anchors": [expected], "geometry": True,
                }
                if require_media:
                    case["retained_source_material"] = {"tables": 1, "illustrations": 1}
                cases = [case]
                (artifact_dir / "cases.json").write_text(
                    json.dumps(cases, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                )
        from xml.etree import ElementTree

        with zipfile.ZipFile(downloaded.value.path()) as archive:
            slides = [name for name in archive.namelist()
                      if name.startswith("ppt/slides/slide") and name.endswith(".xml")]
            assert slides, "PPTX has no slides"
            text = " ".join(
                node.text or ""
                for slide in slides
                for node in ElementTree.fromstring(archive.read(slide)).iter()
                if node.tag.endswith("}t")
            ).casefold()
            assert expected in text, "Expected phrase was not found in the PPTX"
    except Exception:
        raise RuntimeError(f"Smoke failed job_id={job_id} stage={last_status}") from None
    finally:
        if artifact_dir:
            (artifact_dir / "job.json").write_text(
                json.dumps({"job_id": job_id, "last_status": last_status}) + "\n",
                encoding="utf-8",
            )
    print(f"PASS: generated PPTX, slides={len(slides)} job_id={job_id}")


def check_provider_failures(page):
    submissions = []
    path = re.compile(r"/api/v1/presentations(?:/[^/]+/generations)?$")

    def is_submission(request):
        return request.method == "POST" and bool(path.search(request.url))

    def record_request(request):
        if is_submission(request):
            submissions.append(request)

    page.on("request", record_request)
    source = page.get_by_label("Текст доклада или план выступления", exact=True)
    create = page.get_by_role("button", name="Создать презентацию", exact=True)
    for index, (scenario, code, message) in enumerate(
        (
            ("timeout", "ML_PROVIDER_TIMEOUT", "Модель не успела ответить."),
            ("quota", "ML_PROVIDER_BUSY", "Сервис генерации отклонил запрос из-за лимита."),
        ),
        start=1,
    ):
        draft = f"{scenario}\n" + "Тест сохранения доклада после ошибки генерации. " * 4
        source.fill(draft)
        with page.expect_response(lambda response: is_submission(response.request)) as accepted:
            create.dblclick()
        assert accepted.value.ok
        job_id = accepted.value.json()["job_id"]
        alert = page.get_by_role("alert").filter(has_text=message)
        expect(alert).to_contain_text(f"ID задания: {job_id}", timeout=20000)
        expect(source).to_have_value(draft)
        expect(create).to_be_enabled()
        response = page.request.get(f"/api/v1/jobs/{job_id}")
        assert response.ok
        assert response.json()["error"]["code"] == code
        assert len(submissions) == index, f"Duplicate submission for {code}"
        print(f"PASS: {code}, draft preserved, one submission, job_id={job_id}")

def main():
    live_source = os.getenv("PM_BROWSER_REPORT")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True, channel=os.getenv("PM_BROWSER_CHANNEL")
        )
        base_url = os.getenv("PM_BROWSER_URL", "http://localhost:5173")
        context = browser.new_context(accept_downloads=True, base_url=base_url)
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(type(error).__name__))
        page.goto(base_url)
        expect(page.get_by_role("heading", name="С возвращением.", exact=True)).to_be_visible()
        page.evaluate("""localStorage.setItem('ai-presentations:source:v1', JSON.stringify({
            state:{draft:{text:'OLD PRIVATE DEMO TEXT', title:'OLD PRIVATE TITLE', slideCount:8}},
            version:0}))""")
        existing_login = os.getenv("PM_BROWSER_LOGIN") if live_source else None
        if not existing_login:
            page.get_by_role("button", name="Регистрация", exact=True).click()
        account = f"browser-{time.time_ns()}"
        page.get_by_label("Логин", exact=True).fill(existing_login or account)
        page.get_by_label("Пароль", exact=True).fill(
            os.environ["PM_BROWSER_PASSWORD"] if existing_login else "browser test password long"
        )
        page.get_by_role(
            "button", name="Войти" if existing_login else "Создать аккаунт", exact=True
        ).click()
        expect(page.get_by_role("button", name="Выйти", exact=True)).to_be_visible()
        if os.getenv("PM_BROWSER_PROVIDER_FAILURES") == "1":
            check_provider_failures(page)
            browser.close()
            return
        if live_source:
            check_live_generation(page, live_source)
            browser.close()
            return
        expect(page.get_by_text("OLD PRIVATE TITLE", exact=True)).to_have_count(0)
        check_pdf_import_controls(page)
        source = page.get_by_label("Текст доклада или план выступления", exact=True)
        expect(source).to_have_value("")
        source.fill("Синтетический доклад для проверки API, без настоящей генерации. " * 5)
        events = []

        def requested(request):
            if request.method == "GET" and "/api/v1/presentations/" in request.url:
                events.append("document")

        def job_status(route):
            response = route.fetch()
            if response.status == 200 and response.json()["status"] == "succeeded":
                events.append("completed")
            # Record completion before the browser can consume the response.
            route.fulfill(response=response)

        page.on("request", requested)
        page.route("**/api/v1/jobs/*", job_status)
        page.get_by_role("button", name="Создать презентацию", exact=True).click()
        expect(page.get_by_role("heading", name="Правка командой", exact=True)).to_be_visible(
            timeout=20000
        )
        # No eager document read may race with the successful polling result.
        assert events and events[0] == "completed", events
        assert "document" in events, events
        page.remove_listener("request", requested)
        page.unroute("**/api/v1/jobs/*", job_status)
        page.get_by_role("button", name="Полная перегенерация", exact=True).click()
        page.get_by_role("button", name="Создать презентацию", exact=True).click()
        expect(page.get_by_role("button", name="Вернуться к форме", exact=True)).to_be_visible()
        page.get_by_role("button", name="Вернуться к форме", exact=True).click()
        expect(page.get_by_role("button", name="Возобновить ожидание", exact=True)).to_be_visible()
        page.reload()
        expect(page.get_by_role("heading", name="Правка командой", exact=True)).to_be_visible(
            timeout=20000
        )
        expect(page.locator("#presentation-title")).to_have_attribute("readonly", "")
        expect(page.get_by_role("button", name="Разделить слайд", exact=True)).to_have_count(0)
        page.get_by_label("Что изменить", exact=True).fill("Тестовая правка заметок")
        page.get_by_label("Номера слайдов через запятую (необязательно)").fill("3")
        page.get_by_role("button", name="Применить команду", exact=True).click()
        expect(page.get_by_role("button", name="Вернуться к форме", exact=True)).to_be_visible()
        expect(page.get_by_label("Что изменить", exact=True)).to_be_enabled(timeout=20000)
        expect(page.get_by_label("Что изменить", exact=True)).to_have_value("")
        page.get_by_role("button", name="Скачать PPTX", exact=True).click()
        with page.expect_download() as downloaded:
            page.get_by_role("dialog").get_by_role(
                "button", name="Скачать PPTX", exact=True
            ).click()
        with zipfile.ZipFile(BytesIO(open(downloaded.value.path(), "rb").read())) as archive:
            slide_files = [
                n for n in archive.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)
            ]
            assert sorted(slide_files) == [f"ppt/slides/slide{i}.xml" for i in range(1, 9)]
            assert (
                "Тестовая правка фикстуры"
                in archive.read("ppt/notesSlides/notesSlide3.xml").decode()
            )
        page.get_by_role("dialog").wait_for(state="hidden")
        keys = page.evaluate("Object.keys(localStorage).filter(k => k.startsWith('pm:current:'))")
        assert len(keys) == 1
        reference = page.evaluate("key => localStorage.getItem(key)", keys[0])
        assert "Синтетический доклад" not in reference and "Тестовая правка" not in reference
        page.get_by_role("button", name="Выйти", exact=True).click()
        expect(page.get_by_role("heading", name="С возвращением.", exact=True)).to_be_visible()
        expect(page.get_by_role("heading", name="Правка командой", exact=True)).to_have_count(0)
        page.get_by_role("button", name="Регистрация", exact=True).click()
        page.get_by_label("Логин", exact=True).fill(f"other-{time.time_ns()}")
        page.get_by_label("Пароль", exact=True).fill("browser other password long")
        page.get_by_role("button", name="Создать аккаунт", exact=True).click()
        expect(page.get_by_role("button", name="Выйти", exact=True)).to_be_visible()
        expect(page.get_by_label("Текст доклада или план выступления", exact=True)).to_have_value(
            ""
        )
        expect(page.locator("#presentation-title")).to_have_count(0)
        assert not errors, errors
        browser.close()
        print(
            "PASS: register -> generate without race -> regenerate -> stop waiting -> "
            "reload -> preview -> revise -> "
            "PPTX -> logout -> other user"
        )


if __name__ == "__main__":
    main()
