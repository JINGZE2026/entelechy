"""macOS computer use — screen capture, mouse / keyboard automation, window list, accessibility tree.

对标 Codex 的 computer use / GUI 直操：让 agent 能「看屏幕 → 找元素 → 点击/输入 → 再看」，
从而操作没有 API 的桌面应用（Excel 客户端、设计工具、企业遗留 GUI 等）。

实现选择（零新增依赖）：
- 截屏：系统自带 `screencapture` CLI（Screen Recording 权限），统一缩放到逻辑点分辨率
  （Retina 2x 物理像素 → 1x 逻辑点），保证截图坐标与鼠标事件坐标 1:1 对应；
  默认落盘到 generated 目录并返回 `screenshot_url` 供前端内联展示。
- 鼠标/键盘：ctypes 直调 CoreGraphics CGEventPost（HID event tap），
  与 Codex / AppleScript 同为系统级事件注入（Accessibility 权限）；
  长文本/中文自动走剪贴板粘贴（pbcopy + cmd+v），并恢复原剪贴板。
- 窗口列表：CGWindowListCopyWindowInfo（无需辅助功能权限，屏幕录制权限下带标题）。
- 界面元素树：ctypes 直调 macOS Accessibility API（AXUIElement），返回角色/标题/值/
  坐标（逻辑点）/启用/焦点，`ui_action` 可按元素 index 直接 press / focus / set_value。
- 权限检测：CGPreflightScreenCaptureAccess / CGPreflightPostEventAccess / AXIsProcessTrusted

平台：macOS（10.15+）。非 macOS 调用时返回明确错误；Windows/Linux 版留待后续。
"""

from __future__ import annotations

import atexit
import ctypes
import ctypes.util
import platform
import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

__all__ = [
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
    "request_permissions",
    "request_screen_recording_permission",
    "request_accessibility_permission",
    "open_privacy_settings",
]

# ---------------------------------------------------------------------------
# CoreGraphics / CoreFoundation binding (lazy, macOS only)
# ---------------------------------------------------------------------------

_KCG = None
_CF = None
_CG_LOAD_ERROR: str | None = None
_CF_LOAD_ERROR: str | None = None
_CF_UTF8 = 0x08000100  # kCFStringEncodingUTF8
_CF_NUMBER_DOUBLE = 13  # kCFNumberDoubleType

# CGEventType (CGEventTypes.h)
_CG_MOUSE_MOVED = 5
_CG_LEFT_DOWN = 1
_CG_LEFT_UP = 2
_CG_RIGHT_DOWN = 3
_CG_RIGHT_UP = 4
_CG_LEFT_DRAGGED = 6
_CG_RIGHT_DRAGGED = 7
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


class _CGSize(ctypes.Structure):
    _fields_ = [("w", ctypes.c_double), ("h", ctypes.c_double)]


class _CGRect(ctypes.Structure):
    _fields_ = [("origin", _CGPoint), ("size", _CGSize)]


def _load_cf():
    """Load CoreFoundation once; return module-level handle or raise."""
    global _CF, _CF_LOAD_ERROR
    if _CF is not None or _CF_LOAD_ERROR is not None:
        if _CF_LOAD_ERROR is not None:
            raise RuntimeError(_CF_LOAD_ERROR)
        return _CF
    lib = ctypes.util.find_library("CoreFoundation")
    if not lib:
        _CF_LOAD_ERROR = "CoreFoundation framework not found (macOS required)"
        raise RuntimeError(_CF_LOAD_ERROR)
    try:
        cf = ctypes.CDLL(lib)
    except OSError as exc:
        _CF_LOAD_ERROR = f"cannot load CoreFoundation: {exc}"
        raise RuntimeError(_CF_LOAD_ERROR) from exc
    cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
    cf.CFStringCreateWithCString.restype = ctypes.c_void_p
    cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
    cf.CFStringGetCString.restype = ctypes.c_bool
    cf.CFRelease.argtypes = [ctypes.c_void_p]
    cf.CFRelease.restype = None
    cf.CFRetain.argtypes = [ctypes.c_void_p]
    cf.CFRetain.restype = ctypes.c_void_p
    cf.CFGetTypeID.argtypes = [ctypes.c_void_p]
    cf.CFGetTypeID.restype = ctypes.c_ulong
    cf.CFStringGetTypeID.argtypes = []
    cf.CFStringGetTypeID.restype = ctypes.c_ulong
    cf.CFNumberGetTypeID.argtypes = []
    cf.CFNumberGetTypeID.restype = ctypes.c_ulong
    cf.CFBooleanGetTypeID.argtypes = []
    cf.CFBooleanGetTypeID.restype = ctypes.c_ulong
    cf.CFBooleanGetValue.argtypes = [ctypes.c_void_p]
    cf.CFBooleanGetValue.restype = ctypes.c_bool
    cf.CFNumberGetValue.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
    cf.CFNumberGetValue.restype = ctypes.c_bool
    cf.CFArrayGetCount.argtypes = [ctypes.c_void_p]
    cf.CFArrayGetCount.restype = ctypes.c_long
    cf.CFArrayGetValueAtIndex.argtypes = [ctypes.c_void_p, ctypes.c_long]
    cf.CFArrayGetValueAtIndex.restype = ctypes.c_void_p
    cf.CFDictionaryGetValueIfPresent.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
    ]
    cf.CFDictionaryGetValueIfPresent.restype = ctypes.c_bool
    _CF = cf
    return cf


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
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_int32, ctypes.c_int32,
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
    cg.CGEventCreate.argtypes = [ctypes.c_void_p]
    cg.CGEventCreate.restype = ctypes.c_void_p
    cg.CGEventGetLocation.argtypes = [ctypes.c_void_p]
    cg.CGEventGetLocation.restype = _CGPoint
    cg.CGMainDisplayID.restype = ctypes.c_uint32
    cg.CGDisplayBounds.argtypes = [ctypes.c_uint32]
    cg.CGDisplayBounds.restype = _CGRect
    cg.CGGetActiveDisplayList.argtypes = [
        ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_uint32),
    ]
    cg.CGGetActiveDisplayList.restype = ctypes.c_int32
    cg.CGDisplayCopyDisplayMode.argtypes = [ctypes.c_uint32]
    cg.CGDisplayCopyDisplayMode.restype = ctypes.c_void_p
    cg.CGDisplayModeGetPixelWidth.argtypes = [ctypes.c_void_p]
    cg.CGDisplayModeGetPixelWidth.restype = ctypes.c_size_t
    cg.CGDisplayModeGetPixelHeight.argtypes = [ctypes.c_void_p]
    cg.CGDisplayModeGetPixelHeight.restype = ctypes.c_size_t
    cg.CGDisplayModeRelease.argtypes = [ctypes.c_void_p]
    cg.CGDisplayModeRelease.restype = None
    cg.CGWindowListCopyWindowInfo.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
    cg.CGWindowListCopyWindowInfo.restype = ctypes.c_void_p
    cg.CGRectMakeWithDictionaryRepresentation.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(_CGRect),
    ]
    cg.CGRectMakeWithDictionaryRepresentation.restype = ctypes.c_bool

    try:
        _load_cf()
    except RuntimeError:
        pass
    _KCG = cg
    return cg


