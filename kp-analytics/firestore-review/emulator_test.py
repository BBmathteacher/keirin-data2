"""Run only against the isolated demo Firestore emulator."""
import base64
import copy
import json
import os
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from validate_publication import validate

PROJECT = "demo-kr-analytics"
DAY = "2026-12-05"
PUBLIC = "kr_analytics_daily_v1"
DAILY = {
    "schema_version": "1", "race_date": DAY, "publication_status": "approved_official_v1",
    "races": [{
        "venue_code": "28", "venue_name": "テスト開催場", "race_number": 6, "grade": "A3",
        "period": "day", "scheduled_start_at": DAY + "T10:40:00+09:00",
        "captured_at": DAY + "T09:00:00+09:00",
        "scoring": {"status": "official_scored", "final_score_allowed": True, "score": 0,
                    "rank": "A", "scored_at": DAY + "T09:05:00+09:00"},
    }],
}


def encode(value):
    if isinstance(value, dict):
        return {"mapValue": {"fields": {key: encode(item) for key, item in value.items()}}}
    if isinstance(value, list):
        return {"arrayValue": {"values": [encode(item) for item in value]}}
    if isinstance(value, bool):
        return {"booleanValue": value}
    if isinstance(value, int):
        return {"integerValue": str(value)}
    return {"stringValue": value}


def user_token():
    now = int(time.time())
    parts = [{"alg": "none", "typ": "JWT"}, {
        "iss": f"https://securetoken.google.com/{PROJECT}", "aud": PROJECT,
        "sub": "ordinary-test-user", "user_id": "ordinary-test-user", "iat": now,
        "exp": now + 3600, "auth_time": now,
        "firebase": {"sign_in_provider": "password", "identities": {}},
    }]
    return ".".join(base64.urlsafe_b64encode(json.dumps(part).encode()).decode().rstrip("=")
                    for part in parts) + "."


def request(path, method="GET", record=None, token=None):
    if os.getenv("FIRESTORE_EMULATOR_HOST") != "127.0.0.1:8793":
        raise RuntimeError("Only the configured localhost emulator is supported")
    url = f"http://127.0.0.1:8793/v1/projects/{PROJECT}/databases/(default)/documents/{path}"
    data = json.dumps(encode(record)["mapValue"]).encode() if record is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    try:
        with urlopen(Request(url, data=data, headers=headers, method=method), timeout=10) as response:
            return response.status
    except HTTPError as error:
        return error.code


class AccessTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        validate(DAILY)
        for path, doc in {
            f"{PUBLIC}/{DAY}": DAILY,
            f"{PUBLIC}/2026-12-06": DAILY | {"race_date": "2026-12-06", "publication_status": "draft"},
            f"{PUBLIC}/2026-12-07": DAILY | {"race_date": "2026-12-07", "payload": "private"},
            f"keirin_analytics_runs/{DAY}": {"status": "research_partial"},
            f"keirin_research_archive_v1/{DAY}": {"file_count": 0},
            f"{PUBLIC}/{DAY}/private/item": {"status": "private"},
        }.items():
            if request(path, "PATCH", doc, token="owner") != 200:
                raise RuntimeError("Emulator fixture seed failed")

    def test_anonymous_approved_get(self):
        self.assertEqual(request(f"{PUBLIC}/{DAY}"), 200)

    def test_unregistered_day_returns_not_found(self):
        self.assertEqual(request(f"{PUBLIC}/2026-12-08"), 404)

    def test_anonymous_no_enumeration(self):
        self.assertEqual(request(PUBLIC), 403)

    def test_anonymous_other_documents_denied(self):
        for path in (f"{PUBLIC}/2026-12-06", f"{PUBLIC}/2026-12-07",
                     f"keirin_analytics_runs/{DAY}", f"keirin_research_archive_v1/{DAY}",
                     f"{PUBLIC}/{DAY}/private/item"):
            with self.subTest(path=path):
                self.assertEqual(request(path), 403)

    def test_anonymous_and_authenticated_clients_cannot_write(self):
        for token in (None, user_token()):
            with self.subTest(authenticated=token is not None):
                self.assertEqual(request(f"{PUBLIC}/{DAY}", token=token), 200)
                self.assertEqual(request(f"{PUBLIC}/2026-12-08", "PATCH", DAILY, token), 403)
                self.assertEqual(request(f"{PUBLIC}/{DAY}", "PATCH", DAILY, token), 403)
                self.assertEqual(request(f"{PUBLIC}/{DAY}", "DELETE", token=token), 403)

    def test_admission_refuses_research_leak_and_late_scores(self):
        for change in ({"status": "research_partial"}, {"final_score_allowed": False},
                       {"score": None}, {"scored_at": DAY + "T10:40:00+09:00"}, {"private_note": "x"}):
            payload = copy.deepcopy(DAILY)
            payload["races"][0]["scoring"].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate(payload)


if __name__ == "__main__":
    unittest.main()
