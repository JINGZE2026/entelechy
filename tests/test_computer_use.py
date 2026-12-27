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
    """12 tools registered with schemas; input tools require confirmation, read-only ones do not."""

    READ_ONLY = {"computer_use_status", "window_list", "ui_inspect"}
    REQUIRED = {
        "screen_capture",
        "mouse_move",
        "mouse_click",
        "mouse_drag",
        "mouse_scroll",
        "keyboard_type",
        "keyboard_hotkey",
        "app_activate",
        "window_list",
        "ui_inspect",
        "ui_action",
        "computer_use_status",
    }

    def test_all_tools_registered(self, agent):
        names = {t.name for t in agent.registry.list_tools()}
        assert self.REQUIRED <= names

    def test_input_tools_require_confirm(self, agent):
        for name in self.REQUIRED - self.READ_ONLY:
            spec = agent.registry.get(name)
            assert spec.requires_confirm is True, f"{name} should require confirmation"

    def test_read_only_observation_tools(self, agent):
        for name in self.READ_ONLY:
            spec = agent.registry.get(name)
            assert spec.requires_confirm is False, f"{name} should be read-only"
            assert spec.read_only is True, f"{name} should be read-only"
        assert agent.registry.get("ui_action").side_effect_scope == "desktop"
        assert agent.registry.get("mouse_drag").side_effect_scope == "desktop"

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

        drag = agent.registry.get("mouse_drag").parameters
        assert set(drag["required"]) == {"x1", "y1", "x2", "y2"}
        inspect = agent.registry.get("ui_inspect").parameters["properties"]
        assert {"pid", "query", "max_elements", "max_depth"} <= set(inspect)
        action = agent.registry.get("ui_action")
        assert set(action.parameters["properties"]["action"]["enum"]) == {"press", "focus", "set_value"}
        assert agent.registry.get("keyboard_type").parameters["properties"]["method"]["enum"] == [
            "auto", "type", "paste",
        ]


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


# ---------------------------------------------------------------------------
# 1.19 升级：逻辑点截图 / 拖拽 / 剪贴板输入 / 窗口列表 / 辅助功能树与操作 / profile
# ---------------------------------------------------------------------------

class TestScreenCaptureUpgrade:
    @pytest.mark.asyncio
    async def test_capture_resizes_retina_to_logical_points(self, monkeypatch, tmp_path):
        monkeypatch.setattr(cu.platform, "system", lambda: "Darwin")
        monkeypatch.setattr(cu, "screen_recording_allowed", lambda: True)
        monkeypatch.setattr(cu, "_displays", lambda: [{
            "id": 1, "main": True, "x": 0, "y": 0, "width": 1470, "height": 956,
            "pixel_width": 2940, "pixel_height": 1912, "scale": 2.0,
        }])
        monkeypatch.setattr(cu, "_image_size", lambda path: (2940, 1912))
        monkeypatch.setattr(cu, "_frontmost_app", lambda: {"name": "Finder", "pid": 100})
        monkeypatch.setattr(cu, "_cursor_position", lambda: {"x": 10.0, "y": 20.0})
        calls: list[list[str]] = []
        target = tmp_path / "shot.png"

        class _Proc:
            returncode = 0
            stdout = ""
            stderr = ""

        def fake_run(cmd, timeout=15.0):
            calls.append(list(cmd))
            if cmd[0] == "screencapture":
                target.write_bytes(b"png")
            return _Proc()

        monkeypatch.setattr(cu, "_run", fake_run)
        res = await cu.screen_capture(path=str(target))
        assert res["success"] is True
        assert (res["width"], res["height"]) == (1470, 956)
        assert (res["pixel_width"], res["pixel_height"]) == (2940, 1912)
        assert res["scale"] == 2.0
        assert res["frontmost_app"]["name"] == "Finder"
        assert res["cursor"] == {"x": 10.0, "y": 20.0}
        assert "screenshot_url" not in res  # 显式 path 不生成 generated url
        assert calls[0][:4] == ["screencapture", "-x", "-R", "0,0,1470,956"]
        assert ["sips", "-z", "956", "1470", str(target)] in calls

    @pytest.mark.asyncio
    async def test_capture_permission_and_region_validation(self, monkeypatch):
        monkeypatch.setattr(cu.platform, "system", lambda: "Darwin")
        monkeypatch.setattr(cu, "screen_recording_allowed", lambda: False)
        denied = await cu.screen_capture()
        assert denied["success"] is False and "屏幕录制" in denied["error"]
        monkeypatch.setattr(cu, "screen_recording_allowed", lambda: True)
        bad = await cu.screen_capture(region="not-a-region")
        assert bad["success"] is False and "WxH+X+Y" in bad["error"]

    def test_parse_region(self):
        assert cu._parse_region("800x600+100+50") == {"width": 800, "height": 600, "x": 100, "y": 50}
        assert cu._parse_region("bad") is None
        assert cu._parse_region("0x10+0+0") is None

    def test_displays_falls_back_to_main_when_list_empty(self, monkeypatch):
        from types import SimpleNamespace

        class _FakeCg:
            def CGMainDisplayID(self):
                return 1

            def CGGetActiveDisplayList(self, n, ids, count):
                return 0  # count 保持 0（锁屏时可能发生）

            def CGDisplayBounds(self, did):
                return SimpleNamespace(origin=SimpleNamespace(x=0.0, y=0.0), size=SimpleNamespace(w=1470.0, h=956.0))

            def CGDisplayCopyDisplayMode(self, did):
                return None

        monkeypatch.setattr(cu, "_load_cg", lambda: _FakeCg())
        out = cu._displays()
        assert len(out) == 1
        assert out[0]["main"] is True and out[0]["width"] == 1470 and out[0]["height"] == 956