def _cfstr(cf, text: str):
    return cf.CFStringCreateWithCString(None, text.encode("utf-8"), _CF_UTF8)


def _py_from_cf(cf, ref: Any) -> Any:
    """Convert a borrowed CF string / number / boolean to a Python value."""
    if not ref:
        return None
    tid = cf.CFGetTypeID(ref)
    if tid == cf.CFStringGetTypeID():
        buf = ctypes.create_string_buffer(4096)
        if cf.CFStringGetCString(ref, buf, 4096, _CF_UTF8):
            return buf.value.decode("utf-8", "replace")
        return ""
    if tid == cf.CFBooleanGetTypeID():
        return bool(cf.CFBooleanGetValue(ref))
    if tid == cf.CFNumberGetTypeID():
        val = ctypes.c_double()
        if cf.CFNumberGetValue(ref, _CF_NUMBER_DOUBLE, ctypes.byref(val)):
            return val.value
        return None
    return None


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
    """Type text via CGEventKeyboardSetUnicodeString (UTF-16 code units)."""
    cg = _load_cg()
    for ch in text:
        units = [int.from_bytes(ch.encode("utf-16-le")[i:i + 2], "little")
                 for i in range(0, len(ch.encode("utf-16-le")), 2)]
        if not units:
            continue
        buf = (ctypes.c_uint16 * len(units))(*units)
        for down in (True, False):
            ev = cg.CGEventCreateKeyboardEvent(None, 0, down)
            cg.CGEventKeyboardSetUnicodeString(ev, len(units), buf)
            cg.CGEventPost(_KCG_HID_EVENT_TAP, ev)
            if _CF is not None:
                _CF.CFRelease(ev)


# 常见键 → 虚拟键码（kVK_*，Apple Keyboard keycodes）
_KEYCODES = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7,
    "c": 8, "v": 9, "b": 11, "q": 12, "w": 13, "e": 14, "r": 15,
    "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22,
    "5": 23, "9": 25, "7": 26, "8": 28, "0": 29, "o": 31, "u": 32,
    "i": 34, "p": 35, "l": 37, "j": 38, "k": 40, "n": 45, "m": 46,
    "return": 36, "enter": 36, "tab": 48, "space": 49, "delete": 51,
    "backspace": 51, "escape": 53, "esc": 53, "capslock": 57, "clear": 71,
    "help": 114, "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
    "forwarddelete": 117, "up": 126, "down": 125, "left": 123, "right": 124,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97,
    "f7": 98, "f8": 100, "f9": 101, "f10": 109, "f11": 103, "f12": 111,
    "f13": 105, "f14": 107, "f15": 113, "f16": 106, "f17": 64, "f18": 79,
    "f19": 80, "f20": 90,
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


def _post_hotkey(spec: str) -> None:
    key, flags = _parse_hotkey(spec)
    if key is None:
        raise ValueError(f"hotkey 缺少按键: {spec!r}（如 cmd+c）")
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


def ax_trusted() -> bool:
    """True if the process may use the Accessibility (AXUIElement) API."""
    if platform.system() != "Darwin":
        return False
    try:
        ax = _load_ax()
        return bool(ax["lib"].AXIsProcessTrusted())
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Displays / cursor / frontmost app helpers
# ---------------------------------------------------------------------------

def _displays() -> list[dict]:
    """Active displays with logical point bounds + backing pixel size."""
    cg = _load_cg()
    main = int(cg.CGMainDisplayID())
    ids = (ctypes.c_uint32 * 8)()
    count = ctypes.c_uint32(0)
    cg.CGGetActiveDisplayList(8, ids, ctypes.byref(count))
    display_ids = [int(ids[i]) for i in range(int(count.value))]
    if not display_ids:
        # 锁屏 / 后台进程时 CGGetActiveDisplayList 可能返回空列表：至少回退到主显示器。
        display_ids = [main]
    out: list[dict] = []
    for did in display_ids:
        rect = cg.CGDisplayBounds(did)
        width = int(round(rect.size.w))
        height = int(round(rect.size.h))
        pw, ph = width, height
        try:
            mode = cg.CGDisplayCopyDisplayMode(did)
            if mode:
                pw = int(cg.CGDisplayModeGetPixelWidth(mode)) or width
                ph = int(cg.CGDisplayModeGetPixelHeight(mode)) or height
                cg.CGDisplayModeRelease(mode)
        except Exception:
            pass
        out.append({
            "id": did,
            "main": did == main,
            "x": int(round(rect.origin.x)),
            "y": int(round(rect.origin.y)),
            "width": width,
            "height": height,
            "pixel_width": pw,
            "pixel_height": ph,
            "scale": round(pw / width, 2) if width else 1.0,
        })
    return out


