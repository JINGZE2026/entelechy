"""C8: SQL 数据分析连接器（DuckDB 优先，缺失时自动回退 SQLite 引擎）。

只允许只读 SELECT/WITH 查询；把工作区里的 CSV/TSV/JSON/Excel 注册成表后
用一条 SQL 完成分组、聚合、透视、关联与窗口统计，避免模型手写大量 pandas。
"""
from __future__ import annotations

import csv
import json
import logging
import re
import sqlite3
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_DATA_EXTS = (".csv", ".tsv", ".json", ".xlsx", ".xls")
_WRITE_RE = re.compile(
    r"^\s*(insert|update|delete|drop|alter|create|replace|truncate|attach|detach|"
    r"copy|pragma|vacuum|call|merge|grant|revoke|export|import|load)\b",
    re.IGNORECASE,
)
_TABLE_NAME_RE = re.compile(r"[^0-9A-Za-z_\u4e00-\u9fff]+")


def _is_readonly_sql(sql: str) -> bool:
    text = str(sql or "").strip().rstrip(";").strip()
    if not text or ";" in text:
        return False
    if _WRITE_RE.match(text):
        return False
    return bool(re.match(r"^(select|with)\b", text, re.IGNORECASE))


def _table_name(raw: str) -> str:
    name = _TABLE_NAME_RE.sub("_", str(raw or "").strip()).strip("_")
    if not name:
        name = "t"
    if name[0].isdigit():
        name = f"t_{name}"
    return name.lower()


def _resolve_path(workspace: Path, raw: str) -> Path:
    root = workspace.expanduser().resolve()
    path = Path(str(raw)).expanduser()
    if not path.is_absolute():
        path = root / path
    resolved = path.resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise PermissionError(f"数据文件必须位于当前工作区内: {raw}") from exc
    return resolved


def _discover_sources(workspace: Path) -> list[tuple[str, Path]]:
    found: list[tuple[str, Path]] = []
    if not workspace.is_dir():
        return found
    for path in sorted(workspace.iterdir()):
        if not path.is_file() or path.name.startswith("."):
            continue
        if path.suffix.lower() not in _DATA_EXTS:
            continue
        found.append((_table_name(path.stem), path))
    return found[:10]


def resolve_sources(sources: Any, workspace: Path) -> list[tuple[str, Path]]:
    if sources in (None, "", [], {}):
        return _discover_sources(workspace)
    if isinstance(sources, dict):
        items = [(str(k), v) for k, v in sources.items()]
    elif isinstance(sources, str):
        raw = sources.strip()
        if not raw:
            return _discover_sources(workspace)
        items = [(Path(raw).stem, raw)]
    else:
        items = [(Path(str(v)).stem, v) for v in sources]
    resolved: list[tuple[str, Path]] = []
    for name, raw in items:
        path = _resolve_path(workspace, str(raw))
        if not path.is_file():
            raise FileNotFoundError(f"数据文件不存在: {raw}")
        resolved.append((_table_name(name), path))
    return resolved


def _infer_decl(values: list[str]) -> str:
    sample = [v for v in values[:200] if v != "" and v is not None]
    if not sample:
        return "TEXT"
    try:
        for v in sample:
            int(str(v).replace(",", ""))
        return "INTEGER"
    except ValueError:
        pass
    try:
        for v in sample:
            float(str(v).replace(",", ""))
        return "REAL"
    except ValueError:
        return "TEXT"


def _read_csv_rows(path: Path) -> tuple[list[str], list[list[str]]]:
    delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as handle:
        reader = csv.reader(handle, delimiter=delimiter)
        rows = list(reader)
    if not rows:
        return [], []
    header = [str(h or f"col{i + 1}").strip() for i, h in enumerate(rows[0])]
    return header, [r for r in rows[1:] if any(str(c).strip() for c in r)]


def _read_json_rows(path: Path) -> tuple[list[str], list[list[str]]]:
    data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    if isinstance(data, dict):
        data = data.get("data") or data.get("rows") or data.get("items") or [data]
    if not isinstance(data, list) or not data:
        return [], []
    if isinstance(data[0], dict):
        cols: list[str] = []
        for item in data:
            if isinstance(item, dict):
                for key in item:
                    if key not in cols:
                        cols.append(str(key))
        rows = [[("" if item.get(k) is None else item.get(k)) for k in cols] for item in data if isinstance(item, dict)]
        return cols, rows
    return [f"col{i + 1}" for i in range(len(data[0]))], [list(r) for r in data if isinstance(r, list)]


def _read_xlsx_rows(path: Path) -> tuple[list[str], list[list[str]]]:
    import openpyxl

    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    try:
        sheet = wb.worksheets[0]
        rows = []
        for row in sheet.iter_rows(values_only=True):
            if any(v is not None and str(v).strip() for v in row):
                rows.append(["" if v is None else v for v in row])
    finally:
        wb.close()
    if not rows:
        return [], []
    return [str(h or f"col{i + 1}") for i, h in enumerate(rows[0])], rows[1:]


