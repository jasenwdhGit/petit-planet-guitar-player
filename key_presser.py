#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
星布谷地吉他演奏器

两种演奏方式：
  1. 键盘模式：按数字序列敲键盘（1→A 2→S 3→D 4→F 5→J 6→K 7→L），
     走 user32.SendInput + 硬件扫描码，DirectInput 游戏也能识别；
  2. 鼠标点击模式：自动识别游戏里 C Dm Em F G Am G7 那 7 个和弦按钮，
     按数字序列依次点击（1=C 2=Dm 3=Em 4=F 5=G 6=Am 7=G7），
     即使游戏不接收模拟键盘输入，点按钮通常也有效。

支持保存/切换配置，停止方式：F8 / 停止按钮 / 鼠标甩到屏幕左上角。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time

try:
    import kbd_input
except ImportError:
    sys.stderr.write("缺少同目录下的 kbd_input.py，请确认文件都在同一文件夹\n")
    raise SystemExit(1)

try:
    import screen_scan
    HAS_SCAN = True
except Exception:  # noqa: BLE001  （缺 opencv / pillow 时降级为手动坐标）
    screen_scan = None  # type: ignore[assignment]
    HAS_SCAN = False

APP_NAME = "星布谷地吉他演奏器"

HERE = os.path.dirname(os.path.abspath(__file__))
PRESET_PATH = os.path.join(HERE, "presets.json")

DEFAULT_SEQ = "1234567"

# 数字 → 键盘键位
DIGIT_MAP = {
    "1": "a", "2": "s", "3": "d", "4": "f",
    "5": "j", "6": "k", "7": "l",
    "8": "u", "9": "i", "0": "o",
}

# 鼠标模式下，每个数字对应第几个和弦按钮（0 起）
MOUSE_INDEX = {"1": 0, "2": 1, "3": 2, "4": 3, "5": 4, "6": 5, "7": 6}

CHORD_NAMES = screen_scan.CHORD_NAMES if HAS_SCAN else ("C", "Dm", "Em", "F", "G", "Am", "G7")
CHORD_COUNT = 7

VALID_KEYS = set(kbd_input.SCAN_TABLE)

PRESET_FIELDS = ("mode", "seq", "interval", "hold", "loops", "delay", "loop_gap",
                 "points", "auto_detect")

DEFAULTS = {
    "mode": "keyboard",
    "seq": DEFAULT_SEQ,
    "interval": 0.06,
    "hold": 0.02,
    "loops": 1,
    "delay": 3.0,
    "loop_gap": 0.0,
    "points": [],
    "auto_detect": True,
}

FIELD_LABELS = {
    "seq": "按键序列",
    "interval": "按键间隔",
    "hold": "按下时长",
    "loops": "循环次数",
    "delay": "开始前等待",
    "loop_gap": "每轮额外停顿",
}

EXAMPLES = """\
示例:
  python key_presser.py                      打开图形界面
  python key_presser.py -n 10 -i 0.08        键盘模式，循环 10 次，间隔 0.08s
  python key_presser.py -m mouse -p 弹奏      鼠标模式，读入配置「弹奏」
  python key_presser.py -n 0                 无限循环，按 F8 停止

停止: F8 / Ctrl+C / 鼠标甩到屏幕左上角
"""


# --------------------------------------------------------------------------- #
# 配置文件
# --------------------------------------------------------------------------- #
def _clean_points(raw) -> list[list[int]]:
    """把配置里的坐标清洗成 [[x, y], ...] 形式。"""
    result: list[list[int]] = []
    if not isinstance(raw, list):
        return result
    for item in raw:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            try:
                result.append([int(item[0]), int(item[1])])
            except (TypeError, ValueError):
                continue
    return result


def load_config() -> tuple[dict[str, dict], str]:
    """读取 presets.json，返回 (配置字典, 上次使用的配置名)。"""
    try:
        with open(PRESET_PATH, "r", encoding="utf-8") as fp:
            data = json.load(fp)
    except (OSError, ValueError):
        return {}, ""

    if not isinstance(data, dict):
        return {}, ""
    raw = data.get("presets")
    if not isinstance(raw, dict):
        return {}, ""

    presets: dict[str, dict] = {}
    for name, params in raw.items():
        if not isinstance(params, dict):
            continue
        entry: dict = {}
        for field in PRESET_FIELDS:
            if field in params:
                entry[field] = params[field]
        if "points" in entry:
            entry["points"] = _clean_points(entry["points"])
        presets[str(name)] = entry

    last = data.get("last")
    return presets, last if isinstance(last, str) else ""


def save_config(presets: dict[str, dict], last: str = "") -> None:
    """写入 presets.json（先写临时文件再替换，避免写坏）。"""
    payload = {"version": 2, "last": last, "presets": presets}
    tmp = PRESET_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fp:
        json.dump(payload, fp, ensure_ascii=False, indent=2)
    os.replace(tmp, PRESET_PATH)


