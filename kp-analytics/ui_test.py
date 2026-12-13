"""Run browser checks with Python Playwright and a local Chromium installation."""
from datetime import datetime
import hashlib
import json
import mimetypes
import os
from pathlib import Path
import shutil
import unittest

from playwright.sync_api import expect, sync_playwright

HERE = Path(__file__).parent
APP = "https://kr-analytics.test/"
FIREBASE = "https://www.gstatic.com/firebasejs/11.10.0/"
AUTH = """
let listener;
export const getAuth = app => ({app});
export const connectAuthEmulator = () => {};
export const getIdTokenResult = user => ({claims:{
  firebase:{sign_in_provider:"password"}, kr_viewer:user.uid === "test-viewer",
  kr_admin:["test-admin","test-reviewer","solo-author"].includes(user.uid),
  kr_solo_rehearsal:user.uid === "solo-author",auth_time:globalThis.fixture.soloAuthTime}});
export const EmailAuthProvider = {credential:(email,password)=>({email,password})};
export async function reauthenticateWithCredential(user, credential) {
  if (credential.email !== user.email || credential.password !== "stub-password")
    throw new Error("invalid credentials");
}
export const onAuthStateChanged = (auth, fn) => { listener=fn;
  fn(globalThis.fixture.user ? {uid:globalThis.fixture.user,email:"invited@example.test"} : null); };
export const signInWithEmailAndPassword = (auth, email) =>
  listener({uid: email === 'administrator@example.test' ? 'test-admin' : email === 'reviewer@example.test' ? 'test-reviewer' : email === 'solo@example.test' ? 'solo-author' : email === 'invited@example.test' ? 'test-viewer' : 'other-user',email});
export const signOut = () => listener(null);
"""
FIRESTORE = """
export const getFirestore = app => ({app});
export const connectFirestoreEmulator = () => {};
export const collection = (db, ...path) => path.join("/");
export const orderBy = () => null;
export const limit = () => null;
export const query = path => path;
export const serverTimestamp = () => null;
async function admin(path, body) {
  const response = await fetch("./admin-test/" + path, body === undefined ? undefined :
    {method:"POST", body:JSON.stringify(body)});
  if (!response.ok) throw Object.assign(new Error(), {code:"permission-denied"});
  return response.json();
}
export const getDocsFromServer = async path => ({
  docs:(await admin(path)).map(record => ({id:record.id, data:() => record.data})),
});
export const setDoc = (ref, fields) => admin(ref.path, fields);
export function doc(db, name, day, ...tail) {
  if (name === "kr_admin_v1") return {path:[name,day,...tail].join("/")};
  if (globalThis.fixture.history) return {name, day};
  if (name !== "kr_analytics_daily_v1" || day !== globalThis.fixture.day || !db.app) {
    throw new Error("Unexpected daily document");
  }
  return day;
}
export async function getDocFromServer(day) {
  if (day?.path) {
    const data = await admin(day.path);
    return {exists:()=>data!==null,data:()=>data};
  }
  if (globalThis.fixture.history) {
    const response = await fetch("./history-test-read/" + day.name + "/" + day.day);
    if (response.status === 404) return {exists: () => false};
    if (!response.ok) throw new Error("Emulator history read failed");
    const body = await response.json();
    return {exists: () => true, data: () => body};
  }
  if (globalThis.fixture.emulator) {
    const response = await fetch("./emulator-test-read/" + day);
    if (!response.ok) throw new Error("Emulator read failed");
    const body = await response.json();
    return {exists: () => true, data: () => body};
  }
  if (globalThis.fixture.code) throw Object.assign(new Error(), {code:globalThis.fixture.code});
  return {exists: () => globalThis.fixture.races !== null,
    data: () => ({schema_version:"1",publication_status:"approved_official_v1",race_date:day,races:globalThis.fixture.races})};
}
"""
RACE = dict(venue_code="28", venue_name="テスト開催場", race_number=6, grade="A3", period="day",
            scheduled_start_at="2026-12-05T10:40:00+09:00", captured_at="2026-12-05T09:00:00+09:00")
