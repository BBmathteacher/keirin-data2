"""Run browser checks with Python Playwright and a local Chromium installation."""
from datetime import datetime, timezone
import json
import mimetypes
import os
from pathlib import Path
import unittest

from playwright.sync_api import expect, sync_playwright

HERE = Path(__file__).parent
APP = "https://kr-analytics.test/"
FIREBASE = "https://www.gstatic.com/firebasejs/11.10.0/"
AUTH = """
let listener;
export const getAuth = app => ({app});
export const onAuthStateChanged = (auth, fn) => { listener=fn; fn(null); };
export const signInWithEmailAndPassword = (auth, email) =>
  listener({uid: email === 'administrator@example.test' ? 'test-admin' : 'other-user'});
export const signOut = () => listener(null);
"""
FIRESTORE = """
export const getFirestore = app => ({app});
export function doc(db, name, day) {
  if (name !== "kr_analytics_daily_v1" || day !== "2026-12-05" || !db.app) {
    throw new Error("Unexpected daily document");
  }
  return day;
}
export async function getDocFromServer(day) {
  if (globalThis.fixture.code) throw Object.assign(new Error(), {code:globalThis.fixture.code});
  return {exists: () => globalThis.fixture.races !== null,
    data: () => ({schema_version:"1",publication_status:"approved_official_v1",race_date:day,races:globalThis.fixture.races})};
}
"""
RACE = dict(venue_code="28", venue_name="テスト開催場", race_number=6, grade="A3", period="day",
            scheduled_start_at="2026-12-05T10:40:00+09:00", captured_at="2026-12-05T09:00:00+09:00")
FORMAL = RACE | {"scoring": {"status": "official_scored", "final_score_allowed": True,
                            "score": 0, "rank": "A", "scored_at": "2026-12-05T09:05:00+09:00"}}


class UI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(executable_path=os.environ.get("CHROMIUM", "/usr/bin/chromium"))

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def open_app(self, races=None, code=None, width=1280):
        context = self.browser.new_context(viewport={"width": width, "height": 900})
        self.addCleanup(context.close)
        page = context.new_page()
        page.clock.set_fixed_time(datetime(2026, 12, 4, 16, tzinfo=timezone.utc))
        page.add_init_script("globalThis.fixture = " + json.dumps({"races": races, "code": code}))

        def route_app(route):
            name = route.request.url.removeprefix(APP) or "index.html"
            if name == "auth-config.json":
                route.fulfill(json={"firebase": {"apiKey": "test"}, "adminUid": "test-admin"})
                return
            path = HERE / name
            if not path.is_file() or not path.resolve().is_relative_to(HERE.resolve()):
                route.fulfill(status=404)
                return
            route.fulfill(path=path, content_type=mimetypes.guess_type(path)[0])

        modules = {"firebase-app.js": "export const initializeApp = cfg => cfg;",
                   "firebase-auth.js": AUTH, "firebase-firestore.js": FIRESTORE}
        context.route("**/*", lambda route: route.abort())
        context.route(APP + "**", route_app)
        context.route(FIREBASE + "*", lambda route: route.fulfill(
            body=modules[route.request.url.removeprefix(FIREBASE)],
            content_type="text/javascript", headers={"access-control-allow-origin": "*"}))
        page.goto(APP)
        return page

    def test_display_desktop_and_mobile(self):
        for width, name in [(1280, "desktop"), (390, "mobile")]:
            with self.subTest(width=width):
                page = self.open_app([FORMAL], width=width)
                row = page.locator("#content tbody tr")
                expect(row).to_have_count(1)
                expect(row.get_by_role("cell", name="0", exact=True)).to_be_visible()
                expect(row.get_by_role("img", name="A 評価スタンプ")).to_be_visible()
                expect(row).to_contain_text("09:00")
                expect(row).to_contain_text("09:05")
                expect(row).to_contain_text("10:40")
                self.assertTrue(page.locator(".banner").evaluate("(img) => img.complete && img.naturalWidth > 0"))
                self.assertTrue(page.evaluate("document.documentElement.scrollWidth === innerWidth"))
                if os.environ.get("KR_UI_CAPTURES"):
                    page.screenshot(path=Path(os.environ["KR_UI_CAPTURES"]) / f"{name}-fixture.png", full_page=True)
                page.get_by_role("button", name="ナイター", exact=True).click()
                expect(page.get_by_text("該当する時間帯の登録データなし")).to_be_visible()

    def test_read_states(self):
        for races, code, message in [
            (None, None, "本日のデータ未登録"),
            (None, "unavailable", "通信エラー"),
            (None, "permission-denied", "開催データの読み取り権限がありません"),
            ([FORMAL, FORMAL], None, "開催データ欠損"),
        ]:
            with self.subTest(message=message):
                expect(self.open_app(races, code).get_by_role("status").filter(has_text=message)).to_be_visible()

    def test_missing_and_research_do_not_display_score(self):
        research = RACE | {"scoring": FORMAL["scoring"] | {"status": "research_partial", "score": 98}}
        missing = FORMAL | {"race_number": 7, "grade": None, "captured_at": None,
                            "scoring": FORMAL["scoring"] | {"score": None}}
        page = self.open_app([research, missing])
        rows = page.locator("#content tbody tr")
        expect(rows.nth(0)).to_contain_text("未採点")
        expect(rows.nth(1)).to_contain_text("欠損")
        expect(rows.get_by_role("img")).to_have_count(0)
        expect(rows.get_by_role("cell", name="98", exact=True)).to_have_count(0)

    def test_viewer_admin_navigation_and_banner(self):
        page = self.open_app()
        nav = page.locator("#nav")
        expect(nav.get_by_role("button", name="データ管理")).to_have_count(0)
        page.locator("#mode").click()
        expect(page.locator("#login")).to_be_visible()
        page.locator("#email").fill("viewer@example.test")
        page.locator("#password").fill("stub-password")
        page.locator("#loginForm button[type=submit]").click()
        expect(page.locator("#authStatus")).to_have_text("管理者権限がありません。")
        page.locator("#email").fill("administrator@example.test")
        page.locator("#password").fill("stub-password")
        page.locator("#loginForm button[type=submit]").click()
        expect(nav.get_by_role("button", name="データ管理")).to_be_visible()
        nav.get_by_role("button", name="データ管理").click()
        page.locator(".banner").click()
        expect(page.get_by_text("本日の開催", exact=True)).to_be_visible()
        page.locator("#switchMode").click()
        expect(nav.get_by_role("button", name="データ管理")).to_have_count(0)
        page.locator("#switchMode").click()
        expect(nav.get_by_role("button", name="データ管理")).to_be_visible()
        page.locator("#mode").click()
        expect(nav.get_by_role("button", name="データ管理")).to_have_count(0)


if __name__ == "__main__":
    unittest.main()