def fmt_number(value) -> str:
    """0.06 → '0.06'，3.0 → '3'，避免输入框里出现多余小数点。"""
    try:
        return f"{float(value):g}"
    except (TypeError, ValueError):
        return str(value)


# --------------------------------------------------------------------------- #
# 序列解析
# --------------------------------------------------------------------------- #
def parse_sequence(seq: str) -> list[str]:
    """把 "1234567" / "1,2,3" / "1 2 3" / "asdf" 都拆成单键列表。"""
    cleaned = seq.replace("，", " ").replace(",", " ").replace("、", " ")
    tokens: list[str] = []
    for part in cleaned.split():
        low = part.lower()
        if len(part) == 1 or kbd_input.is_valid(low):
            tokens.append(part)
        else:  # "asdfjkl" 这种连写 → 拆成单个字符
            tokens.extend(list(part))
    return tokens


def prepare_keys(seq: str, raw: bool = False) -> list[str]:
    """解析并校验键盘序列，返回扫描码表的规范键名列表。"""
    tokens = parse_sequence(seq)
    if not tokens:
        raise ValueError("按键序列不能为空")

    keys: list[str] = []
    bad: list[str] = []
    for tok in tokens:
        low = tok.lower()
        name = low
        if not raw and low in DIGIT_MAP:
            name = DIGIT_MAP[low]
        name = kbd_input.canonical(name)
        if name is not None:
            keys.append(name)
        else:
            bad.append(tok)

    if bad:
        raise ValueError(
            "无法识别的键: " + " ".join(repr(b) for b in bad)
            + "\n可用键名: 字母 / 数字 / 符号 / space enter tab esc shift ctrl alt "
              "up down left right f1-f12 num0-num9 ..."
        )
    return keys


def prepare_indices(seq: str) -> list[int]:
    """解析鼠标序列，返回按钮序号列表（0~6）。"""
    tokens = parse_sequence(seq)
    if not tokens:
        raise ValueError("按键序列不能为空")

    indices: list[int] = []
    bad: list[str] = []
    for tok in tokens:
        low = tok.lower()
        if low in MOUSE_INDEX:
            indices.append(MOUSE_INDEX[low])
            continue
        # 支持直接写和弦名
        matched = None
        for i, name in enumerate(CHORD_NAMES):
            if low == name.lower():
                matched = i
                break
        if matched is None:
            bad.append(tok)
        else:
            indices.append(matched)

    if bad:
        raise ValueError(
            "无法识别的音符: " + " ".join(repr(b) for b in bad)
            + "\n鼠标模式请用数字 1-7（1=C 2=Dm 3=Em 4=F 5=G 6=Am 7=G7）"
        )
    return indices


def show_name(key: str, raw: bool = False) -> str:
    if not raw:
        for digit, mapped in DIGIT_MAP.items():
            if mapped == key:
                return f"{digit}→{key.upper()}"
    return key.upper() if len(key) == 1 else key


def format_sequence(seq: str, mode: str, raw: bool = False) -> str:
    """把序列渲染成可读形式。"""
    try:
        if mode == "mouse":
            idx = prepare_indices(seq)
            return " ".join(f"{i + 1}{CHORD_NAMES[i]}" for i in idx)
        return " ".join(show_name(k, raw) for k in prepare_keys(seq, raw))
    except ValueError:
        return seq