def _cursor_position() -> dict | None:
    try:
        cg = _load_cg()
        ev = cg.CGEventCreate(None)
        if not ev:
            return None
        try:
            pt = cg.CGEventGetLocation(ev)
        finally:
            if _CF is not None:
                _CF.CFRelease(ev)
        return {"x": round(pt.x, 1), "y": round(pt.y, 1)}
    except Exception:
        return None


def _frontmost_app() -> dict:
    """Return {name, pid} of the frontmost application (via lsappinfo, no AX needed)."""
    try:
        front = _run(["lsappinfo", "front"], timeout=4)
        asn = (front.stdout or "").strip()
        if not asn:
            return {}
        info = _run(["lsappinfo", "info", "-only", "name,pid", asn], timeout=4)
        text = info.stdout or ""
        m_name = re.search(r'^"([^"]*)"', text, re.M)
        m_pid = re.search(r"pid\s*=\s*(\d+)", text)
        return {
            "name": m_name.group(1) if m_name else "",
            "pid": int(m_pid.group(1)) if m_pid else None,
        }
    except Exception:
        return {}


PRIVACY_PANES = {
    "screen_recording": "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
    "accessibility": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
}


def request_screen_recording_permission() -> dict:
    """触发系统「屏幕录制」授权提示，把当前进程加入 系统设置 → 屏幕录制 列表。"""
    if platform.system() != "Darwin":
        return {"granted": False, "prompted": False, "error": "computer use 目前仅支持 macOS"}
    try:
        cg = _load_cg()
        if hasattr(cg, "CGRequestScreenCaptureAccess"):
            cg.CGRequestScreenCaptureAccess.argtypes = []
            cg.CGRequestScreenCaptureAccess.restype = ctypes.c_bool
            granted = bool(cg.CGRequestScreenCaptureAccess())
            return {"granted": granted, "prompted": not granted}
        return {"granted": screen_recording_allowed(), "prompted": False}
    except Exception as exc:
        return {"granted": False, "prompted": False, "error": str(exc)}


def _ax_probe_registration(ax: dict) -> None:
    """真实发起一次 AX 请求，让 macOS 把当前进程（entelechy-backend）登记进
    「辅助功能」授权列表并触发系统提示（仅查询 AXIsProcessTrusted 不登记）。"""
    lib = ax["lib"]
    cf = ax["cf"]
    try:
        sw = lib.AXUIElementCreateSystemWide()
        if not sw:
            return
        try:
            out = ctypes.c_void_p()
            lib.AXUIElementCopyAttributeValue(
                sw, ax["attrs"]["AXFocusedApplication"], ctypes.byref(out),
            )
            if out.value:
                cf.CFRelease(out.value)
        finally:
            cf.CFRelease(sw)
    except Exception:
        pass


def request_accessibility_permission() -> dict:
    """触发系统「辅助功能」授权提示，把当前进程加入 系统设置 → 辅助功能 列表。"""
    if platform.system() != "Darwin":
        return {"granted": False, "prompted": False, "error": "computer use 目前仅支持 macOS"}
    try:
        ax = _load_ax()
        lib = ax["lib"]
        cf = ax["cf"]
        # 先真实调用一次 AX API，把当前进程登记进系统设置列表。
        _ax_probe_registration(ax)
        if not hasattr(lib, "AXIsProcessTrustedWithOptions") or not hasattr(cf, "CFDictionaryCreate"):
            return {"granted": accessibility_allowed(), "prompted": False}
        cf.CFDictionaryCreate.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
            ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p,
        ]
        cf.CFDictionaryCreate.restype = ctypes.c_void_p
        lib.AXIsProcessTrustedWithOptions.argtypes = [ctypes.c_void_p]
        lib.AXIsProcessTrustedWithOptions.restype = ctypes.c_bool
        key_ref = ctypes.c_void_p.in_dll(lib, "kAXTrustedCheckOptionPrompt").value
        bool_true = ax.get("kCFBooleanTrue")
        if not key_ref or not bool_true:
            return {"granted": accessibility_allowed(), "prompted": False}
        keys = (ctypes.c_void_p * 1)(key_ref)
        values = (ctypes.c_void_p * 1)(bool_true)
        options = cf.CFDictionaryCreate(None, keys, values, 1, None, None)
        if not options:
            return {"granted": accessibility_allowed(), "prompted": False}
        try:
            granted = bool(lib.AXIsProcessTrustedWithOptions(options))
        finally:
            cf.CFRelease(options)
        return {"granted": granted, "prompted": not granted}
    except Exception as exc:
        return {"granted": False, "prompted": False, "error": str(exc)}


def open_privacy_settings(which: str = "both") -> dict:
    """打开 macOS 系统设置的隐私授权面板（screen_recording / accessibility / both）。"""
    if platform.system() != "Darwin":
        return {"opened": False, "error": "仅支持 macOS"}
    if which == "both":
        urls = list(PRIVACY_PANES.values())
    else:
        target = PRIVACY_PANES.get(which)
        if not target:
            return {"opened": False, "error": f"unknown pane: {which}"}
        urls = [target]
    opened: list[str] = []
    for url in urls:
        try:
            proc = _run(["open", url], timeout=8)
            if proc.returncode == 0:
                opened.append(url)
        except Exception:
            pass
    return {"opened": bool(opened), "urls": opened}


