"""Exercise the HTTP client on synthetic API replies. No real jobs or accounts."""

import os
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

A = "00000000-0000-4000-8000-000000000001"
B = "00000000-0000-4000-8000-000000000002"
JOB = "00000000-0000-4000-8000-000000000003"
SOURCE = "Synthetic source A. " * 10
USER = {"id": "00000000-0000-4000-8000-000000000004", "login": "tester"}


def current(identifier):
    title = "Alpha" if identifier == A else "Beta"
    return {
        "presentation_id": identifier,
        "document_token": title,
        "active_job": None,
        "slide_count": 3,
        "requested_slide_count": 3,
        "document": {
            "title": title,
            "slides": [
                {"id": "first", "layout": "title", "title": title},
                {"id": "second", "layout": "text", "title": title, "body": "Example"},
                {"id": "last", "layout": "closing", "title": "End"},
            ],
        },
    }


class Scenario:
    def __init__(self, fail):
        self.fail = fail
        self.posts = []
        self.reads = 0
        self.statuses = 0
        self.owner = A

    def serve(self, route):
        url = urlsplit(route.request.url).path.removeprefix("/api/v1")
        if url == "/auth/me":
            return route.fulfill(json={"user": USER})
        if url == "/auth/csrf":
            return route.fulfill(json={"csrf_token": "synthetic"})
        if url == "/health/ready":
            return route.fulfill(json={"ml_adapter": "fixture"})
        if route.request.method == "POST":
            self.posts.append((url, route.request.post_data_json))
            self.owner = B if url == f"/presentations/{B}/generations" else A
            return route.fulfill(
                json={"presentation_id": self.owner, "job_id": JOB, "status_url": "/jobs"}
            )
        if url == "/presentations":
            return route.fulfill(
                json={
                    "presentations": [
                        {
                            "presentation_id": key,
                            "title": title,
                            "active": False,
                            "slide_count": 3,
                            "updated_at": "2026-01-01T00:00:00Z",
                        }
                        for key, title in [(A, "Alpha"), (B, "Beta")]
                    ]
                }
            )
        if url == f"/jobs/{JOB}":
            self.statuses += 1
            if self.fail == "status":
                return route.fulfill(status=503, body="")
            return route.fulfill(
                json={
                    "presentation_id": self.owner,
                    "job_id": JOB,
                    "status": "succeeded",
                    "phase": "done",
                    "output_document_token": current(self.owner)["document_token"],
                    "error": None,
                }
            )
        if url in (f"/presentations/{A}", f"/presentations/{B}"):
            self.reads += 1
            if self.fail == "document":
                return route.fulfill(status=503, body="")
            if self.fail == "rate_limit":
                return route.fulfill(status=429, body="")
            if self.fail == "stale":
                stale = current(A)
                stale["active_job"] = {"presentation_id": A, "job_id": JOB, "status_url": "/jobs"}
                return route.fulfill(json=stale)
            return route.fulfill(json=current(url.split("/")[-1]))
        raise AssertionError("Unexpected API request")


def exercise(browser, url, fail=None):
    page = browser.new_page(reduced_motion="reduce")
    api = Scenario(fail)
    page.route("**/api/v1/**", api.serve)
    endpoint = f"/jobs/{JOB}" if fail == "status" else f"/presentations/{A}"
    replies = []
    page.on("response", lambda r: replies.append(r) if r.url.endswith(endpoint) else None)
    page.clock.install()
    page.goto(url)
    source = page.get_by_label("Текст доклада или план выступления", exact=True)
    title = page.get_by_placeholder("Итоги учебного года", exact=True)
    title.fill("Draft A")
    source.fill(SOURCE)
    source.press("Control+Enter")
    edit = page.get_by_role("button", name="Полная перегенерация", exact=True)
    if fail:
        resume = page.get_by_role("button", name="Возобновить ожидание", exact=True)
        # Wait for each mocked reply before advancing the browser's timers.
        for n in range(1, 7):
            if len(replies) < n:
                page.wait_for_event("response", predicate=lambda r: r.url.endswith(endpoint),
                                    timeout=5000)
            replies[n - 1].finished()
            if n < 6:
                # Let the client consume the response and schedule its next timer.
                page.evaluate("() => new Promise(r => requestAnimationFrame(() => "
                              "requestAnimationFrame(r)))")
                page.clock.fast_forward(31_000)
        expect(resume).to_be_visible()
        page.clock.fast_forward(65_000)
        page.wait_for_timeout(150)
        print(fail, "statuses", api.statuses, "reads", api.reads, "paused", resume.is_visible())
        assert api.statuses == 6 and api.reads == (0 if fail == "status" else 6)
        api.fail = None
        resume.click()
        expect(edit).to_be_visible()
        assert len(api.posts) == 1
        page.close()
        return

    def open_form(name):
        row = page.get_by_role("listitem").filter(has_text=name)
        row.get_by_role("button", name="Открыть", exact=True).click()
        edit.click()

    edit.click()
    source.fill(SOURCE + "unsent")
    open_form("Beta")
    print("B", "empty", source.input_value() == "", "title_empty", title.input_value() == "")
    expect(source).to_have_value("")
    expect(title).to_have_value("")
    source.press("Control+Enter")
    expect(source).to_have_attribute("aria-invalid", "true")
    assert len(api.posts) == 1
    source.fill("Synthetic source B. " * 10)
    open_form("Alpha")
    expect(source).to_have_value(SOURCE + "unsent")
    expect(title).to_have_value("Draft A")
    assert not page.evaluate("JSON.stringify(localStorage).includes('Synthetic source')")
    open_form("Beta")
    expect(source).to_have_value("Synthetic source B. " * 10)
    source.press("Control+Enter")
    expect(edit).to_be_visible()
    assert len(api.posts) == 2
    target, body = api.posts[-1]
    assert target == f"/presentations/{B}/generations"
    assert body["base_document_token"] == "Beta"
    assert body["source"]["blocks"][0]["text"] == ("Synthetic source B. " * 10).strip()
    assert "title" not in body
    page.close()


def main():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, channel=os.getenv("PM_BROWSER_CHANNEL"))
        for fail in (None, "document", "status", "rate_limit", "stale"):
            exercise(browser, os.getenv("PM_BROWSER_URL", "http://localhost:5173"), fail)
        browser.close()


if __name__ == "__main__":
    main()
