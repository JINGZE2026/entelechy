"""macOS computer use — screen capture, mouse and keyboard automation.

对标 Codex 的 computer use / GUI 直操：让 agent 能「看屏幕 → 点击/输入 → 再看」，
从而操作没有 API 的桌面应用（Excel 客户端、设计工具、企业遗留 GUI 等）。

实现选择（零新增依赖）：
- 截屏：系统自带 `screencapture` CLI（Screen Recording 权限）
- 鼠标/键盘：ctypes 直调 CoreGraphics CGEventPost（HID event tap），
  与 Codex / AppleScript 同为系统级事件注入（Accessibility 权限）
- 权限检测：CGPreflightScreenCaptureAccess / CGPreflightPostEventAccess

平台：macOS（10.15+）。非 macOS 调用时返回明确错误；Windows 版留待后续。
"""

from __future__ import annotations

import ctypes
import ctypes.util
import platform
import subprocess
import tempfile
import time
from pathlib import Path

__all__ = [
    "screen_capture",
    "mouse_move",
    "mouse_click",
    "mouse_scroll",
    "keyboard_type",
    "keyboard_hotkey",
    "app_activate",
    "computer_use_status",
]

# ---------------------------------------------------------------------------
# CoreGraphics binding (lazy, macOS only)
# ---------------------------------------------------------------------------

_KCG = None
_CF = None
_CG_LOAD_ERROR: str | None = None

# CGEventType (CGEventTypes.h)
_CG_MOUSE_MOVED = 5
_CG_LEFT_DOWN = 1
_CG_LEFT_UP = 2
_CG_RIGHT_DOWN = 3
_CG_RIGHT_UP = 4
_CG_SCROLL = 22
_CG_KEY_DOWN = 10
_CG_KEY_UP = 11

# CGEventFlags
_CG_FLAG_CMD = 1 << 20
_CG_FLAG_SHIFT = 1 << 17
_CG_FLAG_CTRL = 1 << 18
_CG_FLAG_ALT = 1 << 19

_KCG_HID_EVENT_TAP = 0  # kCGHIDEventTap


class _CGPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


def _load_cg():
    """Load CoreGraphics once; return module-level handle or raise."""
    global _KCG, _CG_LOAD_ERROR
    if _KCG is not None or _CG_LOAD_ERROR is not None:
        if _CG_LOAD_ERROR is not None:
            raise RuntimeError(_CG_LOAD_ERROR)
        return _KCG
    lib = ctypes.util.find_library("CoreGraphics")
    if not lib:
        _CG_LOAD_ERROR = "CoreGraphics framework not found (macOS required)"
        raise RuntimeError(_CG_LOAD_ERROR)
    try:
        cg = ctypes.CDLL(lib)
    except OSError as exc:
        _CG_LOAD_ERROR = f"cannot load CoreGraphics: {exc}"
        raise RuntimeError(_CG_LOAD_ERROR) from exc

    cg.CGEventCreateMouseEvent.restype = ctypes.c_void_p
    cg.CGEventCreateMouseEvent.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, _CGPoint, ctypes.c_uint32,
    ]
    cg.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
    cg.CGEventCreateKeyboardEvent.restype = ctypes.c_void_p
    cg.CGEventCreateKeyboardEvent.argtypes = [
        ctypes.c_void_p, ctypes.c_uint16, ctypes.c_bool,
    ]
    cg.CGEventCreateScrollWheelEvent.restype = ctypes.c_void_p
    cg.CGEventCreateScrollWheelEvent.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_int32,
    ]
    cg.CGEventSetLocation.argtypes = [ctypes.c_void_p, _CGPoint]
    cg.CGEventKeyboardSetUnicodeString.argtypes = [
        ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p,
    ]
    cg.CGEventSetFlags.argtypes = [ctypes.c_void_p, ctypes.c_uint64]
    cg.CGEventSetIntegerValueField.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int64]
    cg.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
    cg.CGPreflightScreenCaptureAccess.argtypes = []
    cg.CGPreflightPostEventAccess.restype = ctypes.c_bool
    cg.CGPreflightPostEventAccess.argtypes = []

    # CFRelease lives in CoreFoundation, not CoreGraphics.
    global _CF
    cf_lib = ctypes.util.find_library("CoreFoundation")
    if cf_lib:
        cf = ctypes.CDLL(cf_lib)
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        cf.CFRelease.restype = None
        _CF = cf
    _KCG = cg
    return cg


