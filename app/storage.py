"""SQLite file for work orders and chat sessions, so both survive an API restart."""
import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))

SCHEMA = """
CREATE TABLE IF NOT EXISTS work_orders (
    seq            INTEGER PRIMARY KEY AUTOINCREMENT,
    id             TEXT UNIQUE NOT NULL,
    created_at     TEXT NOT NULL,
    session_id     TEXT,
    building_id    TEXT NOT NULL,
    building       TEXT,
    sop_id         TEXT NOT NULL,
    priority       TEXT NOT NULL,
    team           TEXT NOT NULL,
    title          TEXT NOT NULL,
    description    TEXT,
    notify         TEXT,
    incident_start TEXT,
    status         TEXT NOT NULL DEFAULT 'open',
    evidence       TEXT
);
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    data       TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


class Storage:
    def __init__(self, path: Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._db.executescript(SCHEMA)

    # ---------- work orders ----------

    def create_work_order(self, wo: dict) -> dict:
        now = datetime.now(IST).isoformat(timespec="seconds")
        with self._lock, self._db:
            cur = self._db.execute(
                "INSERT INTO work_orders (id, created_at, session_id, building_id, building, sop_id, priority, team,"
                " title, description, notify, incident_start, evidence) VALUES ('pending',?,?,?,?,?,?,?,?,?,?,?,?)",
                (now, wo.get("session_id"), wo["building_id"], wo.get("building"), wo["sop_id"], wo["priority"],
                 wo["team"], wo["title"], wo.get("description"), wo.get("notify"), wo.get("incident_start"),
                 json.dumps(wo.get("evidence"), ensure_ascii=False)))
            wo_id = f"WO-{cur.lastrowid:04d}"
            self._db.execute("UPDATE work_orders SET id=? WHERE seq=?", (wo_id, cur.lastrowid))
        return self.get_work_order(wo_id)

    def get_work_order(self, wo_id: str) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM work_orders WHERE id=?", (wo_id,)).fetchone()
        return _wo(row) if row else None

    def find_open_work_order(self, building_id: str, sop_id: str, incident_start: str | None) -> dict | None:
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM work_orders WHERE building_id=? AND sop_id=? AND status='open'"
                " AND incident_start IS ? ORDER BY seq LIMIT 1", (building_id, sop_id, incident_start)).fetchone()
        return _wo(row) if row else None

    def list_work_orders(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM work_orders ORDER BY seq").fetchall()
        return [_wo(r) for r in rows]

    # ---------- sessions ----------

    def load_session(self, session_id: str) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT data FROM sessions WHERE session_id=?", (session_id,)).fetchone()
        return json.loads(row["data"]) if row else None

    def save_session(self, session_id: str, data: dict) -> None:
        now = datetime.now(IST).isoformat(timespec="seconds")
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO sessions (session_id, data, updated_at) VALUES (?,?,?) "
                "ON CONFLICT(session_id) DO UPDATE SET data=excluded.data, updated_at=excluded.updated_at",
                (session_id, json.dumps(data, ensure_ascii=False), now))


def _wo(row: sqlite3.Row) -> dict:
    d = dict(row)
    d.pop("seq", None)
    d["evidence"] = json.loads(d["evidence"]) if d.get("evidence") else None
    return d
