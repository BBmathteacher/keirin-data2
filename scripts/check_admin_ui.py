"""Exercise both production entry points against the same live Firestore lock."""
import json
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.sync_api import expect, sync_playwright

from admin_runs import Runs
from analytics_lock import Busy, FirebaseRunLock
from serve_analytics import create_server


def main():
    token = secrets.token_hex(32)
    shared = FirebaseRunLock()
    competing = FirebaseRunLock()
    with TemporaryDirectory() as state, sync_playwright() as playwright:
        runs = Runs(state, shared_lock=shared)
        with create_server("127.0.0.1", 0, runs=runs, admin_token=token) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page()
                url = f"http://127.0.0.1:{server.server_port}"
                page.goto(url)
                assert page.request.post(url + "/api/admin/runs", data={"action": "all"}).status == 401
                expect(page.get_by_role("button", name="一括実行")).to_have_count(0)
                page.locator("#mode").click()
                page.locator("#nav button").filter(has_text="データ収集").click()
                page.locator("#admin-auth input").fill(token)
                page.get_by_role("button", name="認証", exact=True).click()
                if target := os.environ.get("TARGET_DATE_INPUT"):
                    page.locator("#job-date").fill(target)
                batch = page.get_by_role("button", name="一括実行")

                owner = competing.acquire(f"github:{os.environ.get('GITHUB_RUN_ID', 'integration')}")
                try:
                    with page.expect_response(lambda r: r.request.method == "POST") as denied:
                        batch.click()
                    assert denied.value.status == 409
                finally:
                    assert competing.release(owner)

                with page.expect_response(lambda r: r.request.method == "POST") as started:
                    batch.click()
                assert started.value.status == 202, started.value.text()
                run_id = started.value.json()["run_id"]
                try:
                    other = competing.acquire("github:concurrency-probe")
                except Busy:
                    pass
                else:
                    competing.release(other)
                    raise AssertionError("Actions could acquire the lock during an administrator batch")

                expect(page.get_by_role("cell", name="1 文書", exact=True)).to_be_visible(timeout=900000)
                expect(page.get_by_text("待機中", exact=True)).to_be_visible(timeout=20000)
                again = competing.acquire("github:release-probe")
                assert competing.release(again)
                receipts = list(Path(state).glob(f"{run_id}/*/firebase/readback.json"))
                assert len(receipts) == 1
                assert json.loads(receipts[0].read_text())["run_id"] == run_id
                with page.expect_response(lambda r: r.url.endswith("/api/analytics/latest")) as response:
                    page.reload()
                product = response.value.json()["run"]
                assert product["run_id"] == run_id
                page.locator("#nav button").filter(has_text="レース分析").click()
                expect(page.get_by_text("処理完了（研究用）")).to_be_visible()
                assert page.locator("details").count() == product["audit"]["collected_races"]
                print(f"Verified admin batch {run_id}: {product['audit']}")
                output = Path("ui-verification")
                output.mkdir(exist_ok=True)
                page.screenshot(path=str(output / "admin-batch-research.png"))
            finally:
                browser.close()
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    main()
