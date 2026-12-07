"""Production Firestore writer for the administrator-only documents (kr-publisher service account).

Same append-only logic as the Emulator stores (publish_official.Emulator, internal_store.InternalEmulator,
publish_results.ResultStore): a document is created once, races are only added, an existing race is never
changed, and the commit carries an update-time precondition. Server credentials are not subject to the
security rules; clients cannot write anything (firestore.rules).

Credentials come from FIREBASE_SERVICE_ACCOUNT_JSON. The project ID is the public one in auth-config.json.
Nothing from the key is ever printed: errors are reported by exception type only.
"""
import json
import os
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from publish_official import wire

CONFIG = Path(__file__).resolve().parents[1] / "auth-config.json"
SCOPE = "https://www.googleapis.com/auth/datastore"
PUBLISHER = "kr-publisher"


def credentials():
    """(project, access token). Refuses any account other than kr-publisher of the site's project."""
    project = json.loads(CONFIG.read_text(encoding="utf-8"))["firebase"]["projectId"]
    try:
        info = json.loads(os.environ.get("FIREBASE_SERVICE_ACCOUNT_JSON", ""))
    except ValueError:
        raise ValueError("service account secret is not JSON") from None
    if not isinstance(info, dict) or info.get("type") != "service_account" or info.get("project_id") != project:
        raise ValueError("service account secret is not a key of the site's project")
    if info.get("client_email", "").split("@")[0] != PUBLISHER:
        raise ValueError("service account is not kr-publisher")
    from google.oauth2 import service_account
    from google.auth.transport.requests import Request as AuthRequest
    creds = service_account.Credentials.from_service_account_info(info, scopes=[SCOPE])
    creds.refresh(AuthRequest())
    return project, creds.token


def production(store_class):
    """A production variant of an Emulator store class."""

    class Production(store_class):
        def __init__(self, project=None, token=None):  # noqa: D401  (no Emulator host check)
            if project is None:
                project, token = credentials()
            self.db = f"projects/{project}/databases/(default)"
            self.bearer = token

        def request(self, suffix, payload=None, *, anonymous=False):
            headers = {"Content-Type": "application/json", "Authorization": "Bearer " + self.bearer}
            request = Request(f"https://firestore.googleapis.com/v1/{self.db}/documents{suffix}",
                              data=None if payload is None else json.dumps(payload, allow_nan=False).encode(),
                              headers=headers)
            try:
                with urlopen(request, timeout=20) as response:
                    return response.status, json.load(response)
            except HTTPError as error:
                try:
                    return error.code, json.load(error)
                except ValueError:
                    return error.code, {}
            except (URLError, TimeoutError):
                return 503, {}

        def commit(self, day, document, prior):
            fields = wire({k: v for k, v in document.items() if k != "updated_at"})["mapValue"]["fields"]
            update = {"name": f"{self.db}/documents/{self.collection}/{day}", "fields": fields}
            precondition = {"updateTime": prior["updateTime"]} if prior else {"exists": False}
            return self.request(":commit", {"writes": [{
                "update": update, "currentDocument": precondition,
                "updateTransforms": [{"fieldPath": "updated_at", "setToServerValue": "REQUEST_TIME"}],
            }]})

    Production.__name__ = "Production" + store_class.__name__
    return Production