class TestMouseDragAndKeyboard:
    @pytest.mark.asyncio
    async def test_mouse_drag_posts_down_drag_up(self, monkeypatch):
        monkeypatch.setattr(cu.platform, "system", lambda: "Darwin")
        monkeypatch.setattr(cu, "accessibility_allowed", lambda: True)
        events: list[tuple] = []
        monkeypatch.setattr(cu, "_post_mouse", lambda t, x, y, b=0: events.append((t, round(x, 1), round(y, 1))))
        monkeypatch.setattr(cu.time, "sleep", lambda *_: None)
        res = await cu.mouse_drag(10, 10, 110, 60, duration=0.1)
        assert res["success"] is True
        assert events[0] == (cu._CG_LEFT_DOWN, 10, 10)
        assert events[-1] == (cu._CG_LEFT_UP, 110, 60)
        assert any(e[0] == cu._CG_LEFT_DRAGGED for e in events[1:-1])

    @pytest.mark.asyncio
    async def test_keyboard_type_pastes_long_or_cjk_and_restores_clipboard(self, monkeypatch):
        monkeypatch.setattr(cu.platform, "system", lambda: "Darwin")
        monkeypatch.setattr(cu, "accessibility_allowed", lambda: True)
        monkeypatch.setattr(cu.time, "sleep", lambda *_: None)
        writes: list[bytes] = []
        monkeypatch.setattr(cu, "_clipboard_get", lambda: b"old-clip")
        monkeypatch.setattr(cu, "_clipboard_set", lambda data: writes.append(data) or True)
        hotkeys: list[str] = []
        monkeypatch.setattr(cu, "_post_hotkey", lambda spec: hotkeys.append(spec))
        res = await cu.keyboard_type("你好，世界")
        assert res == {"success": True, "chars": 5, "method": "paste"}
        assert writes[0] == "你好，世界".encode("utf-8")
        assert writes[-1] == b"old-clip"
        assert hotkeys == ["cmd+v"]

    @pytest.mark.asyncio
    async def test_keyboard_type_short_ascii_uses_unicode_events(self, monkeypatch):
        monkeypatch.setattr(cu.platform, "system", lambda: "Darwin")
        monkeypatch.setattr(cu, "accessibility_allowed", lambda: True)
        typed: list[str] = []
        monkeypatch.setattr(cu, "_post_keyboard_unicode", lambda text: typed.append(text))
        res = await cu.keyboard_type("hi")
        assert res == {"success": True, "chars": 2, "method": "type"}
        assert typed == ["hi"]


