"""C10: 应用开发闭环 —— 脚手架、白名单自检、hunk 级补丁接受。

- ``scaffold_app``：按类型生成可直接运行的项目骨架（单文件 HTML 应用 /
  Python CLI / Flask API），含测试入口；
- ``check_app``：白名单确定性检查（py_compile、pytest、node --check、
  HTML 静态结构审计），返回结构化错误与修复提示，供 Runner 修复闭环消费；
- ``apply_patch_hunks``：解析 unified diff 并按 hunk 应用（可只接受部分
  hunk），路径限制在工作区内，任一 hunk 不匹配则整体不写入（原子）。
"""
from __future__ import annotations

import logging
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

APP_KINDS = ("html", "python-cli", "flask-api")


def _safe_name(name: str, default: str = "app") -> str:
    cleaned = re.sub(r"[^0-9A-Za-z_\u4e00-\u9fff-]+", "_", str(name or "").strip()).strip("_")
    return cleaned[:48] or default


def scaffold_app(
    kind: str,
    *,
    name: str = "app",
    features: list[str] | None = None,
    workspace: str = "",
) -> dict[str, Any]:
    """Create a runnable project skeleton in the workspace."""
    app_kind = str(kind or "html").strip().lower()
    if app_kind not in APP_KINDS:
        return {"success": False, "error": f"不支持的应用类型：{app_kind}（可用：{', '.join(APP_KINDS)}）"}
    ws = Path(str(workspace or ".")).expanduser()
    ws.mkdir(parents=True, exist_ok=True)
    safe = _safe_name(name)
    feats = {str(f).strip().lower() for f in (features or []) if str(f).strip()}
    files: list[str] = []

    def _write(rel: str, content: str) -> None:
        target = ws / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        files.append(rel)

    if app_kind == "html":
        filename = safe if safe.endswith(".html") else f"{safe}.html"
        feat_blob = " ".join(feats)
        persist = any(k in feat_blob for k in ("localstorage", "persist", "storage", "持久化"))
        storage_init = "const load = () => JSON.parse(localStorage.getItem(KEY) || '[]');" if persist else "const load = () => [];"
        storage_save = "localStorage.setItem(KEY, JSON.stringify(state));" if persist else ""
        _write(filename, f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{safe}</title>
  <style>
    body {{ font-family: -apple-system, "PingFang SC", sans-serif; margin: 0; background: #f5f6f8; color: #1f2328; }}
    main {{ max-width: 720px; margin: 32px auto; padding: 24px; background: #fff; border-radius: 14px; box-shadow: 0 8px 24px rgba(0,0,0,.06); }}
    h1 {{ font-size: 20px; margin: 0 0 16px; }}
    form {{ display: flex; gap: 8px; margin-bottom: 16px; }}
    input {{ flex: 1; padding: 10px 12px; border: 1px solid #d0d7de; border-radius: 8px; font-size: 14px; }}
    button {{ padding: 10px 16px; border: 0; border-radius: 8px; background: #2563eb; color: #fff; font-size: 14px; cursor: pointer; }}
    ul {{ list-style: none; padding: 0; margin: 0; display: flex; flex-direction: column; gap: 8px; }}
    li {{ display: flex; align-items: center; gap: 8px; padding: 10px 12px; border: 1px solid #e5e7eb; border-radius: 8px; }}
    li.done span {{ text-decoration: line-through; color: #8c959f; }}
    li span {{ flex: 1; }}
    .empty {{ color: #8c959f; font-size: 14px; }}
  </style>
</head>
<body>
  <main>
    <h1>{safe}</h1>
    <form id="form">
      <input id="input" placeholder="输入内容…" autocomplete="off" />
      <button type="submit">添加</button>
    </form>
    <ul id="list"></ul>
  </main>
  <script>
    const KEY = '{safe}:items';
    {storage_init}
    let state = load();
    const list = document.getElementById('list');
    const form = document.getElementById('form');
    const input = document.getElementById('input');
    function save() {{ {storage_save} }}
    function render() {{
      list.innerHTML = '';
      if (!state.length) {{
        const li = document.createElement('li');
        li.className = 'empty';
        li.textContent = '暂无内容';
        list.appendChild(li);
        return;
      }}
      state.forEach((item, index) => {{
        const li = document.createElement('li');
        if (item.done) li.classList.add('done');
        const checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.checked = !!item.done;
        checkbox.addEventListener('change', () => {{ state[index].done = checkbox.checked; save(); render(); }});
        const text = document.createElement('span');
        text.textContent = item.text;
        const remove = document.createElement('button');
        remove.textContent = '删除';
        remove.addEventListener('click', () => {{ state.splice(index, 1); save(); render(); }});
        li.append(checkbox, text, remove);
        list.appendChild(li);
      }});
    }}
    form.addEventListener('submit', (event) => {{
      event.preventDefault();
      const value = input.value.trim();
      if (!value) return;
      state.push({{ text: value, done: false }});
      input.value = '';
      save();
      render();
    }});
    render();
  </script>
</body>
</html>
""")
        return {
            "success": True, "kind": app_kind, "files": files, "entry": filename,
            "run": f"在浏览器中打开 {filename}",
            "next_steps": ["用 app_check 做静态/语法自检", "用 browser_navigate 打开本地文件自检交互"],
        }

    if app_kind == "python-cli":
        pkg = _safe_name(safe.replace("-", "_"))
        _write("main.py", f'''"""Entry point for {safe}."""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="{safe}")
    parser.add_argument("--input", default="", help="Input file path")
    parser.add_argument("--output", default="", help="Output JSON path")
    return parser


def run(input_path: str = "") -> dict:
    items: list[str] = []
    if input_path and Path(input_path).is_file():
        items = [line.strip() for line in Path(input_path).read_text(encoding="utf-8").splitlines() if line.strip()]
    return {{"count": len(items), "items": items}}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    result = run(args.input)
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).write_text(payload, encoding="utf-8")
    print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
''')
        _write("tests/test_main.py", f'''from main import run


def test_run_empty():
    assert run() == {{"count": 0, "items": []}}


def test_run_reads_file(tmp_path):
    path = tmp_path / "data.txt"
    path.write_text("a\\nb\\n", encoding="utf-8")
    assert run(str(path))["count"] == 2
''')
        _write("README.md", f"# {safe}\n\n运行：`python main.py --input data.txt`\n测试：`python -m pytest -q`\n")
        return {
            "success": True, "kind": app_kind, "files": files, "entry": "main.py",
            "run": "python main.py --help",
            "next_steps": ["用 app_check 运行白名单自检（py_compile + pytest）", "按报错修复后再次 app_check"],
        }

    # flask-api
    _write("app.py", f'''"""{safe} — minimal Flask-style JSON API (stdlib fallback if flask missing)."""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, HTTPServer

ITEMS: list[dict] = []


def create_app():
    try:
        from flask import Flask, jsonify, request  # type: ignore
    except Exception:
        Flask = None  # noqa: N806
    if Flask is None:
        return None
    app = Flask("{safe}")

    @app.get("/health")
    def health():
        return jsonify({{"ok": True}})

    @app.get("/items")
    def list_items():
        return jsonify({{"items": ITEMS}})

    @app.post("/items")
    def add_item():
        data = request.get_json(silent=True) or {{}}
        text = str(data.get("text") or "").strip()
        if not text:
            return jsonify({{"error": "text required"}}), 400
        ITEMS.append({{"id": len(ITEMS) + 1, "text": text}})
        return jsonify(ITEMS[-1]), 201

    return app


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body = json.dumps({{"ok": True, "items": ITEMS}}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # noqa: D401
        return


def main() -> None:
    HTTPServer(("127.0.0.1", 8000), _Handler).serve_forever()


if __name__ == "__main__":
    main()
''')
    _write("tests/test_app.py", '''import app


def test_health_and_items():
    flask_app = app.create_app()
    if flask_app is None:
        assert app.ITEMS == []
        return
    client = flask_app.test_client()
    assert client.get("/health").status_code == 200
    resp = client.post("/items", json={"text": "hello"})
    assert resp.status_code == 201
    assert client.get("/items").get_json()["items"][0]["text"] == "hello"
''')
    _write("requirements.txt", "flask>=3.0\npytest>=8.0\n")
    _write("README.md", f"# {safe}\n\n运行：`python app.py`（默认 http://127.0.0.1:8000/）\n测试：`python -m pytest -q`\n")
    return {
        "success": True, "kind": app_kind, "files": files, "entry": "app.py",
        "run": "python app.py",
        "next_steps": ["用 app_check 运行白名单自检", "用 browser_navigate 打开 http://127.0.0.1:8000/ 自检"],
    }


def _run_cmd(cmd: list[str], cwd: Path, timeout: float = 60.0) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout, check=False,
        )
        return proc.returncode, proc.stdout[-4000:], proc.stderr[-4000:]
    except FileNotFoundError as exc:
        return 127, "", str(exc)
    except subprocess.TimeoutExpired:
        return 124, "", f"命令超时（>{timeout:.0f}s）: {' '.join(cmd)}"


def _check_html(path: Path) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    raw = path.read_text(encoding="utf-8", errors="replace")
    lower = raw.lower()
    checks.append({
        "name": "html_structure", "ok": ("<html" in lower and "</html>" in lower and "<body" in lower),
        "detail": "包含 html/body 结构" if "<html" in lower and "</html>" in lower else "缺少 <html>/<body> 结构",
    })
    has_script = "<script" in lower
    checks.append({"name": "has_script", "ok": has_script, "detail": "包含脚本" if has_script else "未包含 <script>"})
    scripts = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", raw, re.IGNORECASE | re.DOTALL)
    node = shutil.which("node")
    for idx, script in enumerate(scripts, start=1):
        if not script.strip():
            continue
        if node:
            tmp = path.parent / f"._{path.stem}_inline_{idx}.js"
            try:
                tmp.write_text(script, encoding="utf-8")
                code, _out, err = _run_cmd([node, "--check", str(tmp)], path.parent, timeout=20)
            finally:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
            checks.append({
                "name": f"inline_script_{idx}_syntax", "ok": code == 0,
                "detail": "语法正确" if code == 0 else err.strip()[:300],
            })
        else:
            checks.append({
                "name": f"inline_script_{idx}_syntax", "ok": True,
                "detail": "未找到 node，跳过 JS 语法检查",
            })
    return checks


def check_app(target: str = "", *, workspace: str = "", timeout: float = 60.0) -> dict[str, Any]:
    """Run whitelisted deterministic checks on the workspace app."""
    ws = Path(str(workspace or ".")).expanduser()
    if not ws.is_dir():
        return {"ok": False, "checks": [], "errors": ["工作区不存在"], "fix_hints": []}
    checks: list[dict[str, Any]] = []
    base = ws / target if target else ws
    if not base.exists():
        return {"ok": False, "checks": [], "errors": [f"目标不存在：{target}"], "fix_hints": []}
    scan_root = base if base.is_dir() else base.parent
    py_files = sorted(p for p in scan_root.rglob("*.py") if ".venv" not in p.parts and "__pycache__" not in p.parts)
    html_files = sorted(scan_root.rglob("*.html")) + sorted(scan_root.rglob("*.htm"))
    js_files = sorted(
        p for p in list(scan_root.rglob("*.js")) + list(scan_root.rglob("*.mjs"))
        if "node_modules" not in p.parts
    )
    if not (py_files or html_files or js_files):
        return {"ok": False, "checks": [], "errors": ["未找到可检查的代码文件（py/html/js）"], "fix_hints": []}

    for path in py_files[:20]:
        code, _out, err = _run_cmd([sys.executable, "-m", "py_compile", str(path)], ws, timeout=20)
        checks.append({
            "name": f"py_compile:{path.relative_to(ws)}", "ok": code == 0,
            "detail": "编译通过" if code == 0 else err.strip()[:300],
        })
    test_files = [p for p in py_files if p.name.startswith("test_") or "tests" in p.parts]
    if test_files:
        code, out, err = _run_cmd([sys.executable, "-m", "pytest", "-q"], ws, timeout=timeout)
        tail = (out + "\n" + err).strip()[-400:]
        checks.append({
            "name": "pytest", "ok": code == 0,
            "detail": tail or ("pytest 通过" if code == 0 else "pytest 失败"),
        })
    for path in html_files[:5]:
        for item in _check_html(path):
            checks.append({"name": f"{path.relative_to(ws)}:{item['name']}", **{k: v for k, v in item.items() if k != "name"}})
    node = shutil.which("node")
    if node:
        for path in js_files[:10]:
            code, _out, err = _run_cmd([node, "--check", str(path)], ws, timeout=20)
            checks.append({
                "name": f"node_check:{path.relative_to(ws)}", "ok": code == 0,
                "detail": "语法正确" if code == 0 else err.strip()[:300],
            })
    errors = [f"{c['name']}: {c.get('detail', '')}" for c in checks if not c["ok"]]
    hints: list[str] = []
    for item in errors:
        if "py_compile" in item or "SyntaxError" in item:
            hints.append("修复 Python 语法错误后重新运行 app_check")
        elif "pytest" in item:
            hints.append("按 pytest 失败用例修复实现或测试后重新运行 app_check")
        elif "node_check" in item or "inline_script" in item:
            hints.append("修复 JavaScript 语法错误（node --check）后重新运行 app_check")
        elif "html_structure" in item:
            hints.append("补全 HTML 文档结构（<html>/<body>/</body></html>）")
    return {
        "success": True,
        "ok": not errors,
        "checks": checks,
        "errors": errors[:12],
        "fix_hints": list(dict.fromkeys(hints))[:6],
    }


_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def parse_unified_diff(patch: str) -> list[dict[str, Any]]:
    hunks: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for raw_line in str(patch or "").splitlines():
        match = _HUNK_RE.match(raw_line)
        if match:
            current = {
                "old_start": int(match.group(1)),
                "old_len": int(match.group(2) or 1),
                "new_start": int(match.group(3)),
                "new_len": int(match.group(4) or 1),
                "lines": [],
            }
            hunks.append(current)
            continue
        if current is None:
            continue
        if raw_line.startswith(("---", "+++", "diff ", "index ")):
            continue
        if raw_line.startswith("\\"):
            continue
        if raw_line[:1] in {" ", "+", "-"}:
            current["lines"].append(raw_line)
    return hunks


def apply_patch_hunks(
    path: str,
    patch: str,
    *,
    hunks: list[int] | None = None,
    workspace: str = "",
) -> dict[str, Any]:
    """Apply unified-diff hunks to one workspace file (optionally a subset)."""
    ws = Path(str(workspace or ".")).expanduser().resolve()
    target = Path(str(path or "")).expanduser()
    if not target.is_absolute():
        target = ws / target
    try:
        target_resolved = target.resolve()
    except OSError:
        return {"success": False, "error": f"无效路径：{path}"}
    if ws not in target_resolved.parents and target_resolved != ws:
        return {"success": False, "error": "路径越界：只允许修改工作区内文件"}
    if not target_resolved.is_file():
        return {"success": False, "error": f"文件不存在：{path}"}
    parsed = parse_unified_diff(patch)
    if not parsed:
        return {"success": False, "error": "未解析到任何 hunk（需要 @@ -a,b +c,d @@ 格式的 unified diff）"}
    wanted = [int(i) for i in hunks] if hunks else list(range(1, len(parsed) + 1))
    original = target_resolved.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    lines = list(original)
    offset = 0
    applied: list[int] = []
    skipped: list[int] = []
    added = removed = 0
    for idx, hunk in enumerate(parsed, start=1):
        if idx not in wanted:
            skipped.append(idx)
            continue
        old_block = [ln[1:] + "\n" for ln in hunk["lines"] if ln[:1] in {" ", "-"}]
        new_block = [ln[1:] + "\n" for ln in hunk["lines"] if ln[:1] in {" ", "+"}]
        start = max(0, hunk["old_start"] - 1 + offset)
        actual = lines[start:start + len(old_block)]
        if [l.rstrip("\n") for l in actual] != [l.rstrip("\n") for l in old_block]:
            # 容错：在 ±20 行范围内搜索上下文完全匹配的位置。
            found = -1
            for delta in range(-20, 21):
                probe = start + delta
                if probe < 0 or probe + len(old_block) > len(lines):
                    continue
                if [l.rstrip("\n") for l in lines[probe:probe + len(old_block)]] == [l.rstrip("\n") for l in old_block]:
                    found = probe
                    break
            if found < 0:
                return {
                    "success": False,
                    "error": f"第 {idx} 个 hunk 上下文不匹配，未写入任何修改",
                    "failed_hunk": idx,
                }
            start = found
        lines[start:start + len(old_block)] = new_block
        offset += len(new_block) - len(old_block)
        applied.append(idx)
        added += sum(1 for l in hunk["lines"] if l.startswith("+"))
        removed += sum(1 for l in hunk["lines"] if l.startswith("-"))
    target_resolved.write_text("".join(lines), encoding="utf-8")
    return {
        "success": True,
        "path": str(target_resolved),
        "applied_hunks": applied,
        "skipped_hunks": skipped,
        "lines_added": added,
        "lines_removed": removed,
        "hunk_count": len(parsed),
    }
