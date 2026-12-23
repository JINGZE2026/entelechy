"""computer use (GUI 直操) tools — registration, schemas, platform/permission guards."""

from __future__ import annotations

import platform

import pytest

from entelechy.config import AgentConfig
from entelechy.legacy.agent import ReActAgent
from entelechy.tools import computer_use as cu
from entelechy.tools.computer_use import (
    _parse_hotkey,
    _KEYCODES,
    accessibility_allowed,
    screen_recording_allowed,
)


@pytest.fixture(scope="module")
def agent():
    cfg = AgentConfig.load_default()
    a = ReActAgent(cfg)
    yield a
    import asyncio

    asyncio.run(a.close())


class TestRegistration:
    """8 tools registered with schemas; all input tools require confirmation."""

    REQUIRED = {
        "screen_capture",
        "mouse_move",
        "mouse_click",
        "mouse_scroll",
        "keyboard_type",
        "keyboard_hotkey",
        "app_activate",
        "computer_use_status",
    }

    def test_all_tools_registered(self, agent):
        names = {t.name for t in agent.registry.list_tools()}
        assert self.REQUIRED <= names

    def test_input_tools_require_confirm(self, agent):
        for name in self.REQUIRED - {"computer_use_status"}:
            spec = agent.registry.get(name)
            assert spec.requires_confirm is True, f"{name} should require confirmation"

    def test_status_tool_is_read_only(self, agent):
        spec = agent.registry.get("computer_use_status")
        assert spec.requires_confirm is False

    def test_schemas(self, agent):
        spec = agent.registry.get("mouse_click")
        props = spec.parameters["properties"]
        assert "x" in props and "y" in props
        assert props["button"]["enum"] == ["left", "right"]
        assert "required" in spec.parameters

        spec = agent.registry.get("screen_capture")
        assert "region" in spec.parameters["properties"]

        spec = agent.registry.get("keyboard_hotkey")
        assert spec.parameters["required"] == ["spec"]


class TestPermissions:
    def test_permission_helpers_return_bool(self):
        assert isinstance(screen_recording_allowed(), bool)
        assert isinstance(accessibility_allowed(), bool)

    def test_status_shape(self):
        st = cu.computer_use_status()
        assert set(st) >= {"platform", "supported", "screen_recording", "accessibility"}
        assert st["supported"] is (platform.system() == "Darwin")


class TestHotkeyParser:
    def test_simple_modifier_key(self):
        key, flags = _parse_hotkey("cmd+c")
        assert key == _KEYCODES["c"]
        assert flags == (1 << 20)

    def test_multi_modifier(self):
        key, flags = _parse_hotkey("cmd+shift+p")
        assert key == _KEYCODES["p"]
        assert flags == ((1 << 20) | (1 << 17))

    def test_plain_key(self):
        key, flags = _parse_hotkey("return")
        assert key == 36
        assert flags == 0

    def test_uppercase_and_spaces(self):
        key, flags = _parse_hotkey("  Cmd + Shift + P ")
        assert key == _KEYCODES["p"]
        assert flags == ((1 << 20) | (1 << 17))

    def test_unsupported_key_raises(self):
        with pytest.raises(ValueError):
            _parse_hotkey("cmd+zzz")


class TestPlatformGuard:
    @pytest.mark.asyncio
    async def test_screen_capture_non_macos_error(self, monkeypatch):
        monkeypatch.setattr(cu.platform, "system", lambda: "Windows")
        res = await cu.screen_capture()
        assert res["success"] is False
        assert "macOS" in res["error"]

    @pytest.mark.asyncio
    async def test_mouse_click_checks_accessibility_first(self, monkeypatch):
        monkeypatch.setattr(cu.platform, "system", lambda: "Darwin")
        monkeypatch.setattr(cu, "accessibility_allowed", lambda: False)
        res = await cu.mouse_click(10, 10)
        assert res["success"] is False
        assert "辅助功能" in res["error"]

    @pytest.mark.asyncio
    async def test_keyboard_hotkey_bad_spec(self, monkeypatch):
        monkeypatch.setattr(cu.platform, "system", lambda: "Darwin")
        monkeypatch.setattr(cu, "accessibility_allowed", lambda: True)
        res = await cu.keyboard_hotkey("cmd+zzz")
        assert res["success"] is False
        assert "unsupported key" in res["error"]

    @pytest.mark.asyncio
    async def test_app_activate_osascript_failure(self, monkeypatch):
        monkeypatch.setattr(cu.platform, "system", lambda: "Darwin")

        class _Proc:
            returncode = 1
            stderr = "application not found"
            stdout = ""

        monkeypatch.setattr(cu, "_run", lambda cmd, timeout=15.0: _Proc())
        res = await cu.app_activate("NoSuchApp")
        assert res["success"] is False
        assert "激活应用失败" in res["error"]
