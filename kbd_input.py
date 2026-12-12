#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Windows 键盘模拟：SendInput + 硬件扫描码（DirectInput / Raw Input 兼容）。

为什么不用 pyautogui / keyboard 库：
    pyautogui 在 Windows 上走 keybd_event，发的是「虚拟键码」，
    很多游戏（DirectInput、Raw Input 一类）根本不响应，按键像被吞掉。
    这里直接调 user32.SendInput，并带上 KEYEVENTF_SCANCODE 标志，
    发出去的是「硬件扫描码」，和真键盘在驱动层看到的内容一致。

零第三方依赖，只用标准库 ctypes。
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

if sys.platform != "win32":  # pragma: no cover
    raise SystemExit("本模块仅支持 Windows")

__all__ = [
    "BackendError", "SCAN_TABLE", "canonical", "is_valid", "describe",
    "Keyboard", "is_key_down", "cursor_pos", "at_top_left",
    "VK_F8", "VK_ESC",
]


class BackendError(RuntimeError):
    """发送按键失败。"""


# --------------------------------------------------------------------------- #
# Win32 结构体
# --------------------------------------------------------------------------- #
user32 = ctypes.WinDLL("user32", use_last_error=True)

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class MOUSEINPUT(ctypes.Structure):
    _fields_ = (
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    )


class KEYBDINPUT(ctypes.Structure):
    _fields_ = (
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    )


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = (
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    )


class _INPUT_UNION(ctypes.Union):
    _fields_ = (
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    )


class INPUT(ctypes.Structure):
    _fields_ = (
        ("type", wintypes.DWORD),
        ("union", _INPUT_UNION),
    )


class POINT(ctypes.Structure):
    _fields_ = (("x", wintypes.LONG), ("y", wintypes.LONG))


INPUT_KEYBOARD = 1
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008

user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.SendInput.restype = wintypes.UINT
user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetCursorPos.argtypes = (ctypes.POINTER(POINT),)
user32.GetCursorPos.restype = wintypes.BOOL

VK_F8 = 0x77
VK_ESC = 0x1B


# --------------------------------------------------------------------------- #
# 扫描码表（Set 1 扫描码，即真键盘发的那套）
# --------------------------------------------------------------------------- #
_KEY_ROWS: tuple[tuple[str, int, bool], ...] = (
    # ---- 主键区第一行 ----
    ("esc", 0x01, False),
    ("1", 0x02, False), ("2", 0x03, False), ("3", 0x04, False),
    ("4", 0x05, False), ("5", 0x06, False), ("6", 0x07, False),
    ("7", 0x08, False), ("8", 0x09, False), ("9", 0x0A, False),
    ("0", 0x0B, False),
    ("-", 0x0C, False), ("=", 0x0D, False),
    ("backspace", 0x0E, False), ("tab", 0x0F, False),

    # ---- 字母区第一排 ----
    ("q", 0x10, False), ("w", 0x11, False), ("e", 0x12, False),
    ("r", 0x13, False), ("t", 0x14, False), ("y", 0x15, False),
    ("u", 0x16, False), ("i", 0x17, False), ("o", 0x18, False),
    ("p", 0x19, False),
    ("[", 0x1A, False), ("]", 0x1B, False),
    ("enter", 0x1C, False), ("ctrl", 0x1D, False), ("lctrl", 0x1D, False),

    # ---- 字母区第二排 ----
    ("a", 0x1E, False), ("s", 0x1F, False), ("d", 0x20, False),
    ("f", 0x21, False), ("g", 0x22, False), ("h", 0x23, False),
    ("j", 0x24, False), ("k", 0x25, False), ("l", 0x26, False),
    (";", 0x27, False), ("'", 0x28, False), ("`", 0x29, False),
    ("shift", 0x2A, False), ("lshift", 0x2A, False),
    ("\\", 0x2B, False),

    # ---- 字母区第三排 ----
    ("z", 0x2C, False), ("x", 0x2D, False), ("c", 0x2E, False),
    ("v", 0x2F, False), ("b", 0x30, False), ("n", 0x31, False),
    ("m", 0x32, False),
    (",", 0x33, False), (".", 0x34, False), ("/", 0x35, False),
    ("rshift", 0x36, False), ("alt", 0x38, False), ("lalt", 0x38, False),
    ("space", 0x39, False), ("capslock", 0x3A, False),
    ("rctrl", 0x1D, True), ("ralt", 0x38, True),

    # ---- 功能键 ----
    ("f1", 0x3B, False), ("f2", 0x3C, False), ("f3", 0x3D, False),
    ("f4", 0x3E, False), ("f5", 0x3F, False), ("f6", 0x40, False),
    ("f7", 0x41, False), ("f8", 0x42, False), ("f9", 0x43, False),
    ("f10", 0x44, False), ("f11", 0x57, False), ("f12", 0x58, False),

    # ---- 编辑键（扩展键）----
    ("up", 0x48, True), ("down", 0x50, True),
    ("left", 0x4B, True), ("right", 0x4D, True),
    ("home", 0x47, True), ("end", 0x4F, True),
    ("pageup", 0x49, True), ("pagedown", 0x51, True),
    ("insert", 0x52, True), ("delete", 0x53, True),
    ("numlock", 0x45, True), ("scrolllock", 0x46, False),
    ("lwin", 0x5B, True), ("rwin", 0x5C, True), ("menu", 0x5D, True),

    # ---- 小键盘 ----
    ("num0", 0x52, True), ("num1", 0x4F, True), ("num2", 0x50, True),
    ("num3", 0x51, True), ("num4", 0x4B, True), ("num5", 0x4C, True),
    ("num6", 0x4D, True), ("num7", 0x47, True), ("num8", 0x48, True),
    ("num9", 0x49, True),
    ("num*", 0x37, False), ("num+", 0x4E, False),
    ("num-", 0x4A, False), ("num.", 0x53, True), ("num/", 0x35, True),
)

