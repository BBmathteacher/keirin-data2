"""Production rules (firestore.rules) against the Firestore Emulator only.

Run: npx firebase-tools emulators:exec --only firestore --project demo-kr-production \
       --config firebase.production-emulator.json "python -m unittest -v prod_rules_check"
Documents are seeded with the emulator's owner credential, which stands in for the kr-publisher
service account (server credentials are not subject to security rules in production either).
"""
import base64
from datetime import datetime, timedelta, timezone
import json
import os
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from internal_store import STATUS as INTERNAL_STATUS
from publish_official import daily, wire

PROJECT = "demo-kr-production"
SERVER = os.environ.get("FIRESTORE_EMULATOR_HOST", "127.0.0.1:8793")
BASE = f"http://{SERVER}/v1/projects/{PROJECT}/databases/(default)/documents"
DAY, OTHER = "2026-12-20", "2026-12-21"


def token(provider="password", **claims):
    now = int(datetime.now(timezone.utc).timestamp())
    payload = {"iss": f"https://securetoken.google.com/{PROJECT}", "aud": PROJECT, "sub": "user-1",
               "user_id": "user-1", "iat": now, "exp": now + 3600, "auth_time": now,
               "firebase": {"sign_in_provider": provider}, **claims}
    parts = ({"alg": "none", "typ": "JWT"}, payload)
    return ".".join(base64.urlsafe_b64encode(json.dumps(p).encode()).decode().rstrip("=") for p in parts) + "."


ANON, OWNER = None, "owner"
USER, VIEWER, ADMIN = token(), token(kr_viewer=True), token(kr_admin=True)
# Identities that must never qualify: anonymous sign-in and custom tokens, even with the claims.
ANON_SIGNIN = token("anonymous", kr_viewer=True)
CUSTOM_ADMIN = token("custom", kr_admin=True)
# Emulator-only identities used elsewhere must have no effect in production.
EMULATOR_WRITER = token(kr_emulator_publisher=True, kr_emulator_results=True, kr_emulator_reflector=True)
SOLO_ADMIN = token(kr_admin=True, kr_solo_rehearsal=True)


def call(method, path, body=None, auth=ANON):
    headers = {"Content-Type": "application/json"}
    if auth:
        headers["Authorization"] = "Bearer " + auth
    request = Request(BASE + path, method=method, headers=headers,
                      data=None if body is None else json.dumps(body).encode())
    try:
        with urlopen(request, timeout=10) as response:
            return response.status
    except HTTPError as error:
        return error.code


def fields(document):
    return wire(document)["mapValue"]["fields"]


def race(number, rank="A"):
    start = datetime(2026, 12, 20, 6, 0, tzinfo=timezone.utc) + timedelta(minutes=30 * number)
    return {"venue_code": "28", "venue_name": "検証場", "race_number": number, "grade": "A3", "period": "day",
            "scheduled_start_at": start.isoformat().replace("+00:00", "Z"), "captured_at": "2026-12-20T00:00:00Z",
            "scoring": {"status": "official_scored", "final_score_allowed": True, "score": 90.0, "rank": rank,
                        "scored_at": "2026-12-20T00:10:00Z"}}


def seed(path, document):
    status = call("PATCH", path, {"fields": fields(document)}, OWNER)
    assert status == 200, (path, status)


class ProductionRulesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Clean the emulator database (emulator-only endpoint).
        urlopen(Request(f"http://{SERVER}/emulator/v1/projects/{PROJECT}/databases/(default)/documents",
                        method="DELETE"), timeout=10).close()
        document = daily(DAY, [race(1)], datetime.now(timezone.utc))
        seed(f"/kr_analytics_daily_v1/{DAY}", document)
        seed(f"/kr_analytics_daily_v1/{OTHER}", document | {"race_date": OTHER, "unexpected": "x"})
        seed(f"/kr_analytics_results_v1/{DAY}", {
            "schema_version": "1", "race_date": DAY, "publication_status": "approved_official_results_v1",
            "races": [{"venue_code": "28", "race_number": 1, "status": "final"}],
            "race_keys": [{"venue_code": "28", "race_number": 1}]})
        seed(f"/kr_admin_v1/internal_daily/days/{DAY}", {
            "schema_version": "1", "race_date": DAY, "publication_status": INTERNAL_STATUS,
            "races": [race(1, "ランク外")], "race_keys": [{"venue_code": "28", "race_number": 1}]})
        seed("/kr_admin_v1/operations", {"state": "ok"})
        seed(f"/kr_admin_v1/source_detail/days/{DAY}", {"races": [{"venue_code": "28", "race_number": 1}]})
        seed("/kr_admin_v1/corrections/proposals/2026-12-20_28_01--2", {"series": "2026-12-20_28_01"})
        seed("/kr_admin_v1/research_stats/months/2026-12", {"payload": "{}", "sha256": "x"})
        seed("/kr_admin_v1/research_stats/months/latest", {"payload": "{}", "sha256": "x"})
        seed("/other_collection/doc", {"secret": "x"})

    def test_administrator_sees_analysis_and_results(self):
        self.assertEqual(call("GET", f"/kr_analytics_daily_v1/{DAY}", auth=ADMIN), 200)
        self.assertEqual(call("GET", f"/kr_analytics_results_v1/{DAY}", auth=ADMIN), 200)

    def test_no_anonymous_uninvited_or_invited_access(self):
        # 2026-12-07: invited readers (kr_viewer) are on hold.
        for auth in (ANON, USER, VIEWER, ANON_SIGNIN, CUSTOM_ADMIN, EMULATOR_WRITER):
            for path in (f"/kr_analytics_daily_v1/{DAY}", f"/kr_analytics_results_v1/{DAY}",
                         "/kr_analytics_daily_v1/2026-12-25"):
                self.assertEqual(call("GET", path, auth=auth), 403, path)

    def test_missing_day_reads_as_not_found_for_administrator(self):
        self.assertEqual(call("GET", "/kr_analytics_daily_v1/2026-12-25", auth=ADMIN), 404)
        self.assertEqual(call("GET", "/kr_analytics_results_v1/2026-12-25", auth=ADMIN), 404)

    def test_malformed_public_document_and_bad_ids_are_hidden(self):
        self.assertEqual(call("GET", f"/kr_analytics_daily_v1/{OTHER}", auth=ADMIN), 403)
        self.assertEqual(call("GET", "/kr_analytics_daily_v1/latest", auth=ADMIN), 403)

    def test_no_listing(self):
        for auth in (ANON, VIEWER, ADMIN):
            self.assertEqual(call("GET", "/kr_analytics_daily_v1", auth=auth), 403)
            self.assertEqual(call("GET", "/kr_analytics_results_v1", auth=auth), 403)
            self.assertEqual(call("GET", "/kr_admin_v1/internal_daily/days", auth=auth), 403)
            self.assertEqual(call("GET", "/kr_admin_v1/source_detail/days", auth=auth), 403)
            self.assertEqual(call("GET", "/kr_admin_v1/research_stats/months", auth=auth), 403)

    def test_source_detail_and_internal_documents_are_admin_only(self):
        for path in (f"/kr_admin_v1/source_detail/days/{DAY}", f"/kr_admin_v1/internal_daily/days/{DAY}",
                     "/kr_admin_v1/operations", "/kr_admin_v1/corrections/proposals/2026-12-20_28_01--2",
                     "/kr_admin_v1/research_stats/months/2026-12"):
            for auth in (ANON, USER, VIEWER, ANON_SIGNIN, CUSTOM_ADMIN, EMULATOR_WRITER):
                self.assertEqual(call("GET", path, auth=auth), 403, path)
            self.assertEqual(call("GET", path, auth=ADMIN), 200, path)

    def test_every_client_write_is_denied(self):
        body = {"fields": fields(daily("2026-12-22", [race(2)], datetime.now(timezone.utc)))}
        paths = ("/kr_analytics_daily_v1/2026-12-22", f"/kr_analytics_daily_v1/{DAY}",
                 "/kr_analytics_results_v1/2026-12-22", "/kr_admin_v1/internal_daily/days/2026-12-22",
                 "/kr_admin_v1/operations", "/kr_admin_v1/corrections/proposals/x--2",
                 "/kr_admin_v1/source_detail/days/2026-12-22",
                 "/kr_admin_v1/research_stats/months/2026-12", "/kr_admin_v1/research_stats/months/2027-01",
                 "/kr_admin_v1/corrections/approvals/x--2", "/kr_admin_v1/policies/solo_approvals/x--1",
                 "/other_collection/doc")
        for path in paths:
            for auth in (ANON, USER, VIEWER, ADMIN, SOLO_ADMIN, EMULATOR_WRITER, CUSTOM_ADMIN):
                self.assertEqual(call("PATCH", path, body, auth), 403, (path, auth and "token"))
                self.assertEqual(call("DELETE", path, auth=auth), 403, (path, auth and "token"))

    def test_research_statistics_only_by_month_id(self):
        self.assertEqual(call("GET", "/kr_admin_v1/research_stats/months/latest", auth=ADMIN), 403)
        self.assertEqual(call("GET", "/kr_admin_v1/research_stats/months/2027-01", auth=ADMIN), 404)
        for month in ("2026-13", "2026-00", "2026-1"):
            self.assertEqual(call("GET", f"/kr_admin_v1/research_stats/months/{month}", auth=ADMIN), 403, month)
        self.assertEqual(call("GET", "/kr_admin_v1/research_stats/other/2026-12", auth=ADMIN), 403)

    def test_unlisted_collections_stay_closed(self):
        for auth in (ANON, USER, VIEWER, ADMIN):
            self.assertEqual(call("GET", "/other_collection/doc", auth=auth), 403)

    def test_writes_left_documents_unchanged(self):
        # The owner credential still sees the seeded values only.
        self.assertEqual(call("GET", "/kr_analytics_daily_v1/2026-12-22", auth=OWNER), 404)


if __name__ == "__main__":
    unittest.main()