def request_permissions(open_settings: bool = False) -> dict:
    """触发屏幕录制 + 辅助功能系统授权提示；可选同时打开系统设置对应面板。"""
    screen = request_screen_recording_permission()
    access = request_accessibility_permission()
    result: dict[str, Any] = {
        "screen_recording": bool(screen.get("granted")) or screen_recording_allowed(),
        "accessibility": bool(access.get("granted")) or accessibility_allowed(),
        "prompted": {
            "screen_recording": bool(screen.get("prompted")),
            "accessibility": bool(access.get("prompted")),
        },
        "errors": [e for e in (screen.get("error"), access.get("error")) if e],
        "hint": "在系统弹窗或 系统设置 → 隐私与安全性 → 屏幕录制 / 辅助功能 中"
                "打开对应开关（macOS 需用户本人确认，无法由程序代勾）；授权后重启后端/应用生效",
        "settings_urls": dict(PRIVACY_PANES),
    }
    if open_settings:
        result["opened"] = open_privacy_settings("both")
    return result


def computer_use_status(prompt: bool = False) -> dict:
    """Report platform + permissions + screen/frontmost info (never raises).

    prompt=True 时先触发 macOS 系统授权弹窗，把当前进程加入屏幕录制/辅助功能列表。
    """
    if platform.system() != "Darwin":
        return {"platform": platform.system(), "supported": False,
                "screen_recording": False, "accessibility": False,
                "note": "computer use 目前仅支持 macOS"}
    permission_prompt = request_permissions() if prompt else None
    displays: list[dict] = []
    main = None
    try:
        displays = _displays()
        main = next((d for d in displays if d.get("main")), displays[0] if displays else None)
    except Exception:
        pass
    result = {
        "platform": "macOS",
        "supported": True,
        "screen_recording": screen_recording_allowed(),
        "accessibility": accessibility_allowed(),
        "ax_trusted": ax_trusted(),
        "screen": (
            {"width": main["width"], "height": main["height"], "scale": main["scale"]}
            if main else None
        ),
        "displays": displays,
        "frontmost_app": _frontmost_app(),
        "cursor": _cursor_position(),
        "hint": "权限不足时请在 系统设置 → 隐私与安全性 中为宿主应用/终端授予 "
                "「屏幕录制」与「辅助功能」权限（输入注入与界面元素树都需要辅助功能）",
    }
    if permission_prompt is not None:
        result["permission_prompt"] = permission_prompt
    return result


# ---------------------------------------------------------------------------
# Screen capture
# ---------------------------------------------------------------------------

def _parse_region(region: str) -> dict | None:
    m = re.match(r"^\s*(\d+)\s*[xX]\s*(\d+)\s*\+\s*(-?\d+)\s*\+\s*(-?\d+)\s*$", region or "")
    if not m:
        return None
    width, height, x, y = (int(g) for g in m.groups())
    if width <= 0 or height <= 0 or width > 20000 or height > 20000:
        return None
    return {"width": width, "height": height, "x": x, "y": y}


def _image_size(path: str | Path) -> tuple[int | None, int | None]:
    try:
        info = _run(["sips", "-g", "pixelWidth", "-g", "pixelHeight", str(path)], timeout=10)
        width = height = None
        for line in (info.stdout or "").splitlines():
            line = line.strip()
            if "pixelWidth:" in line:
                width = int(line.split(":")[1].strip())
            elif "pixelHeight:" in line:
                height = int(line.split(":")[1].strip())
        return width, height
    except Exception:
        return None, None


