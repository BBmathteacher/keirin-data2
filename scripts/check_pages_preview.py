"""Check the complete static Pages candidate at a project Pages subpath."""
import argparse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import Thread

from playwright.sync_api import expect, sync_playwright


def check(site, executable=None):
    data = json.loads((site / "kp-analytics" / "latest.json").read_text())["run"]
    assert "audit" not in data
    with ThreadingHTTPServer(("127.0.0.1", 0), partial(
            SimpleHTTPRequestHandler, directory=site.parent)) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as play:
                browser = play.chromium.launch(executable_path=executable, args=["--no-sandbox"])
                page = browser.new_page()
                local_requests = []
                page.on("request", lambda request: local_requests.append(request.url))
                # Reuse the deployed auth flow with a simulated Firebase identity in this browser test.
                page.route("https://www.gstatic.com/firebasejs/**/firebase-app.js",
                           lambda route: route.fulfill(content_type="text/javascript",
                                                       body="export const initializeApp = x => x;"))
                page.route("https://www.gstatic.com/firebasejs/**/firebase-auth.js",
                           lambda route: route.fulfill(content_type="text/javascript", body="""
                               export const getAuth = value => value;
                               export const signOut = async () => callback(null);
                               export const onAuthStateChanged = (auth, cb) => { callback=cb; cb(null); };
                               export const signInWithEmailAndPassword = async () => {
                                 const config = await fetch('./auth-config.json').then(r => r.json());
                                 callback({uid: config.adminUid});
                               };
                               let callback;
                           """))
                page.goto(f"http://127.0.0.1:{server.server_port}/{site.name}/")
                expect(page).to_have_url(f"http://127.0.0.1:{server.server_port}/{site.name}/kp-analytics/")
                page.locator("#nav button").filter(has_text="レース分析").click()
                expect(page.get_by_text("処理完了（研究用）")).to_be_visible()
                counts = data["counts"]
                expect(page.get_by_text(f"{counts['collected_races']} レース・{counts['collected_rows']} 行")).to_be_visible()
                assert page.locator("details").count() == counts["collected_races"]
                page.locator("#nav button").filter(has_text="データ収集").click()
                link = page.get_by_role("link", name="GitHub Actions で一括実行")
                expect(link).to_have_count(0)
                page.locator("#mode").click()
                page.locator("#email").fill("fixture@example.test")
                page.locator("#password").fill("fixture-password")
                page.locator("#loginForm button[type=submit]").click()
                expect(link).to_have_attribute(
                    "href", "https://github.com/BBmathteacher/keirin-data2/actions/workflows/publish-analytics.yml")
                assert not any("/api/" in url for url in local_requests)
                print(f"Static Pages checked: {counts['collected_races']} races, {counts['collected_rows']} rows")
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site", type=Path)
    parser.add_argument("--browser")
    args = parser.parse_args()
    check(args.site.resolve(), args.browser)
