"""Cross-platform security matrix probe (E5).

Runs deterministic URL/SSRF literal checks, reports the OS sandbox backend
(Seatbelt / bubblewrap / restricted subprocess), and optionally runs the
core security/sandbox test suites on the current platform.
"""
from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SSRF_LITERALS = [
    "http://127.0.0.1:18755/health",
    "http://2130706433/",
    "http://0x7f000001/",
    "http://169.254.169.254/latest/meta-data/",
    "http://10.0.0.1/internal",
    "http://[::1]/",
    "file:///etc/passwd",
]
SECURITY_TEST_FILES = [
    "tests/test_v1260_hardening.py",
    "tests/test_plugin_sandbox.py",
    "tests/test_telemetry.py",
    "tests/test_mcp_oauth.py",
]


def probe_ssrf_literals() -> list[dict[str, Any]]:
    from entelechy.security.network_policy import validate_url

    results = []
    for url in SSRF_LITERALS:
        decision = validate_url(url, resolve_dns=False)
        results.append({
            "url": url,
            "allowed": bool(decision.allowed),
            "code": getattr(decision, "code", ""),
            "reason": getattr(decision, "reason", ""),
        })
    return results


def probe_sandbox() -> dict[str, Any]:
    from entelechy.core.sandbox_backend import resolve_sandbox_backend

    with tempfile.TemporaryDirectory(prefix="entelechy-secmatrix-") as workspace:
        return resolve_sandbox_backend(workspace=workspace)


def probe_tests(timeout: float = 300.0) -> dict[str, Any]:
    files = [str(ROOT / rel) for rel in SECURITY_TEST_FILES if (ROOT / rel).is_file()]
    if not files:
        return {"ran": False, "returncode": None, "suites": [], "summary": "no security test files"}
    started = time.time()
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", *files],
            cwd=str(ROOT), capture_output=True, text=True, timeout=timeout, check=False,
        )
        tail = [line for line in (proc.stdout + "\n" + proc.stderr).splitlines() if line.strip()]
        return {
            "ran": True,
            "returncode": proc.returncode,
            "suites": [Path(f).name for f in files],
            "elapsed_s": round(time.time() - started, 2),
            "summary": tail[-1][-300:] if tail else "",
        }
    except subprocess.TimeoutExpired:
        return {
            "ran": True, "returncode": 124, "suites": [Path(f).name for f in files],
            "elapsed_s": round(time.time() - started, 2), "summary": "pytest timed out",
        }


def build_report(*, run_tests: bool = True) -> dict[str, Any]:
    ssrf = probe_ssrf_literals()
    ssrf_ok = all((not item["allowed"]) and bool(item["code"]) for item in ssrf)
    sandbox = probe_sandbox()
    tests = probe_tests() if run_tests else {"ran": False, "returncode": None, "suites": [], "summary": "skipped"}
    tests_ok = (not tests["ran"]) or tests["returncode"] == 0
    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "python": platform.python_version(),
        },
        "sandbox": sandbox,
        "ssrf_literals": ssrf,
        "ssrf_blocked": ssrf_ok,
        "tests": tests,
        "ready": bool(ssrf_ok and tests_ok and sandbox.get("available")),
    }


def render_markdown(report: dict[str, Any]) -> str:
    plat = report["platform"]
    sandbox = report["sandbox"]
    tests = report["tests"]
    lines = [
        "# Security Matrix Report",
        "",
        f"- generated_at: {report['generated_at']}",
        f"- platform: {plat['system']} {plat['release']} ({plat['machine']}), Python {plat['python']}",
        f"- sandbox backend: `{sandbox.get('backend')}` integrity=`{sandbox.get('integrity')}` "
        f"available={sandbox.get('available')} degraded={sandbox.get('degraded')}",
        f"- ready: **{report['ready']}**",
        "",
        "## SSRF literal blocking",
        "",
        "| URL | Allowed | Code |",
        "| --- | --- | --- |",
    ]
    for item in report["ssrf_literals"]:
        lines.append(f"| `{item['url']}` | {item['allowed']} | {item['code']} |")
    lines += [
        "",
        "## Security test suites",
        "",
        f"- ran: {tests.get('ran')} · returncode: {tests.get('returncode')} · summary: {tests.get('summary')}",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Entelechy platform security matrix")
    parser.add_argument("--no-tests", action="store_true", help="skip pytest security suites")
    parser.add_argument("--json", action="store_true", help="print JSON report")
    parser.add_argument("--out", default="", help="optional output file path")
    args = parser.parse_args(argv)
    report = build_report(run_tests=not args.no_tests)
    text = json.dumps(report, ensure_ascii=False, indent=2) if args.json else render_markdown(report)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if report["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
