"""Browser smoke test against the UI's actual Firestore-backed endpoint."""
import os
from pathlib import Path
from threading import Thread

from playwright.sync_api import expect, sync_playwright

from serve_analytics import create_server


def main():
    output = Path("ui-verification")
    output.mkdir(exist_ok=True)
    with create_server("127.0.0.1", 0) as server, sync_playwright() as playwright:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            root = f"http://127.0.0.1:{server.server_port}"
            with page.expect_response(lambda response: response.url.endswith("/api/analytics/latest"),
                                      timeout=45000) as response:
                page.goto(root)
            assert response.value.ok
            data = response.value.json()["run"]
            assert data and data["races"]
            if expected := os.environ.get("EXPECTED_RUN_ID"):
                assert data["run_id"] == expected, data["run_id"]
            page.locator("#nav button").filter(has_text="レース分析").click()
            expect(page.get_by_text("処理完了（研究用）")).to_be_visible()
            index = next(i for i, race in enumerate(data["races"])
                         if race["name"] and race["start"] and race["lines"])
            details = page.locator("details").nth(index)
            details.locator("summary").click()
            expect(details.get_by_text(data["races"][index]["name"], exact=True)).to_be_visible()
            expect(details.get_by_text("発走予定", exact=False).first).to_be_visible()
            lines = " ／ ".join("－".join(group) for group in data["races"][index]["lines"])
            expect(details.get_by_text(lines, exact=False)).to_be_visible()
            expect(details.get_by_text("取得時点・欠損", exact=True)).to_be_visible()
            page.screenshot(path=str(output / "research.png"))
            page.locator("#mode").click()
            page.locator("#nav button").filter(has_text="データ収集").click()
            expect(page.get_by_role("cell", name="除外行数", exact=True)).to_be_visible()
            page.screenshot(path=str(output / "audit.png"))

            for code, body, message in [
                (200, {"run": None}, "表示できる分析結果がありません。"),
                (503, {"error": "analytics_unavailable"}, "分析結果を取得できませんでした。"),
            ]:
                page.route("**/api/analytics/latest", lambda route: route.fulfill(status=code, json=body))
                page.goto(root)
                expect(page.get_by_role("status")).to_contain_text(message)
                page.unroute("**/api/analytics/latest")
            print(f"Verified Firestore UI run {data['run_id']}: "
                  f"{data['audit']['collected_races']} races, {data['audit']['collected_rows']} rows")
        finally:
            browser.close()
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
