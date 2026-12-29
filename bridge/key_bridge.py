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

import argparse
import collections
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
BRIDGE_VERSION = "3.0"
MIN_INTENSITY = 0.5
MAX_INTENSITY = 2.0
DEFAULT_INTENSITY = 1.0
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
FX_QUEUE: queue.Queue[dict[str, object]] = queue.Queue()
MAX_FLASH_QUEUE = 20
MAX_FX_QUEUE = 10
FLASH_GAP_SEC = 0.15
FLASH_THREAD_STARTED = False

LOG_LOCK = threading.Lock()
BRIDGE_LOGS: collections.deque[dict[str, object]] = collections.deque(maxlen=80)
LOG_SEQ = 0

STATE_LOCK = threading.Lock()
PAUSED = False
PANIC_GEN = 0

WM_MOUSEMOVE = 0x0200
MAX_CHAOS_DURATION = 30.0
MIN_CHAOS_DURATION = 0.5
GLITCH_COLORS = ("#000000", "#00f0ff", "#ff0066", "#ffffff", "#1a1a2e")


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def log_event(kind: str, message: str) -> None:
    global LOG_SEQ
    stamp = datetime.now().strftime("%H:%M:%S")
    print(f"[{stamp}] {message}", flush=True)
    with LOG_LOCK:
        LOG_SEQ += 1
        BRIDGE_LOGS.appendleft({"id": LOG_SEQ, "time": stamp, "kind": kind, "message": message})


def get_logs() -> list[dict[str, object]]:
    with LOG_LOCK:
        return list(BRIDGE_LOGS)


def clear_logs() -> None:
    with LOG_LOCK:
        BRIDGE_LOGS.clear()


def get_panic_gen() -> int:
    with STATE_LOCK:
        return PANIC_GEN


def is_paused() -> bool:
    with STATE_LOCK:
        return PAUSED


def set_paused(value: bool) -> bool:
    global PAUSED
    with STATE_LOCK:
        PAUSED = bool(value)
        current = PAUSED
    log_event("status", "Chaos PAUSED" if current else "Chaos RESUMED")
    return current


def _sleep_unless_panic(seconds: float, my_gen: int) -> bool:
    """Sleep up to `seconds`, returning False immediately if PANIC_GEN changes."""
    if seconds <= 0:
        return get_panic_gen() == my_gen
    end_at = time.monotonic() + seconds
    while True:
        if get_panic_gen() != my_gen:
            return False
        remaining = end_at - time.monotonic()
        if remaining <= 0:
            return True
        time.sleep(min(0.05, remaining))


def _drain_queue(q: queue.Queue[dict[str, object]]) -> None:
    while True:
        try:
            q.get_nowait()
        except queue.Empty:
            break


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
CHAOS_STATE: dict[str, object] = {
    "invert_until": 0.0,
    "invert_last_pt": None,
    "drift_until": 0.0,
    "randomkey_until": 0.0,
    "bsod_until": 0.0,
    "glitch_until": 0.0,
    "chaos_label": "",
    "chaos_banner": True,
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
    "obs64.exe",
    "obs32.exe",
    "obs.exe",
    "chrome.exe",
    "msedge.exe",
    "brave.exe",
    "firefox.exe",
    "opera.exe",
    "vivaldi.exe",
    "discord.exe",
    "code.exe",
}

INTENSITY_LOCK = threading.Lock()
BRIDGE_INTENSITY = DEFAULT_INTENSITY


def get_intensity() -> float:
    with INTENSITY_LOCK:
        return BRIDGE_INTENSITY


def set_intensity(value: object) -> float:
    global BRIDGE_INTENSITY
    clamped = round(clamp_float(value, DEFAULT_INTENSITY, MIN_INTENSITY, MAX_INTENSITY), 2)
    with INTENSITY_LOCK:
        BRIDGE_INTENSITY = clamped
    log_event("status", f"intensity set to {int(round(clamped * 100))}%")
    return clamped


def _scale_val(val: float, lo: float, hi: float) -> float:
    return round(max(lo, min(hi, val * get_intensity())), 2)


EFFECT_QUEUE_LOCK = threading.Lock()
EFFECT_QUEUE: list[dict[str, object]] = []
EFFECT_QUEUE_SEQ = 0


def _queue_add(kind: str, label: str, viewer: str = "", delay: float = 0.0) -> int:
    global EFFECT_QUEUE_SEQ
    with EFFECT_QUEUE_LOCK:
        EFFECT_QUEUE_SEQ += 1
        item_id = EFFECT_QUEUE_SEQ
        EFFECT_QUEUE.append(
            {
                "id": item_id,
                "kind": kind,
                "label": label,
                "viewer": viewer,
                "delay": round(delay, 2),
                "addedAt": time.time(),
            }
        )
        if len(EFFECT_QUEUE) > 40:
            del EFFECT_QUEUE[:-40]
        return item_id


def _queue_remove(item_id: int) -> None:
    with EFFECT_QUEUE_LOCK:
        for i, item in enumerate(EFFECT_QUEUE):
            if item.get("id") == item_id:
                del EFFECT_QUEUE[i]
                break


def get_effect_queue() -> list[dict[str, object]]:
    with EFFECT_QUEUE_LOCK:
        return list(EFFECT_QUEUE)


def skip_effect_queue() -> dict[str, object] | None:
    skipped = None
    with EFFECT_QUEUE_LOCK:
        if EFFECT_QUEUE:
            skipped = EFFECT_QUEUE.pop(0)
    try:
        FLASH_QUEUE.get_nowait()
    except queue.Empty:
        pass
    try:
        FX_QUEUE.get_nowait()
    except queue.Empty:
        pass
    if skipped:
        log_event("status", f"skipped queued effect: {skipped.get('label', '')}")
    return skipped


def clear_effect_queue() -> int:
    with EFFECT_QUEUE_LOCK:
        cleared = len(EFFECT_QUEUE)
        EFFECT_QUEUE.clear()
    cleared += FLASH_QUEUE.qsize() + FX_QUEUE.qsize()
    _drain_queue(FLASH_QUEUE)
    _drain_queue(FX_QUEUE)
    if cleared:
        log_event("status", f"cleared {cleared} queued effect(s)")
    return cleared


DEFAULT_WATCH_RULES: list[dict[str, str]] = [
    {"exe": "VALORANT-Win64-Shipping.exe", "label": "VALORANT", "profile": "safe-anticheat"},
    {"exe": "FortniteClient-Win64-Shipping.exe", "label": "Fortnite", "profile": "safe-anticheat"},
    {"exe": "BloodStrike.exe", "label": "Blood Strike", "profile": "safe-anticheat"},
    {"exe": "cs2.exe", "label": "Counter-Strike 2", "profile": "safe-anticheat"},
    {"exe": "r5apex.exe", "label": "Apex Legends", "profile": "safe-anticheat"},
    {"exe": "cod.exe", "label": "Call of Duty", "profile": "safe-anticheat"},
    {"exe": "League of Legends.exe", "label": "League of Legends", "profile": "safe-anticheat"},
    {"exe": "GenshinImpact.exe", "label": "Genshin Impact", "profile": "safe-anticheat"},
    {"exe": "RustClient.exe", "label": "Rust", "profile": "safe-anticheat"},
    {"exe": "RobloxPlayerBeta.exe", "label": "Roblox", "profile": "safe-anticheat"},
]

SAFETY_LOCK = threading.Lock()
BRIDGE_SAFETY: dict[str, object] = {
    "profile": "full-chaos",
    "autoDetect": True,
    "watchRules": list(DEFAULT_WATCH_RULES),
    "blockedCount": 0,
    "lastBlocked": "",
}


def get_foreground_window_info() -> dict[str, str]:
    try:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return {"exe": "", "title": ""}
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        exe = get_process_image_name(int(pid.value)) if pid.value else ""
        length = user32.GetWindowTextLengthW(hwnd)
        title = ""
        if length > 0:
            buf = ctypes.create_unicode_buffer(min(length + 1, 256))
            user32.GetWindowTextW(hwnd, buf, len(buf))
            title = buf.value.strip()
        return {"exe": exe, "title": title}
    except Exception:
        return {"exe": "", "title": ""}