class TestWindowList:
    @pytest.mark.asyncio
    async def test_filters_and_limits_windows(self, monkeypatch):
        monkeypatch.setattr(cu.platform, "system", lambda: "Darwin")
        monkeypatch.setattr(cu, "_frontmost_app", lambda: {"name": "Finder", "pid": 1})
        monkeypatch.setattr(cu, "_cg_windows", lambda: [
            {"app": "Finder", "title": "Downloads", "layer": 0, "pid": 1, "window_number": 10,
             "bounds": {"x": 0, "y": 0, "width": 800, "height": 600}},
            {"app": "Dock", "title": "Dock", "layer": 20, "pid": 2, "window_number": 11,
             "bounds": {"x": 0, "y": 0, "width": 1470, "height": 80}},
            {"app": "Safari", "title": "Example", "layer": 0, "pid": 3, "window_number": 12,
             "bounds": {"x": 10, "y": 10, "width": 1200, "height": 800}},
        ])
        out = await cu.window_list(app="find")
        assert out["success"] is True and out["count"] == 1
        assert out["windows"][0]["app"] == "Finder"
        allw = await cu.window_list(include_all=True)
        assert allw["total"] == 3
        limited = await cu.window_list(limit=1)
        assert len(limited["windows"]) == 1 and limited["total"] == 2


class TestUiInspectAndAction:
    @pytest.fixture(autouse=True)
    def _reset_ax_cache(self, monkeypatch):
        monkeypatch.setattr(cu, "_AX_CACHE", [])
        monkeypatch.setattr(cu, "_ax_clear_cache", lambda: cu._AX_CACHE.clear())

    @pytest.mark.asyncio
    async def test_inspect_requires_accessibility(self, monkeypatch):
        monkeypatch.setattr(cu.platform, "system", lambda: "Darwin")
        monkeypatch.setattr(cu, "accessibility_allowed", lambda: False)
        out = await cu.ui_inspect()
        assert out["success"] is False and "辅助功能" in out["error"]

    @pytest.mark.asyncio
    async def test_inspect_formats_filters_and_keeps_indices(self, monkeypatch):
        monkeypatch.setattr(cu.platform, "system", lambda: "Darwin")
        monkeypatch.setattr(cu, "accessibility_allowed", lambda: True)
        monkeypatch.setattr(cu, "_frontmost_app", lambda: {"name": "Notes", "pid": 77})
        elements = [
            {"role": "AXWindow", "subrole": "AXStandardWindow", "title": "备忘录", "value": None,
             "description": "", "bounds": {"x": 0, "y": 0, "width": 800, "height": 600},
             "enabled": True, "focused": True, "_ref": "ref-0"},
            {"role": "AXButton", "subrole": "", "title": "保存", "value": None,
             "description": "保存笔记", "bounds": {"x": 700, "y": 10, "width": 60, "height": 30},
             "enabled": True, "focused": False, "_ref": "ref-1"},
            {"role": "AXTextField", "subrole": "", "title": "", "value": "正文",
             "description": "", "bounds": {"x": 10, "y": 40, "width": 500, "height": 24},
             "enabled": True, "focused": False, "_ref": "ref-2"},
        ]
        monkeypatch.setattr(cu, "_ax_collect_tree", lambda pid, limit, depth: {
            "app_name": "备忘录", "elements": elements, "truncated": False,
        })
        out = await cu.ui_inspect()
        assert out["success"] is True
        assert out["app"] == {"pid": 77, "name": "备忘录"}
        assert out["total_elements"] == 3 and out["element_count"] == 3
        assert out["elements"][1]["role"] == "AXButton"
        assert "_ref" not in out["elements"][1]
        filtered = await cu.ui_inspect(query="保存")
        assert filtered["element_count"] == 1
        assert filtered["elements"][0]["index"] == 1
        assert len(cu._AX_CACHE) == 3

    @pytest.mark.asyncio
    async def test_action_guards_and_dispatch(self, monkeypatch):
        monkeypatch.setattr(cu.platform, "system", lambda: "Darwin")
        monkeypatch.setattr(cu, "accessibility_allowed", lambda: True)
        empty = await cu.ui_action(0)
        assert empty["success"] is False and "ui_inspect" in empty["error"]

        monkeypatch.setattr(cu, "_AX_CACHE", ["el-0"])
        monkeypatch.setattr(cu, "_load_ax", lambda: {
            "lib": object(), "cf": object(), "attrs": {}, "kCFBooleanTrue": None,
        })
        oob = await cu.ui_action(5)
        assert oob["success"] is False and "超出范围" in oob["error"]
        bad = await cu.ui_action(0, action="bogus")
        assert bad["success"] is False and "unsupported action" in bad["error"]

        class _FakeLib:
            def __init__(self):
                self.calls: list[tuple] = []

            def AXUIElementPerformAction(self, el, action):
                self.calls.append((el, action))
                return 0

        fake_lib = _FakeLib()
        monkeypatch.setattr(cu, "_load_ax", lambda: {
            "lib": fake_lib, "cf": object(), "attrs": {"AXPress": 123}, "kCFBooleanTrue": None,
        })
        ok = await cu.ui_action(0, action="press")
        assert ok == {"success": True, "index": 0, "action": "press"}
        assert fake_lib.calls == [("el-0", 123)]


