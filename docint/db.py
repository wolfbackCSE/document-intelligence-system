import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .config import settings

_local = threading.local()


def connect() -> sqlite3.Connection:
    """One connection per thread, per database path."""
    path = str(settings.db_path)
    conn = getattr(_local, "conn", None)
    if conn is None or _local.path != path:
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        settings.files_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, timeout=60, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        _local.conn, _local.path = conn, path
    return conn


def init():
    connect().executescript((Path(__file__).parent / "schema.sql").read_text())


@contextmanager
def tx():
    """Write transaction. IMMEDIATE takes the write lock up front, so no lock upgrades can deadlock."""
    conn = connect()
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def rows(sql, args=()):
    return [dict(r) for r in connect().execute(sql, args)]


def one(sql, args=()):
    r = connect().execute(sql, args).fetchone()
    return dict(r) if r else None


def log(conn, document_id, event, detail=None, record_id=None, actor="system"):
    conn.execute(
        "INSERT INTO history(document_id, record_id, at, actor, event, detail) VALUES (?,?,?,?,?,?)",
        (document_id, record_id, time.time(), actor, event, json.dumps(detail or {}, default=str)))
