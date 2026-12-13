"""Firestore Emulator authorization, audit workflow and browser rendering."""
import base64
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen

from emulator_test import request, user_token
from publish_official import DB, PROJECT, Emulator, unwire, wire

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ui_test

OPS = "kr_admin_v1/operations"
SHA = "a" * 64
PREVIOUS = "b" * 64
REPORT = {
    "stages": {"collect": {"status": "success", "processed": 3, "success": 3, "failed": 0, "seconds": 2},
               "validate": {"status": "failed", "processed": 3, "success": 2, "failed": 1}},
    "issues": [{"kind": k, "stage": "validate", "ref": f"race-{i}", "retry": i == 0}
               for i, k in enumerate(("missing", "duplicate", "unlinked", "unscored"))],
    "errors": [{"code": "timeout", "stage": "validate", "ref": "race-0", "retry": True,
                "raw": "raw-secret-like-value"}],
    "storage": [{"area": "archive", "count": 3, "bytes": 4096, "growth_bytes": 0, "basis": "estimated"}],
    "connections": {"scoring": "blocked", "publication": "disconnected"},
}


class Reviewer(Emulator):
    def __init__(self, uid, privileged=True):
        super().__init__()
        self.uid, self.privileged = uid, privileged

    def token(self):
        first, second, last = user_token().split(".")
        claims = json.loads(base64.urlsafe_b64decode(second + "=" * (-len(second) % 4)))
        claims.update(sub=self.uid, user_id=self.uid, kr_admin=self.privileged)
        payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
        return ".".join((first, payload, last))

    def send(self, path, row, timestamp, exists=False):
        return self.request(":commit", {"writes": [{
            "update": {"name": f"{DB}/documents/{path}", "fields": wire(row)["mapValue"]["fields"]},
            "currentDocument": {"exists": exists},
            "updateTransforms": [{"fieldPath": timestamp, "setToServerValue": "REQUEST_TIME"}],
        }]})[0]

    def bridge(self, path, row):
        if row is not None:
            timestamp = "submitted_at" if "/proposals/" in path else "approved_at"
            row.pop(timestamp, None)
            if self.send(path, row, timestamp) != 200:
                raise PermissionError
            return None
        status, record = self.request("/" + path)
        if status == 404:
            return None
        if status != 200:
            raise PermissionError
        if path.endswith("/proposals"):
            return [{"id": doc["name"].rsplit("/", 1)[-1],
                     "data": unwire({"mapValue": {"fields": doc["fields"]}})}
                    for doc in record.get("documents", [])]
        return unwire({"mapValue": {"fields": record["fields"]}})


def proposal(series, version, uid="test-admin", *, corrections=False):
    shared = {"series": series, "version": version, "evidence_sha256": SHA, "submitted_by": uid}
    return shared | ({"previous_sha256": PREVIOUS} if corrections else {
        "stakes": {"wide": 100, "quinella": 200, "exacta": 100},
    })


class AdminTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert request(OPS, "PATCH", REPORT, token="owner") == 200

    def setUp(self):
        self.author = Reviewer("test-admin")
        self.reviewer = Reviewer("test-reviewer")

    def test_admin_server_access_and_public_isolation(self):
        self.assertEqual(self.author.request("/" + OPS)[0], 200)
        self.assertEqual(request(OPS), 403)
        self.assertEqual(Reviewer("test-admin", False).request("/" + OPS)[0], 403)
        self.assertEqual(request("kr_admin_v1/policies/proposals"), 403)
        self.assertEqual(self.author.send(OPS, {"status": "success"}, "updated_at", True), 403)
        self.assertEqual(self.author.send("kr_analytics_daily_v1/2026-11-30", {}, "updated_at"), 403)
        self.assertEqual(self.author.send("kr_analytics_results_v1/2026-11-30", {}, "updated_at"), 403)

    def test_auth_emulator_issued_tokens_enforce_admin_claim(self):
        if os.environ.get("FIREBASE_AUTH_EMULATOR_HOST") != "127.0.0.1:9199":
            self.fail("Expected the isolated Auth Emulator")
        endpoint = "http://127.0.0.1:9199/identitytoolkit.googleapis.com/v1/"
        def auth_call(path, body, owner=False):
            headers = {"Content-Type": "application/json"}
            if owner:
                headers["Authorization"] = "Bearer owner"
            with urlopen(Request(endpoint + path, json.dumps(body).encode(), headers), timeout=5) as response:
                return json.load(response)
        credential = {"email": "verified-reviewer@example.test", "password": "demo-password-only",
                      "returnSecureToken": True}
        ordinary = auth_call("accounts:signUp?key=demo", credential)
        with patch.object(self.reviewer, "token", return_value=ordinary["idToken"]):
            self.assertEqual(self.reviewer.request("/" + OPS)[0], 403)
        auth_call(f"projects/{PROJECT}/accounts:update",
                  {"localId": ordinary["localId"], "customAttributes": '{"kr_admin":true}'}, owner=True)
        approved = auth_call("accounts:signInWithPassword?key=demo", credential)
        with patch.object(self.reviewer, "token", return_value=approved["idToken"]):
            self.assertEqual(self.reviewer.request("/" + OPS)[0], 200)

    def test_result_proposal_approval_are_immutable_and_sequenced(self):
        series = "2026-11-30_28_06"
        props = "kr_admin_v1/corrections/proposals/"
        approvals = "kr_admin_v1/corrections/approvals/"
        first = proposal(series, 2, corrections=True)
        second = proposal(series, 3, corrections=True) | {"previous_sha256": SHA, "evidence_sha256": "c"*64}
        self.assertEqual(self.author.send(props+series+"--2", first, "submitted_at"), 200)
        self.assertEqual(self.author.send(props+series+"--3", second, "submitted_at"), 403)
        self.assertEqual(self.author.send(approvals+series+"--2", {"approved_by":"test-admin"}, "approved_at"), 403)
        self.assertEqual(self.reviewer.send(approvals+series+"--2", {"approved_by":"test-reviewer"}, "approved_at"), 200)
        self.assertEqual(self.author.send(props+series+"--3", second | {"previous_sha256": PREVIOUS}, "submitted_at"), 403)
        self.assertEqual(self.author.send(props+series+"--3", second, "submitted_at"), 200)
        self.assertEqual(self.author.send(props+series+"--2", first, "submitted_at", True), 403)
        self.assertEqual(self.reviewer.send(approvals+series+"--2", {"approved_by":"test-reviewer"}, "approved_at", True), 403)
        self.assertEqual(self.author.bridge(props+series+"--2", None)["evidence_sha256"], SHA)

    def test_policy_rejects_invalid_stakes_and_forged_actors(self):
        props = "kr_admin_v1/policies/proposals/"
        approvals = "kr_admin_v1/policies/approvals/"
        data = proposal("rules-test", 1)
        self.assertEqual(self.author.send(props+"rules-test--1", data | {"submitted_by":"other"}, "submitted_at"), 403)
        self.assertEqual(self.author.send(props+"rules-test--1", data | {"stakes":{"wide":0}}, "submitted_at"), 403)
        self.assertEqual(self.author.send(props+"rules-test--1", data, "submitted_at"), 200)
        self.assertEqual(self.author.send(approvals+"rules-test--1", {"approved_by":"test-reviewer"}, "approved_at"), 403)
        self.assertEqual(self.reviewer.send(approvals+"rules-test--1", {"approved_by":"test-reviewer"}, "approved_at"), 200)
        self.assertEqual(self.author.send(props+"rules-test--2", proposal("rules-test",2), "submitted_at"), 200)
        self.assertEqual(self.author.bridge(props+"rules-test--1", None)["stakes"]["quinella"], 200)

    def test_emulator_dashboard_render_and_modes(self):
        ui_test.UI.setUpClass()
        try:
            for width, name in [(1280,"desktop"),(390,"mobile")]:
                with self.subTest(width=width):
                    case = ui_test.UI()
                    try:
                        page = case.open_app(width=width, admin_bridge=self.author.bridge)
                        expect = ui_test.expect
                        nav = page.locator("#nav")
                        expect(nav.get_by_role("button", name="管理", exact=True)).to_have_count(0)
                        page.locator("#content").get_by_role("button", name="ログイン", exact=True).click()
                        page.locator("#email").fill("administrator@example.test")
                        page.locator("#password").fill("stub-password")
                        page.locator("#loginForm button[type=submit]").click()
                        nav.get_by_role("button", name="管理", exact=True).click()
                        expect(page.get_by_role("heading", name="管理者ダッシュボード")).to_be_visible()
                        expect(page.get_by_text("タイムアウト", exact=True)).to_be_visible()
                        expect(page.get_by_text("推計", exact=True)).to_be_visible()
                        expect(page.get_by_text("4096", exact=True)).to_be_visible()
                        expect(page.get_by_text("未取得", exact=True).first).to_be_visible()
                        expect(page.get_by_text("raw-secret-like-value")).to_have_count(0)
                        page.get_by_text("欠損（1件）", exact=True).click()
                        expect(page.get_by_text("race-0", exact=True).first).to_be_visible()
                        self.assertTrue(page.evaluate("document.documentElement.scrollWidth === innerWidth"))
                        if os.environ.get("KR_UI_CAPTURES"):
                            page.screenshot(path=Path(os.environ["KR_UI_CAPTURES"])/f"{name}-admin.png", full_page=True)
                        page.get_by_role("button", name="レース分析に戻る").click()
                        expect(page.locator("#race-date-form")).to_be_visible()
                        nav.get_by_role("button", name="管理", exact=True).click()
                        page.locator("#account-menu summary").click()
                        page.locator("#switchMode").click()
                        expect(nav.get_by_role("button", name="管理", exact=True)).to_have_count(0)
                        expect(page.get_by_text("タイムアウト")).to_have_count(0)
                        page.locator("#switchMode").click()
                        expect(nav.get_by_role("button", name="管理", exact=True)).to_be_visible()
                    finally:
                        case.doCleanups()
        finally:
            ui_test.UI.tearDownClass()

    def test_browser_submits_proposal_then_second_admin_approves(self):
        ui_test.UI.setUpClass()
        try:
            def login(user, email):
                case = ui_test.UI()
                self.addCleanup(case.doCleanups)
                page = case.open_app(admin_bridge=user.bridge)
                page.locator("#content").get_by_role("button", name="ログイン", exact=True).click()
                page.locator("#email").fill(email)
                page.locator("#password").fill("stub-password")
                page.locator("#loginForm button[type=submit]").click()
                page.locator("#nav").get_by_role("button", name="管理", exact=True).click()
                ui_test.expect(page.get_by_text("エラー履歴", exact=True)).to_be_visible()
                return page
            page = login(self.author, "administrator@example.test")
            form = page.locator('form[data-ledger="policies"]')
            for name, value in {"series":"browser-review","version":"1","evidence_sha256":SHA,
                                "wide":"100","quinella":"200","exacta":"100"}.items():
                form.locator(f'[name="{name}"]').fill(value)
            page.once("dialog", lambda dialog: dialog.dismiss())
            form.get_by_role("button", name="申請を登録").click()
            self.assertIsNone(self.author.bridge("kr_admin_v1/policies/proposals/browser-review--1", None))
            page.once("dialog", lambda dialog: dialog.accept())
            form.get_by_role("button", name="申請を登録").click()
            ui_test.expect(page.get_by_text("申請を登録しました。", exact=True)).to_be_visible()
            self.assertEqual(page.locator('[data-admin-approve="browser-review--1"]').count(), 0)
            second = login(self.reviewer, "reviewer@example.test")
            second.once("dialog", lambda dialog: dialog.accept())
            second.locator('[data-admin-approve="browser-review--1"]').click()
            ui_test.expect(second.get_by_text("承認を記録しました。", exact=True)).to_be_visible()
            self.assertEqual(self.reviewer.bridge("kr_admin_v1/policies/approvals/browser-review--1", None)
                             ["approved_by"], "test-reviewer")
        finally:
            self.doCleanups()
            ui_test.UI.tearDownClass()


if __name__ == "__main__":
    unittest.main()