SCAN_TABLE: dict[str, tuple[int, bool]] = {
    name: (scan, ext) for name, scan, ext in _KEY_ROWS
}

# 常见别名
_ALIASES = {
    "escape": "esc",
    "return": "enter",
    "del": "delete",
    "ins": "insert",
    "control": "ctrl",
    "lcontrol": "lctrl",
    "rcontrol": "rctrl",
    "win": "lwin",
    "windows": "lwin",
    "super": "lwin",
    "spacebar": "space",
    "pgup": "pageup",
    "pgdn": "pagedown",
    "pgdown": "pagedown",
    "prtsc": "printscreen",
    "numpad*": "num*",
    "numpad+": "num+",
    "numpad-": "num-",
    "numpad.": "num.",
    "numpad/": "num/",
    "numpad0": "num0",
    "numpad1": "num1",
    "numpad2": "num2",
    "numpad3": "num3",
    "numpad4": "num4",
    "numpad5": "num5",
    "numpad6": "num6",
    "numpad7": "num7",
    "numpad8": "num8",
    "numpad9": "num9",
}
# 别名指向但表里没有的，补上同码
SCAN_TABLE.setdefault("printscreen", (0x37, True))


def canonical(name: str) -> str | None:
    """把用户输入规范化成扫描码表里的键名，非法返回 None。"""
    text = (name or "").strip()
    if not text:
        return None
    low = text.lower()
    low = _ALIASES.get(low, low)
    return low if low in SCAN_TABLE else None


def is_valid(name: str) -> bool:
    return canonical(name) is not None


def describe(name: str) -> str:
    """给界面/日志用的可读名字。"""
    key = canonical(name) or name
    return key.upper() if len(key) == 1 else key


# --------------------------------------------------------------------------- #
# 发送实现
# --------------------------------------------------------------------------- #
_INPUT_SIZE = ctypes.sizeof(INPUT)


def _emit(name: str, keyup: bool) -> None:
    entry = SCAN_TABLE.get(name)
    if entry is None:
        raise BackendError(f"未知键名：{name}")
    scan, extended = entry

    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.union.ki.wVk = 0                # 扫描码模式下 wVk 留 0
    inp.union.ki.wScan = scan
    flags = KEYEVENTF_SCANCODE
    if extended:
        flags |= KEYEVENTF_EXTENDEDKEY
    if keyup:
        flags |= KEYEVENTF_KEYUP
    inp.union.ki.dwFlags = flags
    inp.union.ki.time = 0
    inp.union.ki.dwExtraInfo = 0

    sent = user32.SendInput(1, ctypes.byref(inp), _INPUT_SIZE)
    if sent != 1:
        raise BackendError(f"SendInput 失败（WinError {ctypes.get_last_error()}）")


class Keyboard:
    """硬件扫描码级别的按键发送器。"""

    def down(self, name: str) -> None:
        _emit(name, False)

    def up(self, name: str) -> None:
        _emit(name, True)

    def tap(self, name: str) -> None:
        _emit(name, False)
        _emit(name, True)

    # 组合多个键一起按（例如 Shift+A）
    def chord(self, names, hold: float = 0.02) -> None:
        import time

        for name in names:
            _emit(name, False)
        try:
            if hold > 0:
                time.sleep(hold)
        finally:
            for name in reversed(list(names)):
                _emit(name, True)


# --------------------------------------------------------------------------- #
# 全局查询（用于停止键与安全中断）
# --------------------------------------------------------------------------- #
def is_key_down(vk: int) -> bool:
    """按键是否处于按下状态。

    同时看 0x8000（当前按下）与 0x0001（自上次查询以来按下过）两位。
    只看 0x8000 的话，一次很快的点按可能正好落在两次轮询之间而被漏掉。
    """
    return bool(user32.GetAsyncKeyState(vk) & 0x8001)


def cursor_pos() -> tuple[int, int]:
    pt = POINT()
    if not user32.GetCursorPos(ctypes.byref(pt)):
        return (-1, -1)
    return (pt.x, pt.y)


def at_top_left(tolerance: int = 2) -> bool:
    x, y = cursor_pos()
    return x >= 0 and y >= 0 and x <= tolerance and y <= tolerance


if __name__ == "__main__":  # 自检：打印表大小并轻敲三个键
    print(f"扫描码表条目：{len(SCAN_TABLE)}")
    kb = Keyboard()
    for key in ("a", "s", "d"):
        kb.tap(key)
    print("已发送 a s d（若终端里出现字符即说明可用）")
