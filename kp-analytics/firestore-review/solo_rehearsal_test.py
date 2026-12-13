"""Server-enforced local-only solo rehearsal and existing reflection integration."""
import base64
from datetime import timedelta
import json
import time
import unittest

from admin_test import Reviewer
from emulator_test import request
from publish_official import DB, PUBLIC, utc_now, wire
from publish_results import ResultStore
from reflect_admin import ReflectionStore, digest, paths, prepare, recalculation, reflect
from results_test import DAY, export, fixture, previous_race, project, read, ui_test


class SoloAuth(Reviewer):
    def __init__(self, *, age=0, solo=True):
        super().__init__("solo-author")
        self.auth_time = int(time.time()) - age
        self.solo = solo

    def token(self):
        header, payload, signature = super().token().split(".")
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        claims["auth_time"] = self.auth_time
        claims["kr_solo_rehearsal"] = self.solo
        payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
        return ".".join((header, payload, signature))


class DemoOwner(ReflectionStore):
    def token(self):
        return "owner"


def permit(kind, id, *, elapsed=0):
    now = utc_now()
    fields = wire({"enabled": True, "uid": "solo-author"})["mapValue"]["fields"]
    fields.update(not_before=wire((now-timedelta(seconds=4)).isoformat(), timestamp=True),
                  expires_at=wire((now+timedelta(seconds=elapsed)).isoformat(), timestamp=True))
    code, _ = DemoOwner().request(":commit", {"writes": [{
        "update": {"name": f"{DB}/documents/kr_admin_v1/{kind}/solo_permits/{id}", "fields": fields},
    }]})
    if code != 200:
        raise RuntimeError(f"Cannot provision emulator-only permit: {code}")


def approval(author, kind, id, evidence, old=None):
    return {"approved_by": "solo-author", "reason": "continuity_drill", "mode": "solo_rehearsal",
            "confirmation": f"SOLO_EMULATOR {kind}/{id}", "previous_sha256": old,
            "proposal_sha256": evidence, "auth_time": author.auth_time}