# --------------------------------------------------------------------------- #
# 执行引擎
# --------------------------------------------------------------------------- #
class Engine(threading.Thread):
    """后台线程执行演奏，支持随时中止（F8 / 鼠标左上角 / 手动 stop）。"""

    def __init__(self, steps, mode="keyboard", points=None, auto_detect=False,
                 interval=0.06, loops=1, hold=0.02, delay=3.0, loop_gap=0.0,
                 log=None, on_done=None, stop_key=True, failsafe=True):
        super().__init__(daemon=True)
        self.steps = list(steps)
        self.mode = mode
        self.points = [list(p) for p in (points or [])]
        self.auto_detect = auto_detect
        self.interval = max(0.0, float(interval))
        self.loops = max(0, int(loops))          # 0 = 无限
        self.hold = max(0.0, float(hold))
        self.delay = max(0.0, float(delay))
        self.loop_gap = max(0.0, float(loop_gap))
        self.log = log or (lambda _m: None)
        self.on_done = on_done or (lambda: None)
        self.stop_key = stop_key
        self.failsafe = failsafe
        self.stop_event = threading.Event()
        self.completed = 0
        self.error: BaseException | None = None
        self.keyboard = None
        self.pag = None
        self._failsafe_armed = not kbd_input.at_top_left()

    # -- 控制 ------------------------------------------------------------- #
    def stop(self):
        self.stop_event.set()

    def _interrupted(self) -> bool:
        if self.stop_event.is_set():
            return True
        if self.stop_key and kbd_input.is_key_down(kbd_input.VK_F8):
            self.log("[F8] 已停止")
            self.stop_event.set()
            return True
        if self.failsafe:
            if kbd_input.at_top_left():
                if self._failsafe_armed:
                    self.log("触发安全中断（鼠标到左上角），已停止")
                    self.stop_event.set()
                    return True
            else:
                self._failsafe_armed = True
        return False

    def _wait(self, sec: float) -> bool:
        """可中断等待，返回 True 表示被要求停止。"""
        if sec <= 0:
            return self._interrupted()
        deadline = time.perf_counter() + sec
        while True:
            if self._interrupted():
                return True
            remain = deadline - time.perf_counter()
            if remain <= 0:
                return False
            time.sleep(remain if remain < 0.02 else 0.02)

    # -- 后端 ------------------------------------------------------------- #
    def _init_keyboard(self):
        if self.keyboard is None:
            self.keyboard = kbd_input.Keyboard()

    def _init_mouse(self):
        if self.pag is None:
            import pyautogui
            pyautogui.PAUSE = 0
            pyautogui.FAILSAFE = True
            self.pag = pyautogui

    def _ensure_points(self) -> bool:
        """准备点击坐标：要求识别时现场识别一次，否则直接用已有坐标。"""
        if self.auto_detect:
            if HAS_SCAN:
                self.log("正在识别和弦按钮位置…")
                try:
                    detected = screen_scan.detect_chords(CHORD_COUNT)
                except Exception as exc:  # noqa: BLE001
                    self.error = exc
                    self.log(f"识别失败：{exc}")
                    return False
                self.points = [list(p) for p in detected]
                self.log("识别完成：" + " ".join(
                    f"{i + 1}{CHORD_NAMES[i]}=({x},{y})"
                    for i, (x, y) in enumerate(self.points)))
            else:
                self.log("缺少识别组件，改用已保存的坐标")

        complete = (len(self.points) >= CHORD_COUNT
                    and not any(p == [0, 0] for p in self.points))
        if not complete:
            self.error = RuntimeError(
                "按钮坐标不完整，请先点“自动识别位置”，或用每行的“拾取”记录 7 个位置"
            )
            self.log(str(self.error))
            return False
        return True

    def _click(self, index: int) -> None:
        x, y = self.points[index]
        self.pag.moveTo(x, y)
        self.pag.mouseDown(button="left")
        try:
            if self.hold:
                self._wait(self.hold)
        finally:
            self.pag.mouseUp(button="left")

    def _press(self, key: str) -> None:
        self.keyboard.down(key)
        try:
            if self.hold:
                self._wait(self.hold)
        finally:
            self.keyboard.up(key)          # 无论如何都要松开，避免卡键

    # -- 主循环 ----------------------------------------------------------- #
    def run(self):
        try:
            if not self._countdown():
                return

            if self.mode == "mouse":
                self._init_mouse()
                if not self._ensure_points():
                    return
            else:
                self._init_keyboard()

            self.log("开始演奏…")
            while not self._interrupted():
                if self.loops and self.completed >= self.loops:
                    break

                for step in self.steps:
                    if self._interrupted():
                        break
                    if self.mode == "mouse":
                        self._click(int(step))
                    else:
                        self._press(str(step))
                    if self.interval and self._wait(self.interval):
                        break

                if self.stop_event.is_set():
                    break
                self.completed += 1
                if self.loops:
                    self.log(f"已完成 {self.completed}/{self.loops} 轮")
                else:
                    self.log(f"已完成 {self.completed} 轮（无限模式）")
                if self.loop_gap and self._wait(self.loop_gap):
                    break

            if self.stop_event.is_set():
                self.log(f"已停止，共完成 {self.completed} 轮")
            else:
                self.log(f"全部完成，共 {self.completed} 轮")
        except kbd_input.BackendError as exc:
            self.error = exc
            self.log(f"发送失败：{exc}")
        except pyautogui_error() as exc:   # 鼠标甩到左上角时的 fail-safe
            self.log(f"触发安全中断（鼠标到左上角），已停止：{exc}")
        except Exception as exc:          # noqa: BLE001
            self.error = exc
            self.log(f"出错：{exc}")
        finally:
            try:
                self.on_done()
            except Exception:             # noqa: BLE001
                pass

    def _countdown(self) -> bool:
        remain = self.delay
        while remain > 0:
            if self._interrupted():
                return False
            whole = int(remain)          # 只播整数秒，避免"0 秒后开始"
            if whole > 0:
                self.log(f"{whole} 秒后开始…（F8 取消）")
            step = min(1.0, remain)
            if self._wait(step):
                return False
            remain -= step
        return not self.stop_event.is_set()


def pyautogui_error():
    """惰性拿到 pyautogui 的 FailSafeException 类型。

    没装 pyautogui 时返回一个永远不会被抛出的占位类型，
    避免误把别的异常当成「鼠标甩到左上角」处理。
    """
    try:
        import pyautogui
        return pyautogui.FailSafeException
    except Exception:  # noqa: BLE001
        class _NeverRaised(Exception):
            pass

        return _NeverRaised