def _normalize_safety_profile(raw: object, default: str = "full-chaos") -> str:
    s = str(raw or "").strip().lower()
    if s in ("safe-anticheat", "full-chaos", "chill"):
        return s
    return default


def get_safety_status(active_window: dict[str, str] | None = None) -> dict[str, object]:
    win = active_window if active_window is not None else get_foreground_window_info()
    active_exe = str(win.get("exe") or "").strip()
    active_norm = active_exe.lower()
    with SAFETY_LOCK:
        profile = str(BRIDGE_SAFETY.get("profile") or "full-chaos")
        auto_detect = bool(BRIDGE_SAFETY.get("autoDetect", True))
        rules = list(BRIDGE_SAFETY.get("watchRules") or [])
        blocked_count = int(BRIDGE_SAFETY.get("blockedCount") or 0)
        last_blocked = str(BRIDGE_SAFETY.get("lastBlocked") or "")

    effective = profile
    auto_enforced = False
    matched_game = ""
    if auto_detect and active_norm:
        for r in rules:
            r_exe = str(r.get("exe") or "").strip().lower()
            if r_exe and r_exe == active_norm:
                target_p = _normalize_safety_profile(r.get("profile"), "safe-anticheat")
                matched_game = str(r.get("label") or r.get("exe") or active_exe)
                # Auto-detect escalates safety (e.g. full-chaos -> safe-anticheat)
                rank = {"chill": 0, "safe-anticheat": 1, "full-chaos": 2}
                if rank.get(target_p, 1) < rank.get(effective, 2):
                    effective = target_p
                    auto_enforced = True
                break

    return {
        "profile": profile,
        "effectiveProfile": effective,
        "autoDetect": auto_detect,
        "autoEnforced": auto_enforced,
        "matchedGame": matched_game,
        "activeExe": active_exe,
        "watchRuleCount": len(rules),
        "blockedCount": blocked_count,
        "lastBlocked": last_blocked,
    }


def update_safety_config(data: dict[str, object]) -> dict[str, object]:
    with SAFETY_LOCK:
        if "profile" in data:
            BRIDGE_SAFETY["profile"] = _normalize_safety_profile(
                data.get("profile"), str(BRIDGE_SAFETY.get("profile") or "full-chaos")
            )
        if "autoDetect" in data:
            raw_ad = data.get("autoDetect")
            if isinstance(raw_ad, bool):
                BRIDGE_SAFETY["autoDetect"] = raw_ad
            else:
                BRIDGE_SAFETY["autoDetect"] = str(raw_ad).strip().lower() not in ("0", "false", "no", "off")
        if isinstance(data.get("watchRules"), list):
            cleaned: list[dict[str, str]] = []
            for item in data["watchRules"][:100]:
                if not isinstance(item, dict):
                    continue
                exe = str(item.get("exe") or "").strip()
                if not exe:
                    continue
                cleaned.append(
                    {
                        "exe": exe,
                        "label": str(item.get("label") or exe).strip()[:80],
                        "profile": _normalize_safety_profile(
                            item.get("profile") or item.get("profileId"), "safe-anticheat"
                        ),
                    }
                )
            BRIDGE_SAFETY["watchRules"] = cleaned
    status = get_safety_status()
    log_event(
        "status",
        f"safety updated: profile={status['profile']} effective={status['effectiveProfile']} autoDetect={status['autoDetect']}",
    )
    return status


