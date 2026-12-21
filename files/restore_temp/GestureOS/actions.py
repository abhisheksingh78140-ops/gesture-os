"""GestureOS - every computer action a gesture can trigger."""
import datetime
import subprocess
import sys
import time
import webbrowser

import pyautogui

import config

pyautogui.FAILSAFE = False
pyautogui.PAUSE = 0

IS_WIN = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"

if IS_WIN:
    try:                      # make Windows report real pixels, not scaled ones (125% / 150% displays)
        import ctypes
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


# ------------------------------------------------------- screen and cursor
def screen_size():
    """Real resolution of the primary monitor in pixels (read every time, never cached)."""
    if IS_WIN:
        try:
            import ctypes
            u = ctypes.windll.user32
            w, h = int(u.GetSystemMetrics(0)), int(u.GetSystemMetrics(1))
            if w > 0 and h > 0:
                return w, h
        except Exception:
            pass
    w, h = pyautogui.size()
    return int(w), int(h)


def get_cursor():
    if IS_WIN:
        try:
            import ctypes
            from ctypes import wintypes
            pt = wintypes.POINT()
            ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
            return int(pt.x), int(pt.y)
        except Exception:
            pass
    x, y = pyautogui.position()
    return int(x), int(y)


def set_cursor(x, y):
    """Move the cursor instantly to absolute pixel (x, y) - uses the Win32 call directly."""
    if IS_WIN:
        try:
            import ctypes
            ctypes.windll.user32.SetCursorPos(int(x), int(y))
            return
        except Exception:
            pass
    pyautogui.moveTo(int(x), int(y))

# param: None | "app" | "hotkey" | "text"
# continuous: handled every frame by the engine (cursor, scroll, volume ...)
# confirm: asks for a thumbs-up before it runs
ACTIONS = {
    "none":                 {"label": "Do nothing"},
    "move_cursor":          {"label": "Move mouse cursor", "continuous": True},
    "left_click":           {"label": "Left click / drag"},
    "right_click":          {"label": "Right click"},
    "double_click":         {"label": "Double click"},
    "scroll":               {"label": "Scroll up / down", "continuous": True},
    "prev_tab":             {"label": "Previous browser tab"},
    "next_tab":             {"label": "Next browser tab"},
    "minimize_window":      {"label": "Minimize active window"},
    "maximize_window":      {"label": "Maximize active window"},
    "close_window":         {"label": "Close active window (confirm)", "confirm": True},
    "switch_app":           {"label": "Switch application (Alt+Tab)"},
    "open_app":             {"label": "Open application / website", "param": "app"},
    "screenshot":           {"label": "Take screenshot"},
    "volume_control":       {"label": "Volume up / down", "continuous": True},
    "volume_mute":          {"label": "Mute volume"},
    "play_pause":           {"label": "Play / pause media"},
    "brightness_control":   {"label": "Brightness up / down", "continuous": True},
    "virtual_desktop_left": {"label": "Virtual desktop left"},
    "virtual_desktop_right": {"label": "Virtual desktop right"},
    "task_view":            {"label": "Task view / all windows"},
    "show_desktop":         {"label": "Show desktop"},
    "hotkey":               {"label": "Press keyboard shortcut", "param": "hotkey"},
    "type_text":            {"label": "Type text", "param": "text"},
    "emergency_stop":       {"label": "Emergency stop (Esc, stop media)"},
    "pause_toggle":         {"label": "Pause / resume gesture control"},
    "confirm":              {"label": "Confirm pending action"},
    "toggle_keyboard":      {"label": "Show / hide virtual keyboard"},
    "toggle_airwrite":      {"label": "Air writing on / off"},
}


def _hk(*keys):
    pyautogui.hotkey(*keys)


def _safe_press(key):
    try:
        pyautogui.press(key)
        return True
    except Exception:
        return False


# ------------------------------------------------------------ window control
def minimize_window():
    if IS_WIN:
        import ctypes
        u = ctypes.windll.user32
        u.ShowWindow(u.GetForegroundWindow(), 6)      # SW_MINIMIZE
    elif IS_MAC:
        _hk("command", "m")
    else:
        _hk("super", "down")
    return "Active window minimized"


def maximize_window():
    if IS_WIN:
        import ctypes
        u = ctypes.windll.user32
        u.ShowWindow(u.GetForegroundWindow(), 3)      # SW_MAXIMIZE
    elif IS_MAC:
        _hk("ctrl", "command", "f")
    else:
        _hk("super", "up")
    return "Active window maximized"


