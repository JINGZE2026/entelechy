"""P1-6: 技能策展（curator）——归档长期未使用/低成功率的技能（可逆）。

借 Hermes curator 思路：技能只增不减会污染检索与提示词预算，因此定期把
「从未使用且创建超过 N 天」或「成功率过低」的技能移动到 ``<skill_dir>/_archive/``，
保留来源/使用统计 provenance，支持恢复。不删除、不绕过 PromotionGate（晋升仍走
人工证据门禁），仅做可逆归档。
"""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any


def curate_skills(
    skill_dir: str | Path,
    *,
    archive_unused_days: int = 30,
    min_success_rate: float | None = None,
    min_use: int = 1,
    dry_run: bool = False,
    now: float | None = None,
) -> dict[str, Any]:
    """Archive stale skills; returns ``{archived, kept, skipped, dry_run}``."""
    from entelechy.memory.skill_memory import SkillMemory

    root = Path(skill_dir).expanduser()
    now_ts = float(now if now is not None else time.time())
    archive_root = root / "_archive"
    archived: list[str] = []
    skipped: list[str] = []
    kept = 0
    try:
        memory = SkillMemory(skill_dir=str(root))
        records = memory.list_skills()
    except Exception:  # noqa: BLE001
        records = []
    record_map = {}
    for rec in records or []:
        if isinstance(rec, dict):
            data = dict(rec)
        else:
            meta = getattr(rec, "metadata", None) or {}
            data = dict(meta) if isinstance(meta, dict) else {}
            data["name"] = getattr(rec, "name", "")
        if data.get("name"):
            record_map[str(data["name"])] = data
    if not root.is_dir():
        return {"archived": [], "kept": 0, "skipped": [], "dry_run": bool(dry_run)}
    for folder in sorted(root.iterdir()):
        if not folder.is_dir() or folder.name.startswith("_") or folder.name.startswith("."):
            continue
        name = folder.name
        rec = record_map.get(name, {})
        meta_path = folder / "metadata.json"
        meta: dict[str, Any] = {}
        if meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                meta = {}
        merged = {**meta, **rec}
        if merged.get("pinned") or merged.get("protected"):
            skipped.append(name)
            kept += 1
            continue
        use_count = int(merged.get("use_count") or 0)
        success_rate = merged.get("success_rate")
        created_at = merged.get("created_at") or meta.get("installed_at")
        created_ts: float | None = None
        if created_at is not None:
            try:
                created_ts = float(created_at)
            except (TypeError, ValueError):
                try:
                    from datetime import datetime

                    created_ts = datetime.fromisoformat(str(created_at).replace("Z", "+00:00")).timestamp()
                except ValueError:
                    created_ts = None
        if created_ts is None:
            created_ts = folder.stat().st_mtime
        age_days = max(0.0, (now_ts - created_ts) / 86400.0)
        reason = ""
        if use_count < int(min_use) and age_days >= float(archive_unused_days):
            reason = f"unused for {age_days:.1f} days (use_count={use_count})"
        elif (
            min_success_rate is not None
            and use_count >= int(min_use)
            and success_rate is not None
            and float(success_rate) < float(min_success_rate)
        ):
            reason = f"low success_rate={float(success_rate):.2f} over {use_count} uses"
        if not reason:
            kept += 1
            continue
        archived.append(name)
        if dry_run:
            continue
        dest = archive_root / name
        archive_root.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            shutil.rmtree(dest, ignore_errors=True)
        # record provenance before moving
        provenance = {
            "name": name,
            "archived_at": now_ts,
            "reason": reason,
            "use_count": use_count,
            "success_rate": success_rate,
            "source": merged.get("source") or "local",
        }
        try:
            (folder / ".archive_provenance.json").write_text(
                json.dumps(provenance, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except OSError:
            pass
        shutil.move(str(folder), str(dest))
    return {"archived": archived, "kept": kept, "skipped": skipped, "dry_run": bool(dry_run)}


def restore_skill(skill_dir: str | Path, name: str) -> bool:
    """Restore an archived skill back to the active skills directory."""
    root = Path(skill_dir).expanduser()
    src = root / "_archive" / name
    if not src.is_dir():
        return False
    dest = root / name
    if dest.exists():
        return False
    shutil.move(str(src), str(dest))
    return True