# --------------------------------------------------------------------------- #
# 命令行模式
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description=f"{APP_NAME}：键盘或鼠标点击两种演奏方式",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=EXAMPLES,
    )
    # 默认值留 None，好让 --preset 里的值优先生效
    p.add_argument("-m", "--mode", choices=("keyboard", "mouse"), default=None,
                   help="演奏方式：keyboard 敲键盘（默认）/ mouse 点击和弦按钮")
    p.add_argument("-s", "--seq", default=None,
                   help=f"音符序列，默认 {DEFAULT_SEQ}")
    p.add_argument("-i", "--interval", type=float, default=None,
                   help="每个音符之间的间隔（秒），默认 0.06")
    p.add_argument("-n", "--loops", type=int, default=None,
                   help="循环次数，0 表示无限循环，默认 1")
    p.add_argument("-H", "--hold", type=float, default=None,
                   help="每次按下保持的时长（秒），默认 0.02")
    p.add_argument("-g", "--loop-gap", type=float, default=None,
                   help="每轮循环之间额外停顿（秒），默认 0")
    p.add_argument("-d", "--delay", type=float, default=None,
                   help="开始前的等待秒数，默认 3")
    p.add_argument("-p", "--preset", metavar="名称", default=None,
                   help="读入已保存的配置（presets.json 里的名字）")
    p.add_argument("--points", metavar="坐标", default=None,
                   help='鼠标模式的 7 个按钮坐标，如 "100,200 300,200 ..."')
    p.add_argument("--no-detect", action="store_true",
                   help="鼠标模式下不自动识别，直接用已有坐标")
    p.add_argument("--raw", action="store_true",
                   help="不启用数字映射，直接按数字键本身")
    p.add_argument("--dry-run", action="store_true",
                   help="只打印将要执行的内容，不真正发送")
    p.add_argument("--no-stop-key", action="store_true",
                   help="关闭 F8 停止键与鼠标左上角安全中断")
    p.add_argument("--gui", action="store_true", help="打开图形界面")
    return p


def parse_points_arg(text: str) -> list[list[int]]:
    """解析 "x,y x,y ..." 形式的坐标串。"""
    points: list[list[int]] = []
    for chunk in text.replace("；", ";").replace(";", " ").split():
        parts = [p for p in chunk.replace("，", ",").split(",") if p.strip()]
        if len(parts) != 2:
            raise ValueError(f"坐标格式不对：{chunk}，应写成 x,y")
        try:
            points.append([int(float(parts[0])), int(float(parts[1]))])
        except ValueError:
            raise ValueError(f"坐标不是数字：{chunk}") from None
    return points


def resolve_config(args) -> dict:
    """把 --preset / 命令行参数 / 默认值合并成一份有效参数。"""
    preset: dict = {}
    if args.preset:
        presets, _last = load_config()
        if args.preset not in presets:
            names = "、".join(presets) if presets else "（还没有任何配置）"
            raise ValueError(f"找不到配置「{args.preset}」，现有：{names}")
        preset = presets[args.preset]

    merged: dict = {}
    for field in PRESET_FIELDS:
        user_value = getattr(args, field, None)
        if user_value is not None:
            merged[field] = user_value
        elif field in preset:
            merged[field] = preset[field]
        else:
            merged[field] = DEFAULTS[field]

    if args.points:
        merged["points"] = parse_points_arg(args.points)
    merged["points"] = _clean_points(merged.get("points"))
    return merged


def run_cli(args) -> int:
    try:
        config = resolve_config(args)
        mode = config["mode"]
        if mode == "mouse":
            steps = prepare_indices(config["seq"])
        else:
            steps = prepare_keys(config["seq"], args.raw)
    except ValueError as exc:
        print(f"参数错误：{exc}", file=sys.stderr)
        return 2

    loops_txt = "无限" if config["loops"] == 0 else str(config["loops"])
    source = f"配置「{args.preset}」" if args.preset else "命令行参数"

    print("演奏方式 : " + ("鼠标点击和弦按钮" if mode == "mouse" else "键盘按键"))
    print("音符序列 : " + format_sequence(config["seq"], mode, args.raw))
    print(f"音符间隔 : {config['interval']}s    按下时长: {config['hold']}s")
    print(f"循环次数 : {loops_txt}    开始前等待: {config['delay']}s")
    print(f"参数来源 : {source}")
    if mode == "mouse":
        if config["points"]:
            print("按钮坐标 : " + " ".join(f"({x},{y})" for x, y in config["points"]))
        else:
            print("按钮坐标 : 未设置（运行时自动识别）")
    print("停止方式 : F8 / Ctrl+C / 鼠标甩到屏幕左上角")
    print("-" * 46)

    if args.dry_run:
        print(f"预览：将重复 {loops_txt} 轮")
        return 0

    has_points = len(config["points"]) >= CHORD_COUNT and not any(
        p == [0, 0] for p in config["points"])
    if args.no_detect or args.points:
        auto_detect = False
    else:
        auto_detect = bool(config["auto_detect"]) or not has_points

    engine = Engine(
        steps,
        mode=mode,
        points=config["points"],
        auto_detect=auto_detect,
        interval=config["interval"],
        loops=config["loops"],
        hold=config["hold"],
        delay=config["delay"],
        loop_gap=config["loop_gap"],
        log=lambda msg: print(msg, flush=True),
        stop_key=not args.no_stop_key,
        failsafe=not args.no_stop_key,
    )

    try:
        engine.run()          # 直接在当前线程跑，Ctrl+C 可中断
    except KeyboardInterrupt:
        engine.stop()
        print("\n[Ctrl+C] 已停止", flush=True)

    return 1 if engine.error else 0


