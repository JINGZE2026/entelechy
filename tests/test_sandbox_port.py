"""SandboxPort behaviour tests."""
from __future__ import annotations

from entelechy.core.kernel import SandboxPort
from entelechy.core.sandbox import Sandbox, SandboxConfig, SandboxLevel


def test_sandbox_implements_probe_and_confine(tmp_path):
    sandbox = Sandbox(SandboxConfig(level=SandboxLevel.SUBPROCESS, auto_detect=False))
    report = sandbox.probe(workspace=str(tmp_path))

    assert isinstance(sandbox, SandboxPort)
    assert isinstance(report, dict)
    assert "integrity" in report
    argv, info = sandbox.confine(["/bin/echo", "ok"], workspace=str(tmp_path))
    assert isinstance(info, dict)
    assert argv is None or isinstance(argv, list)
    if report.get("integrity") == "full":
        assert argv is not None
        assert info.get("integrity") == "full"