def _post_mouse(event_type: int, x: float, y: float, button: int = 0) -> None:
    cg = _load_cg()
    point = _CGPoint(float(x), float(y))
    ev = cg.CGEventCreateMouseEvent(None, event_type, point, button)
    if not ev:
        raise RuntimeError("CGEventCreateMouseEvent failed")
    cg.CGEventPost(_KCG_HID_EVENT_TAP, ev)
    if _CF is not None:
        _CF.CFRelease(ev)


def _post_keyboard_unicode(text: str) -> None:
    cg = _load_cg()
    for ch in text:
        code = ctypes.c_uint16(ord(ch))
        down = cg.CGEventCreateKeyboardEvent(None, 0, True)
        cg.CGEventKeyboardSetUnicodeString(down, 1, ctypes.byref(code))
        cg.CGEventPost(_KCG_HID_EVENT_TAP, down)
        up = cg.CGEventCreateKeyboardEvent(None, 0, False)
        cg.CGEventKeyboardSetUnicodeString(up, 1, ctypes.byref(code))
        cg.CGEventPost(_KCG_HID_EVENT_TAP, up)
        if _CF is not None:
            _CF.CFRelease(down)
            _CF.CFRelease(up)


# 常见键 → 虚拟键码（kVK_*，Apple Keyboard keycodes）
_KEYCODES = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7,
    "c": 8, "v": 9, "b": 11, "q": 12, "w": 13, "e": 14, "r": 15,
    "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22,
    "5": 23, "9": 25, "7": 26, "8": 28, "0": 29, "o": 31, "u": 32,
    "i": 34, "p": 35, "l": 37, "j": 38, "k": 40, "n": 45, "m": 46,
    "return": 36, "enter": 36, "tab": 48, "space": 49, "delete": 51,
    "backspace": 51, "escape": 53, "esc": 53, "home": 115, "end": 119,
    "pageup": 116, "pagedown": 121, "up": 126, "down": 125, "left": 123,
    "right": 124, "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96,
    "f6": 97, "f7": 98, "f8": 100, "f9": 101, "f10": 109, "f11": 103,
    "f12": 111,
}

_MODIFIERS = {
    "cmd": _CG_FLAG_CMD, "command": _CG_FLAG_CMD, "meta": _CG_FLAG_CMD,
    "shift": _CG_FLAG_SHIFT, "ctrl": _CG_FLAG_CTRL, "control": _CG_FLAG_CTRL,
    "alt": _CG_FLAG_ALT, "option": _CG_FLAG_ALT,
}


def _parse_hotkey(spec: str):
    """'cmd+shift+p' → (keycode, flags); returns (None, flags) for pure modifier."""
    parts = [p.strip().lower() for p in spec.split("+") if p.strip()]
    flags = 0
    key = None
    for part in parts:
        if part in _MODIFIERS:
            flags |= _MODIFIERS[part]
        elif part in _KEYCODES:
            key = _KEYCODES[part]
        else:
            # 单字符字母也按 keycode 处理
            lowered = part.lower()
            if len(lowered) == 1 and lowered in _KEYCODES:
                key = _KEYCODES[lowered]
            else:
                raise ValueError(f"unsupported key in hotkey: {part!r}")
    return key, flags


# ---------------------------------------------------------------------------
# Platform guard
# ---------------------------------------------------------------------------

def _require_macos() -> None:
    if platform.system() != "Darwin":
        raise RuntimeError(
            "computer use 目前仅支持 macOS（对标 Codex computer use 首发平台）；"
            f"当前系统为 {platform.system()}，Windows/Linux 版本待后续实现"
        )


def _run(cmd: list[str], timeout: float = 15.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, capture_output=True, text=True, timeout=timeout,
    )


# ---------------------------------------------------------------------------
# Permission checks
# ---------------------------------------------------------------------------

