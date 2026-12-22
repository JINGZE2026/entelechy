"""W66 / C10 应用开发闭环：脚手架、白名单自检、hunk 级补丁测试。"""
from __future__ import annotations

import json

from entelechy.tools.app_dev import (
    apply_patch_hunks,
    check_app,
    parse_unified_diff,
    scaffold_app,
)

DIFF = """--- a/sample.py
+++ b/sample.py
@@ -1,3 +1,3 @@
 def add(a, b):
-    return a - b
+    return a + b
@@ -6,3 +6,4 @@
 def mul(a, b):
     return a * b
+
"""


def test_scaffold_html_then_check(tmp_path):
    res = scaffold_app("html", name="todo", features=["localStorage"], workspace=str(tmp_path))
    assert res["success"] is True
    assert (tmp_path / "todo.html").is_file()
    report = check_app("todo.html", workspace=str(tmp_path))
    assert report["success"] is True
    assert report["ok"] is True, report["errors"]
    names = {c["name"] for c in report["checks"]}
    assert "todo.html:html_structure" in names
    assert "todo.html:has_script" in names
    content = (tmp_path / "todo.html").read_text(encoding="utf-8")
    assert "localStorage" in content and "addEventListener" in content


def test_scaffold_python_cli_runs_pytest(tmp_path):
    res = scaffold_app("python-cli", name="notes", workspace=str(tmp_path))
    assert res["success"] is True
    assert (tmp_path / "main.py").is_file() and (tmp_path / "tests/test_main.py").is_file()
    report = check_app("", workspace=str(tmp_path))
    assert report["ok"] is True, report["errors"]
    names = {c["name"] for c in report["checks"]}
    assert "py_compile:main.py" in names
    assert "pytest" in names


def test_scaffold_flask_api_and_invalid_kind(tmp_path):
    res = scaffold_app("flask-api", name="items-api", workspace=str(tmp_path))
    assert res["success"] is True
    assert (tmp_path / "app.py").is_file()
    report = check_app("", workspace=str(tmp_path))
    assert report["ok"] is True, report["errors"]
    bad = scaffold_app("desktop", workspace=str(tmp_path))
    assert bad["success"] is False


def test_check_app_reports_syntax_error_and_hint(tmp_path):
    (tmp_path / "broken.py").write_text("def oops(:\n    pass\n", encoding="utf-8")
    report = check_app("", workspace=str(tmp_path))
    assert report["ok"] is False
    assert any("py_compile:broken.py" in e for e in report["errors"])
    assert report["fix_hints"]


def test_check_app_html_missing_structure(tmp_path):
    (tmp_path / "page.html").write_text("<div>no html wrapper</div>", encoding="utf-8")
    report = check_app("", workspace=str(tmp_path))
    assert report["ok"] is False
    assert any("html_structure" in e for e in report["errors"])


def test_parse_unified_diff_hunks():
    hunks = parse_unified_diff(DIFF)
    assert len(hunks) == 2
    assert hunks[0]["old_start"] == 1 and hunks[0]["old_len"] == 3
    assert hunks[1]["old_start"] == 6 and hunks[1]["new_len"] == 4


def test_apply_patch_hunk_level_subset(tmp_path):
    target = tmp_path / "sample.py"
    target.write_text(
        "def add(a, b):\n    return a - b\n\n\n\ndef mul(a, b):\n    return a * b\n",
        encoding="utf-8",
    )
    # 只接受第 1 个 hunk
    res = apply_patch_hunks("sample.py", DIFF, hunks=[1], workspace=str(tmp_path))
    assert res["success"] is True, res
    assert res["applied_hunks"] == [1] and res["skipped_hunks"] == [2]
    text = target.read_text(encoding="utf-8")
    assert "return a + b" in text and not text.rstrip().endswith("\n\n")

    # 再接受第 2 个 hunk（旧行号已变化 → 上下文容错匹配）
    res2 = apply_patch_hunks("sample.py", DIFF, hunks=[2], workspace=str(tmp_path))
    assert res2["success"] is True, res2
    assert res2["applied_hunks"] == [2]
    assert target.read_text(encoding="utf-8").rstrip().endswith("return a * b")


def test_apply_patch_atomic_on_mismatch_and_blocks_escape(tmp_path):
    target = tmp_path / "sample.py"
    original = "def add(a, b):\n    return a - b\n\n\n\ndef mul(a, b):\n    return a * b\n"
    target.write_text(original, encoding="utf-8")
    bad = DIFF.replace("def mul(a, b):", "def other(a, b):").replace("return a * b", "return a / b")
    res = apply_patch_hunks("sample.py", bad, workspace=str(tmp_path))
    assert res["success"] is False
    assert target.read_text(encoding="utf-8") == original

    outside = tmp_path.parent / "escape.py"
    outside.write_text("x = 1\n", encoding="utf-8")
    res2 = apply_patch_hunks("../escape.py", DIFF, workspace=str(tmp_path))
    assert res2["success"] is False and "越界" in res2["error"]

    empty = apply_patch_hunks("sample.py", "not a diff", workspace=str(tmp_path))
    assert empty["success"] is False


def test_app_tools_registered():
    from entelechy.config import ToolConfig
    from entelechy.tools import register_builtin_tools
    from entelechy.tools.registry import ToolRegistry

    registry = ToolRegistry(ToolConfig())
    register_builtin_tools(registry)
    for name in ("app_scaffold", "app_check", "apply_patch"):
        spec = registry.get(name)
        assert spec is not None and spec.metadata_complete is True
    assert "core" in registry.get("app_scaffold").profiles
    assert "coding" in registry.get("apply_patch").profiles
    from entelechy.core.planner_contracts import contract_for

    assert "app_check" in contract_for("app")