class TestComputerProfileAndApi:
    def _registry(self):
        from entelechy.tools import register_builtin_tools
        from entelechy.tools.registry import ToolRegistry

        reg = ToolRegistry(AgentConfig().tools)
        register_builtin_tools(reg)
        return reg

    def test_intent_selects_computer_profile(self):
        from entelechy.tools.profiles import select_tool_profile

        assert select_tool_profile("帮我用鼠标点击系统设置里的按钮") == "computer"
        assert select_tool_profile("截屏看看当前桌面，再打开 Finder 操作文件") == "computer"
        # 既有意图不被劫持
        assert select_tool_profile("用单文件 HTML 制作落地页，完成后用浏览器打开检查控制台无报错") == "web"
        assert select_tool_profile("帮我修复这个 bug 并跑 pytest") == "coding"
        assert select_tool_profile("生成一份季度营销 PPT") == "office"

    def test_computer_profile_tools_additive(self):
        reg = self._registry()
        core = {t.name for t in reg.list_tools(profile="core")}
        computer = {t.name for t in reg.list_tools(profile="computer")}
        assert "mouse_click" not in core
        assert {
            "mouse_click", "mouse_drag", "ui_inspect", "ui_action", "window_list", "screen_capture",
        } <= computer
        assert "file_read" in computer

    def test_run_profile_override_accepts_computer(self):
        from entelechy.api_server import _apply_run_tool_profile
        from entelechy.core.runner import AgentRuntimePolicy

        policy = AgentRuntimePolicy()
        out = _apply_run_tool_profile(policy, "computer", {"tool_profile": "computer"})
        assert out.tool_profile == "computer"
        kept = _apply_run_tool_profile(AgentRuntimePolicy(), "bogus-profile", {})
        assert kept.tool_profile == "core"

    def test_computer_status_api(self):
        from fastapi.testclient import TestClient

        from entelechy import api_server

        previous = api_server._api_state.get("config")
        api_server._api_state["config"] = AgentConfig()
        try:
            client = TestClient(api_server.create_app())
            resp = client.get("/computer/status")
            assert resp.status_code == 200
            body = resp.json()
            assert {"platform", "supported", "screen_recording", "accessibility"} <= set(body)
        finally:
            if previous is None:
                api_server._api_state.pop("config", None)
            else:
                api_server._api_state["config"] = previous