def screen_recording_allowed() -> bool:
    """True if the process has Screen Recording permission (macOS 10.15+)."""
    if platform.system() != "Darwin":
        return False
    try:
        cg = _load_cg()
        return bool(cg.CGPreflightScreenCaptureAccess())
    except RuntimeError:
        return False


def accessibility_allowed() -> bool:
    """True if the process has Accessibility (post-event) permission."""
    if platform.system() != "Darwin":
        return False
    try:
        cg = _load_cg()
        return bool(cg.CGPreflightPostEventAccess())
    except RuntimeError:
        return False


def computer_use_status() -> dict:
    """Report platform + permission status (never raises)."""
    if platform.system() != "Darwin":
        return {"platform": platform.system(), "supported": False,
                "screen_recording": False, "accessibility": False,
                "note": "computer use 目前仅支持 macOS"}
    return {
        "platform": "macOS",
        "supported": True,
        "screen_recording": screen_recording_allowed(),
        "accessibility": accessibility_allowed(),
        "hint": "权限不足时请在 系统设置 → 隐私与安全性 中为宿主应用/终端授予 "
                "「屏幕录制」与「辅助功能」权限",
    }


# ---------------------------------------------------------------------------
# Screen capture
# ---------------------------------------------------------------------------

async def screen_capture(path: str | None = None, region: str | None = None) -> dict:
    """Capture the full screen (or a WxH+X+Y region) to a PNG file.

    Args:
        path: 保存路径；默认写入临时目录。
        region: 可选，格式 "WxH+X+Y"（如 800x600+100+100），截取屏幕局部。
    Returns:
        {success, path, width, height, permission_ok, error?}
    """
    try:
        _require_macos()
    except RuntimeError as exc:
        return {"success": False, "error": str(exc)}

    if not screen_recording_allowed():
        return {
            "success": False,
            "permission_ok": False,
            "error": "缺少屏幕录制权限：请在 系统设置 → 隐私与安全性 → 屏幕录制 中"
                     "为宿主应用（终端 / Entelechy.app）开启权限后重试",
        }

    if path is None:
        ts = time.strftime("%Y%m%d-%H%M%S")
        path = str(Path(tempfile.gettempdir()) / f"entelechy-shot-{ts}.png")
    Path(path).parent.mkdir(parents=True, exist_ok=True)

    cmd = ["screencapture", "-x"]
    if region:
        cmd.append("-R")
        cmd.append(region)
    cmd.append(path)
    proc = _run(cmd)
    if proc.returncode != 0:
        return {"success": False, "permission_ok": True,
                "error": f"screencapture 失败: {proc.stderr.strip() or proc.stdout.strip()}"}
    if not Path(path).exists():
        return {"success": False, "permission_ok": True, "error": "截图未生成"}

    width = height = None
    try:
        info = _run(["sips", "-g", "pixelWidth", "-g", "pixelHeight", path])
        for line in info.stdout.splitlines():
            line = line.strip()
            if "pixelWidth:" in line:
                width = int(line.split(":")[1].strip())
            elif "pixelHeight:" in line:
                height = int(line.split(":")[1].strip())
    except Exception:
        pass

    return {"success": True, "path": path, "width": width, "height": height,
            "permission_ok": True}


# ---------------------------------------------------------------------------
# Mouse
# ---------------------------------------------------------------------------

async def mouse_move(x: float, y: float) -> dict:
    """Move the mouse pointer to screen coordinates (x, y)."""
    try:
        _require_macos()
        if not accessibility_allowed():
            return {"success": False,
                    "error": "缺少辅助功能权限：请在 系统设置 → 隐私与安全性 → 辅助功能 "
                             "中为宿主应用开启权限后重试"}
        _post_mouse(_CG_MOUSE_MOVED, x, y)
        return {"success": True, "x": x, "y": y}
    except RuntimeError as exc:
        return {"success": False, "error": str(exc)}


