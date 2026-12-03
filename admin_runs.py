"""Persistent, single-worker administration for the research pipeline."""
from contextlib import closing
from datetime import date, datetime, timezone
import fcntl
import json
from pathlib import Path
import sqlite3
import subprocess
from threading import Thread
from uuid import uuid4
from zoneinfo import ZoneInfo

from analytics_lock import Busy, LockUnavailable
from analytics_pipeline_export import export
from run_pipeline import collect, convert_and_analyze

STAGES = ("collect", "analyze", "publish")


STAGE_LABELS = dict(collect='収集', analyze='分析・監査', publish='保存・読み戻し')


class Conflict(ValueError):
    pass


def now():
    return datetime.now(timezone.utc).isoformat()


def execute_stage(stage, output, earlier, target, run_id, *, lock_fd):
    for name in ("raw", "converted", "audit", "analysis", "errors"):
        (output / name).mkdir(parents=True, exist_ok=True)
    if stage == "collect":
        try:
            collect(output, target_date=date.fromisoformat(target), pass_fds=(lock_fd,), timeout=1200)
        finally:
            errors = output / "raw" / "collection_errors.csv"
            if errors.is_file():
                errors.replace(output / "errors" / errors.name)
        manifest = output / "raw" / "detail_raw" / "manifest.json"
        return len(json.loads(manifest.read_text(encoding="utf-8")))
    if stage == "analyze":
        with (output / "errors" / "analysis.log").open("w", encoding="utf-8") as log:
            return convert_and_analyze(earlier["collect"] / "raw", output, log)
    # Export in the current attempt directory while reusing the immutable analysis.
    for name in ("analysis", "audit"):
        (output / name).rmdir()
        (output / name).symlink_to(earlier["analyze"] / name, target_is_directory=True)
    export(output, run_id, publish=True, resume=True)
    return 1


class Runs:
    def __init__(self, directory, execute=execute_stage, *, shared_lock=None):
        self.root = Path(directory).resolve()
        self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.execute = execute
        self.shared_lock = shared_lock
        with closing(self.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, target TEXT NOT NULL, created TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id),
                    stage TEXT NOT NULL, status TEXT NOT NULL, started TEXT NOT NULL,
                    finished TEXT, count INTEGER, error TEXT
                );
            """)

    def connect(self):
        db = sqlite3.connect(self.root / "history.sqlite3")
        db.row_factory = sqlite3.Row
        return db

    def recover_interrupted(self):
        with (self.root / "active.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            with closing(self.connect()) as db, db:
                db.execute("""UPDATE events SET status='failed', finished=?,
                           error='サーバー停止により中断されました。' WHERE status='running'""", (now(),))

        return False

    def history(self):
        locked = self.recover_interrupted()
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            runs = [dict(row) for row in db.execute(
                "SELECT * FROM runs ORDER BY created DESC LIMIT 30"
            )]
            for run in runs:
                run["events"] = [dict(row) for row in db.execute(
                    "SELECT * FROM events WHERE run_id = ? ORDER BY id", (run["id"],)
                )]
            running = db.execute(
                "SELECT EXISTS(SELECT 1 FROM events WHERE status = 'running')"
            ).fetchone()[0]
        return {"runs": runs, "busy": locked or bool(running)}

    def start(self, action, target=None, run_id=None):
        if action not in (*STAGES, "all", "retry"):
            raise ValueError("不明な操作です。")
        if target is not None:
            try:
                target = date.fromisoformat(target).isoformat()
            except (ValueError, TypeError):
                raise ValueError("対象日は YYYY-MM-DD で指定してください。") from None
        if run_id is not None and not isinstance(run_id, str):
            raise ValueError("無効な実行 ID です。")
        lock = (self.root / "active.lock").open("a")
        owner = None
        try:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Conflict("別の工程を実行中です。") from None
            with closing(self.connect()) as db, db:
                db.execute("""UPDATE events SET status='failed', finished=?,
                           error='サーバー停止により中断されました。' WHERE status='running'""", (now(),))
                if action in ("collect", "all") and run_id is None:
                    run_id = "admin-" + uuid4().hex
                    target = target or datetime.now(ZoneInfo("Asia/Tokyo")).date().isoformat()
                    db.execute("INSERT INTO runs VALUES (?, ?, ?)", (run_id, target, now()))
                    stages = STAGES if action == "all" else ("collect",)
                    earlier = {}
                else:
                    run = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
                    if run is None:
                        raise Conflict("先にデータを収集してください。")
                    target = run["target"]
                    events = db.execute("SELECT * FROM events WHERE run_id=? ORDER BY id",
                                        (run_id,)).fetchall()
                    latest = {event["stage"]: event for event in events}
                    earlier = {key: self.root / run_id / str(event["id"])
                               for key, event in latest.items() if event["status"] == "succeeded"}
                    if action == "retry":
                        if not events or events[-1]["status"] != "failed":
                            raise Conflict("再実行できる失敗工程がありません。")
                        action = events[-1]["stage"]
                    if action not in STAGES or action in earlier:
                        raise Conflict("この工程は再実行できません。")
                    if STAGES.index(action) and STAGES[STAGES.index(action) - 1] not in earlier:
                        raise Conflict("前の工程を完了してください。")
                    stages = (action,)
                if self.shared_lock is not None:
                    try:
                        owner = self.shared_lock.acquire(f"admin:{run_id}")
                    except Busy as exc:
                        raise Conflict(str(exc)) from None
                event_id = self.begin(db, run_id, stages[0])
            Thread(target=self.work, args=(lock, run_id, target, stages, earlier, event_id, owner),
                   daemon=True).start()
        except BaseException:
            try:
                if owner is not None:
                    self.shared_lock.release(owner)
            finally:
                lock.close()
            raise
        return run_id

    @staticmethod
    def begin(db, run_id, stage):
        return db.execute(
            "INSERT INTO events(run_id,stage,status,started) VALUES (?,?,'running',?)",
            (run_id, stage, now()),
        ).lastrowid

    def work(self, lock, run_id, target, stages, earlier, event_id, owner):
        with lock, closing(self.connect()) as db:
            try:
                self.run_stages(db, lock, run_id, target, stages, earlier, event_id)
            finally:
                if owner is not None:
                    try:
                        self.shared_lock.release(owner)
                    except LockUnavailable as exc:
                        with db:
                            db.execute(
                                "UPDATE events SET error=? WHERE id=(SELECT MAX(id) FROM events WHERE run_id=?)",
                                (str(exc), run_id),
                            )

    def run_stages(self, db, lock, run_id, target, stages, earlier, event_id):
        for index, stage in enumerate(stages):
            output = self.root / run_id / str(event_id)
            try:
                count = self.execute(stage, output, earlier, target, run_id, lock_fd=lock.fileno())
            except Exception as exc:
                # Keep credentials and dependency exception contents out of HTTP responses.
                error = f"{type(exc).__name__}: {STAGE_LABELS[stage]}に失敗しました。"
                if isinstance(exc, subprocess.CalledProcessError):
                    error += f" 収集プログラム終了コード {exc.returncode}。"
                elif isinstance(exc, subprocess.TimeoutExpired):
                    error += " 収集が制限時間を超過しました。"
                with db:
                    db.execute("UPDATE events SET status='failed', finished=?, error=? WHERE id=?",
                               (now(), error, event_id))
                return
            earlier[stage] = output
            with db:
                db.execute("UPDATE events SET status='succeeded', finished=?, count=? WHERE id=?",
                           (now(), count, event_id))
                if index + 1 < len(stages):
                    event_id = self.begin(db, run_id, stages[index + 1])
