"""GestureOS - settings, default gesture mapping and profile storage."""
import copy
import json
import re
import sys
from pathlib import Path

HOME = Path.home() / ".gestureos"
PROFILE_DIR = HOME / "profiles"
SETTINGS_FILE = HOME / "settings.json"
AIRWRITE_FILE = HOME / "airwriting.json"
SCREENSHOT_DIR = Path.home() / "Pictures" / "GestureOS_Screenshots"

for _d in (HOME, PROFILE_DIR):
    _d.mkdir(parents=True, exist_ok=True)

if sys.platform.startswith("win"):
    DEFAULT_APP = "calc"
elif sys.platform == "darwin":
    DEFAULT_APP = "Calculator"
else:
    DEFAULT_APP = "gnome-calculator"

DEFAULT_SETTINGS = {
    "camera_index": 0,
    "resolution": "640x480",
    "mirror": True,
    "cursor_sensitivity": 7,     # 1..10: higher = a SMALLER hand movement crosses the whole screen
    "smoothing": 4,              # 1 = raw / instant ... 20 = very smooth
    "frame_margin": 0.15,        # (old setting, no longer used)
    "control_hand": "Right",     # the hand that moves the mouse
    "second_hand": "shortcuts",  # "shortcuts" = other hand can trigger gestures, "off" = ignore it
    "model_complexity": 1,       # 1 = accurate hand model (better thumb / fist), 0 = faster
    "swipe_sensitivity": 5,      # 1..10
    "pinch_sensitivity": 5,      # 1..10
    "detection_confidence": 0.7,
    "tracking_confidence": 0.6,
    "hold_time": 0.6,            # seconds a pose must be held to trigger
    "show_landmarks": True,
    "last_profile": "Default",
}


def load_settings():
    s = dict(DEFAULT_SETTINGS)
    try:
        if SETTINGS_FILE.exists():
            s.update(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")))
    except Exception:
        pass
    return s


def save_settings(settings):
    SETTINGS_FILE.write_text(json.dumps(settings, indent=2), encoding="utf-8")


# ---------------------------------------------------------------- gestures
def _g(label, desc, action, params=None, hold=None):
    g = {"label": label, "description": desc, "action": action,
         "params": params or {}, "enabled": True, "type": "builtin"}
    if hold is not None:
        g["hold"] = hold
    return g


BUILTIN_GESTURES = {
    "index_point": _g("Index finger", "Only the index finger up", "move_cursor"),
    "pinch": _g("Thumb + index pinch", "Quick pinch = click, pinch and hold = drag", "left_click"),
    "two_fingers": _g("Two fingers", "Index + middle up, move hand up/down", "scroll"),
    "swipe_left": _g("Swipe left", "Open palm, quick move to the left", "prev_tab"),
    "swipe_right": _g("Swipe right", "Open palm, quick move to the right", "next_tab"),
    "fist": _g("Closed fist", "All fingers closed (hold)", "minimize_window", hold=0.8),
    "open_palm": _g("Open palm", "Hold still to pause / resume control", "pause_toggle", hold=1.5),
    "thumb_up": _g("Thumb up", "Confirms a pending action", "confirm", hold=0.4),
    "pinch_middle": _g("Thumb + middle pinch", "Right click", "right_click"),
    "three_fingers": _g("Three fingers", "Index, middle, ring up (hold)", "switch_app", hold=0.7),
    "four_fingers": _g("Four fingers", "Four fingers up, thumb tucked (hold)", "maximize_window", hold=1.0),
    "shaka": _g("Thumb + pinky", "Shaka sign (hold)", "screenshot", hold=0.8),
    "rock": _g("Index + pinky", "Rock sign (hold)", "open_app", {"text": DEFAULT_APP}, hold=0.8),
    "l_shape": _g("L shape", "Thumb + index out, move hand up/down", "volume_control"),
    "pinky_only": _g("Pinky only", "Only pinky up, move hand up/down", "brightness_control"),
    "swipe_up": _g("Swipe up", "Open palm, quick move up", "task_view"),
    "swipe_down": _g("Swipe down", "Open palm, quick move down", "close_window"),
    "desktop_left": _g("3-finger swipe left", "Three fingers, swipe left", "virtual_desktop_left"),
    "desktop_right": _g("3-finger swipe right", "Three fingers, swipe right", "virtual_desktop_right"),
    "pinch_ring": _g("Thumb + ring pinch", "Show / hide the virtual keyboard", "toggle_keyboard"),
    "pinch_pinky": _g("Thumb + pinky pinch", "Turn air writing on / off", "toggle_airwrite"),
}


def default_profile(name="Default"):
    return {"name": name, "version": 1, "gestures": copy.deepcopy(BUILTIN_GESTURES)}


# ---------------------------------------------------------------- profiles
def _safe(name):
    return re.sub(r"[^A-Za-z0-9_\- ]", "", name).strip() or "profile"


safe_name = _safe


def profile_path(name):
    return PROFILE_DIR / (_safe(name) + ".json")


def save_profile(profile):
    profile_path(profile["name"]).write_text(json.dumps(profile, indent=2), encoding="utf-8")


def ensure_default_profile():
    if not profile_path("Default").exists():
        save_profile(default_profile("Default"))


def list_profiles():
    ensure_default_profile()
    return sorted(p.stem for p in PROFILE_DIR.glob("*.json"))


def _merge_builtins(profile):
    """Make sure an older profile still contains every built-in gesture."""
    g = profile.setdefault("gestures", {})
    for k, v in BUILTIN_GESTURES.items():
        if k not in g:
            g[k] = copy.deepcopy(v)
    return profile


def load_profile(name):
    try:
        data = json.loads(profile_path(name).read_text(encoding="utf-8"))
        data["name"] = data.get("name") or name
        return _merge_builtins(data)
    except Exception:
        return default_profile(name)


def delete_profile(name):
    try:
        profile_path(name).unlink()
    except FileNotFoundError:
        pass


def restore_defaults(profile):
    """Reset every built-in gesture to factory settings (custom ones are kept)."""
    for k, v in BUILTIN_GESTURES.items():
        profile["gestures"][k] = copy.deepcopy(v)
    return profile


def export_profile(profile, path):
    Path(path).write_text(json.dumps(profile, indent=2), encoding="utf-8")


def import_profile(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if "gestures" not in data:
        raise ValueError("Not a GestureOS profile")
    data["name"] = data.get("name") or Path(path).stem
    return _merge_builtins(data)
