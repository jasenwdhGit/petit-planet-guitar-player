#!/usr/bin/env pythonw
# -*- coding: utf-8 -*-
"""
双击启动版（.pyw 由 pythonw.exe 运行，不会弹出黑色控制台窗口）。

双击本文件即可打开按键脚本的图形界面。
核心逻辑在 key_presser.py 里，本文件只负责拉起界面并在出错时弹窗提示。
"""

import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def show_error(title: str, text: str) -> None:
    """pythonw 没有控制台，用弹窗把错误显示出来。"""
    try:
        import tkinter as tk
        from tkinter import messagebox

        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(title, text)
        root.destroy()
    except Exception:  # noqa: BLE001
        pass


def main() -> int:
    # 依赖检查（缺文件时给出可操作的提示，而不是静默退出）
    if not os.path.exists(os.path.join(HERE, "key_presser.py")):
        show_error(
            "按键脚本启动失败",
            "同目录下找不到 key_presser.py。\n请确认 key_presser.pyw 和 key_presser.py、kbd_input.py 放在同一个文件夹里。",
        )
        return 1

    try:
        import key_presser
    except BaseException:  # noqa: BLE001  包括依赖模块里的 SystemExit
        show_error("按键脚本启动失败", traceback.format_exc())
        return 1

    try:
        return key_presser.run_gui()
    except BaseException:  # noqa: BLE001
        show_error("按键脚本运行出错", traceback.format_exc())
        return 1


if __name__ == "__main__":
    sys.exit(main())
