"""
Local Windows keyboard bridge for tiklive webhook actions.

Listens on http://127.0.0.1:8787 (localhost only) and translates webhook
requests into real Windows keyboard presses via SendInput scan codes so
they work in both regular apps and games.

Examples:
  POST http://127.0.0.1:8787/key
  Body: {"key": "w", "hold": 0.3, "count": 1}

  GET  http://127.0.0.1:8787/key?key=w&hold=0.3
  GET  http://127.0.0.1:8787/health
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import math
import os
import queue
import random
import re
import struct
import subprocess
import tempfile
import threading
import time
import tkinter as tk
from urllib.parse import parse_qs, urlparse
import wave
import winsound

HOST = "127.0.0.1"
PORT = 8787
DEFAULT_HOLD = 0.15
DEFAULT_GAP = 0.08
MAX_HOLD = 10.0
MIN_HOLD = 0.02
MAX_COUNT = 10
MAX_DELAY = 30.0
TEST_VIEWERS = {"test user", "test_user"}

# --- Windows SendInput structs (x64-safe union sizing) ---

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008
MAPVK_VK_TO_VSC = 0

SPIN_TICK = 0.008
MAX_SPIN_DURATION = 10.0
MIN_SPIN_DURATION = 0.1
DEFAULT_SPIN_DURATION = 1.5
DEFAULT_SPIN_SPEED = 35
MAX_SPIN_SPEED = 300

MOUSE_BUTTONS: dict[str, tuple[int, int]] = {
    "lclick": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "rclick": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "mclick": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}

MOUSE_ALIASES: dict[str, str] = {
    "leftclick": "lclick",
    "mouseleft": "lclick",
    "lmouse": "lclick",
    "lmb": "lclick",
    "rightclick": "rclick",
    "mouseright": "rclick",
    "rmouse": "rclick",
    "rmb": "rclick",
    "middleclick": "mclick",
    "mousemiddle": "mclick",
    "mmouse": "mclick",
    "mmb": "mclick",
    "helicopter": "spin",
    "helicopterspin": "spin",
    "spinright": "spin",
    "spinleft": "spin_left",
}

SPECIAL_ACTIONS = set(MOUSE_BUTTONS.keys()) | {"spin", "spin_left"}

# --- Win32 window styles for topmost click-through flashbang overlay ---

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
HWND_TOPMOST = -1
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

FLASH_QUEUE: queue.Queue[dict[str, object]] = queue.Queue()
MAX_FLASH_QUEUE = 20
FLASH_GAP_SEC = 0.15
FLASH_THREAD_STARTED = False

# --- Low-level input freeze (WH_KEYBOARD_LL / WH_MOUSE_LL) ---

WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
LLKHF_INJECTED = 0x0010
LLMHF_INJECTED = 0x0001
WM_QUIT = 0x0012
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_F12 = 0x7B
MAX_FREEZE_DURATION = 30.0
MIN_FREEZE_DURATION = 0.2
MAX_FREEZE_STACK = 60.0
LRESULT = ctypes.c_ssize_t

FREEZE_LOCK = threading.Lock()
FREEZE_STATE: dict[str, object] = {
    "kb_until": 0.0,
    "mouse_until": 0.0,
    "banner": True,
    "label": "",
    "active": False,
}
FREEZE_HOOK_THREAD: threading.Thread | None = None
FREEZE_THREAD_ID = 0

SAFE_EXE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ -]{0,95}\.exe$", re.IGNORECASE)
PROTECTED_PROCESSES = {
    "system",
    "idle",
    "smss.exe",
    "csrss.exe",
    "wininit.exe",
    "winlogon.exe",
    "services.exe",
    "lsass.exe",
    "svchost.exe",
    "dwm.exe",
    "explorer.exe",
    "taskmgr.exe",
    "conhost.exe",
    "cmd.exe",
    "powershell.exe",
    "pwsh.exe",
    "windowsterminal.exe",
    "python.exe",
    "pythonw.exe",
    "bun.exe",
    "node.exe",
}
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.QueryFullProcessImageNameW.argtypes = (
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
)
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
FLASH_THREAD_LOCK = threading.Lock()
FLASH_WAV_PATH = os.path.join(tempfile.gettempdir(), "tiklive_flashbang.wav")
FLASH_AUDIO_LOCK = threading.Lock()


def is_light_hex(color: str) -> bool:
    clean = color.lstrip("#")
    if len(clean) == 3:
        clean = "".join(c * 2 for c in clean)
    if len(clean) != 6:
        return True
    try:
        r = int(clean[0:2], 16)
        g = int(clean[2:4], 16)
        b = int(clean[4:6], 16)
    except ValueError:
        return True
    return (r * 299 + g * 587 + b * 114) / 1000 > 150


def safe_hex_color(raw: object) -> str:
    text = str(raw or "#ffffff").strip()
    clean = text.lstrip("#")
    if len(clean) in (3, 6) and all(c in "0123456789abcdefABCDEF" for c in clean):
        return f"#{clean}"
    return "#ffffff"


def play_flashbang_wav(hold_sec: float, fade_sec: float, volume: float) -> None:
    if volume <= 0:
        return
    try:
        sample_rate = 22050
        total = max(0.8, min(12.0, hold_sec + fade_sec))
        n_samples = int(sample_rate * total)
        bang_len = int(sample_rate * 0.42)
        lp = 0.0
        frames = bytearray(n_samples * 2)
        rng = random.Random()
        for i in range(n_samples):
            t = i / sample_rate
            sample = 0.0
            # Short low-pass filtered noise burst ("bang")
            if i < bang_len:
                env = (1.0 - i / bang_len) ** 2.1
                white = rng.uniform(-1.0, 1.0)
                cutoff = 0.35 * (1.0 - 0.85 * (i / bang_len)) + 0.04
                lp += cutoff * (white - lp)
                sample += lp * env * 1.4
            # High-pitched tinnitus ear-ring whine
            if t < 0.04:
                r_env = t / 0.04
            else:
                r_env = max(0.0, 1.0 - (t - 0.04) / max(0.1, total - 0.04)) ** 1.8
            sample += math.sin(2.0 * math.pi * 4100.0 * t) * r_env * 0.22
            val = max(-1.0, min(1.0, sample * volume))
            struct.pack_into("<h", frames, i * 2, int(val * 32767))

        with FLASH_AUDIO_LOCK:
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sample_rate)
                wf.writeframes(bytes(frames))
            with open(FLASH_WAV_PATH, "wb") as f:
                f.write(buf.getvalue())
            winsound.PlaySound(FLASH_WAV_PATH, winsound.SND_FILENAME | winsound.SND_ASYNC)
    except Exception as exc:
        print(f"flashbang sound error: {exc}", flush=True)


def _apply_clickthrough(hwnd: int) -> None:
    try:
        ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        ex_style |= WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex_style)
        user32.SetWindowPos(
            hwnd,
            HWND_TOPMOST,
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
        )
    except Exception as exc:
        print(f"flashbang click-through warning: {exc}", flush=True)


def _flash_gui_loop() -> None:
    root = tk.Tk()
    root.withdraw()

    win = tk.Toplevel(root)
    win.overrideredirect(True)
    win.attributes("-topmost", True)
    win.attributes("-alpha", 0.0)
    win.configure(bg="#ffffff")
    label = tk.Label(
        win,
        text="",
        bg="#ffffff",
        fg="#111111",
        font=("Segoe UI", 42, "bold"),
        wraplength=1200,
        justify="center",
    )
    label.pack(expand=True, fill="both")
    win.withdraw()

    banner = tk.Toplevel(root)
    banner.overrideredirect(True)
    banner.attributes("-topmost", True)
    banner.attributes("-alpha", 0.92)
    banner.configure(bg="#b91c1c")
    banner_label = tk.Label(
        banner,
        text="",
        bg="#b91c1c",
        fg="#ffffff",
        font=("Segoe UI", 14, "bold"),
        padx=18,
        pady=8,
    )
    banner_label.pack()
    banner.withdraw()
    banner_ready = {"done": False, "shown": False}

    state: dict[str, object] = {
        "active": False,
        "hold_end": 0.0,
        "fade_end": 0.0,
        "fade_dur": 2.5,
        "next_allowed_at": 0.0,
        "hwnd_ready": False,
    }

    def start_flash(cfg: dict[str, object]) -> None:
        color = str(cfg["color"])
        hold_sec = float(cfg["hold"])
        fade_sec = float(cfg["fade"])
        text = str(cfg["text"])
        sound = bool(cfg["sound"])
        volume = float(cfg["volume"])
        screen = str(cfg.get("screen") or "all").strip().lower()

        vx, vy, vw, vh = resolve_monitor_rect(screen, root)

        fg = "#111111" if is_light_hex(color) else "#ffffff"
        win.geometry(f"{vw}x{vh}+{vx}+{vy}")
        win.configure(bg=color)
        label.configure(bg=color, fg=fg, text=text, wraplength=max(400, int(vw * 0.75)))
        win.deiconify()
        win.update_idletasks()
        if not state["hwnd_ready"]:
            hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
            _apply_clickthrough(hwnd)
            state["hwnd_ready"] = True
        hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
        user32.SetWindowPos(
            hwnd,
            HWND_TOPMOST,
            vx,
            vy,
            vw,
            vh,
            SWP_NOACTIVATE,
        )
        win.attributes("-alpha", 1.0)
        win.attributes("-topmost", True)
        now = time.monotonic()
        state["active"] = True
        state["hold_end"] = now + hold_sec
        state["fade_end"] = now + hold_sec + fade_sec
        state["fade_dur"] = max(0.1, fade_sec)

        if sound:
            threading.Thread(
                target=play_flashbang_wav,
                args=(hold_sec, fade_sec, volume),
                daemon=True,
            ).start()

    def tick() -> None:
        now = time.monotonic()
        if state["active"]:
            hold_end = float(state["hold_end"])
            fade_end = float(state["fade_end"])
            if now >= fade_end:
                win.attributes("-alpha", 0.0)
                win.withdraw()
                state["active"] = False
                state["next_allowed_at"] = now + FLASH_GAP_SEC
            elif now > hold_end:
                remaining = fade_end - now
                alpha = max(0.0, min(1.0, remaining / float(state["fade_dur"])))
                # Smooth ease-out curve
                win.attributes("-alpha", alpha ** 1.35)
        elif now >= float(state["next_allowed_at"]):
            try:
                next_cfg = FLASH_QUEUE.get_nowait()
            except queue.Empty:
                next_cfg = None
            if next_cfg is not None:
                start_flash(next_cfg)

        # Update freeze countdown badge
        with FREEZE_LOCK:
            kb_left = max(0.0, float(FREEZE_STATE["kb_until"]) - now)
            mouse_left = max(0.0, float(FREEZE_STATE["mouse_until"]) - now)
            show_banner = bool(FREEZE_STATE["banner"])
            note = str(FREEZE_STATE["label"])
        max_left = max(kb_left, mouse_left)
        if max_left > 0 and show_banner:
            if kb_left > 0 and mouse_left > 0:
                what = "INPUT FROZEN"
            elif kb_left > 0:
                what = "KEYBOARD FROZEN"
            else:
                what = "MOUSE FROZEN"
            by_part = f" by {note}" if note else ""
            banner_label.configure(text=f"{what}{by_part} · {max_left:.1f}s  (Ctrl+Alt+F12 to unlock)")
            if not banner_ready["shown"]:
                banner.update_idletasks()
                monitors = list_monitors()
                primary = next((m for m in monitors if m["primary"]), monitors[0] if monitors else None)
                px = int(primary["x"]) if primary else 0
                py = int(primary["y"]) if primary else 0
                pw = int(primary["width"]) if primary else root.winfo_screenwidth()
                bw = banner.winfo_reqwidth()
                bx = px + max(0, (pw - bw) // 2)
                by = py + 24
                banner.geometry(f"+{bx}+{by}")
                banner.deiconify()
                banner.update_idletasks()
                bhwnd = user32.GetParent(banner.winfo_id()) or banner.winfo_id()
                if not banner_ready["done"]:
                    _apply_clickthrough(bhwnd)
                    banner_ready["done"] = True
                user32.SetWindowPos(bhwnd, HWND_TOPMOST, bx, by, 0, 0, SWP_NOSIZE | SWP_NOACTIVATE)
                banner_ready["shown"] = True
            else:
                banner.update_idletasks()
                monitors = list_monitors()
                primary = next((m for m in monitors if m["primary"]), monitors[0] if monitors else None)
                px = int(primary["x"]) if primary else 0
                py = int(primary["y"]) if primary else 0
                pw = int(primary["width"]) if primary else root.winfo_screenwidth()
                bw = banner.winfo_reqwidth()
                bx = px + max(0, (pw - bw) // 2)
                by = py + 24
                banner.geometry(f"+{bx}+{by}")
        elif banner_ready["shown"]:
            banner.withdraw()
            banner_ready["shown"] = False

        root.after(16, tick)

    root.after(16, tick)
    root.mainloop()


def ensure_flash_thread() -> None:
    global FLASH_THREAD_STARTED
    with FLASH_THREAD_LOCK:
        if not FLASH_THREAD_STARTED:
            threading.Thread(target=_flash_gui_loop, daemon=True).start()
            FLASH_THREAD_STARTED = True


def trigger_pc_flashbang(cfg: dict[str, object]) -> int:
    ensure_flash_thread()
    if FLASH_QUEUE.qsize() >= MAX_FLASH_QUEUE:
        return -1
    FLASH_QUEUE.put(cfg)
    return FLASH_QUEUE.qsize()

ULONG_PTR = wintypes.WPARAM


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [
        ("type", wintypes.DWORD),
        ("u", _INPUT_UNION),
    ]


user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.SendInput.restype = wintypes.UINT
user32.MapVirtualKeyW.argtypes = (wintypes.UINT, wintypes.UINT)
user32.MapVirtualKeyW.restype = wintypes.UINT
user32.GetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int)
user32.GetWindowLongW.restype = wintypes.LONG
user32.SetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int, wintypes.LONG)
user32.SetWindowLongW.restype = wintypes.LONG
user32.SetWindowPos.argtypes = (
    wintypes.HWND,
    wintypes.HWND,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.UINT,
)
user32.SetWindowPos.restype = wintypes.BOOL
user32.GetParent.argtypes = (wintypes.HWND,)
user32.GetParent.restype = wintypes.HWND
user32.GetSystemMetrics.argtypes = (ctypes.c_int,)
user32.GetSystemMetrics.restype = ctypes.c_int

MONITORINFOF_PRIMARY = 1


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


_MONITORENUMPROC = ctypes.WINFUNCTYPE(
    wintypes.BOOL,
    wintypes.HMONITOR,
    wintypes.HDC,
    ctypes.POINTER(wintypes.RECT),
    wintypes.LPARAM,
)
user32.EnumDisplayMonitors.argtypes = (
    wintypes.HDC,
    ctypes.POINTER(wintypes.RECT),
    _MONITORENUMPROC,
    wintypes.LPARAM,
)
user32.EnumDisplayMonitors.restype = wintypes.BOOL
user32.GetMonitorInfoW.argtypes = (wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO))
user32.GetMonitorInfoW.restype = wintypes.BOOL
user32.GetForegroundWindow.argtypes = ()
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.IsWindowVisible.argtypes = (wintypes.HWND,)
user32.IsWindowVisible.restype = wintypes.BOOL
user32.GetWindowTextLengthW.argtypes = (wintypes.HWND,)
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
user32.GetWindowTextW.restype = ctypes.c_int
_WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = (_WNDENUMPROC, wintypes.LPARAM)
user32.EnumWindows.restype = wintypes.BOOL


class _KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


_HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
user32.SetWindowsHookExW.argtypes = (ctypes.c_int, _HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD)
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.UnhookWindowsHookEx.argtypes = (wintypes.HHOOK,)
user32.UnhookWindowsHookEx.restype = wintypes.BOOL
user32.CallNextHookEx.argtypes = (wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
user32.CallNextHookEx.restype = LRESULT
user32.PeekMessageW.argtypes = (
    ctypes.POINTER(wintypes.MSG),
    wintypes.HWND,
    wintypes.UINT,
    wintypes.UINT,
    wintypes.UINT,
)
user32.PeekMessageW.restype = wintypes.BOOL
user32.TranslateMessage.argtypes = (ctypes.POINTER(wintypes.MSG),)
user32.TranslateMessage.restype = wintypes.BOOL
user32.DispatchMessageW.argtypes = (ctypes.POINTER(wintypes.MSG),)
user32.DispatchMessageW.restype = LRESULT
user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.BlockInput.argtypes = (wintypes.BOOL,)
user32.BlockInput.restype = wintypes.BOOL


def _unlock_hotkey_down() -> bool:
    return (
        (user32.GetAsyncKeyState(VK_CONTROL) & 0x8000) != 0
        and (user32.GetAsyncKeyState(VK_MENU) & 0x8000) != 0
        and (user32.GetAsyncKeyState(VK_F12) & 0x8000) != 0
    )


def clear_freeze(reason: str = "manual") -> None:
    with FREEZE_LOCK:
        was_active = (
            float(FREEZE_STATE["kb_until"]) > 0 or float(FREEZE_STATE["mouse_until"]) > 0
        )
        FREEZE_STATE["kb_until"] = 0.0
        FREEZE_STATE["mouse_until"] = 0.0
        FREEZE_STATE["label"] = ""
    if was_active:
        stamp = datetime.now().strftime("%H:%M:%S")
        print(f"[{stamp}] UNFREEZE ({reason})", flush=True)


def _freeze_hook_loop() -> None:
    def kb_proc(n_code: int, w_param: int, l_param: int) -> int:
        if n_code >= 0:
            now = time.monotonic()
            with FREEZE_LOCK:
                kb_until = float(FREEZE_STATE["kb_until"])
            if now < kb_until:
                data = ctypes.cast(l_param, ctypes.POINTER(_KBDLLHOOKSTRUCT)).contents
                # Never block injected events from tiklive itself (e.g. Press W / Helicopter Spin)
                if data.flags & LLKHF_INJECTED:
                    return user32.CallNextHookEx(None, n_code, w_param, l_param)
                # Always allow the emergency unlock hotkey
                if data.vkCode in (VK_CONTROL, VK_MENU, 0xA2, 0xA3, 0xA4, 0xA5):
                    return user32.CallNextHookEx(None, n_code, w_param, l_param)
                if data.vkCode == VK_F12 and (
                    (user32.GetAsyncKeyState(VK_CONTROL) & 0x8000) != 0
                    and (user32.GetAsyncKeyState(VK_MENU) & 0x8000) != 0
                ):
                    clear_freeze("hotkey Ctrl+Alt+F12")
                    return 1
                return 1
        return user32.CallNextHookEx(None, n_code, w_param, l_param)

    def mouse_proc(n_code: int, w_param: int, l_param: int) -> int:
        if n_code >= 0:
            now = time.monotonic()
            with FREEZE_LOCK:
                mouse_until = float(FREEZE_STATE["mouse_until"])
            if now < mouse_until:
                data = ctypes.cast(l_param, ctypes.POINTER(_MSLLHOOKSTRUCT)).contents
                # Let injected mouse moves/clicks (e.g. Helicopter Spin) keep working
                if data.flags & LLMHF_INJECTED:
                    return user32.CallNextHookEx(None, n_code, w_param, l_param)
                return 1
        return user32.CallNextHookEx(None, n_code, w_param, l_param)

    kb_cb = _HOOKPROC(kb_proc)
    mouse_cb = _HOOKPROC(mouse_proc)
    kb_hook = None
    mouse_hook = None
    msg = wintypes.MSG()

    try:
        kb_hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, kb_cb, None, 0)
        mouse_hook = user32.SetWindowsHookExW(WH_MOUSE_LL, mouse_cb, None, 0)
        if not kb_hook or not mouse_hook:
            err = ctypes.get_last_error()
            print(f"freeze hook warning: kb={bool(kb_hook)} mouse={bool(mouse_hook)} winerror={err}", flush=True)

        while True:
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                if msg.message == WM_QUIT:
                    return
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))

            now = time.monotonic()
            with FREEZE_LOCK:
                kb_until = float(FREEZE_STATE["kb_until"])
                mouse_until = float(FREEZE_STATE["mouse_until"])
                if kb_until > 0 and now >= kb_until:
                    FREEZE_STATE["kb_until"] = 0.0
                    kb_until = 0.0
                if mouse_until > 0 and now >= mouse_until:
                    FREEZE_STATE["mouse_until"] = 0.0
                    mouse_until = 0.0
                active = kb_until > 0 or mouse_until > 0
                if not active:
                    FREEZE_STATE["label"] = ""
                    FREEZE_STATE["active"] = False
                    break

            if _unlock_hotkey_down():
                clear_freeze("hotkey Ctrl+Alt+F12")
                break

            time.sleep(0.01)
    finally:
        if kb_hook:
            user32.UnhookWindowsHookEx(kb_hook)
        if mouse_hook:
            user32.UnhookWindowsHookEx(mouse_hook)
        with FREEZE_LOCK:
            FREEZE_STATE["active"] = False
            if float(FREEZE_STATE["kb_until"]) <= time.monotonic():
                FREEZE_STATE["kb_until"] = 0.0
            if float(FREEZE_STATE["mouse_until"]) <= time.monotonic():
                FREEZE_STATE["mouse_until"] = 0.0


def start_freeze(mode: str, duration: float, banner: bool, delay: float, note: str) -> None:
    global FREEZE_HOOK_THREAD
    stamp = datetime.now().strftime("%H:%M:%S")
    suffix = f" ({note})" if note else ""
    if delay > 0:
        print(f"[{stamp}] waiting {delay:.1f}s before freeze {mode} {duration:.1f}s{suffix}", flush=True)
        time.sleep(delay)
        stamp = datetime.now().strftime("%H:%M:%S")

    if banner:
        ensure_flash_thread()

    now = time.monotonic()
    with FREEZE_LOCK:
        if mode in ("both", "keyboard"):
            base = max(now, float(FREEZE_STATE["kb_until"]))
            FREEZE_STATE["kb_until"] = min(now + MAX_FREEZE_STACK, base + duration)
        if mode in ("both", "mouse"):
            base = max(now, float(FREEZE_STATE["mouse_until"]))
            FREEZE_STATE["mouse_until"] = min(now + MAX_FREEZE_STACK, base + duration)
        FREEZE_STATE["banner"] = banner
        FREEZE_STATE["label"] = note
        need_thread = not bool(FREEZE_STATE["active"])
        if need_thread:
            FREEZE_STATE["active"] = True
            FREEZE_HOOK_THREAD = threading.Thread(target=_freeze_hook_loop, daemon=True)
            FREEZE_HOOK_THREAD.start()
        kb_rem = max(0.0, float(FREEZE_STATE["kb_until"]) - now)
        ms_rem = max(0.0, float(FREEZE_STATE["mouse_until"]) - now)

    print(
        f"[{stamp}] FREEZE mode={mode} +{duration:.1f}s (kb={kb_rem:.1f}s mouse={ms_rem:.1f}s){suffix}",
        flush=True,
    )


def list_windowed_processes() -> list[dict[str, object]]:
    by_exe: dict[str, dict[str, object]] = {}

    def callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title:
            return True
        pid_val = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_val))
        pid = int(pid_val.value)
        if pid <= 4 or pid == os.getpid():
            return True
        exe = get_process_image_name(pid)
        if not exe:
            return True
        low = exe.lower()
        if low in PROTECTED_PROCESSES:
            return True
        if low not in by_exe:
            by_exe[low] = {"exe": exe, "title": title, "pid": pid}
        return True

    user32.EnumWindows(_WNDENUMPROC(callback), 0)
    return sorted(by_exe.values(), key=lambda p: str(p["exe"]).lower())


def get_process_image_name(pid: int) -> str:
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value)
        return ""
    finally:
        kernel32.CloseHandle(handle)


def normalize_target_exe(raw: object) -> str:
    text = str(raw or "").strip()
    if not text:
        raise ValueError("Missing process name (for example: BloodStrike.exe)")
    if text.lower() in ("foreground", "active", "current"):
        return "foreground"
    if not text.lower().endswith(".exe"):
        text = f"{text}.exe"
    if not SAFE_EXE_RE.match(text):
        raise ValueError(f"Invalid process name: {text}")
    if text.lower() in PROTECTED_PROCESSES:
        raise ValueError(f"Refusing to kill protected process: {text}")
    return text


def run_taskkill(target: str, force: bool, delay: float, note: str) -> None:
    stamp = datetime.now().strftime("%H:%M:%S")
    suffix = f" ({note})" if note else ""
    if delay > 0:
        print(f"[{stamp}] waiting {delay:.1f}s before taskkill {target}{suffix}", flush=True)
        time.sleep(delay)
        stamp = datetime.now().strftime("%H:%M:%S")

    if target == "foreground":
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            print(f"[{stamp}] taskkill skipped: no active window", flush=True)
            return
        pid_val = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_val))
        pid = int(pid_val.value)
        if pid <= 4 or pid == os.getpid():
            print(f"[{stamp}] taskkill skipped: protected PID {pid}", flush=True)
            return
        exe_name = get_process_image_name(pid)
        if exe_name.lower() in PROTECTED_PROCESSES:
            print(f"[{stamp}] taskkill refused: active window is protected ({exe_name})", flush=True)
            return
        cmd = ["taskkill", "/PID", str(pid)]
        label = f"PID {pid} ({exe_name or 'unknown'})"
    else:
        cmd = ["taskkill", "/IM", target]
        label = target

    if force:
        cmd.append("/F")

    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=8, shell=False)
        out = (res.stdout or res.stderr or "").strip().splitlines()
        msg = out[0] if out else f"exit={res.returncode}"
        print(f"[{stamp}] taskkill {label}{' /F' if force else ''} -> {msg}{suffix}", flush=True)
    except Exception as exc:
        print(f"[{stamp}] taskkill {label} error: {exc}", flush=True)


def list_monitors() -> list[dict[str, object]]:
    found: list[dict[str, object]] = []

    def callback(hmon: int, _hdc: int, _lprect: object, _lparam: int) -> bool:
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            r = info.rcMonitor
            found.append(
                {
                    "x": r.left,
                    "y": r.top,
                    "width": r.right - r.left,
                    "height": r.bottom - r.top,
                    "primary": bool(info.dwFlags & MONITORINFOF_PRIMARY),
                }
            )
        return True

    user32.EnumDisplayMonitors(None, None, _MONITORENUMPROC(callback), 0)
    # Sort left-to-right, then top-to-bottom so Monitor 1, 2, 3 match physical layout.
    found.sort(key=lambda m: (int(m["x"]), int(m["y"])))
    for idx, m in enumerate(found, start=1):
        m["index"] = idx
    return found


def resolve_monitor_rect(screen: str, root: tk.Tk) -> tuple[int, int, int, int]:
    if screen == "all":
        vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
        vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        vw = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN) or root.winfo_screenwidth()
        vh = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN) or root.winfo_screenheight()
        return vx, vy, vw, vh

    monitors = list_monitors()
    chosen: dict[str, object] | None = None
    if screen == "primary":
        chosen = next((m for m in monitors if m["primary"]), None)
    else:
        try:
            idx = int(screen)
            chosen = next((m for m in monitors if m["index"] == idx), None)
        except ValueError:
            chosen = None
    if chosen is None and monitors:
        chosen = next((m for m in monitors if m["primary"]), monitors[0])
    if chosen is not None:
        return int(chosen["x"]), int(chosen["y"]), int(chosen["width"]), int(chosen["height"])
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()

# Virtual-key codes for supported key names.
VK_MAP: dict[str, tuple[int, bool]] = {
    **{chr(c): (c - 32, False) for c in range(ord("a"), ord("z") + 1)},
    **{str(d): (ord(str(d)), False) for d in range(10)},
    "space": (0x20, False),
    "enter": (0x0D, False),
    "return": (0x0D, False),
    "tab": (0x09, False),
    "esc": (0x1B, False),
    "escape": (0x1B, False),
    "backspace": (0x08, False),
    "shift": (0x10, False),
    "lshift": (0xA0, False),
    "rshift": (0xA1, True),
    "ctrl": (0x11, False),
    "control": (0x11, False),
    "lctrl": (0xA2, False),
    "rctrl": (0xA3, True),
    "alt": (0x12, False),
    "lalt": (0xA4, False),
    "ralt": (0xA5, True),
    "win": (0x5B, True),
    "meta": (0x5B, True),
    "super": (0x5B, True),
    "capslock": (0x14, False),
    "up": (0x26, True),
    "down": (0x28, True),
    "left": (0x25, True),
    "right": (0x27, True),
    "insert": (0x2D, True),
    "delete": (0x2E, True),
    "home": (0x24, True),
    "end": (0x23, True),
    "pageup": (0x21, True),
    "pagedown": (0x22, True),
    **{f"f{i}": (0x6F + i, False) for i in range(1, 13)},
    "-": (0xBD, False),
    "minus": (0xBD, False),
    "=": (0xBB, False),
    "+": (0xBB, False),
    "plus": (0xBB, False),
    "[": (0xDB, False),
    "bracketleft": (0xDB, False),
    "]": (0xDD, False),
    "bracketright": (0xDD, False),
    ";": (0xBA, False),
    "semicolon": (0xBA, False),
    "'": (0xDE, False),
    "quote": (0xDE, False),
    ",": (0xBC, False),
    "comma": (0xBC, False),
    ".": (0xBE, False),
    "period": (0xBE, False),
    "/": (0xBF, False),
    "slash": (0xBF, False),
    "\\": (0xDC, False),
    "backslash": (0xDC, False),
    "`": (0xC0, False),
    "backquote": (0xC0, False),
}

KEY_LOCK = threading.Lock()


def parse_keys(raw_key: object) -> list[str]:
    if isinstance(raw_key, list):
        names = [str(k).strip().lower() for k in raw_key if str(k).strip()]
    elif isinstance(raw_key, str):
        names = [k.strip().lower() for k in raw_key.split("+") if k.strip()]
    else:
        raise ValueError("Missing 'key' string (for example: {\"key\": \"w\"})")

    if not names:
        raise ValueError("Empty 'key'")
    normalized = [MOUSE_ALIASES.get(k, k) for k in names]
    unknown = [k for k in normalized if k not in VK_MAP and k not in SPECIAL_ACTIONS]
    if unknown:
        raise ValueError(f"Unsupported key(s): {', '.join(unknown)}")
    return normalized


def send_mouse_button(name: str, button_up: bool) -> None:
    down_flag, up_flag = MOUSE_BUTTONS[name]
    flag = up_flag if button_up else down_flag
    inp = INPUT(
        type=INPUT_MOUSE,
        mi=MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=flag, time=0, dwExtraInfo=0),
    )
    sent = user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
    if sent != 1:
        err = ctypes.get_last_error()
        raise OSError(f"SendInput mouse failed for '{name}' (winerror={err})")


def send_mouse_move(dx: int, dy: int = 0) -> None:
    inp = INPUT(
        type=INPUT_MOUSE,
        mi=MOUSEINPUT(dx=dx, dy=dy, mouseData=0, dwFlags=MOUSEEVENTF_MOVE, time=0, dwExtraInfo=0),
    )
    sent = user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
    if sent != 1:
        err = ctypes.get_last_error()
        raise OSError(f"SendInput mouse move failed (winerror={err})")


SYSTEM_COMBO_MODS = {"alt", "lalt", "ralt", "win", "meta", "super"}


def send_input_down(name: str, use_vk: bool = False) -> None:
    if name in MOUSE_BUTTONS:
        send_mouse_button(name, button_up=False)
    else:
        send_scancode(name, key_up=False, use_vk=use_vk)


def send_input_up(name: str, use_vk: bool = False) -> None:
    if name in MOUSE_BUTTONS:
        send_mouse_button(name, button_up=True)
    else:
        send_scancode(name, key_up=True, use_vk=use_vk)


def run_helicopter_spin(duration: float, speed: int) -> None:
    end_at = time.monotonic() + duration
    while time.monotonic() < end_at:
        send_mouse_move(speed, 0)
        time.sleep(SPIN_TICK)


def send_scancode(name: str, key_up: bool, use_vk: bool = False) -> None:
    vk, extended = VK_MAP[name]
    scan = user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC)
    flags = 0 if use_vk else KEYEVENTF_SCANCODE
    if extended:
        flags |= KEYEVENTF_EXTENDEDKEY
    if key_up:
        flags |= KEYEVENTF_KEYUP

    inp = INPUT(
        type=INPUT_KEYBOARD,
        ki=KEYBDINPUT(wVk=vk if use_vk else 0, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0),
    )
    sent = user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
    if sent != 1:
        err = ctypes.get_last_error()
        raise OSError(f"SendInput failed for '{name}' (winerror={err})")


def press_keys(
    keys: list[str],
    hold: float,
    count: int,
    gap: float,
    delay: float,
    mode: str,
    spin_duration: float,
    spin_speed: int,
    note: str,
) -> None:
    stamp = datetime.now().strftime("%H:%M:%S")
    sep = " -> " if mode == "sequence" else " + "
    label = sep.join(keys)
    suffix = f" ({note})" if note else ""
    if delay > 0:
        print(f"[{stamp}] waiting {delay:.1f}s before {label} x{count}{suffix}", flush=True)
        time.sleep(delay)
        stamp = datetime.now().strftime("%H:%M:%S")
    print(f"[{stamp}] press [{mode}] {label} x{count} hold={hold:.2f}s{suffix}", flush=True)
    with KEY_LOCK:
        for i in range(count):
            if mode == "sequence":
                for j, k in enumerate(keys):
                    if k in ("spin", "spin_left"):
                        dx = -abs(spin_speed) if k == "spin_left" else spin_speed
                        run_helicopter_spin(spin_duration, dx)
                    else:
                        try:
                            send_input_down(k)
                            time.sleep(hold)
                        finally:
                            try:
                                send_input_up(k)
                            except OSError as exc:
                                print(f"[{stamp}] release error: {exc}", flush=True)
                    if j < len(keys) - 1:
                        time.sleep(gap)
            else:
                spin_items = [k for k in keys if k in ("spin", "spin_left")]
                held_items = [k for k in keys if k not in ("spin", "spin_left")]
                use_vk = len(held_items) > 1 and any(k in SYSTEM_COMBO_MODS for k in held_items)
                pressed: list[str] = []
                try:
                    for idx, k in enumerate(held_items):
                        send_input_down(k, use_vk=use_vk)
                        pressed.append(k)
                        if use_vk and idx < len(held_items) - 1:
                            time.sleep(0.025)
                    if spin_items:
                        dx = -abs(spin_speed) if spin_items[0] == "spin_left" else spin_speed
                        run_helicopter_spin(spin_duration, dx)
                    else:
                        time.sleep(hold)
                finally:
                    for idx, k in enumerate(reversed(pressed)):
                        try:
                            send_input_up(k, use_vk=use_vk)
                            if use_vk and idx < len(pressed) - 1:
                                time.sleep(0.02)
                        except OSError as exc:
                            print(f"[{stamp}] release error: {exc}", flush=True)
            if i < count - 1:
                time.sleep(gap)


def clamp_float(value: object, default: float, lo: float, hi: float) -> float:
    if value is None or value == "":
        return default
    return max(lo, min(hi, float(value)))


def clamp_int(value: object, default: int, lo: int, hi: int) -> int:
    if value is None or value == "":
        return default
    return max(lo, min(hi, int(value)))


class BridgeHandler(BaseHTTPRequestHandler):
    def _send_json(self, code: int, payload: dict[str, object]) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        origin = self.headers.get("Origin") or ""
        if origin in ("http://127.0.0.1:8080", "http://localhost:8080"):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _handle_key(self, data: dict[str, object]) -> None:
        try:
            raw_key = data.get("keys") if "keys" in data else data.get("key")
            keys = parse_keys(raw_key)
            hold = clamp_float(data.get("hold"), DEFAULT_HOLD, MIN_HOLD, MAX_HOLD)
            count = clamp_int(data.get("count"), 1, 1, MAX_COUNT)
            gap = clamp_float(data.get("gap"), DEFAULT_GAP, 0.02, 2.0)
            delay = clamp_float(data.get("delay"), 0.0, 0.0, MAX_DELAY)
            test_delay = clamp_float(data.get("testDelay"), 0.0, 0.0, MAX_DELAY)
            raw_mode = str(data.get("mode") or "combo").strip().lower()
            mode = "sequence" if raw_mode in ("sequence", "seq") else "combo"
            spin_duration = clamp_float(
                data.get("spinDuration"),
                DEFAULT_SPIN_DURATION,
                MIN_SPIN_DURATION,
                MAX_SPIN_DURATION,
            )
            spin_speed = clamp_int(
                data.get("spinSpeed"),
                DEFAULT_SPIN_SPEED,
                -MAX_SPIN_SPEED,
                MAX_SPIN_SPEED,
            )
            if str(data.get("spinDir") or "").strip().lower() == "left":
                spin_speed = -abs(spin_speed)
            elif spin_speed == 0:
                spin_speed = DEFAULT_SPIN_SPEED
            dry_run = str(data.get("dryRun", "")).lower() in ("1", "true", "yes")
        except (TypeError, ValueError) as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
            return

        viewer = str(data.get("viewer") or "").strip()
        gift = str(data.get("gift") or "").strip()
        is_test = viewer.lower() in TEST_VIEWERS
        effective_delay = test_delay if (is_test and test_delay > 0) else delay
        has_spin = any(k in ("spin", "spin_left") for k in keys)
        note = " ".join(part for part in [viewer, f"sent {gift}" if gift else ""] if part)

        if dry_run:
            stamp = datetime.now().strftime("%H:%M:%S")
            print(
                f"[{stamp}] dryRun [{mode}] {'+'.join(keys)} x{count} hold={hold:.2f}s delay={effective_delay:.1f}s",
                flush=True,
            )
            resp: dict[str, object] = {
                "ok": True,
                "dryRun": True,
                "keys": keys,
                "mode": mode,
                "hold": hold,
                "count": count,
                "delay": effective_delay,
            }
            if has_spin:
                resp["spinDuration"] = spin_duration
                resp["spinSpeed"] = spin_speed
            self._send_json(200, resp)
            return

        threading.Thread(
            target=press_keys,
            args=(keys, hold, count, gap, effective_delay, mode, spin_duration, spin_speed, note),
            daemon=True,
        ).start()
        resp = {
            "ok": True,
            "keys": keys,
            "mode": mode,
            "hold": hold,
            "count": count,
            "delay": effective_delay,
        }
        if has_spin:
            resp["spinDuration"] = spin_duration
            resp["spinSpeed"] = spin_speed
        self._send_json(200, resp)

    def _handle_flashbang(self, data: dict[str, object]) -> None:
        try:
            color = safe_hex_color(data.get("color"))
            hold = clamp_float(data.get("hold"), 1.0, 0.1, 10.0)
            fade = clamp_float(data.get("fade"), 2.5, 0.2, 10.0)
            sound_raw = str(data.get("sound", "1")).strip().lower()
            sound = sound_raw not in ("0", "false", "no", "off")
            volume = clamp_float(data.get("volume"), 0.7, 0.0, 1.0)
            text = str(data.get("text") or "").strip()[:200]
            raw_screen = str(data.get("screen") or "all").strip().lower()
            screen = raw_screen if raw_screen in ("all", "primary") or raw_screen.isdigit() else "all"
            dry_run = str(data.get("dryRun", "")).lower() in ("1", "true", "yes")
        except (TypeError, ValueError) as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
            return

        stamp = datetime.now().strftime("%H:%M:%S")
        if dry_run:
            print(
                f"[{stamp}] dryRun flashbang screen={screen} color={color} hold={hold:.1f}s fade={fade:.1f}s sound={sound}",
                flush=True,
            )
            self._send_json(
                200,
                {
                    "ok": True,
                    "dryRun": True,
                    "screen": screen,
                    "color": color,
                    "hold": hold,
                    "fade": fade,
                    "sound": sound,
                    "volume": volume,
                    "text": text,
                },
            )
            return

        queued = trigger_pc_flashbang(
            {
                "screen": screen,
                "color": color,
                "hold": hold,
                "fade": fade,
                "sound": sound,
                "volume": volume,
                "text": text,
            }
        )
        if queued < 0:
            print(f"[{stamp}] FLASHBANG dropped (queue full: {MAX_FLASH_QUEUE})", flush=True)
            self._send_json(429, {"ok": False, "error": "Flashbang queue is full"})
            return
        print(
            f"[{stamp}] FLASHBANG queued (#{queued}) screen={screen} color={color} hold={hold:.1f}s fade={fade:.1f}s sound={sound} ({text or 'no text'})",
            flush=True,
        )
        self._send_json(
            200,
            {"ok": True, "queued": queued, "screen": screen, "color": color, "hold": hold, "fade": fade},
        )

    def _handle_kill(self, data: dict[str, object]) -> None:
        try:
            target = normalize_target_exe(data.get("target") or data.get("process"))
            force_raw = str(data.get("force", "1")).strip().lower()
            force = force_raw not in ("0", "false", "no", "off")
            delay = clamp_float(data.get("delay"), 0.0, 0.0, MAX_DELAY)
            test_delay = clamp_float(data.get("testDelay"), 0.0, 0.0, MAX_DELAY)
            dry_run = str(data.get("dryRun", "")).lower() in ("1", "true", "yes")
        except (TypeError, ValueError) as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
            return

        viewer = str(data.get("viewer") or "").strip()
        gift = str(data.get("gift") or "").strip()
        is_test = viewer.lower() in TEST_VIEWERS
        effective_delay = test_delay if (is_test and test_delay > 0) else delay
        note = " ".join(part for part in [viewer, f"sent {gift}" if gift else ""] if part)

        if dry_run:
            stamp = datetime.now().strftime("%H:%M:%S")
            print(
                f"[{stamp}] dryRun taskkill target={target} force={force} delay={effective_delay:.1f}s",
                flush=True,
            )
            self._send_json(
                200,
                {
                    "ok": True,
                    "dryRun": True,
                    "target": target,
                    "force": force,
                    "delay": effective_delay,
                },
            )
            return

        threading.Thread(
            target=run_taskkill,
            args=(target, force, effective_delay, note),
            daemon=True,
        ).start()
        self._send_json(
            200,
            {"ok": True, "target": target, "force": force, "delay": effective_delay},
        )

    def _handle_freeze(self, data: dict[str, object]) -> None:
        try:
            raw_mode = str(data.get("mode") or "both").strip().lower()
            if raw_mode in ("kb", "keys", "keyboard"):
                mode = "keyboard"
            elif raw_mode in ("mouse", "cursor", "pointer"):
                mode = "mouse"
            else:
                mode = "both"
            duration = clamp_float(data.get("duration"), 3.0, MIN_FREEZE_DURATION, MAX_FREEZE_DURATION)
            delay = clamp_float(data.get("delay"), 0.0, 0.0, MAX_DELAY)
            test_delay = clamp_float(data.get("testDelay"), 0.0, 0.0, MAX_DELAY)
            banner_raw = str(data.get("banner", "1")).strip().lower()
            banner = banner_raw not in ("0", "false", "no", "off")
            dry_run = str(data.get("dryRun", "")).lower() in ("1", "true", "yes")
        except (TypeError, ValueError) as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
            return

        viewer = str(data.get("viewer") or "").strip()
        is_test = viewer.lower() in TEST_VIEWERS
        effective_delay = test_delay if (is_test and test_delay > 0) else delay
        note = viewer if viewer else ""

        if dry_run:
            stamp = datetime.now().strftime("%H:%M:%S")
            print(
                f"[{stamp}] dryRun freeze mode={mode} duration={duration:.1f}s delay={effective_delay:.1f}s banner={banner}",
                flush=True,
            )
            self._send_json(
                200,
                {
                    "ok": True,
                    "dryRun": True,
                    "mode": mode,
                    "duration": duration,
                    "delay": effective_delay,
                    "banner": banner,
                },
            )
            return

        threading.Thread(
            target=start_freeze,
            args=(mode, duration, banner, effective_delay, note),
            daemon=True,
        ).start()
        self._send_json(
            200,
            {"ok": True, "mode": mode, "duration": duration, "delay": effective_delay, "banner": banner},
        )

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/health":
            self._send_json(
                200,
                {
                    "ok": True,
                    "sizeofInput": ctypes.sizeof(INPUT),
                    "flashbang": True,
                    "kill": True,
                    "freeze": True,
                    "monitors": list_monitors(),
                },
            )
            return
        if parsed.path == "/monitors":
            self._send_json(200, {"ok": True, "monitors": list_monitors()})
            return
        if parsed.path == "/processes":
            self._send_json(200, {"ok": True, "processes": list_windowed_processes()})
            return
        if parsed.path == "/unfreeze":
            clear_freeze("http")
            self._send_json(200, {"ok": True, "frozen": False})
            return
        if parsed.path == "/key":
            qs = parse_qs(parsed.query)
            data: dict[str, object] = {k: v[0] for k, v in qs.items()}
            self._handle_key(data)
            return
        if parsed.path == "/flashbang":
            qs = parse_qs(parsed.query)
            data = {k: v[0] for k, v in qs.items()}
            self._handle_flashbang(data)
            return
        if parsed.path == "/kill":
            qs = parse_qs(parsed.query)
            data = {k: v[0] for k, v in qs.items()}
            self._handle_kill(data)
            return
        if parsed.path == "/freeze":
            qs = parse_qs(parsed.query)
            data = {k: v[0] for k, v in qs.items()}
            self._handle_freeze(data)
            return
        self._send_json(404, {"ok": False, "error": "Not found"})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/unfreeze":
            clear_freeze("http")
            self._send_json(200, {"ok": True, "frozen": False})
            return
        if parsed.path not in ("/key", "/flashbang", "/kill", "/freeze"):
            self._send_json(404, {"ok": False, "error": "Not found"})
            return

        length = int(self.headers.get("Content-Length") or "0")
        if length > 64 * 1024:
            self._send_json(413, {"ok": False, "error": "Body too large"})
            return

        body = self.rfile.read(length).decode("utf-8", errors="replace").strip()
        if not body:
            self._send_json(400, {"ok": False, "error": "Empty JSON body"})
            return

        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            self._send_json(400, {"ok": False, "error": "Invalid JSON"})
            return

        if not isinstance(data, dict):
            self._send_json(400, {"ok": False, "error": "JSON body must be an object"})
            return

        if parsed.path == "/flashbang":
            self._handle_flashbang(data)
            return
        if parsed.path == "/kill":
            self._handle_kill(data)
            return
        if parsed.path == "/freeze":
            self._handle_freeze(data)
            return
        self._handle_key(data)

    def log_message(self, format: str, *args: object) -> None:
        # Suppress noisy per-request HTTP logs; press_keys logs actions cleanly.
        return


def main() -> None:
    server = ThreadingHTTPServer((HOST, PORT), BridgeHandler)
    print(f"tiklive key bridge listening on http://{HOST}:{PORT}", flush=True)
    print(f"INPUT struct size: {ctypes.sizeof(INPUT)} bytes", flush=True)
    for m in list_monitors():
        tag = " (primary)" if m["primary"] else ""
        print(f"  Monitor {m['index']}: {m['width']}x{m['height']} at ({m['x']}, {m['y']}){tag}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.", flush=True)
    finally:
        clear_freeze("shutdown")
        server.server_close()


if __name__ == "__main__":
    main()