class TestPermissionGuidance:
    def test_request_permissions_reports_prompt_state(self, monkeypatch):
        monkeypatch.setattr(cu.platform, "system", lambda: "Darwin")
        monkeypatch.setattr(cu, "request_screen_recording_permission", lambda: {"granted": False, "prompted": True})
        monkeypatch.setattr(cu, "request_accessibility_permission", lambda: {"granted": False, "prompted": True})
        monkeypatch.setattr(cu, "screen_recording_allowed", lambda: False)
        monkeypatch.setattr(cu, "accessibility_allowed", lambda: False)
        monkeypatch.setattr(cu, "open_privacy_settings", lambda which="both": {
            "opened": True,
            "urls": [cu.PRIVACY_PANES["screen_recording"], cu.PRIVACY_PANES["accessibility"]],
        })
        out = cu.request_permissions(open_settings=True)
        assert out["screen_recording"] is False and out["accessibility"] is False
        assert out["prompted"] == {"screen_recording": True, "accessibility": True}
        assert out["opened"]["opened"] is True
        assert "系统设置" in out["hint"]

    def test_ax_probe_registration_issues_ax_request(self):
        calls: list[tuple] = []

        class _FakeLib:
            def AXUIElementCreateSystemWide(self):
                return "sw"

            def AXUIElementCopyAttributeValue(self, el, attr, out):
                calls.append((el, attr))
                return -25204

        class _FakeCf:
            def CFRelease(self, ref):
                calls.append(("release", ref))

        cu._ax_probe_registration({
            "lib": _FakeLib(), "cf": _FakeCf(), "attrs": {"AXFocusedApplication": 999},
        })
        assert calls[0] == ("sw", 999)
        assert ("release", "sw") in calls

    def test_request_permissions_non_macos(self, monkeypatch):
        monkeypatch.setattr(cu.platform, "system", lambda: "Windows")
        out = cu.request_accessibility_permission()
        assert out["granted"] is False and "macOS" in out["error"]
        opened = cu.open_privacy_settings()
        assert opened["opened"] is False and "macOS" in opened["error"]

    def test_open_privacy_settings_runs_open(self, monkeypatch):
        monkeypatch.setattr(cu.platform, "system", lambda: "Darwin")
        calls: list[list[str]] = []

        class _P:
            returncode = 0

        monkeypatch.setattr(cu, "_run", lambda cmd, timeout=15.0: calls.append(list(cmd)) or _P())
        out = cu.open_privacy_settings("screen_recording")
        assert out["opened"] is True and calls[0][0] == "open"
        assert "Privacy_ScreenCapture" in calls[0][1]
        bad = cu.open_privacy_settings("bogus")
        assert bad["opened"] is False

    def test_status_prompt_true_embeds_permission_prompt(self, monkeypatch):
        monkeypatch.setattr(cu.platform, "system", lambda: "Darwin")
        monkeypatch.setattr(cu, "request_permissions", lambda open_settings=False: {
            "prompted": {"screen_recording": True, "accessibility": True},
        })
        monkeypatch.setattr(cu, "screen_recording_allowed", lambda: False)
        monkeypatch.setattr(cu, "accessibility_allowed", lambda: False)
        monkeypatch.setattr(cu, "ax_trusted", lambda: False)
        monkeypatch.setattr(cu, "_displays", lambda: [])
        monkeypatch.setattr(cu, "_frontmost_app", lambda: {})
        monkeypatch.setattr(cu, "_cursor_position", lambda: None)
        st = cu.computer_use_status(prompt=True)
        assert st["permission_prompt"]["prompted"]["screen_recording"] is True

    def test_request_permissions_api(self, monkeypatch):
        from fastapi.testclient import TestClient

        from entelechy import api_server

        monkeypatch.setattr(
            "entelechy.tools.computer_use.request_permissions",
            lambda open_settings=False: {
                "screen_recording": False,
                "accessibility": False,
                "prompted": {"screen_recording": True, "accessibility": True},
                "opened": {"opened": True} if open_settings else None,
            },
        )
        previous = api_server._api_state.get("config")
        api_server._api_state["config"] = AgentConfig()
        try:
            client = TestClient(api_server.create_app())
            resp = client.post("/computer/request-permissions", json={"open_settings": True})
            assert resp.status_code == 200
            body = resp.json()
            assert body["prompted"]["screen_recording"] is True
            assert body["opened"]["opened"] is True
        finally:
            if previous is None:
                api_server._api_state.pop("config", None)
            else:
                api_server._api_state["config"] = previous