# --------------------------------------------------------------------------- #
# 图形界面模式
# --------------------------------------------------------------------------- #
def run_gui() -> int:
    import tkinter as tk
    from tkinter import ttk, messagebox, simpledialog

    try:
        root = tk.Tk()
    except Exception as exc:  # noqa: BLE001
        print(f"无法打开图形界面（{exc}），请改用命令行参数运行，例如：\n"
              f"  python key_presser.py -n 10 -i 0.08", file=sys.stderr)
        return 2

    root.title(APP_NAME)
    root.resizable(False, False)

    frame = ttk.Frame(root, padding=14)
    frame.grid()

    presets, last_name = load_config()
    state: dict = {"name": "", "engine": None, "dirty": False, "loading": False}

    # ---------------- 顶部：配置条 ----------------
    top = ttk.Frame(frame)
    top.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 8))

    ttk.Label(top, text="配置").grid(row=0, column=0, sticky="w")
    preset_var = tk.StringVar(value="")
    combo = ttk.Combobox(top, textvariable=preset_var, state="readonly", width=18)
    combo.grid(row=0, column=1, padx=(6, 10))

    btn_save = ttk.Button(top, text="保存", width=6)
    btn_saveas = ttk.Button(top, text="另存为", width=7)
    btn_del = ttk.Button(top, text="删除", width=6)
    btn_save.grid(row=0, column=2, padx=2)
    btn_saveas.grid(row=0, column=3, padx=2)
    btn_del.grid(row=0, column=4, padx=2)

    ttk.Separator(frame, orient="horizontal").grid(
        row=1, column=0, columnspan=3, sticky="ew", pady=(0, 8))

    # ---------------- 模式选择 ----------------
    mode_var = tk.StringVar(value="keyboard")
    mode_row = ttk.Frame(frame)
    mode_row.grid(row=2, column=0, columnspan=3, sticky="w", pady=(0, 6))
    ttk.Label(mode_row, text="演奏方式").grid(row=0, column=0, sticky="w")
    radio_kb = ttk.Radiobutton(mode_row, text="键盘按键", value="keyboard", variable=mode_var)
    radio_ms = ttk.Radiobutton(mode_row, text="鼠标点击和弦", value="mouse", variable=mode_var)
    radio_kb.grid(row=0, column=1, padx=(10, 6))
    radio_ms.grid(row=0, column=2)

    # ---------------- 音符序列（两种模式共用）----------------
    seq_row = ttk.Frame(frame)
    seq_row.grid(row=3, column=0, columnspan=3, sticky="ew", pady=4)
    ttk.Label(seq_row, text="音符序列").grid(row=0, column=0, sticky="w")
    seq_var = tk.StringVar(value=DEFAULT_SEQ)
    ttk.Entry(seq_row, textvariable=seq_var, width=20).grid(row=0, column=1, padx=8)
    seq_hint = ttk.Label(seq_row, text="", foreground="gray")
    seq_hint.grid(row=0, column=2, sticky="w")

    # ---------------- 鼠标模式：7 个按钮坐标 ----------------
    mouse_frame = ttk.LabelFrame(frame, text="和弦按钮位置（屏幕坐标）", padding=8)
    mouse_frame.grid(row=4, column=0, columnspan=3, sticky="ew", pady=(6, 0))

    point_vars: list[list[tk.StringVar]] = []
    for i in range(CHORD_COUNT):
        row_frame = ttk.Frame(mouse_frame)
        row_frame.grid(row=i, column=0, sticky="w", pady=2)
        ttk.Label(row_frame, text=f"{i + 1}", width=2).grid(row=0, column=0)
        ttk.Label(row_frame, text=f"{CHORD_NAMES[i]:<3}", width=4).grid(row=0, column=1)
        xs = tk.StringVar(value="")
        ys = tk.StringVar(value="")
        point_vars.append([xs, ys])
        ttk.Entry(row_frame, textvariable=xs, width=7).grid(row=0, column=2, padx=(4, 2))
        ttk.Entry(row_frame, textvariable=ys, width=7).grid(row=0, column=3, padx=2)
        ttk.Button(row_frame, text="拾取", width=6,
                   command=lambda idx=i: pick_point(idx)).grid(row=0, column=4, padx=(6, 0))

    mouse_actions = ttk.Frame(mouse_frame)
    mouse_actions.grid(row=CHORD_COUNT, column=0, sticky="w", pady=(8, 0))
    btn_detect = ttk.Button(mouse_actions, text="自动识别位置", width=14)
    btn_detect.grid(row=0, column=0)
    auto_var = tk.BooleanVar(value=True)
    chk_auto = ttk.Checkbutton(mouse_actions, text="每次开始时重新识别", variable=auto_var)
    chk_auto.grid(row=0, column=1, padx=(10, 0))
    ttk.Label(mouse_actions, text="（窗口化游戏时请勿遮挡按钮）",
              foreground="gray").grid(row=0, column=2, padx=(8, 0))

    # ---------------- 通用参数 ----------------
    param_frame = ttk.Frame(frame)
    param_frame.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(8, 0))

    fields = {
        "interval": tk.StringVar(value="0.06"),
        "hold": tk.StringVar(value="0.02"),
        "loops": tk.StringVar(value="1"),
        "delay": tk.StringVar(value="3"),
        "loop_gap": tk.StringVar(value="0"),
    }
    param_rows = [
        ("音符间隔(秒)", "interval", "每个音符之间的间隔，如 0.05"),
        ("按下时长(秒)", "hold", "按下保持时间，一般 0.02"),
        ("循环次数", "loops", "0 = 无限循环"),
        ("开始前等待(秒)", "delay", "留时间切换到游戏窗口"),
        ("每轮额外停顿(秒)", "loop_gap", "一轮结束后额外等待"),
    ]
    for index, (label, key, hint) in enumerate(param_rows):
        ttk.Label(param_frame, text=label).grid(row=index, column=0, sticky="w", pady=3)
        ttk.Entry(param_frame, textvariable=fields[key], width=18).grid(
            row=index, column=1, padx=8, pady=3)
        ttk.Label(param_frame, text=hint, foreground="gray").grid(
            row=index, column=2, sticky="w")

    ttk.Separator(frame, orient="horizontal").grid(
        row=6, column=0, columnspan=3, sticky="ew", pady=8)

    preset_info = tk.StringVar(value="")
    ttk.Label(frame, textvariable=preset_info, foreground="gray").grid(
        row=7, column=0, columnspan=3, sticky="w")

    status = tk.StringVar(value="就绪")
    ttk.Label(frame, textvariable=status, foreground="#3b7ddd").grid(
        row=8, column=0, columnspan=3, sticky="w", pady=(4, 0))

    btns = ttk.Frame(frame)
    btns.grid(row=9, column=0, columnspan=3, sticky="ew", pady=(10, 0))
    btn_start = ttk.Button(btns, text="开始演奏 (F8 停止)")
    btn_stop = ttk.Button(btns, text="停止", state="disabled")
    btn_start.grid(row=0, column=0, sticky="ew", padx=(0, 6))
    btn_stop.grid(row=0, column=1, sticky="ew")
    btns.columnconfigure(0, weight=1)
    btns.columnconfigure(1, weight=1)

    ttk.Label(
        frame,
        text="停止：F8 键 / 停止按钮 / 把鼠标猛甩到屏幕左上角　|　"
             "游戏以管理员身份运行时，本程序也需以管理员身份运行",
        foreground="gray", justify="left", wraplength=460,
    ).grid(row=10, column=0, columnspan=3, sticky="w", pady=(10, 0))

    # ---------------- 辅助函数 ----------------
    def update_preset_info():
        if state["name"]:
            text = f"当前配置：{state['name']}"
            if state["dirty"]:
                text += "（有未保存的修改）"
        else:
            text = "当前配置：未命名（点“保存”可新建）"
        preset_info.set(text)

    def update_mode_ui(*_args):
        mouse = mode_var.get() == "mouse"
        if mouse:
            mouse_frame.grid()
            seq_hint.config(text="1=C 2=Dm 3=Em 4=F 5=G 6=Am 7=G7")
        else:
            mouse_frame.grid_remove()
            seq_hint.config(text="1→A 2→S 3→D 4→F 5→J 6→K 7→L")

    def mark_dirty(*_args):
        if state["loading"]:
            return
        state["dirty"] = True
        update_preset_info()

    for var in [seq_var, *fields.values()]:
        var.trace_add("write", mark_dirty)
    for pair in point_vars:
        for var in pair:
            var.trace_add("write", mark_dirty)
    mode_var.trace_add("write", lambda *_: (mark_dirty(), update_mode_ui()))
    auto_var.trace_add("write", mark_dirty)

    def read_points() -> list[list[int]]:
        points: list[list[int]] = []
        for i, (xs, ys) in enumerate(point_vars):
            raw_x = xs.get().strip()
            raw_y = ys.get().strip()
            if not raw_x or not raw_y:
                points.append([0, 0])
                continue
            try:
                points.append([int(float(raw_x)), int(float(raw_y))])
            except ValueError:
                raise ValueError(f"第 {i + 1} 个按钮坐标不是数字") from None
        return points

    def read_fields() -> dict:
        mode = mode_var.get()
        seq_text = seq_var.get().strip()

        if mode == "mouse":
            prepare_indices(seq_text)         # 校验
        else:
            prepare_keys(seq_text, raw=False)  # 校验

        values: dict = {"mode": mode, "seq": seq_text,
                        "points": read_points(), "auto_detect": bool(auto_var.get())}
        for field in ("interval", "hold", "delay", "loop_gap"):
            raw = fields[field].get().strip() or "0"
            try:
                value = float(raw)
            except ValueError:
                raise ValueError(f"「{FIELD_LABELS[field]}」请填数字") from None
            if value < 0:
                raise ValueError(f"「{FIELD_LABELS[field]}」不能为负数")
            values[field] = value

        raw_loops = fields["loops"].get().strip() or "0"
        try:
            loops = int(raw_loops)
        except ValueError:
            raise ValueError("「循环次数」请填整数") from None
        if loops < 0:
            raise ValueError("「循环次数」不能为负数")
        values["loops"] = loops
        return values

    def apply_values(params: dict):
        state["loading"] = True
        try:
            if "mode" in params and params["mode"] in ("keyboard", "mouse"):
                mode_var.set(params["mode"])
            if "seq" in params:
                seq_var.set(str(params["seq"]))
            for field in ("interval", "hold", "delay", "loop_gap", "loops"):
                if field in params:
                    fields[field].set(fmt_number(params[field]))
            if "auto_detect" in params:
                auto_var.set(bool(params["auto_detect"]))

            points = _clean_points(params.get("points"))
            for i in range(CHORD_COUNT):
                xs, ys = point_vars[i]
                if i < len(points) and points[i] != [0, 0]:
                    xs.set(str(points[i][0]))
                    ys.set(str(points[i][1]))
                else:
                    xs.set("")
                    ys.set("")
        finally:
            state["loading"] = False
        state["dirty"] = False
        update_mode_ui()
        update_preset_info()

    def refresh_combo(select: str = ""):
        names = list(presets.keys())
        combo["values"] = names
        state["loading"] = True
        try:
            if select and select in presets:
                preset_var.set(select)
                state["name"] = select
            elif not names:
                preset_var.set("")
                state["name"] = ""
        finally:
            state["loading"] = False
        update_preset_info()

    def on_preset_selected(_event=None):
        name = preset_var.get()
        if not name or name not in presets:
            return
        if state["dirty"] and state["name"] and state["name"] != name:
            if messagebox.askyesno(
                "未保存的修改",
                f"配置「{state['name']}」有未保存的修改，切换会丢失。\n要先保存吗？",
                parent=root,
            ):
                do_save()
        state["name"] = name
        apply_values(presets[name])
        status.set(f"已载入配置「{name}」")

    def persist(name: str) -> bool:
        try:
            params = read_fields()
        except ValueError as exc:
            messagebox.showerror("参数错误", str(exc), parent=root)
            return False

        presets[name] = params
        try:
            save_config(presets, last=name)
        except OSError as exc:
            messagebox.showerror("保存失败", f"无法写入配置文件：\n{exc}", parent=root)
            return False

        state["name"] = name
        state["dirty"] = False
        combo["values"] = list(presets.keys())
        state["loading"] = True
        try:
            preset_var.set(name)
        finally:
            state["loading"] = False
        update_preset_info()
        status.set(f"已保存配置「{name}」")
        return True

    def do_save():
        name = state["name"] or ""
        if not name:
            do_save_as()
            return
        persist(name)

    def do_save_as():
        name = simpledialog.askstring("保存配置", "给这个配置起个名字：", parent=root)
        if name is None:
            return
        name = name.strip()
        if not name:
            return
        if name in presets and name != state["name"]:
            if not messagebox.askyesno("覆盖确认",
                                       f"配置「{name}」已存在，要覆盖吗？", parent=root):
                return
        persist(name)

    def do_delete():
        name = state["name"]
        if not name:
            messagebox.showinfo("提示", "还没有选中任何配置。", parent=root)
            return
        if not messagebox.askyesno("删除确认",
                                   f"确定删除配置「{name}」？", parent=root):
            return
        presets.pop(name, None)
        try:
            save_config(presets, last="")
        except OSError as exc:
            messagebox.showerror("删除失败", str(exc), parent=root)
            return
        state["name"] = ""
        state["dirty"] = False
        combo["values"] = list(presets.keys())
        state["loading"] = True
        try:
            preset_var.set("")
        finally:
            state["loading"] = False
        update_preset_info()
        status.set(f"已删除配置「{name}」")

    # ---- 坐标拾取与识别 ----
    def fill_points(points: list[tuple[int, int]] | list[list[int]]):
        state["loading"] = True
        try:
            for i in range(CHORD_COUNT):
                xs, ys = point_vars[i]
                if i < len(points):
                    xs.set(str(points[i][0]))
                    ys.set(str(points[i][1]))
                else:
                    xs.set("")
                    ys.set("")
        finally:
            state["loading"] = False
        state["dirty"] = True
        update_preset_info()

    def countdown_then(seconds: int, action, label: str):
        if seconds <= 0:
            action()
            return
        status.set(f"{label}（{seconds}）")
        root.after(1000, lambda: countdown_then(seconds - 1, action, label))

    def pick_point(index: int):
        name = CHORD_NAMES[index]

        def grab_now():
            x, y = kbd_input.cursor_pos()
            xs, ys = point_vars[index]
            state["loading"] = True
            try:
                xs.set(str(x))
                ys.set(str(y))
            finally:
                state["loading"] = False
            state["dirty"] = True
            update_preset_info()
            status.set(f"已记录 {index + 1}{name}：(x={x}, y={y})")

        countdown_then(3, grab_now, f"把鼠标移到 {index + 1} {name} 上，别点击")

    def do_detect():
        if not HAS_SCAN:
            messagebox.showerror(
                "无法识别",
                "缺少识别组件（opencv / pillow）。\n"
                "可以在命令行执行：pip install opencv-python-headless pillow\n"
                "或者用每行的“拾取”按钮手动记录 7 个位置。",
                parent=root,
            )
            return

        def run_scan():
            status.set("正在识别…")
            root.update_idletasks()
            try:
                points = screen_scan.detect_chords(CHORD_COUNT)
            except Exception as exc:  # noqa: BLE001
                messagebox.showerror("识别失败", str(exc), parent=root)
                status.set("识别失败")
                return
            fill_points(points)
            coords = " ".join(f"{i + 1}({x},{y})" for i, (x, y) in enumerate(points))
            status.set(f"已识别 7 个按钮：{coords}")

        countdown_then(3, run_scan, "3 秒后截屏识别，请让游戏画面露出来")

    # ---- 启动/停止 ----
    def set_status(msg: str):
        root.after(0, lambda: status.set(msg))

    def reset_buttons():
        btn_start.config(state="normal")
        btn_stop.config(state="disabled")

    def do_start():
        engine = state["engine"]
        if engine is not None and engine.is_alive():
            return

        try:
            config = read_fields()
            mode = config["mode"]
            if mode == "mouse":
                steps = prepare_indices(config["seq"])
                points = list(config["points"])
                missing = [i + 1 for i, p in enumerate(points) if p == [0, 0]]
                auto_detect = bool(config["auto_detect"]) or bool(missing)
                if not auto_detect and missing:
                    raise ValueError(
                        "还缺第 " + "、".join(str(i) for i in missing)
                        + " 个按钮坐标：请点“自动识别位置”，或用每行的“拾取”手动记录"
                    )
            else:
                steps = prepare_keys(config["seq"], raw=False)
                points = []
                auto_detect = False
        except ValueError as exc:
            messagebox.showerror("参数错误", str(exc), parent=root)
            return

        engine = Engine(
            steps,
            mode=mode,
            points=points,
            auto_detect=auto_detect,
            interval=config["interval"],
            loops=config["loops"],
            hold=config["hold"],
            delay=config["delay"],
            loop_gap=config["loop_gap"],
            log=set_status,
            on_done=lambda: root.after(0, reset_buttons),
        )
        state["engine"] = engine
        btn_start.config(state="disabled")
        btn_stop.config(state="normal")
        engine.start()

    def do_stop():
        engine = state["engine"]
        if engine is not None:
            engine.stop()

    def on_close():
        if state["engine"] is not None:
            state["engine"].stop()
        root.destroy()

    btn_save.config(command=do_save)
    btn_saveas.config(command=do_save_as)
    btn_del.config(command=do_delete)
    combo.bind("<<ComboboxSelected>>", on_preset_selected)
    btn_start.config(command=do_start)
    btn_stop.config(command=do_stop)
    btn_detect.config(command=do_detect)
    root.protocol("WM_DELETE_WINDOW", on_close)

    # ---- 初始化显示 ----
    update_mode_ui()
    refresh_combo()
    if last_name and last_name in presets:
        state["name"] = last_name
        apply_values(presets[last_name])
        state["loading"] = True
        try:
            preset_var.set(last_name)
        finally:
            state["loading"] = False
        update_preset_info()
        status.set(f"已载入上次使用的配置「{last_name}」")
    elif presets:
        status.set(f"已有 {len(presets)} 个配置，从上方下拉框选择")
    else:
        status.set("首次使用：选好演奏方式、填好参数后点“保存”即可创建配置")

    if not HAS_SCAN:
        status.set(status.get() + "（未安装识别组件，鼠标模式请手动拾取）")

    root.mainloop()
    return 0


# --------------------------------------------------------------------------- #
def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:                     # 双击运行 → 图形界面
        return run_gui()
    args = build_parser().parse_args(argv)
    if args.gui:
        return run_gui()
    return run_cli(args)


if __name__ == "__main__":
    raise SystemExit(main())