FORMAL = RACE | {"scoring": {"status": "official_scored", "final_score_allowed": True,
                            "score": 0, "rank": "A", "scored_at": "2026-12-05T09:05:00+09:00"}}


ANALYSIS = {
    "schema_version": "1", "publication_status": "approved_official_analysis_v1",
    "score_100": 73.5, "model": {"name": "テスト採用モデル", "version": "2.2"},
    "tickets": [{"kind": "3連単", "cars": [1, 3, 9]}],
    "lines": [[1, 3, 9], [2, 4], [5, 6, 7, 8]],
    "riders": [{"car_number": 1, "name": "テスト選手", "grade": "A3",
                "stats": {"score": 80.32, "H": None, "B": 0, "win": 0}}],
    "breakdown": [{"label": "テスト項目", "points": 8}],
    "bank_adjustment": 0, "selection_reason": "テスト用の採用理由",
    "private_note": "画面に出してはいけない情報",
}
CARD = FORMAL | {"analysis": ANALYSIS}


class UI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(executable_path=os.environ.get("CHROMIUM") or shutil.which("chromium"))

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def open_app(self, races=None, code=None, width=1280, analysis=False, *,
                 day="2026-12-05", emulator_reader=None, history_reader=None, statistics=False, statistics_policy=None, admin_bridge=None, solo_auth_time=None, user="test-viewer", production_admin=None, research=False):
        origin = "http://localhost:8370/" if admin_bridge else APP
        context = self.browser.new_context(viewport={"width": width, "height": 900})
        self.addCleanup(context.close)
        page = context.new_page()
        page.clock.set_fixed_time(datetime.fromisoformat(day + "T11:00:00+09:00"))
        page.add_init_script("globalThis.fixture = " + json.dumps({"races": races, "code": code, "day": day, "emulator": bool(emulator_reader), "history": bool(history_reader), "soloAuthTime": solo_auth_time,
                                                                "user": None if admin_bridge else user}))

        def route_app(route):
            name = route.request.url.removeprefix(origin) or "index.html"
            if name == "auth-config.json":
                config = {"firebase": {"apiKey": "test"}, "adminUid": "test-admin"}
                if analysis:
                    config["publicAnalysisContract"] = "official_analysis_v1"
                if history_reader:
                    config["publicResultsContract"] = "official_results_v1"
                if statistics:
                    config["publicStatisticsContract"] = "official_statistics_v1"
                if statistics_policy is not None:
                    config["approvedVirtualPurchase"] = statistics_policy
                if research:
                    config["researchStatisticsContract"] = "research_stats_v1"
                if admin_bridge:
                    config["firebase"]["projectId"] = "demo-kr-analytics"
                    config["adminEmulator"] = True
                    if solo_auth_time is not None:
                        config["soloEmulatorRehearsal"] = True
                route.fulfill(json=config)
                return
            if emulator_reader and name == "emulator-test-read/" + day:
                route.fulfill(json=emulator_reader(day))
                return
            if history_reader and name.startswith("history-test-read/"):
                _, collection, requested_day = name.split("/")
                document = history_reader(collection, requested_day)
                if document is None:
                    route.fulfill(status=404)
                else:
                    route.fulfill(json=document)
                return
            if (admin_bridge or production_admin) and name.startswith("admin-test/"):
                try:
                    result = (admin_bridge or production_admin)(name.removeprefix("admin-test/"), route.request.post_data_json)
                except PermissionError:
                    route.fulfill(status=403)
                else:
                    route.fulfill(body=json.dumps(result), content_type="application/json")
                return
            path = HERE / name
            if not path.is_file() or not path.resolve().is_relative_to(HERE.resolve()):
                route.fulfill(status=404)
                return
            route.fulfill(path=path, content_type=mimetypes.guess_type(path)[0])

        modules = {"firebase-app.js": "export const initializeApp = cfg => cfg;",
                   "firebase-auth.js": AUTH, "firebase-firestore.js": FIRESTORE}
        context.route("**/*", lambda route: route.abort())
        context.route(origin + "**", route_app)
        context.route(FIREBASE + "*", lambda route: route.fulfill(
            body=modules[route.request.url.removeprefix(FIREBASE)],
            content_type="text/javascript", headers={"access-control-allow-origin": "*"}))
        page.goto(origin)
        return page

    def test_display_desktop_and_mobile(self):
        for width, name in [(1280, "desktop"), (768, "tablet"), (390, "mobile")]:
            with self.subTest(width=width):
                page = self.open_app([CARD], width=width, analysis=True)
                row = page.locator(".race-card")
                expect(row).to_have_count(1)
                expect(row.get_by_text("0", exact=True)).to_have_count(0)
                expect(row.get_by_role("img", name="A 評価スタンプ")).to_be_visible()
                expect(row).not_to_contain_text("09:00")
                expect(row).not_to_contain_text("09:05")
                expect(row).to_contain_text("10:40")
                self.assertTrue(page.locator(".banner").evaluate("(img) => img.complete && img.naturalWidth > 0"))
                self.assertTrue(page.evaluate("document.documentElement.scrollWidth === innerWidth"))
                if os.environ.get("KR_UI_CAPTURES"):
                    page.screenshot(path=Path(os.environ["KR_UI_CAPTURES"]) / f"{name}-fixture.png", full_page=True)
                expect(row.locator(".normalized-score").get_by_text("73.5", exact=True)).to_be_visible()
                expect(row.get_by_text("3連単", exact=True)).to_be_visible()
                row.get_by_role("button", name="詳細分析").click()
                detail = page.locator(".race-detail")
                expect(detail.get_by_role("heading", name="テスト開催場 6R 詳細分析")).to_be_focused()
                expect(detail.get_by_text("テスト用の採用理由")).to_be_visible()
                expect(detail.get_by_text("テスト項目")).to_be_visible()
                expect(detail.get_by_text("テスト選手")).to_be_visible()
                expect(detail.get_by_text("欠損", exact=True).first).to_be_visible()
                expect(detail.get_by_text("画面に出してはいけない情報")).to_have_count(0)
                self.assertTrue(page.evaluate("document.documentElement.scrollWidth === innerWidth"))
                if os.environ.get("KR_UI_CAPTURES"):
                    page.screenshot(path=Path(os.environ["KR_UI_CAPTURES"]) / f"{name}-detail-fixture.png", full_page=True)
                page.get_by_role("button", name="レース一覧に戻る").click()
                expect(row.get_by_role("button", name="詳細分析")).to_be_focused()
                page.locator("[data-race-settings] summary").first.click()
                page.get_by_role("button", name="ナイター", exact=True).click()
                expect(page.get_by_text("該当する時間帯の登録データなし")).to_be_visible()

    def test_rank_sort_and_back_preserve_filters(self):
        slower = CARD | {"venue_code": "45", "venue_name": "アテスト場", "race_number": 8, "scheduled_start_at": "2026-12-05T12:00:00+09:00",
                         "analysis": ANALYSIS | {"score_100": 91}}
        night = CARD | {"race_number": 9, "period": "night",
                        "scoring": FORMAL["scoring"] | {"rank":"B"}}
        page = self.open_app([CARD, slower, night], width=390, analysis=True)
        page.locator("[data-race-settings] summary").first.click()
        page.locator('[data-period-index="1"]').click()
        expect(page.locator('[data-rank-filter="A"]')).to_contain_text("2件")
        expect(page.locator('[data-rank-filter="B"]')).to_contain_text("0件")
        page.locator('[data-rank-filter="A"]').click()
        expect(page.locator(".race-card").first).to_contain_text("6R")
        page.locator('[data-race-order]').select_option("venue")
        expect(page.locator(".race-card").first).to_contain_text("8R")
        page.locator('[data-race-order]').select_option("score")
        expect(page.locator(".race-card").first).to_contain_text("8R")
        page.locator("[data-race]").first.click()
        page.locator("[data-race-back]").click()
        expect(page.locator('[data-rank-filter="A"]')).to_have_attribute("aria-pressed", "true")
        expect(page.locator('[data-race-order]')).to_have_value("score")
        expect(page.locator(".race-card").first).to_contain_text("8R")
        expect(page.locator('[data-rank-filter="unscored"]')).to_have_count(0)

    def test_race_date_cache_refresh_and_saved_preferences(self):
        calls = []
        def read(collection, day):
            calls.append((collection, day))
            if collection == "kr_analytics_daily_v1":
                return dict(schema_version="1", publication_status="approved_official_v1",
                            race_date=day, races=[CARD])
            return None
        page = self.open_app(analysis=True, history_reader=read)
        expect(page.locator(".race-card")).to_have_count(1)
        page.locator('[data-rank-filter="A"]').click()
        page.locator('[data-race-day="-1"]').click()
        expect(page.get_by_label("開催日")).to_have_value("2026-12-04")
        expect(page.locator(".race-card")).to_have_count(1)
        page.locator('[data-race-day="1"]').click()
        expect(page.locator(".race-card")).to_have_count(1)
        self.assertEqual(calls.count(("kr_analytics_daily_v1","2026-12-05")),1)
        page.locator('[data-race-day="refresh"]').click()
        expect(page.locator(".race-card")).to_have_count(1)
        self.assertEqual(calls.count(("kr_analytics_daily_v1","2026-12-05")),2)
        page.reload()
        expect(page.locator('[data-rank-filter="A"]')).to_have_attribute("aria-pressed","true")
        self.assertEqual(page.evaluate("JSON.parse(localStorage.getItem('kr-race-filters-v1'))"),
                         {"rank":"A","tab":0,"order":"start"})

    def test_back_data_period_navigation_and_access(self):
        for width, name in [(1280, "desktop"), (768, "tablet"), (390, "mobile")]:
            calls = []
            def read(collection, day):
                calls.append((collection, day))
                if collection == "kr_analytics_daily_v1" and day == "2026-12-05":
                    model = {"name":"challenge", "version":"3.0"}
                    card = CARD | {"analysis":ANALYSIS | {"model":model,
                        "tickets":[{"kind":"ワイド","cars":[1,3]}]}}
                    return dict(schema_version="1", publication_status="approved_official_v1",
                                race_date=day, races=[card])
                return None
            page = self.open_app(width=width, analysis=True, statistics=True, history_reader=read)
            expect(page.locator('#nav').get_by_text("個別レース検証")).to_have_count(0)
            page.locator('#nav').get_by_text("BACK DATA").click()
            expect(page.locator(".back-card")).to_have_count(1)
            expect(page.locator(".back-card.rank-a")).to_contain_text("対象レース数1")
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth === innerWidth"))
            if os.environ.get("KR_UI_CAPTURES"):
                page.screenshot(path=Path(os.environ["KR_UI_CAPTURES"]) / f"{name}-back-data-fixture.png",
                                full_page=True)
            page.locator('[data-back-move="-1"]').click()
            expect(page.get_by_text("この期間の対象データなし")).to_be_visible()
            page.locator('[data-back-move="1"]').click()
            expect(page.locator(".back-card.rank-a")).to_contain_text("対象レース数1")
            self.assertEqual(calls.count(("kr_analytics_results_v1", "2026-12-05")), 1)
            page.locator('[data-back-period="month"]').click()
            expect(page.get_by_text("2026-12-01 〜 2026-12-31")).to_be_visible()
            expect(page.locator(".back-card")).to_have_count(1)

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
        # Viewers list SS/S/A/B only (approved 2026-12-07); unscored and missing races stay for admins.
        expect(page.get_by_text("該当する時間帯の登録データなし")).to_be_visible()
        expect(page.locator(".race-card")).to_have_count(0)
        expect(page.get_by_text("98", exact=True)).to_have_count(0)

    def test_approved_data_gate_and_missing_conversion(self):
        page = self.open_app([CARD])
        page.locator(".race-open").click()
        expect(page.get_by_text("公開用の詳細分析データ未登録")).to_be_visible()
        expect(page.get_by_text("テスト採用モデル", exact=False)).to_have_count(0)
        invalid = CARD | {"race_number": 7, "analysis": ANALYSIS | {"score_100": None}}
        draft = CARD | {"race_number": 8, "analysis": ANALYSIS | {"publication_status": "draft"}}
        page = self.open_app([invalid, draft], analysis=True)
        expect(page.locator(".race-card").nth(0)).to_contain_text("100点換算欠損")
        expect(page.locator(".race-card").nth(1)).not_to_contain_text("テスト採用モデル")

    def test_car_palette_and_all_stamp_assets(self):
        races = [CARD | {"race_number": index, "scoring": FORMAL["scoring"] | {"rank": rank}}
                 for index, rank in enumerate(("SS", "S", "A", "B"), start=1)]
        page = self.open_app(races, analysis=True)
        for rank in ("SS", "S", "A", "B"):
            img = page.get_by_role("img", name=f"{rank} 評価スタンプ", exact=True)
            expect(img).to_be_visible()
            expect(img).to_have_js_property("complete", True)
            self.assertGreater(img.evaluate("(node) => node.naturalWidth"), 0)
        page.locator(".race-open").first.click()
        expected = ["rgb(255, 255, 255)", "rgb(17, 17, 17)", "rgb(191, 32, 44)",
                    "rgb(23, 87, 174)", "rgb(242, 209, 65)", "rgb(22, 128, 68)",
                    "rgb(242, 134, 49)", "rgb(243, 163, 192)", "rgb(100, 43, 147)"]
        for n, color in enumerate(expected, start=1):
            expect(page.locator(f".race-detail .car-{n}").first).to_have_css("background-color", color)
        page.get_by_role("button", name="レース分析に戻る").click()
        expect(page.locator(".race-card")).to_have_count(4)

    def test_anonymous_sees_only_the_login_gate(self):
        page = self.open_app([CARD], analysis=True, user=None)
        expect(page.get_by_text("招待制の研究アプリです")).to_be_visible()
        expect(page.locator(".race-card")).to_have_count(0)
        expect(page.get_by_text("本日の開催", exact=True)).to_have_count(0)
        page.locator("#content").get_by_role("button", name="ログイン", exact=True).click()
        page.locator("#email").fill("invited@example.test")
        page.locator("#password").fill("stub-password")
        page.locator("#loginForm button[type=submit]").click()
        expect(page.locator(".race-card")).to_have_count(1)
        expect(page.locator("#switchMode")).to_be_hidden()
        page.locator("#account-menu summary").click()
        page.locator("#mode").click()
        expect(page.locator(".race-card")).to_have_count(0)
        expect(page.get_by_text("招待制の研究アプリです")).to_be_visible()

    def test_viewer_admin_navigation_and_banner(self):
        page = self.open_app(user=None)
        nav = page.locator("#nav")
        expect(nav.get_by_role("button", name="管理", exact=True)).to_have_count(0)
        page.locator("#content").get_by_role("button", name="ログイン", exact=True).click()
        expect(page.locator("#login")).to_be_visible()
        page.locator("#email").fill("viewer@example.test")
        page.locator("#password").fill("stub-password")
        page.locator("#loginForm button[type=submit]").click()
        expect(page.locator("#authStatus")).to_have_text("閲覧権限がありません（招待制）。")
        page.locator("#email").fill("administrator@example.test")
        page.locator("#password").fill("stub-password")
        page.locator("#loginForm button[type=submit]").click()
        expect(nav.get_by_role("button", name="管理", exact=True)).to_be_visible()
        nav.get_by_role("button", name="管理", exact=True).click()
        page.locator(".banner").click()
        expect(page.locator("#race-date-form")).to_be_visible()
        expect(page.locator("#account-menu")).to_be_hidden()
        nav.get_by_role("button", name="管理", exact=True).click()
        page.locator("#account-menu summary").click()
        page.locator("#switchMode").click()
        expect(nav.get_by_role("button", name="管理", exact=True)).to_have_count(0)
        page.locator("#switchMode").click()
        expect(nav.get_by_role("button", name="管理", exact=True)).to_be_visible()
        nav.get_by_role("button", name="管理", exact=True).click()
        page.locator("#mode").click()
        expect(nav.get_by_role("button", name="管理", exact=True)).to_have_count(0)

    def test_production_admin_reads_run_records_read_only(self):
        """Production (no Emulator): the administrator reads kr_admin_v1 and the pages show the stored runs."""
        run = {"run_id": "1-1", "label": "morning", "mode": "prerace", "target_date": "2026-12-05",
               "started_at": "2026-12-04T22:20:00Z", "finished_at": "2026-12-04T22:50:00Z", "seconds": 1800,
               "result": "ok", "collection": {"target_races": 20, "saved": 20, "failed": 0, "success_rate": 1},
               "scoring": {"scored": 18, "unscored": 2, "ranks": {"SS": 0, "S": 1, "A": 1, "B": 2, "ランク外": 14}},
               "results": None, "errors": [], "schedule_enabled": False,
               "stages": [{"stage": "collect", "state": "ok", "started_at": "2026-12-04T22:21:00Z",
                           "finished_at": "2026-12-04T22:23:00Z", "seconds": 120}],
               "firebase": {"status": "connected", "bank_versions_read": "ok"},
               "versions": {"scoring": "3.0", "bank_used": {"2026-12-men": 18}, "bank_available": ["2026-12"]}}
        stored = {"schema": "operations_v1", "updated_at": "2026-12-04T22:51:00Z", "runs": [run]}
        reads, writes = [], []

        def bridge(path, body):
            if body is not None:
                writes.append(path)
                raise PermissionError
            reads.append(path)
            if path == "kr_admin_v1/operations":
                return {"payload": json.dumps(stored, ensure_ascii=False), "sha256": "x"}
            if path.endswith("/proposals"):
                return []
            return None

        page = self.open_app([CARD], analysis=True, user="test-admin", production_admin=bridge)
        nav = page.locator("#nav")
        nav.get_by_role("button", name="管理", exact=True).click()
        content = page.locator("#content")
        expect(content.get_by_role("heading",name="運用状況")).to_be_visible()
        content.get_by_text("次回予定・接続状況",exact=True).click()
        content.get_by_text("処理件数・所要時間",exact=True).click()
        expect(content).to_contain_text("自動スケジュール：日次 無効")
        expect(content.locator("tr", has_text="収集対象レース数")).to_contain_text("20")
        expect(content.locator("tr", has_text="ランク別 ランク外")).to_contain_text("14")
        expect(content.locator("form.admin-register")).to_have_count(0)
        content.get_by_role("button", name="履歴", exact=True).click()
        expect(content.get_by_role("heading", name="タスク管理")).to_be_visible()
        expect(content.locator("tr", has_text="朝（モーニング・デイ）")).to_contain_text("2026-12-05")
        expect(content).not_to_contain_text("データ未接続")
        content.get_by_role("button", name="設定", exact=True).click()
        expect(content.locator("tr", has_text="採点バージョン")).to_contain_text("Ver.3.0")
        expect(content.locator("tr", has_text="KR_DAILY_SCHEDULE_ENABLED")).to_contain_text("無効")
        self.assertIn("kr_admin_v1/operations", reads)
        self.assertEqual(writes, [])

    def test_back_data_research_view_is_separate_and_labeled(self):
        def row(cond, rank, kind, hits, returned):
            return ["2026-12-05", cond, rank, "a12_escape", kind, 1, 1, hits, returned]
        rows = [r for cond in ("timeline", "100", "75", "50", "25") for r in (row(cond, "B", "ワイド", 1, 250), row(cond, "B", "2車複", 0, 0))]
        rows += [row("0", "ランク外", "ワイド", 1, 150), row("0", "ランク外", "2車複", 1, 400)]
        document = {"schema_version": "kr_research_backdata_v1", "month": "2026-12",
                    "label": "研究用・遡及採点（発走後取得）", "generated_at": "2026-12-13T18:30:00+09:00",
                    "stakes": {"SS": 2000, "S": 2000, "A": 1000, "B": 500}, "rows": rows,
                    "coverage": [["2026-12-05", 10, 70, 9, 1, 10, 6, 2, 1, 1]],
                    "notes": {"bank": "バンク版の注記", "policy": "現行条件の注記"}}
        text = json.dumps(document, ensure_ascii=False, sort_keys=True)
        stored = {"payload": text, "sha256": hashlib.sha256(text.encode()).hexdigest()}
        reads, writes = [], []

        def bridge(path, body):
            if body is not None:
                writes.append(path)
                raise PermissionError
            reads.append(path)
            if path == "kr_admin_v1/research_stats/months/2026-12":
                return stored
            if path == "kr_admin_v1/operations" or path.endswith("/proposals"):
                return [] if path.endswith("/proposals") else None
            return None

        page = self.open_app(analysis=True, statistics=True, history_reader=lambda c, d: None, user="test-admin",
                             production_admin=bridge, research=True)
        page.locator("#nav").get_by_text("BACK DATA").click()
        content = page.locator("#content")
        expect(content.locator('[data-back-source="official"]')).to_have_attribute("aria-pressed", "true")
        expect(content).not_to_contain_text("研究データ（事後取得・遡及採点）")
        content.locator('[data-back-source="research"]').click()
        expect(content.locator(".research-notice")).to_contain_text("発走後に取得")
        expect(content.locator(".research-notice")).to_contain_text("正式運用成績とは合算していません")
        expect(content.locator(".back-card")).to_have_count(5)
        expect(content.locator(".back-card.rank-b")).to_contain_text("対象レース数1")
        expect(content.locator(".back-card.rank-b")).to_contain_text("50.0%")
        expect(content).to_contain_text("採点可能率（全レース）")
        expect(content.locator("tr", has_text="100%")).to_contain_text("125.0%")
        expect(content.locator("tr", has_text="時系列制約あり")).to_contain_text("125.0%")
        expect(content.locator("[data-research-condition]")).to_have_value("timeline")
        expect(content).not_to_contain_text("2026-12版のバンク特性を研究専用として全レースへ適用した参考値")
        expect(content.locator("tr", has_text="A級1・2班 逃げ")).to_contain_text("1")
        content.locator("[data-research-purchase]").select_option("policy")
        expect(content.locator(".back-card.rank-b")).to_contain_text("1,000円")
        content.locator("[data-research-condition]").select_option("0")
        expect(content).to_contain_text("2026-12版のバンク特性を研究専用として全レースへ適用した参考値")
        expect(content.locator(".back-card.rank-b")).to_contain_text("対象レース数0")
        expect(content.locator(".back-card.rank-outside")).to_contain_text("対象レース数1")
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth === innerWidth"))
        content.locator('[data-back-period="month"]').click()
        expect(content.get_by_text("2026-12-01 〜 2026-12-31")).to_be_visible()
        content.locator('[data-back-move="-1"]').click()
        expect(content).to_contain_text("この期間の研究データなし")
        content.locator('[data-back-source="official"]').click()
        expect(content.locator(".back-card")).to_have_count(0)
        expect(content).not_to_contain_text("研究データ（事後取得・遡及採点）")
        self.assertIn("kr_admin_v1/research_stats/months/2026-12", reads)
        self.assertTrue(all(p.startswith("kr_admin_v1/research_stats/months/") or p.startswith("kr_admin_v1/operations")
                            or p.endswith("/proposals") for p in reads if p.startswith("kr_admin_v1/research")))
        self.assertEqual(writes, [])

    def test_research_view_needs_configuration_and_administrator(self):
        page = self.open_app(analysis=True, statistics=True, history_reader=lambda c, d: None, research=False,
                             user="test-admin", production_admin=lambda path, body: None)
        page.locator("#nav").get_by_text("BACK DATA").click()
        expect(page.locator("[data-back-source]")).to_have_count(0)
        page = self.open_app(analysis=True, statistics=True, history_reader=lambda c, d: None, research=True)
        page.locator("#nav").get_by_text("BACK DATA").click()
        expect(page.get_by_text("この期間の対象データなし")).to_be_visible()
        expect(page.locator("[data-back-source]")).to_have_count(0)


if __name__ == "__main__":
    unittest.main()
