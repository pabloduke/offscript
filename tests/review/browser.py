"""Run against the disposable review stack with request 3 set to fail once."""

import os
import sys
from typing import Any

from playwright.sync_api import Locator, Page, Route, expect, sync_playwright


def row(page: Page, number: int, state: str) -> Locator:
    item = page.locator(f'[data-request-id="{number}"][data-status="{state}"]')
    expect(item).to_be_visible(timeout=20000)
    return item


def history(page: Page, cut: int) -> list[dict[str, Any]]:
    response = page.request.get(f"/api/v1/cuts/{cut}/revision-requests")
    assert response.ok
    data = response.json()
    assert isinstance(data, list)
    return data


def add(page: Page, body: str) -> None:
    field = page.get_by_role("textbox", name="New note")
    field.fill(body)
    page.get_by_role("button", name="Save note").click()
    expect(field).to_have_value("")


def playback(page: Page) -> None:
    page.bring_to_front()
    video = page.locator("video")
    page.wait_for_function("document.querySelector('video').readyState >= 1")
    video.evaluate("v => { v.currentTime = 73 }")
    page.wait_for_function("!document.querySelector('video').seeking")
    field = page.get_by_role("textbox", name="New note")
    field.fill("Tighten")
    expect(page.locator("[data-pin]")).to_have_attribute("data-frame", "2190")
    # Stop within the page so slow test drivers cannot overshoot the target.
    video.evaluate("""v => {
      v.playbackRate = 1;
      function watch() {
        if (v.currentTime < 80) requestAnimationFrame(watch);
        else v.pause();
      }
      requestAnimationFrame(watch);
      return v.play();
    }""")
    field.press("End")
    field.press_sequentially(" this pause.")
    page.wait_for_function("document.querySelector('video').paused")
    assert int(video.evaluate("v => v.currentTime")) == 80
    with page.expect_response(
        lambda r: r.url.endswith("/notes") and r.request.method == "POST"
    ) as saved:
        page.get_by_role("button", name="Save note").click()
    assert saved.value.status == 201 and saved.value.json()["at_frame"] == 2190
    page.locator('[data-note-id="1"]').click()
    page.wait_for_function("!document.querySelector('video').seeking")
    assert video.evaluate("v => v.paused && v.currentTime === 73")


def exercise(page: Page, other: Page) -> None:
    page.goto("/")
    original = page.request.get("/api/v1/cuts/1").json()
    page.locator('a[href="/cuts/1"]').click()
    playback(page)
    add(page, "Brighten the scene")
    keys: set[str] = set()

    def submit(tab: Page, number: int, notes: list[int]) -> str:
        with tab.expect_response(
            lambda r: (
                r.request.method == "POST" and r.url.endswith("/revision-requests")
            )
        ) as posted:
            tab.locator("[data-submit]").click()
        response = posted.value
        assert response.status == 202, response.text()
        receipt = response.json()
        assert receipt["id"] == number and receipt["note_ids"] == notes, receipt
        key = response.request.headers["idempotency-key"]
        assert key.strip() and key not in keys
        keys.add(key)
        return key

    started = page.evaluate("performance.timeOrigin")
    # Drop only the response, after PostgreSQL has committed the request.
    lost_keys: list[str] = []

    def lose_receipt(route: Route) -> None:
        lost_keys.append(route.request.headers["idempotency-key"])
        assert route.fetch().status == 202
        route.abort()

    page.route("**/api/v1/cuts/1/revision-requests", lose_receipt, times=1)
    page.locator("[data-submit]").click()
    expect(page.locator("[data-notice]")).to_contain_text("confirm")
    key = submit(page, 1, [1, 2])
    assert lost_keys == [key]
    row(page, 1, "running")
    add(page, "Hold the final beat")
    replay = page.request.post(
        "/api/v1/cuts/1/revision-requests", headers={"Idempotency-Key": key}
    )
    assert replay.status == 202 and replay.json()["id"] == 1
    submit(page, 2, [3])
    row(page, 2, "queued")
    row(page, 1, "succeeded")
    row(page, 2, "running")
    result = row(page, 2, "succeeded")
    assert page.evaluate("performance.timeOrigin") == started
    first, second = history(page, 1)
    assert second["predecessor_id"] == first["id"]
    draft = second["result_draft_id"]
    assert draft != first["result_draft_id"]
    result.locator(f'a[href="/cuts/{draft}"]').click()
    row(page, 2, "succeeded")
    assert history(page, draft) == [first, second]
    page.wait_for_function("document.querySelector('video').readyState >= 1")
    page.locator("video").evaluate("v => v.play()")
    page.wait_for_function("document.querySelector('video').currentTime > 0.1")
    page.goto("/cuts/1")
    assert page.request.get("/api/v1/cuts/1").json() == original
    expect(page.locator("[data-note-id]")).to_have_count(3)

    add(page, "Test failure")
    submit(page, 3, [4])
    row(page, 3, "running")
    add(page, "Dependent revision")
    submit(page, 4, [5])
    row(page, 4, "failed")
    failed = row(page, 3, "failed")
    assert history(page, 1)[3]["error"] == {
        "code": "failed_dependency",
        "failed_request_id": 3,
    }
    failed.get_by_role("button", name="Retry chain").click()
    row(page, 3, "running")
    row(page, 4, "succeeded")
    assert history(page, 1)[:2] == [first, second]

    add(page, "Skip this edit")
    submit(page, 5, [6])
    running = row(page, 5, "running")
    add(page, "Continue here")
    submit(page, 6, [7])
    row(page, 6, "queued")
    running.get_by_role("button", name="Cancel", exact=True).click()
    row(page, 5, "canceled")
    row(page, 6, "succeeded")
    assert history(page, 1)[5]["predecessor_id"] == 4

    other.goto("/")
    other.locator('a[href="/cuts/2"]').click()
    expect(other.get_by_role("textbox", name="New note")).to_be_enabled()
    add(page, "Stop this attempt")
    submit(page, 7, [8])
    row(page, 7, "running")
    add(page, "Pending work")
    submit(page, 8, [9])
    add(other, "Independent video")
    submit(other, 9, [10])
    row(other, 9, "running")
    page.locator("[data-cancel-all]").click()
    row(page, 7, "canceled")
    row(page, 8, "canceled")
    row(other, 9, "succeeded")
    final = history(page, 1)
    assert [r["id"] for r in final] == list(range(1, 9))
    assert [r["status"] for r in final] == ["succeeded"] * 4 + [
        "canceled",
        "succeeded",
        "canceled",
        "canceled",
    ]
    assert all(r["result_draft_id"] is None for r in final if r["status"] == "canceled")
    expect(page.locator("[data-note-id]")).to_have_count(9)
    page.set_viewport_size({"width": 390, "height": 800})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def main() -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            channel=os.getenv("PLAYER_BROWSER", "chrome")
        )
        context = browser.new_context(base_url=sys.argv[1].rstrip("/"))
        errors: list[str] = []
        context.on("weberror", lambda error: errors.append(str(error.error)))
        exercise(context.new_page(), context.new_page())
        assert not errors, errors
        browser.close()
    print(
        "PASS: playback, notes, live drafts, chain retry and video-scoped cancellation"
    )


if __name__ == "__main__":
    main()