async def mouse_click(x: float, y: float, clicks: int = 1, button: str = "left") -> dict:
    """Click at screen coordinates. button: left | right. clicks: 1 单击 / 2 双击."""
    try:
        _require_macos()
        if not accessibility_allowed():
            return {"success": False,
                    "error": "缺少辅助功能权限：请在 系统设置 → 隐私与安全性 → 辅助功能 "
                             "中为宿主应用开启权限后重试"}
        down = _CG_LEFT_DOWN if button == "left" else _CG_RIGHT_DOWN
        up = _CG_LEFT_UP if button == "left" else _CG_RIGHT_UP
        btn = 0 if button == "left" else 1
        for _ in range(max(1, clicks)):
            _post_mouse(down, x, y, btn)
            _post_mouse(up, x, y, btn)
            time.sleep(0.05)
        return {"success": True, "x": x, "y": y, "button": button, "clicks": clicks}
    except RuntimeError as exc:
        return {"success": False, "error": str(exc)}


async def mouse_scroll(delta_y: int, x: float | None = None, y: float | None = None) -> dict:
    """Scroll vertically (delta_y > 0 向上 / < 0 向下) at current or given position."""
    try:
        _require_macos()
        if not accessibility_allowed():
            return {"success": False, "error": "缺少辅助功能权限"}
        cg = _load_cg()
        point = _CGPoint(float(x or 0), float(y or 0))
        ev = cg.CGEventCreateScrollWheelEvent(None, 0, 1, int(delta_y))
        if not ev:
            raise RuntimeError("CGEventCreateScrollWheelEvent failed")
        if x is not None and y is not None:
            cg.CGEventSetLocation(ev, point)
        cg.CGEventPost(_KCG_HID_EVENT_TAP, ev)
        if _CF is not None:
            _CF.CFRelease(ev)
        return {"success": True, "delta_y": delta_y}
    except RuntimeError as exc:
        return {"success": False, "error": str(exc)}


# ---------------------------------------------------------------------------
# Keyboard
# ---------------------------------------------------------------------------

async def keyboard_type(text: str) -> dict:
    """Type a Unicode string into the focused field."""
    try:
        _require_macos()
        if not accessibility_allowed():
            return {"success": False, "error": "缺少辅助功能权限"}
        _post_keyboard_unicode(text)
        return {"success": True, "chars": len(text)}
    except RuntimeError as exc:
        return {"success": False, "error": str(exc)}


async def keyboard_hotkey(spec: str) -> dict:
    """Send a hotkey, e.g. 'cmd+c', 'cmd+shift+p', 'ctrl+up'.

    Special keys: return/enter/tab/space/delete/escape/up/down/left/right/f1-f12.
    """
    try:
        _require_macos()
        if not accessibility_allowed():
            return {"success": False, "error": "缺少辅助功能权限"}
        key, flags = _parse_hotkey(spec)
        if key is None:
            return {"success": False, "error": f"hotkey 缺少按键: {spec!r}（如 cmd+c）"}
        cg = _load_cg()
        down = cg.CGEventCreateKeyboardEvent(None, key, True)
        up = cg.CGEventCreateKeyboardEvent(None, key, False)
        if flags:
            cg.CGEventSetFlags(down, flags)
            cg.CGEventSetFlags(up, flags)
        cg.CGEventPost(_KCG_HID_EVENT_TAP, down)
        cg.CGEventPost(_KCG_HID_EVENT_TAP, up)
        if _CF is not None:
            _CF.CFRelease(down)
            _CF.CFRelease(up)
        return {"success": True, "hotkey": spec}
    except (RuntimeError, ValueError) as exc:
        return {"success": False, "error": str(exc)}


# ---------------------------------------------------------------------------
# App activation
# ---------------------------------------------------------------------------

async def app_activate(app_name: str) -> dict:
    """Bring an app to the foreground by name (e.g. 'Safari', 'Visual Studio Code').

    使用 AppleScript `activate`，不需要辅助功能权限（仅需自动化权限，通常放行）。
    """
    try:
        _require_macos()
    except RuntimeError as exc:
        return {"success": False, "error": str(exc)}
    script = f'tell application {app_name!r} to activate'
    proc = _run(["osascript", "-e", script])
    if proc.returncode != 0:
        return {"success": False,
                "error": f"激活应用失败（应用名可能不正确）: {proc.stderr.strip() or proc.stdout.strip()}"}
    time.sleep(0.3)
    return {"success": True, "app": app_name}
