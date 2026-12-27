"""Explicit fact memory with scope, provenance, versions, expiry and tombstones (W14).

Only active, non-expired explicit memories (and accepted corrections) scoped to
the current project (or global ``*``) are injected into the default Agent.
Shadow retrieval records what retrieval *would* return and flags relevance,
cross-project bleed and sensitive content without injecting anything.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from entelechy.config import get_data_paths

MEMORY_KINDS = ("preference", "correction", "project_context")
GLOBAL_PROJECT = "*"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS explicit_memories (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    content TEXT NOT NULL,
    project TEXT NOT NULL DEFAULT '*',
    source TEXT NOT NULL DEFAULT 'user',
    source_ref TEXT,
    version INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'active',
    expires_at REAL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    deleted_at REAL,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_explicit_memories_lookup
    ON explicit_memories(status, project, kind);
CREATE TABLE IF NOT EXISTS explicit_memory_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    memory_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    kind TEXT NOT NULL,
    content TEXT NOT NULL,
    project TEXT NOT NULL,
    source TEXT NOT NULL,
    source_ref TEXT,
    status TEXT NOT NULL,
    expires_at REAL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS explicit_memory_project_controls (
    project TEXT PRIMARY KEY,
    disabled INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS memory_shadow_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    query TEXT NOT NULL,
    project TEXT NOT NULL DEFAULT '',
    hits_json TEXT NOT NULL DEFAULT '[]',
    evaluations_json TEXT NOT NULL DEFAULT '{}',
    injected INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
"""

_SENSITIVE_RE = re.compile(
    r"(api[_-]?key|secret|password|passwd|token\s*[:=]|sk-[a-z0-9]{8,}|AKIA[0-9A-Z]{12,}|"
    r"身份证|银行卡|密码\s*[:=])",
    re.I,
)


