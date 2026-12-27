"""Schema versioning + migration framework regressions."""
from __future__ import annotations

import sqlite3

import pytest

from entelechy.core.db_migrations import apply_migrations, schema_version


def _connect(tmp_path, name: str) -> sqlite3.Connection:
    conn = sqlite3.connect(tmp_path / name)
    conn.row_factory = sqlite3.Row
    return conn


def test_apply_migrations_in_order_then_idempotent(tmp_path):
    calls: list[str] = []

    def m1(conn):
        calls.append("m1")
        conn.execute("CREATE TABLE IF NOT EXISTS t1 (id INTEGER)")

    def m2(conn):
        calls.append("m2")
        conn.execute("CREATE TABLE IF NOT EXISTS t2 (id INTEGER)")

    conn = _connect(tmp_path, "a.db")
    assert apply_migrations(conn, "ns", [m1, m2]) == 2
    assert calls == ["m1", "m2"]
    assert schema_version(conn, "ns") == 2
    conn.close()

    conn = _connect(tmp_path, "a.db")
    assert apply_migrations(conn, "ns", [m1, m2]) == 2
    assert calls == ["m1", "m2"]  # no re-application
    conn.close()


def test_failed_migration_keeps_previous_version(tmp_path):
    def m1(conn):
        conn.execute("CREATE TABLE IF NOT EXISTS t1 (id INTEGER)")

    def boom(conn):
        raise RuntimeError("boom")

    conn = _connect(tmp_path, "b.db")
    with pytest.raises(RuntimeError):
        apply_migrations(conn, "ns", [m1, boom])
    assert schema_version(conn, "ns") == 1
    conn.close()


def test_session_manager_migrates_legacy_db(tmp_path):
    from entelechy.memory.session_manager import SessionManager

    db = tmp_path / "sessions.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT, "
        "created_at TEXT, updated_at TEXT, message_count INTEGER DEFAULT 0)"
    )
    conn.execute("INSERT INTO sessions VALUES ('s1','legacy','2026-01-01','2026-01-01',0)")
    conn.commit()
    conn.close()

    SessionManager(db)
    conn = sqlite3.connect(db)
    cols = {row[1] for row in conn.execute("PRAGMA table_info(sessions)")}
    assert {"project", "folder", "summary"} <= cols
    version = conn.execute(
        "SELECT version FROM entelechy_schema_migrations WHERE namespace='sessions'"
    ).fetchone()
    assert version is not None and version[0] == 4
    assert conn.execute("SELECT id FROM sessions WHERE id='s1'").fetchone()[0] == "s1"
    conn.close()


def test_episodic_store_migrates_legacy_db(tmp_path):
    from entelechy.memory.episodic_store import EpisodicStore

    db = tmp_path / "epi.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE episodes (id INTEGER PRIMARY KEY AUTOINCREMENT, query TEXT, "
        "response TEXT, trace_json TEXT, success INTEGER, created_at TEXT)"
    )
    conn.execute(
        "INSERT INTO episodes (query,response,trace_json,success,created_at) "
        "VALUES ('q','a','[]',1,'2026-01-01')"
    )
    conn.commit()
    conn.close()

    EpisodicStore(str(db))
    conn = sqlite3.connect(db)
    cols = {row[1] for row in conn.execute("PRAGMA table_info(episodes)")}
    assert {"archived", "project", "tags"} <= cols
    version = conn.execute(
        "SELECT version FROM entelechy_schema_migrations WHERE namespace='episodic'"
    ).fetchone()
    assert version is not None and version[0] == 1
    assert conn.execute("SELECT response FROM episodes").fetchone()[0] == "a"
    conn.close()


def test_explicit_memory_store_versions_schema_and_reattaches(tmp_path):
    from entelechy.memory.explicit_memory import ExplicitMemoryStore

    db = tmp_path / "explicit.db"
    ExplicitMemoryStore(db)
    conn = sqlite3.connect(db)
    version = conn.execute(
        "SELECT version FROM entelechy_schema_migrations WHERE namespace='explicit_memory'"
    ).fetchone()
    assert version is not None and version[0] == 1
    conn.close()
    ExplicitMemoryStore(db)  # idempotent re-init