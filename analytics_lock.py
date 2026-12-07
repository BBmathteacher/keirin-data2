"""Coordinate live ANALYTICS runs using an atomic Firestore document."""
import argparse
from datetime import datetime, timezone
from http import HTTPStatus
import re
import subprocess
from uuid import uuid4

from scripts.verify_analytics import get_firestore_client

COLLECTION = "keirin_analytics_operations"
DOCUMENT = "active_run"


class Busy(RuntimeError):
    pass


class LockUnavailable(RuntimeError):
    pass


class FirebaseRunLock:
    def __init__(self, client=None):
        self.client = client if client is not None else get_firestore_client()
        self.reference = self.client.collection(COLLECTION).document(DOCUMENT)

    def acquire(self, executor):
        owner = uuid4().hex
        try:
            self.reference.create({
                "owner": owner, "executor": executor,
                "started_at": datetime.now(timezone.utc).isoformat(),
            }, retry=None, timeout=15)
        except Exception as exc:
            if getattr(exc, "code", None) == HTTPStatus.CONFLICT:
                raise Busy("別の管理者操作または GitHub Actions が実行中です。") from None
            raise LockUnavailable("共通ロックを取得できません。") from None
        return owner

    def inspect(self):
        snapshot = self.reference.get(timeout=15)
        return snapshot.to_dict() if snapshot.exists else None

    def release(self, owner):
        try:
            snapshot = self.reference.get(timeout=15)
            if not snapshot.exists or snapshot.to_dict().get("owner") != owner:
                return False
            option = self.client.write_option(last_update_time=snapshot.update_time)
            self.reference.delete(option=option, retry=None, timeout=15)
        except Exception:
            raise LockUnavailable("共通ロックの解除を確認できません。") from None
        return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    operation = parser.add_subparsers(dest="operation", required=True)
    execute = operation.add_parser("run")
    execute.add_argument("--executor", required=True)
    execute.add_argument("command", nargs=argparse.REMAINDER)
    operation.add_parser("inspect")
    release = operation.add_parser("release")
    release.add_argument("--stopped-owner", required=True)
    args = parser.parse_args()
    lock = FirebaseRunLock()
    try:
        if args.operation == "inspect":
            item = lock.inspect()
            print(item or "idle")
            return 0
        if args.operation == "release":
            if not re.fullmatch(r"[a-f0-9]{32}", args.stopped_owner):
                parser.error("invalid owner")
            return 0 if lock.release(args.stopped_owner) else 1
        command = args.command[1:] if args.command[:1] == ["--"] else args.command
        if not command:
            parser.error("a command is required")
        owner = lock.acquire(args.executor)
        try:
            result = subprocess.run(command, check=False)
        finally:
            lock.release(owner)
        return result.returncode
    except (Busy, LockUnavailable) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
