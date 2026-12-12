#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
截屏并识别《星布谷地》吉他界面里那 7 个和弦按钮的位置。

识别思路：
    按钮是米白色圆盘，在 HSV 里「饱和度低 + 亮度高」，
    整个画面中只有它们是这种规则的浅色圆形。
    于是用掩码 + 连通域，按「面积、宽高比、圆形填充率」筛候选，
    再从候选里挑出 7 个横向等距、纵向对齐的，取质心作为点击坐标。

    实测在三张不同分辨率/窗口尺寸的截图上（1920x802、1282x758、1920x1116）
    都能精确命中，间距变异 < 1%，纵向完全对齐。

坐标体系：
    启动时声明 DPI 感知，保证截图像素坐标与鼠标坐标一致。
"""

from __future__ import annotations

import ctypes
import os
import sys

if sys.platform != "win32":  # pragma: no cover
    raise SystemExit("本模块仅支持 Windows")

# DPI 感知：不声明的话，高分屏下截图(物理像素)和鼠标坐标(逻辑像素)会错位
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:  # noqa: BLE001
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:  # noqa: BLE001
        pass

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from PIL import ImageGrab  # noqa: E402

__all__ = [
    "TARGET_COUNT", "CHORD_NAMES", "ScanError",
    "grab_screen", "find_chords", "detect_chords", "annotate",
]

TARGET_COUNT = 7

# 从左到右（即数字 1~7）对应的和弦
CHORD_NAMES = ("C", "Dm", "Em", "F", "G", "Am", "G7")


class ScanError(RuntimeError):
    """识别失败。"""


def grab_screen() -> np.ndarray:
    """截取主屏，返回 BGR 图像。"""
    try:
        pil = ImageGrab.grab(all_screens=False)
    except Exception as exc:  # noqa: BLE001
        raise ScanError(f"截屏失败：{exc}") from exc
    rgb = np.asarray(pil.convert("RGB"))
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)


def _pick_evenly(cands: list[tuple], count: int, height: int):
    """从候选里挑出 count 个横向等距、纵向对齐的圆。"""
    cands = sorted(cands, key=lambda c: c[0])
    best = None

    for start in range(len(cands) - count + 1):
        group = cands[start:start + count]
        xs = np.array([c[0] for c in group], dtype=float)
        gaps = np.diff(xs)
        if gaps.min() <= 0:
            continue

        gap_cv = float(gaps.std() / gaps.mean())
        ys = [c[1] for c in group]
        y_spread = max(ys) - min(ys)
        widths = np.array([c[2] for c in group], dtype=float)
        width_cv = float(widths.std() / widths.mean())

        if gap_cv > 0.12 or width_cv > 0.30 or y_spread > height * 0.08:
            continue

        score = gap_cv * 2 + width_cv + y_spread / max(height * 0.05, 1)
        if best is None or score < best[0]:
            best = (score, group)

    return list(best[1]) if best else None


def find_chords(img: np.ndarray, count: int = TARGET_COUNT) -> list[tuple[int, int]] | None:
    """在 BGR 图像里找 count 个和弦圆盘，返回质心坐标（按 x 升序）。找不到返回 None。"""
    if img is None or img.size == 0:
        return None

    height, width = img.shape[:2]
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)

    # 米白色圆盘：饱和度低、亮度高
    mask = cv2.inRange(hsv, np.array([0, 0, 185]), np.array([180, 70, 255]))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))

    total, _labels, stats, centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)

    area_lo = (height * width) * 0.0008
    area_hi = (height * width) * 0.05

    cands: list[tuple[int, int, int, int, int]] = []
    for index in range(1, total):
        x, y, box_w, box_h, area = stats[index]
        if area < area_lo or area > area_hi:
            continue
        if box_w < 12 or box_h < 12:
            continue

        aspect = box_h / box_w
        if not (0.65 <= aspect <= 1.55):
            continue

        # 圆的填充率约 0.785，方形是 1.0，用它排除方块/长条
        fill = area / float(box_w * box_h)
        if not (0.55 <= fill <= 0.95):
            continue

        cands.append((int(centroids[index][0]), int(centroids[index][1]),
                      int(box_w), int(box_h), int(area)))

    if len(cands) < count:
        return None

    picked = _pick_evenly(cands, count, height)
    if not picked:
        return None
    return [(c[0], c[1]) for c in picked]


def detect_chords(count: int = TARGET_COUNT) -> list[tuple[int, int]]:
    """截屏 + 识别，返回屏幕坐标；失败抛 ScanError。"""
    img = grab_screen()
    points = find_chords(img, count=count)

    if not points:
        # 存一张当前屏幕，方便排查
        debug_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                  "scan_debug.png")
        try:
            cv2.imwrite(debug_path, img)
        except Exception:  # noqa: BLE001
            debug_path = ""

        hint = (
            "没识别到 7 个和弦按钮。请检查：\n"
            "  1. 游戏里已经打开弹琴界面（能看到 C Dm Em F G Am G7 那排圆）\n"
            "  2. 按钮没有被别的窗口挡住\n"
            "  3. 游戏窗口处于前台、画面已渲染完成"
        )
        if debug_path:
            hint += f"\n\n当前屏幕已保存到：\n{debug_path}"
        raise ScanError(hint)
    return points


def annotate(img: np.ndarray, points: list[tuple[int, int]]) -> np.ndarray:
    """在图上画出识别结果，用于调试。"""
    out = img.copy()
    for index, (x, y) in enumerate(points):
        cv2.circle(out, (x, y), 12, (0, 0, 255), 2)
        cv2.putText(out, str(index + 1), (x - 5, y - 16),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2)
    return out


if __name__ == "__main__":
    pts = detect_chords()
    print(f"识别到 {len(pts)} 个按钮（屏幕坐标）：")
    for i, (x, y) in enumerate(pts):
        name = CHORD_NAMES[i] if i < len(CHORD_NAMES) else "?"
        print(f"  {i + 1}  {name:<3}  ({x}, {y})")