async def screen_capture(path: str | None = None, region: str | None = None, context: dict | None = None) -> dict:
    """Capture the main screen (or a region) to a PNG in logical-point coordinates.

    Retina 屏幕的 screencapture 会输出 2x 物理像素，而鼠标事件坐标是逻辑点；
    这里统一把图片缩放到逻辑点尺寸（width/height），保证截图坐标与
    mouse_click / mouse_drag 坐标 1:1 对应，同时保留 pixel_width/pixel_height/scale。

    Args:
        path: 保存路径；默认写入 generated 目录并返回 screenshot_url（/generated/...）。
        region: 可选，格式 "WxH+X+Y"（逻辑点，如 800x600+100+100），截取屏幕局部。
    Returns:
        {success, path, width, height, pixel_width, pixel_height, scale, region,
         displays, frontmost_app, cursor, screenshot_url?, permission_ok, error?}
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

    displays: list[dict] = []
    try:
        displays = _displays()
    except Exception:
        displays = []
    main = next((d for d in displays if d.get("main")), displays[0] if displays else None)

    if region:
        parsed = _parse_region(region)
        if not parsed:
            return {"success": False, "error": "region 格式应为 WxH+X+Y（如 800x600+100+100）"}
        x, y, width, height = parsed["x"], parsed["y"], parsed["width"], parsed["height"]
    else:
        if not main:
            return {"success": False, "error": "无法获取显示器信息"}
        x, y, width, height = main["x"], main["y"], main["width"], main["height"]

    screenshot_url = None
    if path is None:
        from entelechy.generated import get_generated_dir

        ts = time.strftime("%Y%m%d-%H%M%S")
        target = get_generated_dir() / f"screen_{ts}.png"
        screenshot_url = f"/generated/{target.name}"
    else:
        from entelechy.core.path_guard import check_path

        workspace = (context or {}).get("workspace")
        decision = check_path(path, workspace=workspace, write=True)
        if not decision.allowed:
            return {"success": False, "error": decision.reason}
        target = Path(decision.resolved)
        target.parent.mkdir(parents=True, exist_ok=True)

    cmd = ["screencapture", "-x", "-R", f"{x},{y},{width},{height}", str(target)]
    try:
        proc = _run(cmd, timeout=25)
    except Exception as exc:
        return {"success": False, "permission_ok": True, "error": f"screencapture 执行失败: {exc}"}
    if proc.returncode != 0:
        return {"success": False, "permission_ok": True,
                "error": f"screencapture 失败: {proc.stderr.strip() or proc.stdout.strip()}"}
    if not target.exists():
        return {"success": False, "permission_ok": True, "error": "截图未生成"}

    px_w, px_h = _image_size(target)
    scale = round(px_w / width, 2) if (px_w and width) else 1.0
    if px_w and px_h and (px_w, px_h) != (width, height):
        try:
            _run(["sips", "-z", str(height), str(width), str(target)], timeout=20)
        except Exception:
            pass

    result: dict[str, Any] = {
        "success": True,
        "path": str(target),
        "width": width,
        "height": height,
        "pixel_width": px_w or width,
        "pixel_height": px_h or height,
        "scale": scale,
        "region": {"x": x, "y": y, "width": width, "height": height},
        "coordinate_space": "logical points（截图像素与鼠标坐标 1:1）",
        "displays": displays,
        "frontmost_app": _frontmost_app(),
        "cursor": _cursor_position(),
        "permission_ok": True,
    }
    if screenshot_url:
        result["screenshot_url"] = screenshot_url
    return result


# ---------------------------------------------------------------------------
# Mouse
# ---------------------------------------------------------------------------

_ACCESS_DENIED = (
    "缺少辅助功能权限：请在 系统设置 → 隐私与安全性 → 辅助功能 "
    "中为宿主应用开启权限后重试"
)


async def mouse_move(x: float, y: float) -> dict:
    """Move the mouse pointer to screen coordinates (x, y) in logical points."""
    try:
        _require_macos()
        if not accessibility_allowed():
            return {"success": False, "error": _ACCESS_DENIED}
        _post_mouse(_CG_MOUSE_MOVED, x, y)
        return {"success": True, "x": x, "y": y}
    except RuntimeError as exc:
        return {"success": False, "error": str(exc)}


async def mouse_click(x: float, y: float, clicks: int = 1, button: str = "left") -> dict:
    """Click at screen coordinates (logical points). button: left | right. clicks: 1/2/3."""
    try:
        _require_macos()
        if not accessibility_allowed():
            return {"success": False, "error": _ACCESS_DENIED}
        if button not in ("left", "right"):
            return {"success": False, "error": f"button 仅支持 left / right，收到 {button!r}"}
        down = _CG_LEFT_DOWN if button == "left" else _CG_RIGHT_DOWN
        up = _CG_LEFT_UP if button == "left" else _CG_RIGHT_UP
        btn = 0 if button == "left" else 1
        count = max(1, min(int(clicks or 1), 3))
        for _ in range(count):
            _post_mouse(down, x, y, btn)
            _post_mouse(up, x, y, btn)
            time.sleep(0.05)
        return {"success": True, "x": x, "y": y, "button": button, "clicks": count}
    except RuntimeError as exc:
        return {"success": False, "error": str(exc)}


async def mouse_drag(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    duration: float = 0.3,
    button: str = "left",
) -> dict:
    """Press at (x1, y1), drag smoothly to (x2, y2), then release (logical points)."""
    try:
        _require_macos()
        if not accessibility_allowed():
            return {"success": False, "error": _ACCESS_DENIED}
        if button not in ("left", "right"):
            return {"success": False, "error": f"button 仅支持 left / right，收到 {button!r}"}
        duration = max(0.05, min(float(duration or 0.3), 5.0))
        steps = max(2, min(60, int(duration / 0.02)))
        down_t = _CG_LEFT_DOWN if button == "left" else _CG_RIGHT_DOWN
        drag_t = _CG_LEFT_DRAGGED if button == "left" else _CG_RIGHT_DRAGGED
        up_t = _CG_LEFT_UP if button == "left" else _CG_RIGHT_UP
        btn = 0 if button == "left" else 1
        _post_mouse(down_t, x1, y1, btn)
        for i in range(1, steps + 1):
            t = i / steps
            _post_mouse(drag_t, x1 + (x2 - x1) * t, y1 + (y2 - y1) * t, btn)
            time.sleep(duration / steps)
        _post_mouse(up_t, x2, y2, btn)
        return {
            "success": True,
            "from": [x1, y1],
            "to": [x2, y2],
            "duration": duration,
            "button": button,
        }
    except RuntimeError as exc:
        return {"success": False, "error": str(exc)}


async def mouse_scroll(
    delta_y: int,
    x: float | None = None,
    y: float | None = None,
    delta_x: int = 0,
) -> dict:
    """Scroll at the current (or given) position. delta_y > 0 向上 / < 0 向下；delta_x 横向滚动。"""
    try:
        _require_macos()
        if not accessibility_allowed():
            return {"success": False, "error": "缺少辅助功能权限"}
        cg = _load_cg()
        point = _CGPoint(float(x or 0), float(y or 0))
        ev = cg.CGEventCreateScrollWheelEvent(
            None, 0, 2 if delta_x else 1, int(delta_y), int(delta_x or 0),
        )
        if not ev:
            raise RuntimeError("CGEventCreateScrollWheelEvent failed")
        if x is not None and y is not None:
            cg.CGEventSetLocation(ev, point)
        cg.CGEventPost(_KCG_HID_EVENT_TAP, ev)
        if _CF is not None:
            _CF.CFRelease(ev)
        return {"success": True, "delta_y": delta_y, "delta_x": delta_x}
    except RuntimeError as exc:
        return {"success": False, "error": str(exc)}


# ---------------------------------------------------------------------------
# Keyboard
# ---------------------------------------------------------------------------

def _clipboard_get() -> bytes:
    try:
        proc = subprocess.run(["pbpaste"], capture_output=True, timeout=5)
        return proc.stdout or b""
    except Exception:
        return b""


def _clipboard_set(data: bytes) -> bool:
    try:
        proc = subprocess.run(["pbcopy"], input=data, capture_output=True, timeout=5)
        return proc.returncode == 0
    except Exception:
        return False


async def keyboard_type(text: str, method: str = "auto") -> dict:
    """Type a Unicode string into the focused field.

    method: auto（默认：长文本/非 ASCII 自动走剪贴板粘贴，其余逐字符输入）|
    type（逐字符 CGEvent Unicode）| paste（剪贴板 + cmd+v，并恢复原剪贴板）。
    """
    try:
        _require_macos()
        if not accessibility_allowed():
            return {"success": False, "error": "缺少辅助功能权限"}
        if not text:
            return {"success": True, "chars": 0, "method": "type"}
        method = (method or "auto").lower()
        if method not in ("auto", "type", "paste"):
            return {"success": False, "error": f"unsupported method: {method}（支持 auto / type / paste）"}
        use_paste = method == "paste" or (
            method == "auto" and (len(text) > 24 or any(ord(c) > 126 for c in text))
        )
        if use_paste:
            previous = _clipboard_get()
            if _clipboard_set(text.encode("utf-8")):
                time.sleep(0.05)
                _post_hotkey("cmd+v")
                time.sleep(0.15)
                _clipboard_set(previous)
                return {"success": True, "chars": len(text), "method": "paste"}
            if method == "paste":
                return {"success": False, "error": "剪贴板写入失败，无法粘贴文本"}
        _post_keyboard_unicode(text)
        return {"success": True, "chars": len(text), "method": "type"}
    except (RuntimeError, ValueError) as exc:
        return {"success": False, "error": str(exc)}


async def keyboard_hotkey(spec: str) -> dict:
    """Send a hotkey, e.g. 'cmd+c', 'cmd+shift+p', 'ctrl+up'.

    Special keys: return/enter/tab/space/delete/escape/up/down/left/right/f1-f20.
    """
    try:
        _require_macos()
        if not accessibility_allowed():
            return {"success": False, "error": "缺少辅助功能权限"}
        key, _flags = _parse_hotkey(spec)
        if key is None:
            return {"success": False, "error": f"hotkey 缺少按键: {spec!r}（如 cmd+c）"}
        _post_hotkey(spec)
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
    return {"success": True, "app": app_name, "frontmost": _frontmost_app()}


# ---------------------------------------------------------------------------
# Window list (CGWindowListCopyWindowInfo)
# ---------------------------------------------------------------------------

_WINDOW_KEYS = (
    "kCGWindowOwnerName",
    "kCGWindowName",
    "kCGWindowBounds",
    "kCGWindowLayer",
    "kCGWindowNumber",
    "kCGWindowOwnerPID",
)


def _cg_windows() -> list[dict]:
    """Raw on-screen windows (front-to-back) parsed from CGWindowListCopyWindowInfo."""
    cg = _load_cg()
    cf = _load_cf()
    arr = cg.CGWindowListCopyWindowInfo(1, 0)  # kCGWindowListOptionOnScreenOnly
    if not arr:
        return []
    keys = {name: _cfstr(cf, name) for name in _WINDOW_KEYS}
    out: list[dict] = []
    try:
        count = int(cf.CFArrayGetCount(arr))
        for i in range(count):
            entry = cf.CFArrayGetValueAtIndex(arr, i)
            if not entry:
                continue

            def read_py(key_name: str):
                ptr = ctypes.c_void_p()
                if cf.CFDictionaryGetValueIfPresent(entry, keys[key_name], ctypes.byref(ptr)):
                    return _py_from_cf(cf, ptr.value)
                return None

            bounds_ref = ctypes.c_void_p()
            rect = _CGRect()
            ok_bounds = bool(
                cf.CFDictionaryGetValueIfPresent(
                    entry, keys["kCGWindowBounds"], ctypes.byref(bounds_ref),
                )
                and cg.CGRectMakeWithDictionaryRepresentation(bounds_ref.value, ctypes.byref(rect))
            )
            layer = read_py("kCGWindowLayer")
            pid = read_py("kCGWindowOwnerPID")
            number = read_py("kCGWindowNumber")
            out.append({
                "app": str(read_py("kCGWindowOwnerName") or ""),
                "title": str(read_py("kCGWindowName") or ""),
                "layer": int(layer) if isinstance(layer, (int, float)) else 0,
                "pid": int(pid) if isinstance(pid, (int, float)) else None,
                "window_number": int(number) if isinstance(number, (int, float)) else None,
                "bounds": (
                    {
                        "x": round(rect.origin.x, 1),
                        "y": round(rect.origin.y, 1),
                        "width": round(rect.size.w, 1),
                        "height": round(rect.size.h, 1),
                    }
                    if ok_bounds else None
                ),
            })
    finally:
        for ptr in keys.values():
            if ptr:
                cf.CFRelease(ptr)
        cf.CFRelease(arr)
    return out


async def window_list(
    app: str | None = None,
    limit: int = 20,
    include_all: bool = False,
) -> dict:
    """List on-screen windows (front-to-back) with app name, title and logical bounds.

    Args:
        app: 可选，按应用名子串过滤（大小写不敏感，如 "Finder"）。
        limit: 最多返回条数（默认 20，最大 100）。
        include_all: 默认只返回普通窗口（layer 0）；True 时包含面板/菜单栏等所有层。
    """
    try:
        _require_macos()
        raw = _cg_windows()
    except RuntimeError as exc:
        return {"success": False, "error": str(exc)}
    needle = (app or "").strip().lower()
    items: list[dict] = []
    for win in raw:
        if not include_all and (win.get("layer") or 0) != 0:
            continue
        bounds = win.get("bounds") or {}
        if (bounds.get("width") or 0) < 20 or (bounds.get("height") or 0) < 20:
            continue
        if needle and needle not in (win.get("app") or "").lower():
            continue
        items.append(win)
    cap = max(1, min(int(limit or 20), 100))
    return {
        "success": True,
        "count": len(items[:cap]),
        "total": len(items),
        "windows": items[:cap],
        "frontmost_app": _frontmost_app(),
    }


# ---------------------------------------------------------------------------
# Accessibility tree (AXUIElement)
# ---------------------------------------------------------------------------

_AX: dict | None = None
_AX_ERROR: str | None = None
_AX_CACHE: list[Any] = []  # retained AXUIElement refs from the latest ui_inspect
_AX_ATTR_NAMES = (
    "AXRole", "AXSubrole", "AXTitle", "AXDescription", "AXValue",
    "AXEnabled", "AXFocused", "AXPosition", "AXSize", "AXChildren", "AXPress",
    "AXFocusedApplication",
)


def _load_ax() -> dict:
    """Load ApplicationServices accessibility bindings once."""
    global _AX, _AX_ERROR
    if _AX is not None:
        return _AX
    if _AX_ERROR is not None:
        raise RuntimeError(_AX_ERROR)
    lib_path = ctypes.util.find_library("ApplicationServices")
    if not lib_path:
        _AX_ERROR = "ApplicationServices framework not found (macOS required)"
        raise RuntimeError(_AX_ERROR)
    try:
        cf = _load_cf()
        lib = ctypes.CDLL(lib_path)
    except Exception as exc:
        _AX_ERROR = f"cannot load Accessibility API: {exc}"
        raise RuntimeError(_AX_ERROR) from exc
    lib.AXUIElementCreateApplication.argtypes = [ctypes.c_int32]
    lib.AXUIElementCreateApplication.restype = ctypes.c_void_p
    lib.AXUIElementCreateSystemWide.argtypes = []
    lib.AXUIElementCreateSystemWide.restype = ctypes.c_void_p
    lib.AXUIElementCopyAttributeValue.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
    ]
    lib.AXUIElementCopyAttributeValue.restype = ctypes.c_int32
    lib.AXUIElementPerformAction.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    lib.AXUIElementPerformAction.restype = ctypes.c_int32
    lib.AXUIElementSetAttributeValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    lib.AXUIElementSetAttributeValue.restype = ctypes.c_int32
    lib.AXUIElementGetPid.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int32)]
    lib.AXUIElementGetPid.restype = ctypes.c_int32
    lib.AXValueGetValue.argtypes = [ctypes.c_void_p, ctypes.c_int32, ctypes.c_void_p]
    lib.AXValueGetValue.restype = ctypes.c_bool
    lib.AXIsProcessTrusted.argtypes = []
    lib.AXIsProcessTrusted.restype = ctypes.c_bool

    attrs = {name: _cfstr(cf, name) for name in _AX_ATTR_NAMES}
    try:
        bool_true = ctypes.c_void_p.in_dll(cf, "kCFBooleanTrue").value
    except Exception:
        bool_true = None
    _AX = {"lib": lib, "cf": cf, "attrs": attrs, "kCFBooleanTrue": bool_true}
    return _AX


def _ax_clear_cache() -> None:
    global _AX_CACHE
    if not _AX_CACHE:
        return
    try:
        ax = _load_ax()
        cf = ax["cf"]
        for ref in _AX_CACHE:
            if ref:
                cf.CFRelease(ref)
    except Exception:
        pass
    _AX_CACHE = []


atexit.register(_ax_clear_cache)


def _ax_attr_copy(ax: dict, el: Any, name: str) -> Any:
    out = ctypes.c_void_p()
    err = ax["lib"].AXUIElementCopyAttributeValue(el, ax["attrs"][name], ctypes.byref(out))
    if err != 0 or not out.value:
        return None
    return out.value


def _ax_read_element(ax: dict, el: Any) -> dict:
    cf = ax["cf"]

    def attr_py(name: str):
        ref = _ax_attr_copy(ax, el, name)
        if not ref:
            return None
        try:
            return _py_from_cf(cf, ref)
        finally:
            cf.CFRelease(ref)

    def geom(name: str, kind: str):
        ref = _ax_attr_copy(ax, el, name)
        if not ref:
            return None
        try:
            if kind == "point":
                pt = _CGPoint()
                return (pt.x, pt.y) if ax["lib"].AXValueGetValue(ref, 1, ctypes.byref(pt)) else None
            sz = _CGSize()
            return (sz.w, sz.h) if ax["lib"].AXValueGetValue(ref, 2, ctypes.byref(sz)) else None
        finally:
            cf.CFRelease(ref)

    role = attr_py("AXRole") or ""
    subrole = attr_py("AXSubrole") or ""
    title = attr_py("AXTitle") or ""
    description = attr_py("AXDescription") or ""
    value = attr_py("AXValue")
    enabled = attr_py("AXEnabled")
    focused = attr_py("AXFocused")
    pos = geom("AXPosition", "point")
    size = geom("AXSize", "size")
    bounds = None
    if pos and size:
        bounds = {
            "x": round(pos[0], 1),
            "y": round(pos[1], 1),
            "width": round(size[0], 1),
            "height": round(size[1], 1),
        }
    if isinstance(value, str) and len(value) > 200:
        value = value[:200] + "…"
    if isinstance(value, float) and value == int(value):
        value = int(value)
    return {
        "role": str(role),
        "subrole": str(subrole),
        "title": str(title),
        "value": value,
        "description": str(description),
        "bounds": bounds,
        "enabled": bool(enabled) if enabled is not None else None,
        "focused": bool(focused) if focused is not None else None,
    }


def _ax_children(ax: dict, el: Any) -> list[Any]:
    """Return retained child AXUIElement refs (caller owns each ref)."""
    cf = ax["cf"]
    ref = _ax_attr_copy(ax, el, "AXChildren")
    if not ref:
        return []
    out: list[Any] = []
    try:
        count = int(cf.CFArrayGetCount(ref))
        for i in range(min(count, 80)):
            child = cf.CFArrayGetValueAtIndex(ref, i)
            if child:
                cf.CFRetain(child)
                out.append(child)
    finally:
        cf.CFRelease(ref)
    return out


def _ax_collect_tree(pid: int, max_elements: int = 80, max_depth: int = 8) -> dict:
    """Traverse the accessibility tree of `pid`; returns elements with retained refs."""
    ax = _load_ax()
    cf = ax["cf"]
    app_el = ax["lib"].AXUIElementCreateApplication(int(pid))
    if not app_el:
        raise RuntimeError("AXUIElementCreateApplication failed")
    app_name = ""
    ref = _ax_attr_copy(ax, app_el, "AXTitle")
    if ref:
        try:
            val = _py_from_cf(cf, ref)
            if isinstance(val, str):
                app_name = val
        finally:
            cf.CFRelease(ref)

    elements: list[dict] = []
    truncated = False
    queue: list[tuple[Any, int]] = [(app_el, 0)]
    while queue:
        el, depth = queue.pop(0)
        if len(elements) >= max_elements:
            truncated = True
            cf.CFRelease(el)
            for rest, _d in queue:
                cf.CFRelease(rest)
            queue = []
            break
        try:
            info = _ax_read_element(ax, el)
        except Exception:
            info = {
                "role": "", "subrole": "", "title": "", "value": None, "description": "",
                "bounds": None, "enabled": None, "focused": None,
            }
        children = _ax_children(ax, el) if depth < max_depth else []
        cf.CFRetain(el)
        info["_ref"] = el
        elements.append(info)
        for child in children:
            queue.append((child, depth + 1))
        cf.CFRelease(el)
    if queue:
        truncated = True
        for rest, _d in queue:
            cf.CFRelease(rest)
    return {"app_name": app_name, "elements": elements, "truncated": truncated}


async def ui_inspect(
    pid: int | None = None,
    max_elements: int = 80,
    max_depth: int = 8,
    query: str | None = None,
) -> dict:
    """Read the accessibility tree of the frontmost app (or `pid`).

    返回每个界面元素的 role / title / value / description / bounds（逻辑点）/
    enabled / focused，按 BFS 顺序编号（index）。后续可用 ui_action(index, ...)
    直接 press / focus / set_value，或把 bounds 中心点交给 mouse_click。
    """
    try:
        _require_macos()
    except RuntimeError as exc:
        return {"success": False, "error": str(exc)}
    if not accessibility_allowed():
        return {
            "success": False,
            "permission_ok": False,
            "error": "缺少辅助功能权限：请在 系统设置 → 隐私与安全性 → 辅助功能 "
                     "中为宿主应用（终端 / Entelechy.app）开启权限后重试",
        }
    try:
        target_pid = int(pid) if pid else None
        front = {}
        if target_pid is None:
            front = _frontmost_app()
            target_pid = front.get("pid")
        if not target_pid:
            return {"success": False, "error": "无法确定目标应用：请先激活应用，或传入 window_list 返回的 pid"}
        limit = max(1, min(int(max_elements or 80), 300))
        depth = max(1, min(int(max_depth or 8), 12))
        _ax_clear_cache()
        tree = _ax_collect_tree(int(target_pid), limit, depth)
        elements = tree["elements"]
        _AX_CACHE.extend(e["_ref"] for e in elements)
        needle = (query or "").strip().lower()
        formatted: list[dict] = []
        for i, item in enumerate(elements):
            rec = {"index": i}
            rec.update({k: v for k, v in item.items() if k != "_ref"})
            if needle:
                hay = " ".join(str(rec.get(k) or "") for k in ("role", "title", "value", "description")).lower()
                if needle not in hay:
                    continue
            formatted.append(rec)
        return {
            "success": True,
            "app": {"pid": int(target_pid), "name": tree.get("app_name") or front.get("name") or ""},
            "element_count": len(formatted),
            "total_elements": len(elements),
            "truncated": bool(tree.get("truncated")),
            "elements": formatted,
        }
    except Exception as exc:
        _ax_clear_cache()
        return {"success": False, "error": f"读取界面元素失败：{exc}"}


async def ui_action(index: int, action: str = "press", value: str | None = None) -> dict:
    """Act on an element from the latest ui_inspect.

    action: press（AXPress）| focus（聚焦）| set_value（写入值，需要 value）。
    """
    try:
        _require_macos()
    except RuntimeError as exc:
        return {"success": False, "error": str(exc)}
    if not accessibility_allowed():
        return {"success": False, "error": _ACCESS_DENIED}
    if not _AX_CACHE:
        return {"success": False, "error": "尚未读取界面元素：请先调用 ui_inspect，再用返回的 index 操作"}
    try:
        idx = int(index)
    except (TypeError, ValueError):
        return {"success": False, "error": f"无效的 index: {index!r}"}
    if idx < 0 or idx >= len(_AX_CACHE):
        return {"success": False, "error": f"index 超出范围（当前共 {len(_AX_CACHE)} 个元素），请重新 ui_inspect"}
    act = (action or "press").strip().lower()
    try:
        ax = _load_ax()
        cf = ax["cf"]
        el = _AX_CACHE[idx]
        if act == "press":
            err = ax["lib"].AXUIElementPerformAction(el, ax["attrs"]["AXPress"])
        elif act == "focus":
            if ax.get("kCFBooleanTrue") is None:
                return {"success": False, "error": "无法获取 kCFBooleanTrue，focus 不可用"}
            err = ax["lib"].AXUIElementSetAttributeValue(
                el, ax["attrs"]["AXFocused"], ax["kCFBooleanTrue"],
            )
        elif act == "set_value":
            if value is None:
                return {"success": False, "error": "set_value 需要传入 value"}
            s = _cfstr(cf, str(value))
            try:
                err = ax["lib"].AXUIElementSetAttributeValue(el, ax["attrs"]["AXValue"], s)
            finally:
                cf.CFRelease(s)
        else:
            return {"success": False, "error": f"unsupported action: {action!r}（支持 press / focus / set_value）"}
    except Exception as exc:
        return {"success": False, "error": f"AX 操作失败：{exc}"}
    if err != 0:
        return {
            "success": False,
            "error": f"AX 操作失败（错误码 {err}）：元素可能不支持 {act} 或已变化，请重新 ui_inspect",
            "ax_error": int(err),
            "index": idx,
            "action": act,
        }
    return {"success": True, "index": idx, "action": act}