def read_table(path: Path) -> tuple[list[str], list[list[Any]]]:
    ext = path.suffix.lower()
    if ext in (".csv", ".tsv"):
        return _read_csv_rows(path)
    if ext == ".json":
        return _read_json_rows(path)
    if ext in (".xlsx", ".xls"):
        return _read_xlsx_rows(path)
    raise ValueError(f"不支持的表格格式: {ext}")


def _sqlite_execute(
    sources: list[tuple[str, Path]], sql: str, limit: int
) -> dict[str, Any]:
    conn = sqlite3.connect(":memory:")
    tables: list[dict[str, Any]] = []
    try:
        for name, path in sources:
            columns, rows = read_table(path)
            if not columns:
                tables.append({"name": name, "path": str(path), "rows": 0, "columns": []})
                continue
            decls = []
            for idx, col in enumerate(columns):
                col_type = _infer_decl([str(r[idx]) if idx < len(r) else "" for r in rows])
                decls.append(f'"{str(col).replace(chr(34), chr(34) * 2)}" {col_type}')
            conn.execute(f'CREATE TABLE "{name}" ({", ".join(decls)})')
            placeholders = ",".join("?" for _ in columns)
            conn.executemany(
                f'INSERT INTO "{name}" VALUES ({placeholders})',
                [
                    [r[i] if i < len(r) else "" for i in range(len(columns))]
                    for r in rows
                ],
            )
            tables.append({"name": name, "path": str(path), "rows": len(rows), "columns": columns})
        conn.commit()
        cursor = conn.execute(sql)
        columns_out = [d[0] for d in (cursor.description or [])]
        fetched = cursor.fetchmany(limit + 1)
    finally:
        conn.close()
    truncated = len(fetched) > limit
    rows_out = [list(r) for r in fetched[:limit]]
    return {
        "columns": columns_out,
        "rows": rows_out,
        "row_count": len(rows_out),
        "truncated": truncated,
        "tables": tables,
    }


def _duckdb_execute(
    sources: list[tuple[str, Path]], sql: str, limit: int
) -> dict[str, Any]:
    import duckdb

    con = duckdb.connect()
    tables: list[dict[str, Any]] = []
    try:
        for name, path in sources:
            ext = path.suffix.lower()
            reader = "read_csv_auto(?)" if ext in (".csv", ".tsv") else "read_json_auto(?)" if ext == ".json" else None
            if reader is None:
                raise RuntimeError("duckdb 不支持该格式，回退 SQLite")
            con.execute(f'CREATE VIEW "{name}" AS SELECT * FROM {reader}', [str(path)])
            count = con.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
            tables.append({"name": name, "path": str(path), "rows": int(count)})
        cursor = con.execute(sql)
        columns_out = [d[0] for d in cursor.description or []]
        fetched = cursor.fetchmany(limit + 1)
    finally:
        con.close()
    truncated = len(fetched) > limit
    rows_out = [list(r) for r in fetched[:limit]]
    return {
        "columns": columns_out,
        "rows": rows_out,
        "row_count": len(rows_out),
        "truncated": truncated,
        "tables": tables,
    }


def query_data_sql(
    sql: str,
    *,
    sources: Any = None,
    limit: int = 200,
    workspace: str = "",
) -> dict[str, Any]:
    """Execute one read-only SQL query over workspace data files."""
    statement = str(sql or "").strip().rstrip(";").strip()
    if not _is_readonly_sql(statement):
        return {
            "success": False,
            "error": "只允许单条只读 SELECT/WITH 查询（禁止写入/DDL/多语句）",
            "columns": [],
            "rows": [],
        }
    limit = max(1, min(int(limit or 200), 2000))
    ws = Path(str(workspace or ".")).expanduser()
    try:
        resolved = resolve_sources(sources, ws)
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "error": str(exc), "columns": [], "rows": []}
    if not resolved:
        return {
            "success": False,
            "error": "没有可查询的数据文件（支持 csv/tsv/json/xlsx，放在工作区或通过 sources 指定）",
            "columns": [],
            "rows": [],
        }
    engine = "duckdb"
    try:
        try:
            import duckdb  # noqa: F401

            data = _duckdb_execute(resolved, statement, limit)
        except ImportError:
            engine = "sqlite"
            data = _sqlite_execute(resolved, statement, limit)
        except Exception:  # noqa: BLE001 - duckdb format/dialect issue → sqlite fallback
            logger.debug("duckdb query failed, falling back to sqlite", exc_info=True)
            engine = "sqlite"
            data = _sqlite_execute(resolved, statement, limit)
    except Exception as exc:  # noqa: BLE001
        return {
            "success": False,
            "error": f"SQL 执行失败: {type(exc).__name__}: {exc}",
            "columns": [],
            "rows": [],
            "tables": [{"name": n, "path": str(p)} for n, p in resolved],
        }
    return {
        "success": True,
        "engine": engine,
        "sql": statement,
        **data,
    }