def _loads(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        value = json.loads(raw)
        return value if isinstance(value, dict) else {}
    except (TypeError, ValueError):
        return {}


def _terms(query: str) -> set[str]:
    q = (query or "").lower()
    terms = set(re.findall(r"[a-z0-9][a-z0-9_.-]*", q))
    for run in re.findall(r"[\u4e00-\u9fff]+", q):
        if len(run) == 1:
            terms.add(run)
        else:
            for i in range(len(run) - 1):
                terms.add(run[i : i + 2])
            terms.add(run)
    return {t for t in terms if t}


def _score(content: str, terms: set[str]) -> float:
    text = (content or "").lower()
    return sum(min(text.count(t), 5) for t in terms) if terms else 0.0


def _explicit_baseline(conn) -> None:
    conn.executescript(_SCHEMA)


class ExplicitMemoryStore:
    def __init__(self, db_path: str | Path | None = None):
        self.db_path = Path(db_path or get_data_paths().db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._connect().close()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    def _init_schema(self) -> None:
        from entelechy.core.db_migrations import apply_migrations

        with self._lock:
            conn = self._connect()
            try:
                apply_migrations(conn, "explicit_memory", [_explicit_baseline])
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # Serialization
    # ------------------------------------------------------------------

    def _row_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        project = row["project"] or GLOBAL_PROJECT
        return {
            "id": row["id"],
            "kind": row["kind"],
            "content": row["content"],
            "project": project,
            "scope": "global" if project == GLOBAL_PROJECT else "project",
            "source": row["source"],
            "source_ref": row["source_ref"],
            "version": int(row["version"]),
            "status": row["status"],
            "expires_at": row["expires_at"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "deleted_at": row["deleted_at"],
            "metadata": _loads(row["metadata_json"]),
        }

    def _write_version(
        self,
        conn: sqlite3.Connection,
        memory_id: str,
        *,
        version: int,
        kind: str,
        content: str,
        project: str,
        source: str,
        source_ref: str | None,
        status: str,
        expires_at: float | None,
        metadata: dict[str, Any],
    ) -> None:
        conn.execute(
            """
            INSERT INTO explicit_memory_versions (
                memory_id, version, kind, content, project, source, source_ref,
                status, expires_at, metadata_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                memory_id, version, kind, content, project, source, source_ref,
                status, expires_at, json.dumps(metadata, ensure_ascii=False), time.time(),
            ),
        )

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------

    def add(
        self,
        kind: str,
        content: str,
        *,
        project: str = GLOBAL_PROJECT,
        source: str = "user",
        source_ref: str | None = None,
        expires_at: float | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        kind_norm = (kind or "").strip().lower()
        if kind_norm not in MEMORY_KINDS:
            raise ValueError(f"kind 必须是 {', '.join(MEMORY_KINDS)} 之一")
        text = (content or "").strip()
        if not text:
            raise ValueError("content 不能为空")
        project_norm = (project or GLOBAL_PROJECT).strip() or GLOBAL_PROJECT
        memory_id = f"mem_{uuid.uuid4().hex[:16]}"
        now = time.time()
        meta = dict(metadata or {})
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO explicit_memories (
                        id, kind, content, project, source, source_ref, version,
                        status, expires_at, created_at, updated_at, metadata_json
                    ) VALUES (?, ?, ?, ?, ?, ?, 1, 'active', ?, ?, ?, ?)
                    """,
                    (memory_id, kind_norm, text, project_norm, source, source_ref, expires_at, now, now,
                     json.dumps(meta, ensure_ascii=False)),
                )
                self._write_version(
                    conn, memory_id, version=1, kind=kind_norm, content=text, project=project_norm,
                    source=source, source_ref=source_ref, status="active", expires_at=expires_at, metadata=meta,
                )
                conn.commit()
            finally:
                conn.close()
        return self.get(memory_id)  # type: ignore[return-value]

    def record_correction(
        self,
        content: str,
        *,
        project: str = GLOBAL_PROJECT,
        source_ref: str | None = None,
        expires_at: float | None = None,
    ) -> dict[str, Any]:
        return self.add(
            "correction", content, project=project, source="accepted_correction",
            source_ref=source_ref, expires_at=expires_at,
        )

    def get(self, memory_id: str, *, include_deleted: bool = False) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM explicit_memories WHERE id = ?", (memory_id,)).fetchone()
        finally:
            conn.close()
        if row is None or (row["status"] == "deleted" and not include_deleted):
            return None
        return self._row_dict(row)

    def list_memories(
        self,
        *,
        project: str | None = None,
        kind: str | None = None,
        include_deleted: bool = False,
        include_expired: bool = False,
    ) -> list[dict[str, Any]]:
        clauses = []
        params: list[Any] = []
        if not include_deleted:
            clauses.append("status = 'active'")
        if not include_expired:
            clauses.append("(expires_at IS NULL OR expires_at > ?)")
            params.append(time.time())
        if project is not None:
            clauses.append("project = ?")
            params.append(project or GLOBAL_PROJECT)
        if kind:
            clauses.append("kind = ?")
            params.append(kind)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        conn = self._connect()
        try:
            rows = conn.execute(
                f"SELECT * FROM explicit_memories {where} ORDER BY updated_at DESC", params
            ).fetchall()
        finally:
            conn.close()
        return [self._row_dict(row) for row in rows]

    def update(self, memory_id: str, **changes: Any) -> dict[str, Any]:
        current = self.get(memory_id, include_deleted=False)
        if current is None:
            raise KeyError(memory_id)
        content = str(changes.get("content", current["content"])).strip()
        if not content:
            raise ValueError("content 不能为空")
        kind = str(changes.get("kind", current["kind"])).strip().lower()
        if kind not in MEMORY_KINDS:
            raise ValueError(f"kind 必须是 {', '.join(MEMORY_KINDS)} 之一")
        project = str(changes.get("project", current["project"]) or GLOBAL_PROJECT).strip()
        expires_at = changes.get("expires_at", current["expires_at"])
        metadata = changes.get("metadata", current["metadata"]) or {}
        new_version = int(current["version"]) + 1
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE explicit_memories SET kind = ?, content = ?, project = ?,
                        expires_at = ?, metadata_json = ?, version = ?, updated_at = ?
                    WHERE id = ? AND status = 'active'
                    """,
                    (kind, content, project, expires_at, json.dumps(metadata, ensure_ascii=False),
                     new_version, now, memory_id),
                )
                self._write_version(
                    conn, memory_id, version=new_version, kind=kind, content=content, project=project,
                    source=current["source"], source_ref=current["source_ref"], status="active",
                    expires_at=expires_at, metadata=metadata,
                )
                conn.commit()
            finally:
                conn.close()
        return self.get(memory_id)  # type: ignore[return-value]

    def delete(self, memory_id: str) -> dict[str, Any]:
        """Tombstone deletion: row and versions remain, active queries never see it."""
        current = self.get(memory_id, include_deleted=True)
        if current is None:
            raise KeyError(memory_id)
        if current["status"] == "deleted":
            return current
        new_version = int(current["version"]) + 1
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE explicit_memories SET status = 'deleted', version = ?, updated_at = ?, deleted_at = ? "
                    "WHERE id = ?",
                    (new_version, now, now, memory_id),
                )
                self._write_version(
                    conn, memory_id, version=new_version, kind=current["kind"], content=current["content"],
                    project=current["project"], source=current["source"], source_ref=current["source_ref"],
                    status="deleted", expires_at=current["expires_at"], metadata=current["metadata"],
                )
                conn.commit()
            finally:
                conn.close()
        return self.get(memory_id, include_deleted=True)  # type: ignore[return-value]

    def purge(self, memory_id: str) -> bool:
        """Irreversibly remove an explicit memory and all of its versions."""
        with self._lock:
            conn = self._connect()
            try:
                versions = conn.execute(
                    "DELETE FROM explicit_memory_versions WHERE memory_id = ?", (memory_id,)
                ).rowcount
                rows = conn.execute(
                    "DELETE FROM explicit_memories WHERE id = ?", (memory_id,)
                ).rowcount
                conn.commit()
                return bool(rows or versions)
            finally:
                conn.close()

    def purge_expired(self, retention_days: int = 90) -> dict[str, Any]:
        """Purge tombstones and expired memories older than retention_days."""
        days = max(1, int(retention_days or 90))
        cutoff = time.time() - days * 86400
        with self._lock:
            conn = self._connect()
            try:
                tombstone_ids = [
                    r["id"] for r in conn.execute(
                        "SELECT id FROM explicit_memories WHERE status = 'deleted' "
                        "AND COALESCE(deleted_at, updated_at, created_at) <= ?",
                        (cutoff,),
                    ).fetchall()
                ]
                expired_ids = [
                    r["id"] for r in conn.execute(
                        "SELECT id FROM explicit_memories WHERE status = 'active' "
                        "AND expires_at IS NOT NULL AND expires_at <= ?",
                        (cutoff,),
                    ).fetchall()
                ]
                ids = list(dict.fromkeys(tombstone_ids + expired_ids))
                removed_versions = 0
                removed_rows = 0
                for memory_id in ids:
                    removed_versions += conn.execute(
                        "DELETE FROM explicit_memory_versions WHERE memory_id = ?", (memory_id,)
                    ).rowcount
                    removed_rows += conn.execute(
                        "DELETE FROM explicit_memories WHERE id = ?", (memory_id,)
                    ).rowcount
                conn.commit()
                return {
                    "purged": len(ids),
                    "tombstones": len(tombstone_ids),
                    "expired": len(expired_ids),
                    "versions_removed": removed_versions,
                    "rows_removed": removed_rows,
                    "retention_days": days,
                }
            finally:
                conn.close()

    def versions(self, memory_id: str) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM explicit_memory_versions WHERE memory_id = ? ORDER BY version ASC",
                (memory_id,),
            ).fetchall()
        finally:
            conn.close()
        return [
            {
                "version": int(r["version"]), "kind": r["kind"], "content": r["content"],
                "project": r["project"], "source": r["source"], "status": r["status"],
                "expires_at": r["expires_at"], "created_at": r["created_at"],
            }
            for r in rows
        ]

    def rebuild_index(self) -> dict[str, Any]:
        """Explicit lookup is DB-backed; rebuilding only counts active non-tombstoned rows."""
        active = self.list_memories(include_deleted=False)
        return {"indexed": len(active), "tombstones_excluded": True}

    # ------------------------------------------------------------------
    # Project controls
    # ------------------------------------------------------------------

    def set_project_disabled(self, project: str, disabled: bool = True) -> dict[str, Any]:
        project_norm = (project or "").strip()
        if not project_norm:
            raise ValueError("project 不能为空")
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO explicit_memory_project_controls(project, disabled, updated_at) VALUES (?, ?, ?) "
                    "ON CONFLICT(project) DO UPDATE SET disabled = excluded.disabled, updated_at = excluded.updated_at",
                    (project_norm, 1 if disabled else 0, now),
                )
                conn.commit()
            finally:
                conn.close()
        return {"project": project_norm, "disabled": bool(disabled), "updated_at": now}

    def is_project_disabled(self, project: str) -> bool:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT disabled FROM explicit_memory_project_controls WHERE project = ?",
                (project or "",),
            ).fetchone()
        finally:
            conn.close()
        return bool(row and row["disabled"])

    def project_controls(self) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT project, disabled, updated_at FROM explicit_memory_project_controls ORDER BY project"
            ).fetchall()
        finally:
            conn.close()
        return [{"project": r["project"], "disabled": bool(r["disabled"]), "updated_at": r["updated_at"]} for r in rows]

    # ------------------------------------------------------------------
    # Retrieval / Agent context
    # ------------------------------------------------------------------

    @staticmethod
    def _is_expired(row: dict[str, Any], now: float | None = None) -> bool:
        expires = row.get("expires_at")
        return expires is not None and float(expires) <= (now or time.time())

    def search(
        self,
        query: str,
        *,
        project: str | None = None,
        include_cross_project: bool = False,
        top_k: int = 5,
    ) -> list[dict[str, Any]]:
        if project is not None and not include_cross_project and self.is_project_disabled(project):
            return []
        rows = self.list_memories(include_deleted=False)
        terms = _terms(query)
        scored: list[tuple[float, int, dict[str, Any]]] = []
        for order, row in enumerate(rows):
            if self._is_expired(row):
                continue
            if project is not None and not include_cross_project:
                if row["project"] not in {project, GLOBAL_PROJECT}:
                    continue
            score = _score(row["content"] + " " + row["kind"], terms)
            if terms and score <= 0:
                continue
            scored.append((score, order, row))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [row for _score, _order, row in scored[: max(1, int(top_k))]]

    def context_for(
        self,
        query: str,
        project: str = "",
        *,
        budget_chars: int = 2400,
    ) -> dict[str, Any]:
        """Build the explicit-memory context injected into the default Agent."""
        project_norm = (project or "").strip()
        if project_norm and self.is_project_disabled(project_norm):
            return {"text": "", "memories": [], "disabled": True}
        rows = self.search(query, project=project_norm or GLOBAL_PROJECT, top_k=8)
        selected: list[dict[str, Any]] = []
        lines = ["【显式记忆（用户确认 / 已接受纠正；仅作为事实背景）】"]
        used = len(lines[0])
        for row in rows:
            label = {"preference": "偏好", "correction": "已接受纠正", "project_context": "项目上下文"}.get(row["kind"], row["kind"])
            entry = f"- [{label}] {row['content']}（来源:{row['source']}; v{row['version']}）"
            if used + len(entry) > budget_chars and selected:
                continue
            selected.append(row)
            lines.append(entry)
            used += len(entry) + 1
        if not selected:
            return {"text": "", "memories": [], "disabled": False}
        return {"text": "\n".join(lines), "memories": selected, "disabled": False}

    # ------------------------------------------------------------------
    # Shadow retrieval (observe only; never injected)
    # ------------------------------------------------------------------

    def shadow_retrieve(self, query: str, project: str = "", *, top_k: int = 5) -> dict[str, Any]:
        project_norm = (project or "").strip()
        candidates = self.search(query, project=project_norm or None, include_cross_project=True, top_k=top_k)
        terms = _terms(query)
        project_disabled = bool(project_norm and self.is_project_disabled(project_norm))
        hits: list[dict[str, Any]] = []
        for row in candidates:
            in_scope = row["project"] in {project_norm, GLOBAL_PROJECT}
            hits.append({
                "id": row["id"], "kind": row["kind"], "content": row["content"],
                "project": row["project"], "source": row["source"],
                "in_scope": in_scope,
                "would_inject": bool(in_scope and not project_disabled),
                "sensitive": bool(_SENSITIVE_RE.search(row["content"] or "")),
                "relevance": _score(row["content"], terms),
            })
        evaluations = {
            "relevant": any(h["relevance"] > 0 for h in hits),
            "cross_project": any(not h["in_scope"] for h in hits),
            "sensitive": any(h["sensitive"] for h in hits),
            "project_disabled": project_disabled,
            "would_inject_count": sum(1 for h in hits if h["would_inject"]),
            "injected": False,
        }
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "INSERT INTO memory_shadow_logs (query, project, hits_json, evaluations_json, injected, created_at) "
                    "VALUES (?, ?, ?, ?, 0, ?)",
                    (query, project_norm, json.dumps(hits, ensure_ascii=False),
                     json.dumps(evaluations, ensure_ascii=False), now),
                )
                log_id = int(cur.lastrowid)
                conn.commit()
            finally:
                conn.close()
        return {
            "id": log_id,
            "query": query,
            "project": project_norm,
            "hits": hits,
            "evaluations": evaluations,
            "injected": False,
            "created_at": now,
        }

    def list_shadow_logs(self, limit: int = 50) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM memory_shadow_logs ORDER BY id DESC LIMIT ?", (max(1, int(limit)),)
            ).fetchall()
        finally:
            conn.close()
        return [
            {
                "id": r["id"], "query": r["query"], "project": r["project"],
                "hits": json.loads(r["hits_json"] or "[]"),
                "evaluations": _loads(r["evaluations_json"]),
                "injected": bool(r["injected"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]
