"""W64 / C8 数据分析内核：SQL 连接器、声明式图表、内核状态韧性测试。"""
from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

import pytest

CSV = """month,region,product,revenue,units
2025-01,华东,A,1200,10
2025-01,华南,A,800,8
2025-01,华东,B,1500,12
2025-02,华南,A,900,9
2025-02,华东,B,1700,14
"""


def _write_sales(tmp_path: Path) -> Path:
    path = tmp_path / "sales.csv"
    path.write_text(CSV, encoding="utf-8")
    return path


class TestDuckdbQuery:
    def test_auto_discovery_and_aggregation(self, tmp_path):
        from entelechy.tools.data_sql import query_data_sql

        _write_sales(tmp_path)
        res = query_data_sql(
            "SELECT region, SUM(revenue) AS total FROM sales GROUP BY region ORDER BY total DESC",
            workspace=str(tmp_path),
        )
        assert res["success"] is True, res
        assert res["columns"] == ["region", "total"]
        assert res["rows"] == [["华东", 4400], ["华南", 1700]]
        assert res["engine"] in {"duckdb", "sqlite"}
        assert res["tables"][0]["name"] == "sales"

    def test_write_and_multi_statement_rejected(self, tmp_path):
        from entelechy.tools.data_sql import query_data_sql

        _write_sales(tmp_path)
        for sql in (
            "DELETE FROM sales",
            "DROP TABLE sales",
            "CREATE TABLE x (a int)",
            "SELECT 1; DROP TABLE sales",
            "PRAGMA table_info(sales)",
        ):
            res = query_data_sql(sql, workspace=str(tmp_path))
            assert res["success"] is False, sql
            assert "只读" in res["error"] or "禁止" in res["error"]

    def test_limit_truncation_and_errors(self, tmp_path):
        from entelechy.tools.data_sql import query_data_sql

        _write_sales(tmp_path)
        res = query_data_sql("SELECT * FROM sales", limit=2, workspace=str(tmp_path))
        assert res["success"] is True
        assert res["row_count"] == 2 and res["truncated"] is True

        bad = query_data_sql("SELECT * FROM sales", sources="missing.csv", workspace=str(tmp_path))
        assert bad["success"] is False and "不存在" in bad["error"]

        syntax = query_data_sql("SELECT FROM WHERE", workspace=str(tmp_path))
        assert syntax["success"] is False

        empty = query_data_sql("SELECT 1", workspace=str(tmp_path / "nope"))
        assert empty["success"] is False

    def test_explicit_sources_mapping_and_json(self, tmp_path):
        from entelechy.tools.data_sql import query_data_sql

        data = tmp_path / "items.json"
        data.write_text('[{"name": "a", "qty": 2}, {"name": "b", "qty": 5}]', encoding="utf-8")
        res = query_data_sql(
            "SELECT name, qty FROM my_items WHERE qty > 2",
            sources={"my_items": "items.json"},
            workspace=str(tmp_path),
        )
        assert res["success"] is True, res
        assert res["rows"] == [["b", 5]]


class TestMakeChart:
    def test_bar_chart_created_and_editable(self, tmp_path):
        from entelechy.tools.data_viz import make_chart

        _write_sales(tmp_path)
        first = make_chart(
            data_path="sales.csv", chart_type="bar", x="region", y="revenue",
            agg="sum", title="区域营收", workspace=str(tmp_path),
        )
        assert first["success"] is True, first
        path1 = Path(first["path"])
        assert path1.is_file() and path1.stat().st_size > 1000
        assert first["rows"] == 2

        # 编辑：改图表类型/标题/文件名（可编辑图表的参数化路径）。
        second = make_chart(
            data_path="sales.csv", chart_type="line", x="month", y="revenue",
            agg="sum", title="月度趋势", filename="chart_monthly.png",
            workspace=str(tmp_path),
        )
        assert second["success"] is True, second
        assert Path(second["path"]).name == "chart_monthly.png"
        assert Path(second["path"]).is_file()
        assert Path(second["path"]).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"

    def test_pie_group_and_top_n(self, tmp_path):
        from entelechy.tools.data_viz import make_chart

        _write_sales(tmp_path)
        pie = make_chart(
            data_path=str(tmp_path / "sales.csv"), chart_type="pie", x="product",
            y="units", agg="sum", top_n=1, workspace=str(tmp_path),
        )
        assert pie["success"] is True, pie
        assert pie["rows"] == 1
        grouped = make_chart(
            data_path="sales.csv", chart_type="bar", x="month", y="revenue",
            group_by="region", workspace=str(tmp_path),
        )
        assert grouped["success"] is True, grouped

    def test_invalid_column_and_file(self, tmp_path):
        from entelechy.tools.data_viz import make_chart

        _write_sales(tmp_path)
        bad = make_chart(data_path="sales.csv", x="nope", y="revenue", workspace=str(tmp_path))
        assert bad["success"] is False and "不存在" in bad["error"]
        missing = make_chart(data_path="missing.csv", x="region", workspace=str(tmp_path))
        assert missing["success"] is False
        bad_kind = make_chart(data_path="sales.csv", x="region", y="revenue", chart_type="radar", workspace=str(tmp_path))
        assert bad_kind["success"] is False


class TestKernelStateResilience:
    def test_state_persists_after_error_and_can_be_reset(self, tmp_path):
        from entelechy.tools.document_gen import reset_kernel_state, run_python_analysis

        session = f"w64_{uuid.uuid4().hex[:6]}"
        r1 = asyncio.run(run_python_analysis(
            code=(
                "import pandas as pd\n"
                "df = pd.DataFrame({'a': [1, 2], 'b': [3, 4]})\n"
                "keep = 42\n"
                "raise ValueError('boom')\n"
            ),
            filename="w64_fail",
            session=session,
            context={"workspace": str(tmp_path)},
            timeout=90,
        ))
        if not r1.get("success") and "未找到可用的 Python 解释器" in str(r1.get("error", "")):
            pytest.skip("no science python interpreter in this environment")
        assert r1["success"] is False
        assert "boom" in r1.get("stderr", "") or "boom" in str(r1.get("error") or "")
        assert r1["kernel"]["state_saved"] is True

        r2 = asyncio.run(run_python_analysis(
            code="print('RECOVERED', len(df), keep)",
            filename="w64_next",
            session=session,
            context={"workspace": str(tmp_path)},
            timeout=90,
        ))
        assert r2["success"] is True, r2
        assert "RECOVERED 2 42" in r2["stdout"]

        cleared = reset_kernel_state(session)
        assert cleared["success"] is True and cleared["cleared"] is True

        r3 = asyncio.run(run_python_analysis(
            code="print('df' in globals())",
            filename="w64_after_reset",
            session=session,
            context={"workspace": str(tmp_path)},
            timeout=90,
        ))
        assert r3["success"] is True, r3
        assert "False" in r3["stdout"]


def test_new_tools_registered_with_metadata():
    from entelechy.config import ToolConfig
    from entelechy.tools import register_builtin_tools
    from entelechy.tools.registry import ToolRegistry

    registry = ToolRegistry(ToolConfig())
    register_builtin_tools(registry)
    names = {spec.name for spec in registry.list_tools()}
    assert {"duckdb_query", "make_chart", "kernel_reset"} <= names
    for name in ("duckdb_query", "make_chart", "kernel_reset"):
        spec = registry.get(name)
        assert spec.metadata_complete is True
    assert registry.get("duckdb_query").read_only is True
    assert "core" in registry.get("make_chart").profiles