def check_safety_tier(tier: str, action_label: str) -> tuple[bool, str, dict[str, object]]:
    status = get_safety_status()
    eff = str(status["effectiveProfile"])
    if eff == "chill":
        reason = f"Blocked {action_label}: Chill Stream mode disables all PC actions."
    elif eff == "safe-anticheat" and tier == "injected-input":
        if status["autoEnforced"] and status["matchedGame"]:
            reason = f"Blocked {action_label}: Safe Anti-Cheat auto-locked for {status['matchedGame']}."
        else:
            reason = f"Blocked {action_label}: Safe Anti-Cheat blocks keyboard, mouse, freeze, and kill hooks."
    else:
        return True, "", status
    with SAFETY_LOCK:
        BRIDGE_SAFETY["blockedCount"] = int(BRIDGE_SAFETY.get("blockedCount") or 0) + 1
        BRIDGE_SAFETY["lastBlocked"] = reason
    log_event("status", reason)
    return False, reason, status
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

    # Dedicated click-through window for Fake BSOD and Screen Glitch effects.
    fx_win = tk.Toplevel(root)
    fx_win.overrideredirect(True)
    fx_win.attributes("-topmost", True)
    fx_win.attributes("-alpha", 1.0)
    fx_win.configure(bg="#0078d7")
    fx_win.withdraw()

    bsod_frame = tk.Frame(fx_win, bg="#0078d7")
    bsod_inner = tk.Frame(bsod_frame, bg="#0078d7")
    bsod_inner.place(relx=0.1, rely=0.18, relwidth=0.8)
    tk.Label(
        bsod_inner,
        text=":(",
        bg="#0078d7",
        fg="#ffffff",
        font=("Segoe UI", 108),
        anchor="w",
    ).pack(anchor="w", pady=(0, 12))
    bsod_headline = tk.Label(
        bsod_inner,
        text="Your PC ran into a problem caused by TikTok LIVE.",
        bg="#0078d7",
        fg="#ffffff",
        font=("Segoe UI", 26),
        anchor="w",
        justify="left",
        wraplength=1100,
    )
    bsod_headline.pack(anchor="w", pady=(0, 18))
    bsod_pct = tk.Label(
        bsod_inner,
        text="0% complete",
        bg="#0078d7",
        fg="#ffffff",
        font=("Segoe UI", 22),
        anchor="w",
    )
    bsod_pct.pack(anchor="w", pady=(0, 24))
    bsod_sub = tk.Label(
        bsod_inner,
        text="STOP CODE: TIKLIVE_CHAOS_OVERLOAD",
        bg="#0078d7",
        fg="#e5f2ff",
        font=("Segoe UI", 15, "bold"),
        anchor="w",
    )
    bsod_sub.pack(anchor="w", pady=(0, 10))
    bsod_hint = tk.Label(
        bsod_inner,
        text="Fake screen — auto-closes in 4.0s · Ctrl+Alt+F12 to dismiss",
        bg="#0078d7",
        fg="#cfe7ff",
        font=("Segoe UI", 13),
        anchor="w",
    )
    bsod_hint.pack(anchor="w")

    glitch_canvas = tk.Canvas(fx_win, bg="#05050a", highlightthickness=0, bd=0)

    fx_state: dict[str, object] = {
        "active": False,
        "kind": "",
        "end_at": 0.0,
        "start_at": 0.0,
        "duration": 3.0,
        "last_draw": 0.0,
        "width": 1920,
        "height": 1080,
        "text": "",
        "hwnd_ready": False,
    }
    rng = random.Random()
    last_panic_gen = {"val": get_panic_gen()}

    state: dict[str, object] = {
        "active": False,
        "hold_end": 0.0,
        "fade_end": 0.0,
        "fade_dur": 2.5,
        "next_allowed_at": 0.0,
        "hwnd_ready": False,
    }

    def start_fx(cfg: dict[str, object]) -> None:
        kind = str(cfg["kind"])
        duration = float(cfg["duration"])
        screen = str(cfg.get("screen") or "primary").strip().lower()
        text = str(cfg.get("text") or "").strip()
        viewer = str(cfg.get("viewer") or "").strip()
        sound = bool(cfg.get("sound", True))

        vx, vy, vw, vh = resolve_monitor_rect(screen, root)
        fx_win.geometry(f"{vw}x{vh}+{vx}+{vy}")
        bsod_frame.pack_forget()
        glitch_canvas.pack_forget()

        now = time.monotonic()
        fx_state["active"] = True
        fx_state["kind"] = kind
        fx_state["start_at"] = now
        fx_state["end_at"] = now + duration
        fx_state["duration"] = max(0.2, duration)
        fx_state["last_draw"] = 0.0
        fx_state["width"] = vw
        fx_state["height"] = vh

        if kind == "bsod":
            fx_win.configure(bg="#0078d7")
            fx_win.attributes("-alpha", 1.0)
            headline = text or "Your PC ran into a problem caused by TikTok LIVE."
            if viewer and not text:
                headline += f"\nTriggered by {viewer}."
            bsod_headline.configure(text=headline, wraplength=max(400, int(vw * 0.78)))
            bsod_pct.configure(text="0% complete")
            bsod_sub.configure(
                text=f"STOP CODE: TIKLIVE_CHAOS_OVERLOAD{(' · ' + viewer.upper()) if viewer else ''}"
            )
            bsod_hint.configure(
                text=f"Fake screen — auto-closes in {duration:.1f}s · Ctrl+Alt+F12 to dismiss"
            )
            bsod_frame.pack(expand=True, fill="both")
            fx_state["text"] = headline
            if sound:
                try:
                    winsound.MessageBeep(winsound.MB_ICONHAND)
                except Exception:
                    pass
            with FREEZE_LOCK:
                CHAOS_STATE["bsod_until"] = now + duration
                CHAOS_STATE["glitch_until"] = 0.0
        else:
            fx_win.configure(bg="#05050a")
            fx_win.attributes("-alpha", 0.68)
            glitch_canvas.configure(width=vw, height=vh)
            glitch_canvas.pack(expand=True, fill="both")
            fx_state["text"] = text or (f"SIGNAL CORRUPTED · {viewer}" if viewer else "SIGNAL CORRUPTED")
            if sound:
                try:
                    winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
                except Exception:
                    pass
            with FREEZE_LOCK:
                CHAOS_STATE["glitch_until"] = now + duration
                CHAOS_STATE["bsod_until"] = 0.0

        fx_win.deiconify()
        fx_win.update_idletasks()
        hwnd = user32.GetParent(fx_win.winfo_id()) or fx_win.winfo_id()
        if not fx_state["hwnd_ready"]:
            _apply_clickthrough(hwnd)
            fx_state["hwnd_ready"] = True
        user32.SetWindowPos(hwnd, HWND_TOPMOST, vx, vy, vw, vh, SWP_NOACTIVATE)
        fx_win.attributes("-topmost", True)

    def draw_glitch(now: float) -> None:
        if now - float(fx_state["last_draw"]) < 0.11:
            return
        fx_state["last_draw"] = now
        vw = int(fx_state["width"])
        vh = int(fx_state["height"])
        glitch_canvas.delete("all")
        for _ in range(18):
            y = rng.randint(0, max(1, vh - 8))
            h = rng.randint(6, max(12, vh // 14))
            x = rng.randint(-80, max(1, vw // 3))
            w = rng.randint(max(120, vw // 4), vw + 120)
            col = rng.choice(GLITCH_COLORS)
            glitch_canvas.create_rectangle(x, y, x + w, y + h, fill=col, outline="")
        for _ in range(12):
            y = rng.randint(0, max(1, vh - 2))
            glitch_canvas.create_rectangle(0, y, vw, y + 2, fill="#00f0ff" if rng.random() < 0.5 else "#ff0066", outline="")
        jitter_x = rng.randint(-14, 14)
        jitter_y = rng.randint(-10, 10)
        label_text = str(fx_state["text"])
        glitch_canvas.create_text(
            vw // 2 + jitter_x + 4,
            vh // 2 + jitter_y,
            text=label_text,
            fill="#ff0066",
            font=("Consolas", 44, "bold"),
        )
        glitch_canvas.create_text(
            vw // 2 + jitter_x - 4,
            vh // 2 + jitter_y,
            text=label_text,
            fill="#00f0ff",
            font=("Consolas", 44, "bold"),
        )
        glitch_canvas.create_text(
            vw // 2 + jitter_x,
            vh // 2 + jitter_y,
            text=label_text,
            fill="#ffffff",
            font=("Consolas", 44, "bold"),
        )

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
        cur_panic = get_panic_gen()
        if cur_panic != last_panic_gen["val"]:
            last_panic_gen["val"] = cur_panic
            _drain_queue(FLASH_QUEUE)
            _drain_queue(FX_QUEUE)
            if state["active"]:
                win.attributes("-alpha", 0.0)
                win.withdraw()
                state["active"] = False
            state["next_allowed_at"] = 0.0
            if fx_state["active"]:
                fx_win.withdraw()
                bsod_frame.pack_forget()
                glitch_canvas.pack_forget()
                fx_state["active"] = False
            if banner_ready["shown"]:
                banner.withdraw()
                banner_ready["shown"] = False
            try:
                winsound.PlaySound(None, 0)
            except Exception:
                pass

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

        # Fake BSOD / Screen Glitch window update
        if fx_state["active"]:
            end_at = float(fx_state["end_at"])
            if now >= end_at:
                fx_win.withdraw()
                bsod_frame.pack_forget()
                glitch_canvas.pack_forget()
                fx_state["active"] = False
                with FREEZE_LOCK:
                    CHAOS_STATE["bsod_until"] = 0.0
                    CHAOS_STATE["glitch_until"] = 0.0
            elif fx_state["kind"] == "bsod":
                rem = max(0.0, end_at - now)
                dur = float(fx_state["duration"])
                pct = min(100, int(((dur - rem) / dur) * 100))
                bsod_pct.configure(text=f"{pct}% complete")
                bsod_hint.configure(
                    text=f"Fake screen — auto-closes in {rem:.1f}s · Ctrl+Alt+F12 to dismiss"
                )
            else:
                draw_glitch(now)
        else:
            try:
                next_fx = FX_QUEUE.get_nowait()
            except queue.Empty:
                next_fx = None
            if next_fx is not None:
                start_fx(next_fx)

        # Update top-center status countdown badge (freeze + invert + drift + randomkey)
        with FREEZE_LOCK:
            kb_left = max(0.0, float(FREEZE_STATE["kb_until"]) - now)
            mouse_left = max(0.0, float(FREEZE_STATE["mouse_until"]) - now)
            freeze_banner = bool(FREEZE_STATE["banner"])
            freeze_note = str(FREEZE_STATE["label"])
            invert_left = max(0.0, float(CHAOS_STATE["invert_until"]) - now)
            drift_left = max(0.0, float(CHAOS_STATE["drift_until"]) - now)
            rand_left = max(0.0, float(CHAOS_STATE["randomkey_until"]) - now)
            chaos_banner = bool(CHAOS_STATE["chaos_banner"])
            chaos_note = str(CHAOS_STATE["chaos_label"])

        tags: list[str] = []
        note = ""
        if freeze_banner and (kb_left > 0 or mouse_left > 0):
            if kb_left > 0 and mouse_left > 0:
                tags.append(f"INPUT FROZEN {max(kb_left, mouse_left):.1f}s")
            elif kb_left > 0:
                tags.append(f"KEYBOARD FROZEN {kb_left:.1f}s")
            else:
                tags.append(f"MOUSE FROZEN {mouse_left:.1f}s")
            note = freeze_note
        if chaos_banner:
            if invert_left > 0:
                tags.append(f"MOUSE INVERTED {invert_left:.1f}s")
                note = note or chaos_note
            if drift_left > 0:
                tags.append(f"DRUNK MOUSE {drift_left:.1f}s")
                note = note or chaos_note
            if rand_left > 0:
                tags.append(f"RANDOM KEYS {rand_left:.1f}s")
                note = note or chaos_note

        if tags:
            by_part = f" · by {note}" if note else ""
            banner_label.configure(text=f"{'  |  '.join(tags)}{by_part}  (Ctrl+Alt+F12 to stop)")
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
            if not banner_ready["shown"]:
                banner.deiconify()
                banner.update_idletasks()
                bhwnd = user32.GetParent(banner.winfo_id()) or banner.winfo_id()
                if not banner_ready["done"]:
                    _apply_clickthrough(bhwnd)
                    banner_ready["done"] = True
                user32.SetWindowPos(bhwnd, HWND_TOPMOST, bx, by, 0, 0, SWP_NOSIZE | SWP_NOACTIVATE)
                banner_ready["shown"] = True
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


def trigger_fx(cfg: dict[str, object]) -> int:
    ensure_flash_thread()
    if FX_QUEUE.qsize() >= MAX_FX_QUEUE:
        return -1
    FX_QUEUE.put(cfg)
    return FX_QUEUE.qsize()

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
user32.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
user32.GetCursorPos.restype = wintypes.BOOL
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
            float(FREEZE_STATE["kb_until"]) > 0
            or float(FREEZE_STATE["mouse_until"]) > 0
            or float(CHAOS_STATE["invert_until"]) > 0
        )
        FREEZE_STATE["kb_until"] = 0.0
        FREEZE_STATE["mouse_until"] = 0.0
        FREEZE_STATE["label"] = ""
        CHAOS_STATE["invert_until"] = 0.0
        CHAOS_STATE["invert_last_pt"] = None
    if was_active:
        log_event("freeze", f"UNFREEZE ({reason})")


def panic_stop(reason: str = "manual") -> None:
    global PANIC_GEN
    with STATE_LOCK:
        PANIC_GEN += 1
    with FREEZE_LOCK:
        FREEZE_STATE["kb_until"] = 0.0
        FREEZE_STATE["mouse_until"] = 0.0
        FREEZE_STATE["label"] = ""
        CHAOS_STATE["invert_until"] = 0.0
        CHAOS_STATE["invert_last_pt"] = None
        CHAOS_STATE["drift_until"] = 0.0
        CHAOS_STATE["randomkey_until"] = 0.0
        CHAOS_STATE["bsod_until"] = 0.0
        CHAOS_STATE["glitch_until"] = 0.0
        CHAOS_STATE["chaos_label"] = ""
    _drain_queue(FLASH_QUEUE)
    _drain_queue(FX_QUEUE)
    try:
        winsound.PlaySound(None, 0)
    except Exception:
        pass
    log_event("panic", f"PANIC STOP ({reason}) — all active effects cleared")


def get_active_effects() -> dict[str, float]:
    now = time.monotonic()
    with FREEZE_LOCK:
        return {
            "keyboardFreeze": round(max(0.0, float(FREEZE_STATE["kb_until"]) - now), 1),
            "mouseFreeze": round(max(0.0, float(FREEZE_STATE["mouse_until"]) - now), 1),
            "mouseInvert": round(max(0.0, float(CHAOS_STATE["invert_until"]) - now), 1),
            "mouseDrift": round(max(0.0, float(CHAOS_STATE["drift_until"]) - now), 1),
            "randomKey": round(max(0.0, float(CHAOS_STATE["randomkey_until"]) - now), 1),
            "bsod": round(max(0.0, float(CHAOS_STATE["bsod_until"]) - now), 1),
            "glitch": round(max(0.0, float(CHAOS_STATE["glitch_until"]) - now), 1),
            "flashQueue": float(FLASH_QUEUE.qsize()),
        }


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
                    panic_stop("hotkey Ctrl+Alt+F12")
                    return 1
                return 1
        return user32.CallNextHookEx(None, n_code, w_param, l_param)

    def mouse_proc(n_code: int, w_param: int, l_param: int) -> int:
        if n_code >= 0:
            now = time.monotonic()
            with FREEZE_LOCK:
                mouse_until = float(FREEZE_STATE["mouse_until"])
                invert_until = float(CHAOS_STATE["invert_until"])
                last_pt = CHAOS_STATE["invert_last_pt"]
            if now < mouse_until or now < invert_until:
                data = ctypes.cast(l_param, ctypes.POINTER(_MSLLHOOKSTRUCT)).contents
                if data.flags & LLMHF_INJECTED:
                    if now < invert_until and w_param == WM_MOUSEMOVE:
                        with FREEZE_LOCK:
                            CHAOS_STATE["invert_last_pt"] = (data.pt.x, data.pt.y)
                    return user32.CallNextHookEx(None, n_code, w_param, l_param)
                if now < mouse_until:
                    return 1
                if now < invert_until and w_param == WM_MOUSEMOVE:
                    if last_pt is None:
                        with FREEZE_LOCK:
                            CHAOS_STATE["invert_last_pt"] = (data.pt.x, data.pt.y)
                        return user32.CallNextHookEx(None, n_code, w_param, l_param)
                    dx = max(-200, min(200, data.pt.x - last_pt[0]))
                    dy = max(-200, min(200, data.pt.y - last_pt[1]))
                    if dx != 0 or dy != 0:
                        try:
                            send_mouse_move(-dx, -dy)
                        except OSError:
                            pass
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
            log_event("error", f"freeze hook warning: kb={bool(kb_hook)} mouse={bool(mouse_hook)} winerror={err}")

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
                invert_until = float(CHAOS_STATE["invert_until"])
                if kb_until > 0 and now >= kb_until:
                    FREEZE_STATE["kb_until"] = 0.0
                    kb_until = 0.0
                if mouse_until > 0 and now >= mouse_until:
                    FREEZE_STATE["mouse_until"] = 0.0
                    mouse_until = 0.0
                if invert_until > 0 and now >= invert_until:
                    CHAOS_STATE["invert_until"] = 0.0
                    CHAOS_STATE["invert_last_pt"] = None
                    invert_until = 0.0
                active = kb_until > 0 or mouse_until > 0 or invert_until > 0
                if not active:
                    FREEZE_STATE["label"] = ""
                    FREEZE_STATE["active"] = False
                    break

            if _unlock_hotkey_down():
                panic_stop("hotkey Ctrl+Alt+F12")
                break

            time.sleep(0.01)
    finally:
        if kb_hook:
            user32.UnhookWindowsHookEx(kb_hook)
        if mouse_hook:
            user32.UnhookWindowsHookEx(mouse_hook)
        with FREEZE_LOCK:
            FREEZE_STATE["active"] = False
            now_end = time.monotonic()
            if float(FREEZE_STATE["kb_until"]) <= now_end:
                FREEZE_STATE["kb_until"] = 0.0
            if float(FREEZE_STATE["mouse_until"]) <= now_end:
                FREEZE_STATE["mouse_until"] = 0.0
            if float(CHAOS_STATE["invert_until"]) <= now_end:
                CHAOS_STATE["invert_until"] = 0.0
                CHAOS_STATE["invert_last_pt"] = None


def _ensure_hook_thread() -> None:
    global FREEZE_HOOK_THREAD
    if not bool(FREEZE_STATE["active"]):
        FREEZE_STATE["active"] = True
        FREEZE_HOOK_THREAD = threading.Thread(target=_freeze_hook_loop, daemon=True)
        FREEZE_HOOK_THREAD.start()


def start_freeze(mode: str, duration: float, banner: bool, delay: float, note: str, my_gen: int) -> None:
    suffix = f" ({note})" if note else ""
    if delay > 0:
        log_event("freeze", f"waiting {delay:.1f}s before freeze {mode} {duration:.1f}s{suffix}")
        if not _sleep_unless_panic(delay, my_gen):
            return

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
        _ensure_hook_thread()
        kb_rem = max(0.0, float(FREEZE_STATE["kb_until"]) - now)
        ms_rem = max(0.0, float(FREEZE_STATE["mouse_until"]) - now)

    log_event("freeze", f"FREEZE mode={mode} +{duration:.1f}s (kb={kb_rem:.1f}s mouse={ms_rem:.1f}s){suffix}")


def _run_chaos_invert(duration: float, banner: bool, note: str) -> None:
    if banner:
        ensure_flash_thread()
    pt = wintypes.POINT()
    got_pt = bool(user32.GetCursorPos(ctypes.byref(pt)))
    now = time.monotonic()
    with FREEZE_LOCK:
        base = max(now, float(CHAOS_STATE["invert_until"]))
        CHAOS_STATE["invert_until"] = min(now + MAX_FREEZE_STACK, base + duration)
        CHAOS_STATE["invert_last_pt"] = (pt.x, pt.y) if got_pt else None
        CHAOS_STATE["chaos_banner"] = banner
        CHAOS_STATE["chaos_label"] = note
        _ensure_hook_thread()
        rem = max(0.0, float(CHAOS_STATE["invert_until"]) - now)
    log_event("chaos", f"MOUSE INVERT +{duration:.1f}s (total {rem:.1f}s){f' ({note})' if note else ''}")


def _run_chaos_drift(duration: float, intensity: int, banner: bool, note: str, my_gen: int) -> None:
    if banner:
        ensure_flash_thread()
    now = time.monotonic()
    end_at = now + duration
    with FREEZE_LOCK:
        CHAOS_STATE["drift_until"] = max(float(CHAOS_STATE["drift_until"]), end_at)
        CHAOS_STATE["chaos_banner"] = banner
        CHAOS_STATE["chaos_label"] = note
    log_event("chaos", f"DRUNK MOUSE {duration:.1f}s intensity={intensity}{f' ({note})' if note else ''}")
    rng = random.Random()
    try:
        while time.monotonic() < end_at:
            if get_panic_gen() != my_gen:
                break
            dx = rng.randint(-intensity, intensity)
            dy = rng.randint(-intensity, intensity)
            try:
                send_mouse_move(dx, dy)
            except OSError as exc:
                log_event("error", f"drift move failed: {exc}")
                break
            time.sleep(0.025)
    finally:
        with FREEZE_LOCK:
            if time.monotonic() >= float(CHAOS_STATE["drift_until"]) or get_panic_gen() != my_gen:
                CHAOS_STATE["drift_until"] = 0.0


def _run_chaos_randomkey(
    duration: float,
    pool: list[str],
    banner: bool,
    note: str,
    my_gen: int,
) -> None:
    if banner:
        ensure_flash_thread()
    now = time.monotonic()
    end_at = now + duration
    with FREEZE_LOCK:
        CHAOS_STATE["randomkey_until"] = max(float(CHAOS_STATE["randomkey_until"]), end_at)
        CHAOS_STATE["chaos_banner"] = banner
        CHAOS_STATE["chaos_label"] = note
    log_event("chaos", f"RANDOM KEYS {duration:.1f}s pool={','.join(pool)}{f' ({note})' if note else ''}")
    rng = random.Random()
    try:
        while time.monotonic() < end_at:
            if get_panic_gen() != my_gen:
                break
            key = rng.choice(pool)
            hold = rng.uniform(0.08, 0.28)
            try:
                send_input_down(key)
                if not _sleep_unless_panic(hold, my_gen):
                    break
            except OSError as exc:
                log_event("error", f"randomkey failed: {exc}")
                break
            finally:
                try:
                    send_input_up(key)
                except OSError:
                    pass
            if not _sleep_unless_panic(0.06, my_gen):
                break
    finally:
        with FREEZE_LOCK:
            if time.monotonic() >= float(CHAOS_STATE["randomkey_until"]) or get_panic_gen() != my_gen:
                CHAOS_STATE["randomkey_until"] = 0.0


def _tap_vk(name: str) -> None:
    send_scancode(name, key_up=False, use_vk=True)
    time.sleep(0.025)
    send_scancode(name, key_up=True, use_vk=True)


def _run_chaos_volume(
    volume_action: str,
    steps: int,
    duration: float,
    note: str,
    my_gen: int,
) -> None:
    suffix = f" ({note})" if note else ""
    try:
        if volume_action == "mute":
            _tap_vk("volmute")
            if duration > 0:
                log_event("chaos", f"VOLUME MUTE for {duration:.1f}s{suffix}")
                if _sleep_unless_panic(duration, my_gen):
                    _tap_vk("volmute")
                    log_event("chaos", f"VOLUME UNMUTED (after {duration:.1f}s)")
            else:
                log_event("chaos", f"VOLUME MUTE TOGGLE{suffix}")
        else:
            key = "volup" if volume_action == "up" else "voldown"
            log_event("chaos", f"VOLUME {volume_action.upper()} x{steps}{suffix}")
            for _ in range(steps):
                if get_panic_gen() != my_gen:
                    break
                _tap_vk(key)
                time.sleep(0.035)
    except OSError as exc:
        log_event("error", f"volume troll failed: {exc}")


def run_chaos(cfg: dict[str, object], delay: float, my_gen: int) -> None:
    effect = str(cfg["effect"])
    note = str(cfg.get("note") or "")
    if delay > 0:
        log_event("chaos", f"waiting {delay:.1f}s before chaos {effect}{f' ({note})' if note else ''}")
        if not _sleep_unless_panic(delay, my_gen):
            return
    if get_panic_gen() != my_gen:
        return
    if effect == "invert":
        _run_chaos_invert(float(cfg["duration"]), bool(cfg["banner"]), note)
    elif effect == "drift":
        _run_chaos_drift(float(cfg["duration"]), int(cfg["intensity"]), bool(cfg["banner"]), note, my_gen)
    elif effect == "randomkey":
        _run_chaos_randomkey(float(cfg["duration"]), list(cfg["keys"]), bool(cfg["banner"]), note, my_gen)
    elif effect == "volume":
        _run_chaos_volume(str(cfg["volumeAction"]), int(cfg["volumeSteps"]), float(cfg["duration"]), note, my_gen)
    elif effect in ("bsod", "glitch"):
        queued = trigger_fx(
            {
                "kind": effect,
                "duration": float(cfg["duration"]),
                "screen": str(cfg["screen"]),
                "sound": bool(cfg["sound"]),
                "text": str(cfg["text"]),
                "viewer": note,
            }
        )
        if queued < 0:
            log_event("error", f"{effect.upper()} dropped (FX queue full)")
        else:
            log_event(
                "chaos",
                f"{effect.upper()} queued (#{queued}) screen={cfg['screen']} duration={float(cfg['duration']):.1f}s"
                f"{f' ({note})' if note else ''}",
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


def run_taskkill(target: str, force: bool, delay: float, note: str, my_gen: int) -> None:
    suffix = f" ({note})" if note else ""
    if delay > 0:
        log_event("kill", f"waiting {delay:.1f}s before taskkill {target}{suffix}")
        if not _sleep_unless_panic(delay, my_gen):
            return

    if target == "foreground":
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            log_event("kill", "taskkill skipped: no active window")
            return
        pid_val = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_val))
        pid = int(pid_val.value)
        if pid <= 4 or pid == os.getpid():
            log_event("kill", f"taskkill skipped: protected PID {pid}")
            return
        exe_name = get_process_image_name(pid)
        if exe_name.lower() in PROTECTED_PROCESSES:
            log_event("kill", f"taskkill refused: active window is protected ({exe_name})")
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
        log_event("kill", f"taskkill {label}{' /F' if force else ''} -> {msg}{suffix}")
    except Exception as exc:
        log_event("error", f"taskkill {label} error: {exc}")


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
        tag = " (Primary)" if m["primary"] else ""
        m["label"] = f"Monitor {idx} — {m['width']}×{m['height']}{tag}"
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
    "volmute": (0xAD, True),
    "voldown": (0xAE, True),
    "volup": (0xAF, True),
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


def run_helicopter_spin(duration: float, speed: int, my_gen: int) -> None:
    end_at = time.monotonic() + duration
    while time.monotonic() < end_at:
        if get_panic_gen() != my_gen:
            return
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
    my_gen: int,
) -> None:
    sep = " -> " if mode == "sequence" else " + "
    label = sep.join(keys)
    suffix = f" ({note})" if note else ""
    if delay > 0:
        log_event("key", f"waiting {delay:.1f}s before {label} x{count}{suffix}")
        if not _sleep_unless_panic(delay, my_gen):
            return
    log_event("key", f"press [{mode}] {label} x{count} hold={hold:.2f}s{suffix}")
    with KEY_LOCK:
        for i in range(count):
            if get_panic_gen() != my_gen:
                return
            if mode == "sequence":
                for j, k in enumerate(keys):
                    if get_panic_gen() != my_gen:
                        return
                    if k in ("spin", "spin_left"):
                        dx = -abs(spin_speed) if k == "spin_left" else spin_speed
                        run_helicopter_spin(spin_duration, dx, my_gen)
                    else:
                        try:
                            send_input_down(k)
                            _sleep_unless_panic(hold, my_gen)
                        finally:
                            try:
                                send_input_up(k)
                            except OSError as exc:
                                log_event("error", f"release error: {exc}")
                    if j < len(keys) - 1:
                        if not _sleep_unless_panic(gap, my_gen):
                            return
            else:
                spin_items = [k for k in keys if k in ("spin", "spin_left")]
                held_items = [k for k in keys if k not in ("spin", "spin_left")]
                use_vk = len(held_items) > 1 and any(k in SYSTEM_COMBO_MODS for k in held_items)
                pressed: list[str] = []
                try:
                    for idx, k in enumerate(held_items):
                        if get_panic_gen() != my_gen:
                            return
                        send_input_down(k, use_vk=use_vk)
                        pressed.append(k)
                        if use_vk and idx < len(held_items) - 1:
                            time.sleep(0.025)
                    if spin_items:
                        dx = -abs(spin_speed) if spin_items[0] == "spin_left" else spin_speed
                        run_helicopter_spin(spin_duration, dx, my_gen)
                    else:
                        _sleep_unless_panic(hold, my_gen)
                finally:
                    for idx, k in enumerate(reversed(pressed)):
                        try:
                            send_input_up(k, use_vk=use_vk)
                            if use_vk and idx < len(pressed) - 1:
                                time.sleep(0.02)
                        except OSError as exc:
                            log_event("error", f"release error: {exc}")
            if i < count - 1:
                if not _sleep_unless_panic(gap, my_gen):
                    return


def clamp_float(value: object, default: float, lo: float, hi: float) -> float:
    if value is None or value == "":
        return default
    return max(lo, min(hi, float(value)))


def clamp_int(value: object, default: int, lo: int, hi: int) -> int:
    if value is None or value == "":
        return default
    return max(lo, min(hi, int(value)))


class BridgeHandler(BaseHTTPRequestHandler):
    def _is_allowed_origin(self, origin: str) -> bool:
        if not origin:
            return True
        try:
            parsed = urlparse(origin)
            return parsed.scheme in ("http", "https") and parsed.hostname in ("127.0.0.1", "localhost")
        except Exception:
            return False

    def _is_allowed_host(self) -> bool:
        host = (self.headers.get("Host") or "").strip().lower()
        if not host:
            return True
        hostname = host.split(":", 1)[0]
        return hostname in ("127.0.0.1", "localhost", "[::1]")

    def _check_request_security(self) -> bool:
        if not self._is_allowed_host():
            self._send_json(403, {"ok": False, "error": "Forbidden host"})
            return False
        origin = (self.headers.get("Origin") or "").strip()
        if origin and not self._is_allowed_origin(origin):
            self._send_json(403, {"ok": False, "error": "Forbidden origin"})
            return False
        return True

    def _cors_headers(self) -> None:
        origin = (self.headers.get("Origin") or "").strip()
        if origin and self._is_allowed_origin(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Max-Age", "600")
            self.send_header("Vary", "Origin")

    def _send_json(self, code: int, payload: dict[str, object]) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self._cors_headers()
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_OPTIONS(self) -> None:
        if not self._check_request_security():
            return
        self.send_response(204)
        self._cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _enforce_safety(self, tier: str, action_label: str) -> bool:
        allowed, reason, safety = check_safety_tier(tier, action_label)
        if not allowed:
            self._send_json(409, {"ok": False, "blocked": True, "error": reason, "safety": safety})
            return False
        return True

    def _check_paused(self, data: dict[str, object], action_name: str, dry_run: bool) -> bool:
        if dry_run:
            return False
        bypass = str(data.get("bypassPause", "")).lower() in ("1", "true", "yes")
        if bypass:
            return False
        if is_paused():
            log_event("status", f"skipped {action_name} (bridge is paused)")
            self._send_json(200, {"ok": True, "paused": True})
            return True
        return False

    def _handle_key(self, data: dict[str, object]) -> None:
        try:
            raw_key = data.get("keys") if "keys" in data else data.get("key")
            keys = parse_keys(raw_key)
            raw_hold = data.get("hold")
            if raw_hold is None and data.get("holdMs") is not None:
                raw_hold = float(data.get("holdMs")) / 1000.0
            hold = _scale_val(clamp_float(raw_hold, DEFAULT_HOLD, MIN_HOLD, MAX_HOLD), MIN_HOLD, MAX_HOLD)
            count = clamp_int(data.get("count"), 1, 1, MAX_COUNT)
            gap = clamp_float(data.get("gap"), DEFAULT_GAP, 0.02, 2.0)
            delay = clamp_float(data.get("delay"), 0.0, 0.0, MAX_DELAY)
            test_delay = clamp_float(data.get("testDelay"), 0.0, 0.0, MAX_DELAY)
            raw_mode = str(data.get("mode") or "combo").strip().lower()
            mode = "sequence" if raw_mode in ("sequence", "seq") else "combo"
            spin_duration = _scale_val(
                clamp_float(
                    data.get("spinDuration"),
                    DEFAULT_SPIN_DURATION,
                    MIN_SPIN_DURATION,
                    MAX_SPIN_DURATION,
                ),
                MIN_SPIN_DURATION,
                MAX_SPIN_DURATION,
            )
            spin_speed = clamp_int(
                round(
                    clamp_int(
                        data.get("spinSpeed"),
                        DEFAULT_SPIN_SPEED,
                        -MAX_SPIN_SPEED,
                        MAX_SPIN_SPEED,
                    )
                    * get_intensity()
                ),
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

        if not self._enforce_safety("injected-input", f"key {'+'.join(keys)}"):
            return

        viewer = str(data.get("viewer") or "").strip()
        gift = str(data.get("gift") or "").strip()
        is_test = viewer.lower() in TEST_VIEWERS
        effective_delay = test_delay if (is_test and test_delay > 0) else delay
        has_spin = any(k in ("spin", "spin_left") for k in keys)
        note = " ".join(part for part in [viewer, f"sent {gift}" if gift else ""] if part)

        if dry_run:
            log_event(
                "key",
                f"dryRun [{mode}] {'+'.join(keys)} x{count} hold={hold:.2f}s delay={effective_delay:.1f}s",
            )
            resp: dict[str, object] = {
                "ok": True,
                "dryRun": True,
                "intensity": get_intensity(),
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

        if self._check_paused(data, f"key {'+'.join(keys)}", dry_run):
            return

        my_gen = get_panic_gen()
        qid = _queue_add("key", "Helicopter Spin" if has_spin else f"Key {'+'.join(keys)}", viewer, effective_delay)

        def _run_key_queued() -> None:
            try:
                press_keys(keys, hold, count, gap, effective_delay, mode, spin_duration, spin_speed, note, my_gen)
            finally:
                _queue_remove(qid)

        threading.Thread(target=_run_key_queued, daemon=True).start()
        resp = {
            "ok": True,
            "intensity": get_intensity(),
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
            raw_hold = data.get("hold")
            if raw_hold is None and data.get("holdMs") is not None:
                raw_hold = float(data.get("holdMs")) / 1000.0
            raw_fade = data.get("fade")
            if raw_fade is None and data.get("fadeMs") is not None:
                raw_fade = float(data.get("fadeMs")) / 1000.0
            hold = _scale_val(clamp_float(raw_hold, 1.0, 0.1, 10.0), 0.1, 10.0)
            fade = _scale_val(clamp_float(raw_fade, 2.5, 0.2, 10.0), 0.2, 10.0)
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

        if not self._enforce_safety("safe-visual", "flashbang"):
            return

        if dry_run:
            log_event(
                "flashbang",
                f"dryRun flashbang screen={screen} color={color} hold={hold:.1f}s fade={fade:.1f}s sound={sound}",
            )
            self._send_json(
                200,
                {
                    "ok": True,
                    "dryRun": True,
                    "intensity": get_intensity(),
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

        if self._check_paused(data, "flashbang", dry_run):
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
            log_event("error", f"FLASHBANG dropped (queue full: {MAX_FLASH_QUEUE})")
            self._send_json(429, {"ok": False, "error": "Flashbang queue is full"})
            return
        log_event(
            "flashbang",
            f"FLASHBANG queued (#{queued}) screen={screen} color={color} hold={hold:.1f}s fade={fade:.1f}s sound={sound} ({text or 'no text'})",
        )
        self._send_json(
            200,
            {
                "ok": True,
                "intensity": get_intensity(),
                "queued": queued,
                "screen": screen,
                "color": color,
                "hold": hold,
                "fade": fade,
            },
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

        if not self._enforce_safety("injected-input", f"taskkill {target}"):
            return

        viewer = str(data.get("viewer") or "").strip()
        gift = str(data.get("gift") or "").strip()
        is_test = viewer.lower() in TEST_VIEWERS
        effective_delay = test_delay if (is_test and test_delay > 0) else delay
        note = " ".join(part for part in [viewer, f"sent {gift}" if gift else ""] if part)

        if dry_run:
            log_event("kill", f"dryRun taskkill target={target} force={force} delay={effective_delay:.1f}s")
            self._send_json(
                200,
                {
                    "ok": True,
                    "dryRun": True,
                    "intensity": get_intensity(),
                    "target": target,
                    "force": force,
                    "delay": effective_delay,
                },
            )
            return

        if self._check_paused(data, f"taskkill {target}", dry_run):
            return

        my_gen = get_panic_gen()
        qid = _queue_add("kill", f"Close {target}", viewer, effective_delay)

        def _run_kill_queued() -> None:
            try:
                run_taskkill(target, force, effective_delay, note, my_gen)
            finally:
                _queue_remove(qid)

        threading.Thread(target=_run_kill_queued, daemon=True).start()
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
            duration = _scale_val(
                clamp_float(data.get("duration"), 3.0, MIN_FREEZE_DURATION, MAX_FREEZE_DURATION),
                MIN_FREEZE_DURATION,
                MAX_FREEZE_DURATION,
            )
            delay = clamp_float(data.get("delay"), 0.0, 0.0, MAX_DELAY)
            test_delay = clamp_float(data.get("testDelay"), 0.0, 0.0, MAX_DELAY)
            banner_raw = str(data.get("banner", "1")).strip().lower()
            banner = banner_raw not in ("0", "false", "no", "off")
            dry_run = str(data.get("dryRun", "")).lower() in ("1", "true", "yes")
        except (TypeError, ValueError) as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
            return

        if not self._enforce_safety("injected-input", f"freeze {mode}"):
            return

        viewer = str(data.get("viewer") or "").strip()
        is_test = viewer.lower() in TEST_VIEWERS
        effective_delay = test_delay if (is_test and test_delay > 0) else delay
        note = viewer if viewer else ""

        if dry_run:
            log_event(
                "freeze",
                f"dryRun freeze mode={mode} duration={duration:.1f}s delay={effective_delay:.1f}s banner={banner}",
            )
            self._send_json(
                200,
                {
                    "ok": True,
                    "dryRun": True,
                    "intensity": get_intensity(),
                    "mode": mode,
                    "duration": duration,
                    "delay": effective_delay,
                    "banner": banner,
                },
            )
            return

        if self._check_paused(data, f"freeze {mode}", dry_run):
            return

        my_gen = get_panic_gen()
        qid = _queue_add("freeze", f"Freeze {mode} ({duration:.1f}s)", viewer, effective_delay)

        def _run_freeze_queued() -> None:
            try:
                start_freeze(mode, duration, banner, effective_delay, note, my_gen)
            finally:
                _queue_remove(qid)

        threading.Thread(target=_run_freeze_queued, daemon=True).start()
        self._send_json(
            200,
            {
                "ok": True,
                "intensity": get_intensity(),
                "mode": mode,
                "duration": duration,
                "delay": effective_delay,
                "banner": banner,
            },
        )

    def _handle_chaos(self, data: dict[str, object]) -> None:
        try:
            effect = str(data.get("effect") or "").strip().lower()
            if effect not in ("invert", "drift", "bsod", "glitch", "randomkey", "volume"):
                raise ValueError(
                    "Invalid chaos effect. Use: invert, drift, bsod, glitch, randomkey, or volume"
                )
            default_dur = 4.0 if effect in ("invert", "drift", "bsod") else 3.0
            if effect == "volume":
                duration = clamp_float(data.get("duration"), 0.0, 0.0, MAX_CHAOS_DURATION)
            elif effect == "randomkey":
                duration = _scale_val(
                    clamp_float(data.get("duration"), 3.0, MIN_CHAOS_DURATION, 15.0),
                    MIN_CHAOS_DURATION,
                    15.0,
                )
            else:
                duration = _scale_val(
                    clamp_float(data.get("duration"), default_dur, MIN_CHAOS_DURATION, MAX_CHAOS_DURATION),
                    MIN_CHAOS_DURATION,
                    MAX_CHAOS_DURATION,
                )
            intensity = clamp_int(round(clamp_int(data.get("intensity"), 22, 5, 100) * get_intensity()), 22, 5, 100)
            raw_screen = str(data.get("screen") or "primary").strip().lower()
            screen = raw_screen if raw_screen in ("all", "primary") or raw_screen.isdigit() else "primary"
            sound_raw = str(data.get("sound", "1")).strip().lower()
            sound = sound_raw not in ("0", "false", "no", "off")
            banner_raw = str(data.get("banner", "1")).strip().lower()
            banner = banner_raw not in ("0", "false", "no", "off")
            text = str(data.get("text") or "").strip()[:200]
            volume_action = str(data.get("volumeAction") or "mute").strip().lower()
            if volume_action not in ("mute", "down", "up"):
                volume_action = "mute"
            volume_steps = clamp_int(data.get("volumeSteps"), 8, 1, 15)
            raw_keys = data.get("keys")
            if isinstance(raw_keys, list):
                key_pool = [str(k).strip().lower() for k in raw_keys if str(k).strip()]
            elif isinstance(raw_keys, str) and raw_keys.strip():
                key_pool = [k.strip().lower() for k in re.split(r"[,\s+]+", raw_keys) if k.strip()]
            else:
                key_pool = ["w", "a", "s", "d", "space"]
            key_pool = [k for k in key_pool if k in VK_MAP]
            if not key_pool:
                key_pool = ["w", "a", "s", "d", "space"]
            delay = clamp_float(data.get("delay"), 0.0, 0.0, MAX_DELAY)
            test_delay = clamp_float(data.get("testDelay"), 0.0, 0.0, MAX_DELAY)
            dry_run = str(data.get("dryRun", "")).lower() in ("1", "true", "yes")
        except (TypeError, ValueError) as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
            return

        tier = "safe-visual" if effect in ("bsod", "glitch") else "injected-input"
        if not self._enforce_safety(tier, f"chaos {effect}"):
            return

        viewer = str(data.get("viewer") or "").strip()
        is_test = viewer.lower() in TEST_VIEWERS
        effective_delay = test_delay if (is_test and test_delay > 0) else delay

        if dry_run:
            log_event("chaos", f"dryRun chaos effect={effect} duration={duration:.1f}s delay={effective_delay:.1f}s")
            self._send_json(
                200,
                {
                    "ok": True,
                    "dryRun": True,
                    "intensity": get_intensity(),
                    "effect": effect,
                    "duration": duration,
                    "chaosIntensity": intensity,
                    "screen": screen,
                    "sound": sound,
                    "banner": banner,
                    "volumeAction": volume_action,
                    "volumeSteps": volume_steps,
                    "keys": key_pool,
                    "delay": effective_delay,
                },
            )
            return

        if self._check_paused(data, f"chaos {effect}", dry_run):
            return

        my_gen = get_panic_gen()
        cfg: dict[str, object] = {
            "effect": effect,
            "duration": duration,
            "intensity": intensity,
            "screen": screen,
            "sound": sound,
            "banner": banner,
            "text": text,
            "volumeAction": volume_action,
            "volumeSteps": volume_steps,
            "keys": key_pool,
            "note": viewer,
        }
        qid = _queue_add("chaos", f"Chaos {effect} ({duration:.1f}s)", viewer, effective_delay)

        def _run_chaos_queued() -> None:
            try:
                run_chaos(cfg, effective_delay, my_gen)
            finally:
                _queue_remove(qid)

        threading.Thread(target=_run_chaos_queued, daemon=True).start()
        self._send_json(
            200,
            {"ok": True, "intensity": get_intensity(), "effect": effect, "duration": duration, "delay": effective_delay},
        )

    def _handle_pause(self, data: dict[str, object] | None = None) -> None:
        if data and "paused" in data:
            raw = str(data.get("paused")).strip().lower()
            target = raw in ("1", "true", "yes", "on")
        else:
            target = not is_paused()
        paused = set_paused(target)
        self._send_json(200, {"ok": True, "paused": paused})

    def _status_payload(self) -> dict[str, object]:
        active_win = get_foreground_window_info()
        return {
            "ok": True,
            "version": BRIDGE_VERSION,
            "isAdmin": is_admin(),
            "paused": is_paused(),
            "intensity": get_intensity(),
            "activeWindow": active_win,
            "safety": get_safety_status(active_win),
            "queue": get_effect_queue(),
            "sizeofInput": ctypes.sizeof(INPUT),
            "flashbang": True,
            "kill": True,
            "freeze": True,
            "chaos": True,
            "monitors": list_monitors(),
            "active": get_active_effects(),
            "logs": get_logs(),
        }

    def _read_optional_json(self) -> tuple[dict[str, object] | None, bool]:
        length = int(self.headers.get("Content-Length") or "0")
        if length == 0:
            return {}, True
        if length > 64 * 1024:
            self._send_json(413, {"ok": False, "error": "Body too large"})
            return None, False
        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":
            self._send_json(415, {"ok": False, "error": "Content-Type must be application/json"})
            return None, False
        body = self.rfile.read(length).decode("utf-8", errors="replace").strip()
        if not body:
            return {}, True
        try:
            decoded = json.loads(body)
        except json.JSONDecodeError:
            self._send_json(400, {"ok": False, "error": "Invalid JSON"})
            return None, False
        if not isinstance(decoded, dict):
            self._send_json(400, {"ok": False, "error": "JSON body must be an object"})
            return None, False
        return decoded, True

    def do_GET(self) -> None:
        if not self._check_request_security():
            return
        parsed = urlparse(self.path)
        if parsed.path == "/health":
            active_win = get_foreground_window_info()
            self._send_json(
                200,
                {
                    "ok": True,
                    "version": BRIDGE_VERSION,
                    "isAdmin": is_admin(),
                    "paused": is_paused(),
                    "intensity": get_intensity(),
                    "activeWindow": active_win,
                    "safety": get_safety_status(active_win),
                    "queue": get_effect_queue(),
                    "sizeofInput": ctypes.sizeof(INPUT),
                    "flashbang": True,
                    "kill": True,
                    "freeze": True,
                    "chaos": True,
                    "monitors": list_monitors(),
                },
            )
            return
        if parsed.path == "/status":
            self._send_json(200, self._status_payload())
            return
        if parsed.path == "/intensity":
            self._send_json(200, {"ok": True, "intensity": get_intensity()})
            return
        if parsed.path == "/safety":
            self._send_json(200, {"ok": True, "safety": get_safety_status()})
            return
        if parsed.path == "/queue":
            self._send_json(200, {"ok": True, "queue": get_effect_queue()})
            return
        if parsed.path == "/monitors":
            self._send_json(200, {"ok": True, "monitors": list_monitors()})
            return
        if parsed.path == "/processes":
            self._send_json(200, {"ok": True, "processes": list_windowed_processes()})
            return
        if parsed.path == "/flashbang":
            # Keep backward compatibility for existing GET flashbang webhook rules, while blocking browser <img>/cross-site triggers
            fetch_dest = (self.headers.get("Sec-Fetch-Dest") or "").strip().lower()
            fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
            if fetch_dest in ("image", "audio", "video", "embed", "object", "script", "style") or fetch_site == "cross-site":
                self._send_json(403, {"ok": False, "error": "Cross-site or media-tag GET blocked"})
                return
            qs = parse_qs(parsed.query)
            data: dict[str, object] = {k: v[0] for k, v in qs.items()}
            self._handle_flashbang(data)
            return
        if parsed.path in ("/key", "/kill", "/freeze", "/chaos", "/panic", "/pause", "/unfreeze", "/logs/clear", "/queue/skip", "/queue/clear"):
            self._send_json(405, {"ok": False, "error": "Use POST for action endpoints"})
            return
        self._send_json(404, {"ok": False, "error": "Not found"})

    def do_POST(self) -> None:
        if not self._check_request_security():
            return
        parsed = urlparse(self.path)
        if parsed.path == "/unfreeze":
            clear_freeze("http")
            self._send_json(200, {"ok": True, "frozen": False})
            return
        if parsed.path == "/panic":
            clear_effect_queue()
            panic_stop("http")
            self._send_json(200, {"ok": True, "panic": True})
            return
        if parsed.path == "/logs/clear":
            clear_logs()
            self._send_json(200, {"ok": True})
            return
        if parsed.path == "/queue/skip":
            skipped = skip_effect_queue()
            self._send_json(200, {"ok": True, "skipped": skipped, "queue": get_effect_queue()})
            return
        if parsed.path == "/queue/clear":
            cleared = clear_effect_queue()
            self._send_json(200, {"ok": True, "cleared": cleared, "queue": get_effect_queue()})
            return
        if parsed.path == "/pause":
            data, ok = self._read_optional_json()
            if not ok or data is None:
                return
            self._handle_pause(data if "paused" in data else None)
            return
        if parsed.path == "/intensity":
            data, ok = self._read_optional_json()
            if not ok or data is None:
                return
            if "intensity" not in data:
                self._send_json(400, {"ok": False, "error": "Missing intensity"})
                return
            val = set_intensity(data.get("intensity"))
            self._send_json(200, {"ok": True, "intensity": val})
            return
        if parsed.path == "/safety":
            data, ok = self._read_optional_json()
            if not ok or data is None:
                return
            status = update_safety_config(data)
            self._send_json(200, {"ok": True, "safety": status})
            return
        if parsed.path not in ("/key", "/flashbang", "/kill", "/freeze", "/chaos"):
            self._send_json(404, {"ok": False, "error": "Not found"})
            return

        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":
            self._send_json(415, {"ok": False, "error": "Content-Type must be application/json"})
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
        if parsed.path == "/chaos":
            self._handle_chaos(data)
            return
        self._handle_key(data)

    def log_message(self, format: str, *args: object) -> None:
        # Suppress noisy per-request HTTP logs; log_event logs actions cleanly.
        return


def main() -> None:
    parser = argparse.ArgumentParser(description="tiklive local Windows bridge v3.0")
    parser.add_argument("--port", type=int, default=PORT, help=f"Port to listen on (default {PORT})")
    args = parser.parse_args()
    listen_port = args.port
    server = ThreadingHTTPServer((HOST, listen_port), BridgeHandler)
    admin_tag = "Administrator" if is_admin() else "Standard User"
    print(f"tiklive key bridge v{BRIDGE_VERSION} listening on http://{HOST}:{listen_port} ({admin_tag})", flush=True)
    print(f"INPUT struct size: {ctypes.sizeof(INPUT)} bytes", flush=True)
    for m in list_monitors():
        print(f"  {m['label']} at ({m['x']}, {m['y']})", flush=True)
    log_event("status", f"Bridge v{BRIDGE_VERSION} ready ({admin_tag})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.", flush=True)
    finally:
        panic_stop("shutdown")
        server.server_close()


if __name__ == "__main__":
    main()