class SoloRehearsal(unittest.TestCase):
    def test_declines_default_stale_missing_claim_and_missing_confirmation(self):
        kind, id, evidence = "policies", "solo-gates--1", "7"*64
        prefix = f"kr_admin_v1/{kind}"
        author = SoloAuth()
        self.assertEqual(author.send(f"{prefix}/proposals/{id}", {
            "series": "solo-gates", "version": 1, "evidence_sha256": evidence, "submitted_by": "solo-author",
            "stakes": {"wide": 100, "quinella": 200, "exacta": 100},
        }, "submitted_at"), 200)
        regular = f"{prefix}/approvals/{id}"
        path = f"{prefix}/solo_approvals/{id}"
        self.assertEqual(author.send(regular, {"approved_by": "solo-author"}, "approved_at"), 403)
        row = approval(author, kind, id, evidence)
        self.assertEqual(author.send(path, row, "approved_at"), 403)
        permit(kind, id, elapsed=-1)
        self.assertEqual(author.send(path, row, "approved_at"), 403)
        permit(kind, id, elapsed=120)
        stale = SoloAuth(age=180)
        self.assertEqual(stale.send(path, approval(stale, kind, id, evidence), "approved_at"), 403)
        denied = SoloAuth(solo=False)
        self.assertEqual(denied.send(path, approval(denied, kind, id, evidence), "approved_at"), 403)
        self.assertEqual(author.send(path, row | {"reason": "other"}, "approved_at"), 403)
        self.assertEqual(author.send(path, row | {"confirmation": "wrong"}, "approved_at"), 403)
        self.assertEqual(author.send(path, row, "approved_at"), 200)
        self.assertEqual(author.send(path, row, "approved_at", True), 403)
        reviewer = Reviewer("another-solo-reviewer")
        self.assertEqual(reviewer.send(regular, {"approved_by": "another-solo-reviewer"}, "approved_at"), 403)
        self.assertEqual(request(path), 403)
        self.assertEqual(request(f"{prefix}/solo_permits/{id}"), 403)
        with self.assertRaisesRegex(ValueError, "cannot read"):
            prepare(ReflectionStore(), kind, "solo-gates", "apply", 1)

    def test_browser_confirmation_requires_reason_and_reauthentication(self):
        kind, identity, evidence = "policies", "solo-browser--1", "8"*64
        author = SoloAuth()
        prefix = f"kr_admin_v1/{kind}"
        self.assertEqual(author.send(f"{prefix}/proposals/{identity}", {
            "series": "solo-browser", "version": 1, "evidence_sha256": evidence, "submitted_by": "solo-author",
            "stakes": {"wide": 100, "quinella": 200, "exacta": 100},
        }, "submitted_at"), 200)
        permit(kind, identity, elapsed=120)
        ui_test.UI.setUpClass()
        case = ui_test.UI()
        try:
            page = case.open_app(admin_bridge=author.bridge, solo_auth_time=author.auth_time)
            page.locator("#content").get_by_role("button", name="ログイン", exact=True).click()
            page.locator("#email").fill("solo@example.test")
            page.locator("#password").fill("stub-password")
            page.locator("#loginForm button[type=submit]").click()
            page.locator("#nav").get_by_role("button", name="管理", exact=True).click()
            page.locator(f'button[data-admin-solo="{identity}"]').click()
            dialog = page.locator("#solo-confirm")
            ui_test.expect(dialog).to_be_visible()
            ui_test.expect(dialog.locator("#solo-preview")).to_contain_text("二車複 200")
            dialog.locator('[name="reason"]').select_option("continuity_drill")
            dialog.locator('[name="confirmation"]').fill(f"SOLO_EMULATOR {kind}/{identity}")
            dialog.locator('[name="password"]').fill("wrong-password")
            dialog.get_by_role("button", name="再認証して隔離承認").click()
            ui_test.expect(dialog.locator("#solo-message")).to_have_text("再認証または隔離承認が拒否されました。")
            self.assertEqual(author.request(f"/{prefix}/solo_approvals/{identity}")[0], 404)
            ui_test.expect(dialog.locator('[name="password"]')).to_have_value("")
            dialog.locator('[name="password"]').fill("stub-password")
            dialog.get_by_role("button", name="再認証して隔離承認").click()
            ui_test.expect(page.get_by_text("隔離承認を記録しました。", exact=True)).to_be_visible()
            self.assertEqual(author.bridge(f"{prefix}/solo_approvals/{identity}", None)["reason"], "continuity_drill")
        finally:
            case.doCleanups()
            ui_test.UI.tearDownClass()

    def test_correction_recalculates_and_rolls_back_without_public_mutation(self):
        day = "2026-11-23"
        series, kind = f"{day}_28_06", "corrections"
        identity = f"{series}--2"
        store = ReflectionStore()
        result_store = ResultStore()
        raw = fixture(day=day)
        _, baseline = project(raw, utc_now())
        self.assertEqual(result_store.append(day, baseline), "saved")
        before = read(result_store, day)
        pre_race = previous_race(6)
        pre_race["analysis"].pop("private_note", None)
        for name in ("scheduled_start_at", "captured_at"):
            pre_race[name] = pre_race[name].replace(DAY, day)
        pre_race["scoring"]["scored_at"] = pre_race["scoring"]["scored_at"].replace(DAY, day)
        public = {"schema_version": "1", "race_date": day, "publication_status": "approved_official_v1",
                  "races": [pre_race]}
        self.assertEqual(request(f"{PUBLIC}/{day}", "PATCH", public, token="owner"), 200)
        score = store.read(f"{PUBLIC}/{day}")[0]

        raw["payout"][0]["combination"] = "2=3"
        artifact, proof = export(raw)
        old_hash = digest(baseline)
        prefix = f"kr_admin_v1/{kind}"
        author = SoloAuth()
        self.assertEqual(author.send(f"{prefix}/proposals/{identity}", {
            "series": series, "version": 2, "previous_sha256": old_hash,
            "evidence_sha256": proof, "submitted_by": "solo-author",
        }, "submitted_at"), 200)
        permit(kind, identity, elapsed=120)
        row = approval(author, kind, identity, proof, old_hash)
        self.assertEqual(author.send(f"{prefix}/solo_approvals/{identity}", row, "approved_at"), 200)
        change = prepare(store, kind, series, "apply", 2, artifact, solo_rehearsal=True)
        self.assertEqual(change["approval_reason"], "continuity_drill")
        self.assertEqual((change["before"]["version"], change["after"]["version"]), (1, 2))
        with self.assertRaisesRegex(ValueError, "differs"):
            reflect(store, change, "0"*64)
        reflect(store, change, digest(change))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            prepare(store, kind, series, "apply", 2, artifact, solo_rehearsal=True)
        report = recalculation(store, series)
        self.assertEqual((report["active_revision"], report["before"]["overall"]["hits"],
                          report["after"]["overall"]["hits"]), (2, 1, 0))
        _, audit = paths(kind, series)
        saved = store.read(f"{audit}/{digest(change)}")[0]
        self.assertEqual((saved["approval_mode"], saved["approval_reason"], saved["approval_actor"]),
                         ("solo_rehearsal", "continuity_drill", "solo-author"))
        self.assertEqual((saved["before"], saved["after"]), (change["before"], change["after"]))
        undo = prepare(store, kind, series, "rollback")
        reflect(store, undo, digest(undo))
        self.assertEqual(recalculation(store, series)["after"]["overall"]["hits"], 1)
        self.assertEqual(read(result_store, day), before)
        self.assertEqual(store.read(f"{PUBLIC}/{day}")[0], score)
        self.assertEqual(store.read(f"{audit}/{digest(change)}")[0], saved)