def close_window():
    if IS_MAC:
        _hk("command", "w")
    else:
        _hk("alt", "f4")
    return "Active window closed"


def switch_app():
    _hk("command" if IS_MAC else "alt", "tab")
    return "Switched application"


def task_view():
    if IS_WIN:
        _hk("win", "tab")
    elif IS_MAC:
        _hk("ctrl", "up")
    else:
        _hk("super")
    return "Task view opened"


def show_desktop():
    if IS_WIN:
        _hk("win", "d")
    elif IS_MAC:
        _hk("fn", "f11")
    else:
        _hk("super", "d")
    return "Desktop shown"


def virtual_desktop(direction):
    if IS_WIN:
        _hk("ctrl", "win", direction)
    elif IS_MAC:
        _hk("ctrl", direction)
    else:
        _hk("ctrl", "alt", direction)
    return "Virtual desktop " + direction


# ------------------------------------------------------------------- others
def screenshot():
    config.SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    name = datetime.datetime.now().strftime("screenshot_%Y%m%d_%H%M%S.png")
    path = config.SCREENSHOT_DIR / name
    pyautogui.screenshot().save(str(path))
    return "Screenshot saved: " + str(path)


def open_app(target):
    target = (target or config.DEFAULT_APP).strip()
    if target.startswith(("http://", "https://", "www.")):
        webbrowser.open(target if target.startswith("http") else "https://" + target)
    elif IS_WIN:
        subprocess.Popen(target, shell=True)
    elif IS_MAC:
        subprocess.Popen(["open", "-a", target])
    else:
        subprocess.Popen(target.split())
    return "Opened " + target


def volume(up, steps=1):
    for _ in range(max(1, steps)):
        _safe_press("volumeup" if up else "volumedown")
    return "Volume " + ("up" if up else "down")


def brightness(up, amount=5):
    try:
        import screen_brightness_control as sbc
        cur = sbc.get_brightness(display=0)
        cur = cur[0] if isinstance(cur, (list, tuple)) else cur
        sbc.set_brightness(max(0, min(100, int(cur) + (amount if up else -amount))), display=0)
        return "Brightness " + ("up" if up else "down")
    except ImportError:
        return "Brightness needs: pip install screen-brightness-control"
    except Exception as e:
        return "Brightness not supported on this display (%s)" % e


def emergency_stop():
    for _ in range(3):
        _safe_press("esc")
        time.sleep(0.04)
    _safe_press("stop")
    return "Esc sent, media stop sent"


def run_hotkey(text):
    keys = [k.strip().lower() for k in (text or "").replace(" ", "").split("+") if k.strip()]
    if not keys:
        return "No shortcut set"
    pyautogui.hotkey(*keys)
    return "Pressed " + "+".join(keys)


def execute(action_id, params=None):
    """Run a one-shot action and return a short message for the activity log."""
    p = (params or {}).get("text", "")
    if action_id == "left_click":
        pyautogui.click(); return "Left click"
    if action_id == "right_click":
        pyautogui.rightClick(); return "Right click"
    if action_id == "double_click":
        pyautogui.doubleClick(); return "Double click"
    if action_id == "prev_tab":
        _hk("ctrl", "shift", "tab"); return "Previous tab"
    if action_id == "next_tab":
        _hk("ctrl", "tab"); return "Next tab"
    if action_id == "minimize_window":
        return minimize_window()
    if action_id == "maximize_window":
        return maximize_window()
    if action_id == "close_window":
        return close_window()
    if action_id == "switch_app":
        return switch_app()
    if action_id == "open_app":
        return open_app(p)
    if action_id == "screenshot":
        return screenshot()
    if action_id == "volume_mute":
        _safe_press("volumemute"); return "Volume muted"
    if action_id == "play_pause":
        _safe_press("playpause"); return "Play / pause"
    if action_id == "virtual_desktop_left":
        return virtual_desktop("left")
    if action_id == "virtual_desktop_right":
        return virtual_desktop("right")
    if action_id == "task_view":
        return task_view()
    if action_id == "show_desktop":
        return show_desktop()
    if action_id == "hotkey":
        return run_hotkey(p)
    if action_id == "type_text":
        pyautogui.write(p, interval=0.02); return "Typed text"
    if action_id == "emergency_stop":
        return emergency_stop()
    return "Nothing to do"
