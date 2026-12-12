"""Read-only production connection check (analytics-57b49). Never writes.

Checks:
  1. The kr-publisher service account key parses, belongs to the expected project, and obtains a token.
  2. Server reads with that token: today's public day document and the internal admin document
     (found or not found are both fine; a permission error is not).
  3. Client view without sign-in, as the site sees it: a public day read, a listing, and an internal read.
     Expected with the reviewed rules: public day 200/404, listing 403, internal 403.
     With the current deny-all rules the public day read is 403 (reported as rules_state deny_all).
Secrets are read from the environment and never printed.
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

SCOPE = "https://www.googleapis.com/auth/datastore"
RULES_SCOPE = "https://www.googleapis.com/auth/firebase.readonly"
RULES_FILE = Path(__file__).with_name("firestore.rules")
CONFIG = Path(__file__).resolve().parents[1] / "auth-config.json"


def get(url, token=None):
    headers = {"Authorization": "Bearer " + token} if token else {}
    try:
        with urlopen(Request(url, headers=headers), timeout=15) as response:
            return response.status
    except HTTPError as error:
        return error.code
    except (URLError, TimeoutError):
        return 0


def fetch(url, token, body=None):
    """JSON response of a read-only call (GET, or the read-only listCollectionIds POST)."""
    request = Request(url, headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
                      data=None if body is None else json.dumps(body).encode())
    try:
        with urlopen(request, timeout=20) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        try:  # the API's error kind and short message only (no request or key material)
            detail = json.load(error).get("error", {})
            return error.code, {"_error": {"status": detail.get("status"), "message": str(detail.get("message", ""))[:160]}}
        except ValueError:
            return error.code, {}
    except (URLError, TimeoutError, ValueError):
        return 0, {}


def documents(url, token):
    """(id, createTime, updateTime, is_missing) of every document in a collection, including parents
    that exist only through subcollections. Field values are never requested."""
    found, page, codes = [], "", set()
    for _ in range(50):
        code, data = fetch(f"{url}?pageSize=300&showMissing=true&mask.fieldPaths=__name__"
                           + (f"&pageToken={page}" if page else ""), token)
        codes.add(code)
        for doc in data.get("documents", []):
            found.append((doc["name"].rsplit("/", 1)[-1], doc.get("createTime"), doc.get("updateTime"),
                          "createTime" not in doc))
        page = data.get("nextPageToken", "")
        if not page:
            break
    return found, sorted(codes)


def inventory(base, token, depth=0, path=""):
    """Collections, document counts and timestamps (no field values), three levels deep."""
    code, data = fetch(f"{base}{path}:listCollectionIds", token, {"pageSize": 100})
    result = {"list_status": code, "collections": {}}
    for collection in data.get("collectionIds", []):
        docs, codes = documents(f"{base}{path}/{collection}", token)
        times = sorted(t for _, created, updated, _ in docs for t in (created, updated) if t)
        entry = {"list_status": codes, "documents": sum(not m for *_, m in docs), "missing_parents": sum(m for *_, m in docs),
                 "ids_sample": [d[0] for d in docs[:10]],
                 "earliest": times[0] if times else None, "latest": times[-1] if times else None}
        if depth < 2:
            entry["sub"] = {d[0]: inventory(base, token, depth + 1, f"{path}/{collection}/{d[0]}")
                            for d in docs[:50]}
            entry["sub"] = {k: v for k, v in entry["sub"].items() if v["collections"]}
        result["collections"][collection] = entry
    return result


def audit(info, project, since):
    """Read-only security review after the key incident: Auth accounts (times and flags only, no
    e-mail or names) and Cloud Audit Logs entries since `since` (method, service, time, caller kind).
    A permission error is reported as not checkable, never worked around."""
    from google.oauth2 import service_account
    from google.auth.transport.requests import Request as AuthRequest
    credentials = service_account.Credentials.from_service_account_info(
        info, scopes=["https://www.googleapis.com/auth/cloud-platform"])
    credentials.refresh(AuthRequest())
    token, result = credentials.token, {}
    code, data = fetch(f"https://identitytoolkit.googleapis.com/v1/projects/{project}/accounts:batchGet"
                       "?maxResults=1000", token)
    stamp = lambda ms: datetime.fromtimestamp(int(ms) / 1000, timezone.utc).isoformat() if ms else None
    users = data.get("users", [])
    result["auth_users"] = {"status": code, "error": data.get("_error"), "count": len(users), "accounts": [{
        "created": stamp(u.get("createdAt")), "last_login": stamp(u.get("lastLoginAt")),
        "last_refresh": u.get("lastRefreshAt"), "disabled": bool(u.get("disabled")),
        "kr_admin": json.loads(u.get("customAttributes") or "{}").get("kr_admin") is True,
        "providers": sorted(p.get("providerId", "") for p in u.get("providerUserInfo", []))} for u in users]}
    body = {"resourceNames": [f"projects/{project}"], "pageSize": 200, "orderBy": "timestamp desc",
            "filter": f'logName:"cloudaudit.googleapis.com" AND timestamp>="{since}"'}
    code, data = fetch("https://logging.googleapis.com/v2/entries:list", token, body)
    entries = data.get("entries", [])
    def caller(entry):
        email = entry.get("protoPayload", {}).get("authenticationInfo", {}).get("principalEmail", "")
        return email.split("@")[0] + "@service-account" if email.endswith("gserviceaccount.com") else \
            ("user-account" if email else "unknown")
    result["audit_logs"] = {"status": code, "since": since, "entries": len(entries), "items": [{
        "time": e.get("timestamp"), "log": e.get("logName", "").rsplit("%2F", 1)[-1],
        "service": e.get("protoPayload", {}).get("serviceName"), "method": e.get("protoPayload", {}).get("methodName"),
        "caller": caller(e), "status": e.get("protoPayload", {}).get("status", {}).get("code", 0)} for e in entries]}
    # Service accounts and their user-managed keys: key ID prefix, creation time, disabled flag only.
    code, data = fetch(f"https://iam.googleapis.com/v1/projects/{project}/serviceAccounts?pageSize=100", token)
    accounts = []
    for item in data.get("accounts", []):
        email = item.get("email", "")
        kcode, keys = fetch(f"https://iam.googleapis.com/v1/projects/{project}/serviceAccounts/{email}/keys"
                            "?keyTypes=USER_MANAGED", token)
        accounts.append({"account": email.split("@")[0], "disabled": bool(item.get("disabled")), "keys_status": kcode,
                         "keys": [{"id_prefix": k.get("name", "").rsplit("/", 1)[-1][:8],
                                   "created": k.get("validAfterTime"), "disabled": bool(k.get("disabled"))}
                                  for k in keys.get("keys", [])]})
    result["service_accounts"] = {"status": code, "accounts": accounts}
    return result


def released_rules(project, info):
    """Whether the Firestore Rules released in production equal firestore.rules of this commit.
    Read-only (Firebase Rules API). The rules text is compared, never printed."""
    from google.oauth2 import service_account
    from google.auth.transport.requests import Request as AuthRequest
    credentials = service_account.Credentials.from_service_account_info(info, scopes=[RULES_SCOPE])
    credentials.refresh(AuthRequest())
    code, release = fetch(f"https://firebaserules.googleapis.com/v1/projects/{project}/releases/cloud.firestore",
                          credentials.token)
    if code != 200:
        return {"status": code, "matches_repository": None,
                "note": "no permission to read the released rules" if code == 403 else "release not readable"}
    code, ruleset = fetch(f"https://firebaserules.googleapis.com/v1/{release['rulesetName']}", credentials.token)
    if code != 200:
        return {"status": code, "matches_repository": None}
    compact = lambda text: "".join(text.split())  # noqa: E731  whitespace-insensitive comparison
    files = ruleset.get("source", {}).get("files", [])
    released = compact("".join(f.get("content", "") for f in files))
    return {"status": 200, "matches_repository": released == compact(RULES_FILE.read_text(encoding="utf-8")),
            "release_updated": release.get("updateTime")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day", help="JST day to read (default: today)")
    parser.add_argument("--expect-rules", choices=("deny_all", "invite_only", "admin_only", "production"), required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--audit-since", help="Also review Auth accounts and audit logs since this UTC time")
    args = parser.parse_args()
    raw_project = os.environ.get("FIREBASE_PROJECT_ID", "")
    project = raw_project.strip()
    # A secret value must never reach a URL, a log line or an error message. Stop before any request
    # when the project ID secret does not look like a project ID (for example a pasted key file).
    site_project = json.loads(CONFIG.read_text(encoding="utf-8"))["firebase"]["projectId"]
    try:
        account = json.loads(os.environ.get("FIREBASE_SERVICE_ACCOUNT_JSON", ""))
    except ValueError:
        account = None
    # Booleans only: whether the key secret is a service account key file of the site's project.
    account_shape = {"parses_as_json": isinstance(account, dict),
                     "type_is_service_account": isinstance(account, dict) and account.get("type") == "service_account",
                     "project_matches_site": isinstance(account, dict) and account.get("project_id") == site_project,
                     "has_key_material": isinstance(account, dict) and bool(account.get("private_key"))}
    # The project ID is public (auth-config.json). The FIREBASE_PROJECT_ID secret is only checked for
    # shape, so a key file pasted there by mistake can never reach a URL or a log.
    project_secret = {"valid": project == site_project,
                      "shape": {"length": len(raw_project), "empty": not raw_project,
                                "has_whitespace_or_newline": any(c.isspace() for c in raw_project),
                                "starts_with_brace": project.startswith("{")}}
    # Key ID prefixes (8 hex characters, as the console shows them) to compare with the console's
    # key list. A key ID is an identifier, not key material; nothing else of either secret is output.
    def key_id_prefix(text):
        try:
            value = json.loads(text) if text.lstrip().startswith("{") else None
        except ValueError:
            return "not_json"
        key_id = value.get("private_key_id") if isinstance(value, dict) else None
        return key_id[:8] if isinstance(key_id, str) and re.fullmatch(r"[0-9a-f]{40}", key_id) else None
    project_secret["key_id_prefix"] = key_id_prefix(raw_project)
    project_secret["key_account"] = (lambda v: v.get("client_email", "").split("@")[0] if isinstance(v, dict) else None)(
        (lambda t: json.loads(t) if t.lstrip().startswith("{") else None)(raw_project)) if project_secret["key_id_prefix"] not in (None, "not_json") else None
    account_shape["key_id_prefix"] = key_id_prefix(os.environ.get("FIREBASE_SERVICE_ACCOUNT_JSON", ""))
    project = site_project
    day = args.day or datetime.now(ZoneInfo("Asia/Tokyo")).date().isoformat()
    report = {"checked_at": datetime.now(timezone.utc).isoformat(), "project": project, "day": day,
              "writes": "none", "checks": {}, "secrets": {"FIREBASE_PROJECT_ID": project_secret,
                                                          "FIREBASE_SERVICE_ACCOUNT_JSON": account_shape},
              "warnings": [] if project_secret["valid"] else [
                  "FIREBASE_PROJECT_ID secret is not analytics-57b49 (not used by this check)"]}
    checks = report["checks"]

    try:
        info = account if isinstance(account, dict) else json.loads("")
        checks["service_account_parses"] = info.get("type") == "service_account"
        checks["service_account_project_matches"] = info.get("project_id") == project
        report["service_account_name"] = info.get("client_email", "").split("@")[0]  # account name only
        checks["service_account_is_kr_publisher"] = report["service_account_name"] == "kr-publisher"
        from google.oauth2 import service_account
        from google.auth.transport.requests import Request as AuthRequest
        credentials = service_account.Credentials.from_service_account_info(info, scopes=[SCOPE])
        credentials.refresh(AuthRequest())
        token = credentials.token
        checks["service_account_token"] = bool(token)
    except Exception as error:  # report the kind of failure only, never the key material
        checks["service_account_token"] = False
        report["service_account_error"] = type(error).__name__
        token = None

    base = f"https://firestore.googleapis.com/v1/projects/{project}/databases/(default)/documents"
    key = json.loads(CONFIG.read_text(encoding="utf-8"))["firebase"]["apiKey"]
    public, internal = f"{base}/kr_analytics_daily_v1/{day}", f"{base}/kr_admin_v1/internal_daily/days/{day}"
    if token:
        report["server_public_day"] = get(public, token)
        report["server_internal_day"] = get(internal, token)
        report["inventory"] = inventory(base, token)
        checks["inventory_read"] = report["inventory"]["list_status"] == 200
        checks["server_reads_allowed"] = report["server_public_day"] in (200, 404) and \
            report["server_internal_day"] in (200, 404)
    if token and args.audit_since:
        try:
            report["security_review"] = audit(info, project, args.audit_since)
        except Exception as error:  # noqa: BLE001  kind only
            report["security_review"] = {"error": type(error).__name__}
    # Repository variables (not secrets): reported as set value or "unset".
    report["variables"] = {name: os.environ.get(name) or "unset"
                           for name in ("KR_DAILY_SCHEDULE_ENABLED", "KR_V30_BANK_MONTHLY_ENABLED")}
    if token:
        try:
            report["rules_release"] = released_rules(project, info)
        except Exception as error:  # noqa: BLE001  kind only
            report["rules_release"] = {"error": type(error).__name__, "matches_repository": None}
    report["client_public_day"] = get(f"{public}?key={key}")
    report["client_listing"] = get(f"{base}/kr_analytics_daily_v1?key={key}")
    report["client_internal_day"] = get(f"{internal}?key={key}")
    report["rules_state"] = ("production" if report["client_public_day"] in (200, 404) else
                             "deny_all" if report["client_public_day"] == 403 else "unknown")
    # Invitation-only rules deny anonymous clients exactly like deny_all; invited access is checked by
    # signing in on the site (administrator and an invited test account).
    checks["rules_state_as_expected"] = report["rules_state"] == (
        "deny_all" if args.expect_rules in ("invite_only", "admin_only") else args.expect_rules)
    if args.expect_rules == "admin_only":
        # Anonymous denial looks the same for invitation-only and administrator-only rules; the released
        # rules must equal the administrator-only file of this commit.
        release = report.get("rules_release", {})
        if release.get("status") == 403 and release.get("matches_repository") is None:
            # kr-publisher may not read the released rules (firebaserules.releases.get). This is a limit of
            # the service account, not a failure of the rules: it stays unverified here and is checked by
            # the administrator in the Firebase console. The account is not widened for the audit.
            report.setdefault("unverified", {})["released_rules_match_repository"] = \
                "service_account_cannot_read_released_rules"
        else:
            checks["released_rules_match_repository"] = release.get("matches_repository") is True
    checks["client_listing_denied"] = report["client_listing"] == 403
    checks["client_internal_denied"] = report["client_internal_day"] == 403
    report["result"] = ("failed" if not all(checks.values()) else
                        "ok_with_unverified" if report.get("unverified") else "ok")
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["result"] in ("ok", "ok_with_unverified") else 1


def guarded():
    """Only the exception type is ever printed, so no secret can appear in the log."""
    try:
        return main()
    except SystemExit:
        raise
    except BaseException as error:  # noqa: BLE001
        print(f"production check stopped: {type(error).__name__} (details withheld)")
        return 1


if __name__ == "__main__":
    sys.exit(guarded())
