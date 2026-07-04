"""Audit logger for harness operations."""
from __future__ import annotations

import csv
import json
import logging
import os
from datetime import datetime, timezone
from typing import Any

from entelechy.harness.types import AuditRecord

logger = logging.getLogger(__name__)


class AuditLogger:
    """Stores audit logs in JSONL files with daily rotation."""

    def __init__(self, audit_dir: str) -> None:
        self.audit_dir = audit_dir
        os.makedirs(self.audit_dir, exist_ok=True)

    def _current_file(self) -> str:
        """Return the current audit log filename."""
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        return os.path.join(self.audit_dir, f"audit_{today}.jsonl")

    def log(self, record: AuditRecord) -> None:
        """Append a single audit record to the current log file."""
        log_file = self._current_file()
        entry = {
            "timestamp": record.timestamp,
            "action": record.action,
            "result": record.result,
            "user_id": record.user_id,
            "trace_id": record.trace_id,
        }
        with open(log_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def query(self, since: str | None = None, action_type: str | None = None) -> list[AuditRecord]:
        """Query audit records with optional filters."""
        records: list[AuditRecord] = []
        if not os.path.exists(self.audit_dir):
            return records

        for filename in os.listdir(self.audit_dir):
            if not filename.startswith("audit_") or not filename.endswith(".jsonl"):
                continue
            filepath = os.path.join(self.audit_dir, filename)
            try:
                with open(filepath, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            entry = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        # Filter by since timestamp
                        if since is not None:
                            if entry.get("timestamp", "") < since:
                                continue
                        # Filter by action type
                        if action_type is not None and entry.get("action") != action_type:
                            continue
                        records.append(
                            AuditRecord(
                                timestamp=entry.get("timestamp", ""),
                                action=entry.get("action", ""),
                                result=entry.get("result", ""),
                                user_id=entry.get("user_id", ""),
                                trace_id=entry.get("trace_id", ""),
                            )
                        )
            except Exception as exc:
                logger.warning("Failed to read audit file %s: %s", filepath, exc)

        # Sort by timestamp ascending
        records.sort(key=lambda r: r.timestamp)
        return records

    def export(self, path: str) -> None:
        """Export all audit records to a CSV file."""
        records = self.query()
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["timestamp", "action", "result", "user_id", "trace_id"])
            for r in records:
                writer.writerow([r.timestamp, r.action, r.result, r.user_id, r.trace_id])
