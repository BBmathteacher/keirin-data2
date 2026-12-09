"""Administrator-only Firestore storage of the bank statistics (kr-publisher service account).

  kr_admin_v1/bank_counts/days/{YYYY-MM-DD}    one day's per-venue counts (daily_ops.bank_counts)
  kr_admin_v1/bank_versions/v30/{YYYY-MM}      monthly Ver.3.0 bank versions (scoring.v30.bank_monthly)

Clients can never read or write these paths (firestore.rules: kr_admin_v1/{kind}/{part}/{id} allows
reads of corrections and policies only, no writes). A day document is replaced only by a document that
is at least as complete; a version document is created once and never changed, so history is kept.
Each payload is stored as JSON text with its SHA-256. Nothing from the payload is printed.

  python -m daily_ops.bank_store put-counts --file bank-counts.json
  python -m daily_ops.bank_store fetch-versions --out banks/
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

REVIEW = Path(__file__).resolve().parents[1] / "kp-analytics" / "firestore-review"
COUNTS = "kr_admin_v1/bank_counts/days"
VERSIONS = "kr_admin_v1/bank_versions/v30"


def packed(payload):
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return text, sha256(text.encode()).hexdigest()


class Store:
    """Firestore REST over the production database (or a fake with the same request method)."""

    def __init__(self, project=None, token=None):
        if project is None:
            sys.path.insert(0, str(REVIEW))
            from production_store import credentials
            project, token = credentials()
        self.db, self.bearer = f"projects/{project}/databases/(default)", token

    def request(self, suffix, payload=None, method=None):
        request = Request(f"https://firestore.googleapis.com/v1/{self.db}/documents{suffix}",
                          data=None if payload is None else json.dumps(payload).encode(), method=method,
                          headers={"Content-Type": "application/json", "Authorization": "Bearer " + self.bearer})
        try:
            with urlopen(request, timeout=20) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            return error.code, {}
        except (URLError, TimeoutError):
            return 503, {}

    def read(self, path):
        code, body = self.request("/" + path)
        if code == 404:
            return None
        if code != 200:
            raise RuntimeError(f"read failed: {code}")
        fields = body["fields"]
        text = fields["payload"]["stringValue"]
        if sha256(text.encode()).hexdigest() != fields["sha256"]["stringValue"]:
            raise ValueError("stored payload digest mismatch")
        return {"payload": json.loads(text), "updateTime": body["updateTime"]}

    def write(self, path, payload, prior):
        text, digest = packed(payload)
        fields = {"payload": {"stringValue": text}, "sha256": {"stringValue": digest}}
        precondition = {"updateTime": prior["updateTime"]} if prior else {"exists": False}
        code, _ = self.request(":commit", {"writes": [{
            "update": {"name": f"{self.db}/documents/{path}", "fields": fields}, "currentDocument": precondition,
            "updateTransforms": [{"fieldPath": "saved_at", "setToServerValue": "REQUEST_TIME"}]}]})
        if code != 200:
            raise RuntimeError(f"write failed: {code}")

    def names(self, collection):
        found, token = [], ""
        while True:
            code, body = self.request(f"/{collection}?pageSize=300&mask.fieldPaths=sha256" +
                                      (f"&pageToken={token}" if token else ""))
            if code != 200:
                raise RuntimeError(f"list failed: {code}")
            found += [d["name"].rsplit("/", 1)[-1] for d in body.get("documents", [])]
            token = body.get("nextPageToken")
            if not token:
                return sorted(found)


def put_counts(store, document, keep_existing=False):
    """saved / unchanged / kept_complete (an incomplete rerun never replaces a complete day; with
    keep_existing, as in backfills, no stored complete day is replaced at all)."""
    path = f"{COUNTS}/{document['day']}"
    prior = store.read(path)
    if prior and packed(prior["payload"])[1] == packed(document)[1]:
        return "unchanged"
    if prior and prior["payload"]["complete"] and (keep_existing or not document["complete"]):
        return "kept_complete"
    store.write(path, document, prior)
    return "saved"


def get_counts(store, days):
    return {day: (found["payload"] if (found := store.read(f"{COUNTS}/{day}")) else None) for day in days}


def put_version(store, version):
    path = f"{VERSIONS}/{version['month']}"
    if store.read(path):
        return "exists"
    store.write(path, version, None)
    return "saved"


def fetch_versions(store, out):
    out.mkdir(parents=True, exist_ok=True)
    names = store.names(VERSIONS)
    for name in names:
        (out / f"{name}.json").write_text(json.dumps(store.read(f"{VERSIONS}/{name}")["payload"], ensure_ascii=False),
                                          encoding="utf-8")
    return names


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    put = sub.add_parser("put-counts")
    put.add_argument("--file", type=Path, required=True)
    put.add_argument("--keep-existing", action="store_true", help="never replace a stored complete day")
    sub.add_parser("stored").add_argument("--date", required=True)
    sub.add_parser("fetch-versions").add_argument("--out", type=Path, required=True)
    args = cli.parse_args(argv)
    try:
        store = Store()
        if args.action == "put-counts":
            document = json.loads(args.file.read_text(encoding="utf-8"))
            print(json.dumps({"bank_counts": put_counts(store, document, args.keep_existing)}))
        elif args.action == "stored":
            found = store.read(f"{COUNTS}/{args.date}")
            print(json.dumps({"stored": "none" if not found else
                              "complete" if found["payload"]["complete"] else "incomplete"}))
        else:
            print(json.dumps({"bank_versions": len(fetch_versions(store, args.out))}))
    except Exception as error:  # noqa: BLE001  kind only, never payload or key material
        print(json.dumps({"error": type(error).__name__}))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
