"""Read mounted deployment secrets without exposing their contents in arguments."""
import os
from pathlib import Path

SECRET_NAMES = ("ANALYTICS_ADMIN_TOKEN", "FIREBASE_SERVICE_ACCOUNT_JSON",
                "FIREBASE_PROJECT_ID")


def load_secrets():
    for name in SECRET_NAMES:
        filename = os.environ.get(f"{name}_FILE")
        if not filename:
            continue
        if name in os.environ:
            raise ValueError(f"Configure either {name} or {name}_FILE")
        try:
            value = Path(filename).read_text(encoding="utf-8").strip()
        except OSError:
            raise RuntimeError(f"Unable to read {name}_FILE") from None
        if not value:
            raise ValueError(f"{name}_FILE is empty")
        os.environ[name] = value
