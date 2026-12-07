"""Serve the KR Analytics UI and a read-only Firestore projection."""
import argparse
from collections import Counter
from hmac import compare_digest
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path

from admin_runs import Conflict, Runs
from analytics_lock import FirebaseRunLock, LockUnavailable
from provenance import timestamp
from scripts.publish_analytics import ALLOWED_MODELS
from scripts.verify_analytics import COLLECTION_DEFAULT, get_firestore_client, validate_document

ROOT = Path(__file__).resolve().parent / "kp-analytics"
RESEARCH_TEMPLATE = "research.html"
STATIC = {
    "/": (RESEARCH_TEMPLATE, "text/html; charset=utf-8"),
    "/index.html": (RESEARCH_TEMPLATE, "text/html; charset=utf-8"),
    "/admin.js": ("admin.js", "text/javascript; charset=utf-8"),
    "/analytics.js": ("analytics.js", "text/javascript; charset=utf-8"),
    "/assets/banner.png": ("assets/banner.png", "image/png"),
}


def view_document(doc, run_id):
    validate_document(doc, run_id)
    published = doc["published_at"]
    timestamp(published)
    payload = doc["payload"]
    if payload.get("format") != "research_pipeline_v1":
        raise ValueError("Missing pipeline data")
    audit = payload["audit"]
    races = {}
    for race in audit["races"]:
        race_id = race["race_id"]
        races[race_id] = {
            "id": race_id, "name": race.get("race_name"),
            "start": race.get("start_at"), "lines": [
                [car for car in group["cars"] if car in "123456789" and len(car) == 1]
                for group in race.get("line_prediction", [])
            ],
            "snapshots": [], "models": [], "descriptive": [],
            "flags": race["flags"].split(";") if race["flags"] else [],
        }

    captured = []
    excluded = Counter()
    for snapshot in audit["snapshots"]:
        race = races[snapshot["race_id"]]
        status = snapshot["snapshot_status"]
        race["snapshots"].append({
            "car": snapshot["car"], "status": status,
            "missing": snapshot["missing_fields"].split(";") if snapshot["missing_fields"] else [],
        })
        if not race["start"] and snapshot.get("start_at"):
            race["start"] = snapshot["start_at"]
        if snapshot.get("captured_at"):
            try:
                captured.append((timestamp(snapshot["captured_at"]), snapshot["captured_at"]))
            except (ValueError, AttributeError):
                pass
        if status == "result_excluded":
            excluded[status] += 1

    analysed = set()
    for name, model in payload["models"].items():
        if name not in ALLOWED_MODELS:
            raise ValueError("Invalid research model")
        for entry in model["entries"]:
            key = (entry["race_id"], entry["car"])
            analysed.add(key)
            races[key[0]]["models"].append({
                "car": key[1], "model": name, "status": entry["status"],
                "missing": entry["missing"], "unresolved": entry["unresolved"],
            })
    for analysis in audit["model_statuses"]:
        if (analysis["race_id"], analysis["car"]) not in analysed:
            excluded[analysis["status"]] += 1

    for rider in payload.get("descriptive", []):
        races[rider["race_id"]]["descriptive"].append({
            key: rider[key] for key in ("car", "grade", "status", "escape_share",
                                       "makuri_share", "sashi_share", "mark_share")
        })
    summary = audit["summary"]
    if (len(races) != summary["races"] or
            len(audit["snapshots"]) != summary["converted_rows"] or
            len(analysed) != audit["evaluated_rows"] or
            sum(excluded.values()) + len(analysed) != summary["converted_rows"]):
        raise ValueError("Inconsistent pipeline totals")
    return {
        "run_id": run_id, "status": "research_partial", "published_at": published,
        "captured_at": max(captured)[1] if captured else None, "races": list(races.values()),
        "audit": {"collected_races": len(races), "collected_rows": summary["converted_rows"],
                  "analysed": len(analysed), "excluded": sum(excluded.values()),
                  "reasons": dict(excluded)},
    }


def latest_view(client):
    for snapshot in client.collection(COLLECTION_DEFAULT).order_by(
        "published_at", direction="DESCENDING"
    ).stream(timeout=15):
        try:
            return view_document(snapshot.to_dict(), snapshot.id)
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
    return None


def create_server(host, port, load=None, *, runs=None, admin_token=None):
    if admin_token is not None and (len(admin_token) < 32 or not admin_token.isascii()
                                    or not admin_token.isalnum()):
        raise ValueError("ANALYTICS_ADMIN_TOKEN requires 32 or more ASCII letters or digits")
    if load is None:
        load = lambda: latest_view(get_firestore_client())

    class Handler(BaseHTTPRequestHandler):
        def send_content(self, status, content_type, body):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, status, data):
            body = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
            self.send_content(status, "application/json; charset=utf-8", body)

        def authorize_admin(self):
            if not (runs is not None and admin_token):
                self.send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "管理者実行は未設定です。"})
                return False
            headers = self.headers.get_all("Authorization", [])
            expected = f"Bearer {admin_token}".encode("ascii")
            if len(headers) != 1 or not compare_digest(headers[0].encode("latin-1"), expected):
                self.send_json(HTTPStatus.UNAUTHORIZED, {"error": "管理者認証が必要です。"})
                return False
            return True

        def do_POST(self):
            if self.path != "/api/admin/runs":
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            if not self.authorize_admin():
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 2048 or self.headers.get_content_type() != "application/json":
                    raise ValueError("無効なリクエストです。")
                request = json.loads(self.rfile.read(size))
                if not isinstance(request, dict) or set(request) - {"action", "target", "run_id"}:
                    raise ValueError("無効なリクエストです。")
                run_id = runs.start(request.get("action"), request.get("target"),
                                    request.get("run_id"))
            except LockUnavailable as exc:
                self.send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(exc)})
            except Conflict as exc:
                self.send_json(HTTPStatus.CONFLICT, {"error": str(exc)})
            except (ValueError, TypeError) as exc:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            else:
                self.send_json(HTTPStatus.ACCEPTED, {"run_id": run_id})

        def do_GET(self):
            if self.path == "/api/admin/runs":
                if self.authorize_admin():
                    self.send_json(HTTPStatus.OK, runs.history())
            elif self.path == "/api/analytics/latest":
                try:
                    body = json.dumps({"run": load()}, ensure_ascii=False, allow_nan=False).encode()
                    status = HTTPStatus.OK
                except Exception as exc:
                    self.log_error("Firestore read failed (%s)", type(exc).__name__)
                    body = b'{"error":"analytics_unavailable"}'
                    status = HTTPStatus.SERVICE_UNAVAILABLE
                self.send_content(status, "application/json; charset=utf-8", body)
            elif self.path in STATIC:
                filename, mime = STATIC[self.path]
                self.send_content(HTTPStatus.OK, mime, (ROOT / filename).read_bytes())
            else:
                self.send_error(HTTPStatus.NOT_FOUND)

    return ThreadingHTTPServer((host, port), Handler)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=3000, type=int)
    parser.add_argument("--admin-state", type=Path, help="Persistent directory for private admin runs")
    args = parser.parse_args()
    from deployment_secrets import load_secrets
    load_secrets()
    token = os.environ.get("ANALYTICS_ADMIN_TOKEN")
    if args.admin_state and not token:
        parser.error("--admin-state requires ANALYTICS_ADMIN_TOKEN")
    runs = Runs(args.admin_state, shared_lock=FirebaseRunLock()) if args.admin_state else None
    with create_server(args.host, args.port, runs=runs, admin_token=token) as server:
        server.serve_forever()
