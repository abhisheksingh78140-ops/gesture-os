"""GestureOS - the real-time engine (runs in its own thread).

webcam frame -> MediaPipe (up to 2 hands) -> hand assignment (mouse hand / second hand)
             -> pose / swipe / custom-ML recognition -> gesture -> action in the active profile
             -> PyAutoGUI / Win32

Two hands are tracked independently. The configured "control hand" (Settings, default Right)
is the MOUSE hand: only it moves the cursor, scrolls, drags and changes volume. The other hand
can still trigger shortcut gestures (swipes, poses, right click ...) unless it is switched off.
"""
import math
import sys
import time
from collections import Counter, deque

import cv2
import numpy as np
import pyautogui

from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QImage

import actions
import config
from recognizer import (AirWriter, CustomClassifier, SwipeDetector, TIP, classify_static, d2,
                        features, finger_ratio, finger_states, hand_size, open_amount)

PINCH_NAMES = {"index": "pinch", "middle": "pinch_middle",
               "ring": "pinch_ring", "pinky": "pinch_pinky"}
EDGE_GESTURES = {"pinch", "pinch_middle", "pinch_ring", "pinch_pinky"}
ACTION_COOLDOWN = 1.2
EDGE_COOLDOWN = 0.8
CONFIRM_TIMEOUT = 6.0
DRAG_DEADZONE = 0.015        # palm movement (fraction of the frame) before a held pinch becomes a drag
LOST_GRACE = 0.25            # keep a held click alive if the hand vanishes for a split second

HAND_CONNECTIONS = [(0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8), (5, 9), (9, 10),
                    (10, 11), (11, 12), (9, 13), (13, 14), (14, 15), (15, 16), (13, 17), (17, 18),
                    (18, 19), (19, 20), (0, 17)]
FINGERTIPS = (4, 8, 12, 16, 20)
PRIMARY_COL = (80, 220, 80)      # green  (BGR) - mouse hand
SECOND_COL = (255, 160, 60)      # blue   (BGR) - second hand


class HandState:
    """Everything the engine remembers about ONE hand, so two hands never interfere."""

    def __init__(self, role):
        self.role = role                       # "primary" (mouse hand) or "secondary"
        self.reset()

    def reset(self):
        self.present = False
        self.label = ""
        self.last_seen = 0.0
        self.last_wrist = None
        self.sm = None                         # stabilised landmarks
        self.stable = None
        self.gesture = "-"
        self.hist = deque(maxlen=5)
        self.pinch_finger = None
        self.cand = None
        self.on_cnt = 0
        self.off_cnt = 0
        self.pinch_dist = 9.0                  # thumb-index distance / hand size
        self.enter = 0.4
        self.swipe_palm = SwipeDetector()
        self.swipe_three = SwipeDetector()
        self.swipe_lock_until = 0.0
        self.prev_gesture = None
        self.hold_name = None
        self.hold_start = 0.0
        self.hold_pos = (0.0, 0.0)
        self.hold_fired = False
        self.hold_progress = 0.0
        self.cont_name = None
        self.cont_start = 0.0
        self.cont_ref = None
        self.mouse_down = False
        self.drag_active = False
        self.pinch_t0 = 0.0
        self.anchor = (0.0, 0.0)
        self.palm_ref = (0.0, 0.0)
        self.finger_debug = ""


class GestureEngine(QThread):
    frame_ready = Signal(QImage)
    log_event = Signal(str, str, str)       # gesture, action, message
    status_changed = Signal(dict)
    confirm_needed = Signal(str)
    confirm_cleared = Signal()
    keyboard_toggled = Signal()
    sample_captured = Signal(int)
    capture_done = Signal(list)
    letter_recognized = Signal(str, float)
    teach_done = Signal(str, int)
    error = Signal(str)

    def __init__(self, settings, profile):
        super().__init__()
        self.settings = settings
        self.profile = profile
        self.control_enabled = True
        self.paused = False
        self.airwrite = False
        self.teach_letter = None
        self._running = False
        self._cap_req = None
        self.classifier = CustomClassifier()
        self.reload_classifier()
        self.writer = AirWriter(config.AIRWRITE_FILE)
        self._reset_state()

    # ------------------------------------------------------------ public API
    def reload_classifier(self):
        samples = {k: g["samples"] for k, g in self.profile["gestures"].items()
                   if g.get("type") == "custom" and g.get("samples")}
        clf = CustomClassifier()
        clf.train(samples)
        self.classifier = clf

    def set_profile(self, profile):
        self.profile = profile
        self.reload_classifier()

    def request_capture(self, count=30, interval=0.12):
        self._cap_req = {"left": count, "interval": interval, "next": 0.0, "vecs": []}

    def cancel_capture(self):
        self._cap_req = None

    def set_airwrite(self, flag):
        self.airwrite = bool(flag)
        self.pen_down = False
        self.stroke = []
        self.last_stroke = []
        if not flag:
            self.teach_letter = None

    def confirm_pending(self):
        msg = self._confirm_now()
        self.log_event.emit("Dashboard", "Confirm", msg)

    def stop(self):
        self._running = False
        self.wait(4000)

    # --------------------------------------------------------------- state
    def _reset_state(self):
        self.hands = {"primary": HandState("primary"), "secondary": HandState("secondary")}
        self.cx = None                         # current cursor position (float pixels)
        self.cy = None
        self.last_fire = {}
        self.last_cont_log = {}
        self.pending = None
        self.pen_down = False
        self.stroke = []
        self.last_stroke = []
        self.last_stroke_time = 0.0
        self.last_letter = ""
        self.current_gesture = "-"
        self.flash_text = ""
        self.flash_until = 0.0

    # ----------------------------------------------------------------- loop
    def run(self):
        try:
            import mediapipe as mp
            if not hasattr(mp, "solutions"):
                raise RuntimeError("This MediaPipe version has no 'solutions' API. "
                                   "Install it with: pip install mediapipe==0.10.14 (Python 3.8-3.11).")
            s = self.settings
            w, h = (int(v) for v in s["resolution"].split("x"))
            idx = int(s["camera_index"])
            cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW) if sys.platform.startswith("win") else cv2.VideoCapture(idx)
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, w)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, h)
            if not cap.isOpened():
                raise RuntimeError("Could not open the webcam (index %d). Close other apps using the camera, "
                                   "or change the camera index in Settings." % idx)
            hands = mp.solutions.hands.Hands(
                max_num_hands=2,                                   # track BOTH hands
                model_complexity=int(s.get("model_complexity", 1)),
                min_detection_confidence=float(s["detection_confidence"]),
                min_tracking_confidence=float(s["tracking_confidence"]))
        except Exception as e:
            self.error.emit(str(e))
            self.status_changed.emit(self._status(False, 0))
            return

        self._running = True
        self._reset_state()
        fails, frames, fps, t_fps, t_status = 0, 0, 0.0, time.time(), 0.0
        try:
            while self._running:
                ok, frame = cap.read()
                if not ok:
                    fails += 1
                    if fails > 60:
                        self.error.emit("The webcam stopped sending frames.")
                        break
                    time.sleep(0.01)
                    continue
                fails = 0
                if self.settings.get("mirror", True):
                    frame = cv2.flip(frame, 1)
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                rgb.flags.writeable = False
                result = hands.process(rgb)
                now = time.time()

                dets = []
                if result.multi_hand_landmarks:
                    for i, hl in enumerate(result.multi_hand_landmarks):
                        label, score = "Right", 1.0
                        if result.multi_handedness and i < len(result.multi_handedness):
                            c = result.multi_handedness[i].classification[0]
                            label, score = c.label, c.score
                        pts = np.array([[p.x, p.y, p.z] for p in hl.landmark], dtype=float)
                        dets.append((pts, label, score))
                self._process_detections(dets, now)

                self._check_pending(now)
                self._draw_overlay(frame, now)
                out = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                hh, ww, ch = out.shape
                self.frame_ready.emit(QImage(out.data, ww, hh, ch * ww, QImage.Format.Format_RGB888).copy())

                frames += 1
                if now - t_fps >= 1.0:
                    fps, frames, t_fps = frames / (now - t_fps), 0, now
                if now - t_status > 0.25:
                    t_status = now
                    self.status_changed.emit(self._status(True, fps))
        except Exception as e:
            self.error.emit("Engine error: %s" % e)
        finally:
            self._running = False
            try:
                for hs in self.hands.values():
                    if hs.mouse_down:
                        pyautogui.mouseUp()
                        hs.mouse_down = False
            except Exception:
                pass
            cap.release()
            hands.close()
            self.status_changed.emit(self._status(False, 0))

    def _status(self, running, fps):
        p, s = self.hands["primary"], self.hands["secondary"]
        want = self.settings.get("control_hand", "Right")
        hands_txt = "Mouse hand (%s): %s  |  2nd hand: %s" % (
            want, "tracking" if p.present else "not visible", "tracking" if s.present else "not visible")
        label = self.profile["gestures"].get(self.current_gesture, {}).get("label", self.current_gesture)
        return {"running": running, "control": self.control_enabled, "paused": self.paused,
                "airwrite": self.airwrite, "gesture": label, "fps": fps, "hands": hands_txt,
                "profile": self.profile.get("name", "Default")}

    # ------------------------------------------------- two-hand bookkeeping
    def _process_detections(self, dets, now):
        """dets: list of (landmarks[21x3], handedness label, score). Called once per camera frame."""
        assigned = self._assign(dets, now)
        for role in ("primary", "secondary"):
            hs = self.hands[role]
            if role in assigned:
                pts, label = assigned[role]
                hs.label = label
                self._on_hand(hs, pts, now)
            else:
                self._on_no_hand(hs, now)
        p, s = self.hands["primary"], self.hands["secondary"]
        self.current_gesture = p.gesture if p.present else (s.gesture if s.present else "-")

    def _assign(self, dets, now):
        """Decide which detected hand is the MOUSE hand and which is the second hand.

        * two hands visible -> the hand MediaPipe labels as the control hand is the mouse hand
          (if both carry the same label the hand on the correct side of the image wins)
        * one hand visible  -> it keeps the role of whichever hand was last seen closest to it,
          so control never jumps to the other hand just because a label flickered."""
        want = self.settings.get("control_hand", "Right")
        out = {}
        if not dets:
            return out
        if len(dets) >= 2:
            two = sorted(dets[:2], key=lambda d: -d[2])
            matches = [d for d in two if d[1] == want]
            if len(matches) == 1:
                prim = matches[0]
            else:       # the image is mirrored: the user's right hand appears on the right side
                prim = max(two, key=lambda d: d[0][0][0]) if want == "Right" else min(two, key=lambda d: d[0][0][0])
            sec = two[1] if prim is two[0] else two[0]
            out["primary"] = (prim[0], prim[1])
            out["secondary"] = (sec[0], sec[1])
            return out
        pts, label, _ = dets[0]
        best, best_d = None, 9.0
        for role, hs in self.hands.items():
            if hs.last_wrist is not None and now - hs.last_seen < 0.5:
                dd = math.hypot(pts[0][0] - hs.last_wrist[0], pts[0][1] - hs.last_wrist[1])
                if dd < best_d:
                    best, best_d = role, dd
        if best is not None and best_d < 0.25:
            role = best
        else:
            role = "primary" if label == want else "secondary"
        out[role] = (pts, label)
        return out

    def _smooth(self, hs, raw, now):
        """Stabilise landmarks. A landmark that 'teleports' relative to the wrist in one frame
        (this is what made the thumb draw strange lines in a closed fist) is mostly ignored."""
        if hs.sm is None or now - hs.last_seen > 0.3:
            hs.sm = raw.copy()
            return hs.sm
        prev = hs.sm
        size = hand_size(prev)
        rel_old = prev[:, :2] - prev[0, :2]
        rel_new = raw[:, :2] - raw[0, :2]
        jump = np.linalg.norm(rel_new - rel_old, axis=1) / size
        a = np.where(jump > 0.6, 0.15, 0.7)
        rel = rel_old + a[:, None] * (rel_new - rel_old)
        wrist = prev[0, :2] + 0.8 * (raw[0, :2] - prev[0, :2])
        out = raw.copy()
        out[:, :2] = wrist + rel
        out[0, :2] = wrist
        hs.sm = out
        return out

    # ----------------------------------------------------------- hand logic
    def _on_hand(self, hs, raw, now):
        s = self.settings
        pts = self._smooth(hs, raw, now)
        hs.present = True
        hs.last_seen = now
        hs.last_wrist = (pts[0][0], pts[0][1])
        size = hand_size(pts)
        hs.enter = 0.20 + 0.04 * float(s["pinch_sensitivity"])
        pinch = self._pinch_update(hs, pts, size)
        static = classify_static(pts)
        hs.finger_debug = "".join("1" if f else "0" for f in finger_states(pts))

        # --- training sample capture (custom gestures) from whichever hand is shown
        cr = self._cap_req
        if cr is not None and now >= cr["next"]:
            cr["vecs"].append(features(pts).tolist())
            cr["left"] -= 1
            cr["next"] = now + cr["interval"]
            self.sample_captured.emit(len(cr["vecs"]))
            if cr["left"] <= 0:
                self._cap_req = None
                self.capture_done.emit(cr["vecs"])

        # --- which gesture is this hand making?
        if pinch:
            gesture = PINCH_NAMES[pinch]
            hs.hist.clear()
        else:
            custom = self.classifier.predict(features(pts)) if self.classifier.ready else None
            raw_g = custom or static
            if hs.stable in PINCH_NAMES.values():
                # the pinch just ended: leave the pinch state immediately so the mouse button is
                # released without delay (otherwise fast double clicks merge into one)
                hs.hist.clear()
                hs.hist.extend([raw_g] * 3)
                gesture = raw_g
            else:
                hs.hist.append(raw_g)
                common, cnt = Counter(hs.hist).most_common(1)[0]
                gesture = common if cnt >= 3 else hs.stable
        hs.stable = gesture
        hs.gesture = gesture or "-"

        # --- swipes (fast palm / three-finger movement)
        swipe = None
        thr = max(0.12, 0.42 - 0.035 * float(s["swipe_sensitivity"]))
        if not pinch and static in ("open_palm", "four_fingers"):
            hs.swipe_three.reset()
            d = hs.swipe_palm.update(pts[9][0], pts[9][1], now, thr)
            swipe = ("swipe_" + d) if d else None
        elif not pinch and static == "three_fingers":
            hs.swipe_palm.reset()
            d = hs.swipe_three.update(pts[9][0], pts[9][1], now, thr)
            swipe = ("desktop_" + d) if d in ("left", "right") else None
        else:
            hs.swipe_palm.reset()
            hs.swipe_three.reset()

        # --- air writing uses the mouse hand as the pen
        if self.airwrite and hs.role == "primary":
            self._airwrite_step(hs, raw, pinch, now)

        if self._cap_req is not None or not self.control_enabled:
            self._reset_hold(hs)
            self._end_continuous(hs)
            self._pinch_logic(hs, False, pts, now)
            hs.prev_gesture = gesture
            return gesture

        self._dispatch(hs, gesture, swipe, pts, now)
        return gesture

    def _on_no_hand(self, hs, now):
        hs.present = False
        hs.gesture = "-"
        if hs.mouse_down and now - hs.last_seen < LOST_GRACE:
            return                              # a split-second detection drop must not cancel a click / drag
        hs.stable = None
        hs.hist.clear()
        hs.pinch_finger = None
        hs.cand = None
        hs.on_cnt = hs.off_cnt = 0
        hs.pinch_dist = 9.0
        hs.swipe_palm.reset()
        hs.swipe_three.reset()
        self._reset_hold(hs)
        self._end_continuous(hs)
        self._pinch_logic(hs, False, None, now)
        hs.prev_gesture = None
        hs.finger_debug = ""
        if hs.role == "primary" and self.airwrite and self.pen_down:
            self._finish_stroke()

    # ---------------------------------------------------------------- pinch
    def _pinch_update(self, hs, pts, size):
        """Thumb touching a fingertip. Needs 2 consecutive frames to start and 2 to end,
        with a wide gap between 'start' and 'end' distances (hysteresis), so it never flickers."""
        enter = hs.enter
        leave = enter * 1.35
        dists = {n: d2(pts[4], pts[TIP[n]]) / size for n in PINCH_NAMES}
        hs.pinch_dist = dists["index"]
        if hs.pinch_finger:
            n = hs.pinch_finger
            if dists[n] < leave:
                hs.off_cnt = 0
                return n
            hs.off_cnt += 1
            if hs.off_cnt >= 2:
                hs.pinch_finger, hs.off_cnt = None, 0
                return None
            return n
        cands = []
        for n in PINCH_NAMES:
            if dists[n] >= enter:
                continue
            # the touching finger must not be curled into the palm (that is a fist, not a pinch)
            if open_amount(pts, n) < 0.42:
                continue
            if n != "index" and finger_ratio(pts, n) < 0.8:
                continue
            cands.append(n)
        if cands:
            n = min(cands, key=dists.get)
            hs.on_cnt = hs.on_cnt + 1 if hs.cand == n else 1
            hs.cand = n
            if hs.on_cnt >= 2:
                hs.pinch_finger, hs.on_cnt, hs.cand = n, 0, None
                return n
        else:
            hs.cand, hs.on_cnt = None, 0
        return None

    def _palm(self, pts):
        c = pts[[0, 5, 9, 13, 17], :2].mean(axis=0)
        return float(c[0]), float(c[1])

    def _pinch_logic(self, hs, active, pts, now):
        """Press-and-hold mouse button.

        pinch starts  -> mouse button goes DOWN once, cursor is frozen where it was
        quick release -> that is a normal click (double pinch = double click)
        held + hand moves -> drag; release -> button UP. No repeated clicks while held."""
        if active:
            if not hs.mouse_down:
                self.cx, self.cy = (float(v) for v in actions.get_cursor())
                hs.anchor = (self.cx, self.cy)
                hs.palm_ref = self._palm(pts)
                hs.drag_active = False
                hs.pinch_t0 = now
                pyautogui.mouseDown()
                hs.mouse_down = True
                self._flash("PINCH", 0.5)
            else:
                palm = self._palm(pts)
                dx, dy = palm[0] - hs.palm_ref[0], palm[1] - hs.palm_ref[1]
                if not hs.drag_active and math.hypot(dx, dy) > DRAG_DEADZONE:
                    hs.drag_active = True
                    hs.anchor = (self.cx, self.cy)        # start dragging smoothly from here
                    hs.palm_ref = palm
                    self.log_event.emit("Thumb + index pinch", "Drag", "Drag started")
                    dx = dy = 0.0
                if hs.drag_active:
                    area = self._area()
                    W, H = actions.screen_size()
                    self._move_cursor_to(hs.anchor[0] + dx / area * W, hs.anchor[1] + dy / area * H)
        elif hs.mouse_down:
            pyautogui.mouseUp()
            hs.mouse_down = False
            if hs.drag_active:
                hs.drag_active = False
                self._flash("DROP", 0.6)
                self.log_event.emit("Thumb + index pinch", "Drag", "Drag finished")
            else:
                self._flash("CLICK", 0.6)
                self.log_event.emit("Thumb + index pinch", "Left click", "Left click")

    # ------------------------------------------------------------- dispatch
    def _dispatch(self, hs, gesture, swipe, pts, now):
        primary = hs.role == "primary"
        prev = hs.prev_gesture
        hs.prev_gesture = gesture
        if not primary and self.settings.get("second_hand", "shortcuts") == "off":
            self._reset_hold(hs)
            self._end_continuous(hs)
            return
        entries = self.profile["gestures"]

        if swipe:
            hs.swipe_lock_until = now + 1.0
            self._reset_hold(hs)
            self._pinch_logic(hs, False, pts, now)
            self._fire(swipe, now)
            return
        if now < hs.swipe_lock_until and gesture in ("open_palm", "four_fingers", "three_fingers"):
            self._reset_hold(hs)          # the open hand after a swipe must not trigger pause / maximize
            return

        entry = entries.get(gesture) if gesture else None
        usable = bool(entry) and entry.get("enabled", True) and entry.get("action") not in (None, "none")
        aid = entry.get("action") if usable else None

        # pinch = click / drag, mouse hand only
        click_pinch = primary and usable and gesture == "pinch" and aid == "left_click" \
            and not self.paused and not self.airwrite
        self._pinch_logic(hs, click_pinch, pts, now)
        if click_pinch:
            self._reset_hold(hs)
            self._end_continuous(hs)
            return

        if not usable or aid not in actions.ACTIONS:
            self._reset_hold(hs)
            self._end_continuous(hs)
            return
        if self.paused and aid != "pause_toggle":
            self._reset_hold(hs)
            self._end_continuous(hs)
            return
        if self.airwrite and aid not in ("toggle_airwrite", "pause_toggle"):
            self._reset_hold(hs)
            self._end_continuous(hs)
            return

        if actions.ACTIONS[aid].get("continuous"):
            self._reset_hold(hs)
            if primary:                                    # only the mouse hand moves / scrolls / sets volume
                self._continuous(hs, aid, gesture, entry, pts, now)
            else:
                self._end_continuous(hs)
            return
        self._end_continuous(hs)

        if gesture in EDGE_GESTURES:
            self._reset_hold(hs)
            if gesture != prev and now - self.last_fire.get(gesture, 0) > EDGE_COOLDOWN:
                self._fire(gesture, now)
            return
        self._hold_trigger(hs, gesture, entry, pts, now)

    def _hold_trigger(self, hs, gesture, entry, pts, now):
        hold = float(entry.get("hold", self.settings["hold_time"]))
        pos = (pts[9][0], pts[9][1])
        if hs.hold_name != gesture:
            hs.hold_name, hs.hold_start, hs.hold_pos, hs.hold_fired = gesture, now, pos, False
        if np.hypot(pos[0] - hs.hold_pos[0], pos[1] - hs.hold_pos[1]) > 0.12:
            hs.hold_start, hs.hold_pos = now, pos        # hand is moving: restart the timer
            if hs.hold_fired:
                return
        if hs.hold_fired:
            hs.hold_progress = 1.0
            return
        hs.hold_progress = min(1.0, (now - hs.hold_start) / hold)
        if hs.hold_progress >= 1.0 and now - self.last_fire.get(gesture, 0) > ACTION_COOLDOWN:
            hs.hold_fired = True
            self._fire(gesture, now)

    def _reset_hold(self, hs):
        hs.hold_name = None
        hs.hold_progress = 0.0
        hs.hold_fired = False

    def _end_continuous(self, hs):
        hs.cont_name = None
        hs.cont_ref = None

    # -------------------------------------------------------------- cursor
    def _area(self):
        """Fraction of the camera frame (width and height) that covers the WHOLE screen.
        Higher sensitivity = smaller area = smaller hand movement for the same cursor travel."""
        sens = float(self.settings.get("cursor_sensitivity", 7))
        return float(min(0.92, max(0.2, 1.0 - 0.08 * sens)))

    def _screen_xy(self, p):
        """Camera coordinates -> real screen pixels. The edges of the control area (a small
        'snap' border) map exactly to the screen edges, so every corner is reachable."""
        area = self._area()
        W, H = actions.screen_size()
        lo = 0.5 - area / 2.0
        edge = 0.04
        nx = ((p[0] - lo) / area - edge) / (1.0 - 2 * edge)
        ny = ((p[1] - lo) / area - edge) / (1.0 - 2 * edge)
        nx = min(1.0, max(0.0, nx))
        ny = min(1.0, max(0.0, ny))
        return nx * (W - 1), ny * (H - 1)

    def _move_cursor_to(self, tx, ty):
        """Glide the cursor toward (tx, ty): smooth when close, fast when far, with a cap on
        the step size so it can never teleport."""
        W, H = actions.screen_size()
        ax, ay = actions.get_cursor()
        if self.cx is None or math.hypot(ax - self.cx, ay - self.cy) > 25:
            self.cx, self.cy = float(ax), float(ay)          # something else moved the mouse: re-sync
        tx = min(max(tx, 0.0), W - 1.0)
        ty = min(max(ty, 0.0), H - 1.0)
        dx, dy = tx - self.cx, ty - self.cy
        dist = math.hypot(dx, dy)
        if dist < 1.5:
            return
        smooth = max(1.0, float(self.settings.get("smoothing", 4)))
        base = 1.0 / smooth
        k = min(1.0, dist / (0.18 * W))
        alpha = base + (1.0 - base) * k * k
        step = min(dist * alpha, 0.12 * W)
        self.cx += dx / dist * step
        self.cy += dy / dist * step
        actions.set_cursor(int(round(self.cx)), int(round(self.cy)))

    def _continuous(self, hs, aid, gesture, entry, pts, now):
        if gesture != hs.cont_name:
            hs.cont_name, hs.cont_start, hs.cont_ref = gesture, now, None
            if now - self.last_cont_log.get(gesture, 0) > 4:
                self.last_cont_log[gesture] = now
                self.log_event.emit(entry.get("label", gesture), actions.ACTIONS[aid]["label"], "Active")
        if aid == "move_cursor":
            if hs.pinch_dist < hs.enter * 1.7:
                return          # fingers are closing for a pinch: keep the cursor exactly where it is
            self._move_cursor_to(*self._screen_xy(pts[8]))
        elif aid == "scroll":
            y = pts[8][1]
            if hs.cont_ref is not None:
                dy = hs.cont_ref - y
                if abs(dy) > 0.008:
                    pyautogui.scroll(int(dy * 1800))
            hs.cont_ref = y
        elif aid in ("volume_control", "brightness_control"):
            if now - hs.cont_start < 0.4:                 # short delay avoids accidental changes
                return
            y = pts[9][1]
            if hs.cont_ref is None:
                hs.cont_ref = y
                return
            dy = hs.cont_ref - y
            if abs(dy) >= 0.04:
                steps = int(abs(dy) / 0.04)
                if aid == "volume_control":
                    actions.volume(dy > 0, steps)
                else:
                    actions.brightness(dy > 0, 5 * steps)
                hs.cont_ref = y

    def _flash(self, text, secs):
        self.flash_text = text
        self.flash_until = time.time() + secs

    # ------------------------------------------------------------ run action
    def _fire(self, gname, now):
        entry = self.profile["gestures"].get(gname)
        if not entry or not entry.get("enabled", True):
            return
        aid = entry.get("action")
        if aid in (None, "none") or aid not in actions.ACTIONS:
            return
        if self.paused and aid != "pause_toggle":
            return
        if self.airwrite and aid not in ("toggle_airwrite", "pause_toggle"):
            return
        self.last_fire[gname] = now
        self._run_action(gname, entry)

    def _run_action(self, gname, entry):
        aid = entry["action"]
        params = entry.get("params") or {}
        meta = actions.ACTIONS[aid]
        try:
            if aid == "pause_toggle":
                self.paused = not self.paused
                msg = "Gesture control PAUSED" if self.paused else "Gesture control RESUMED"
            elif aid == "confirm":
                msg = self._confirm_now()
            elif aid == "toggle_keyboard":
                self.keyboard_toggled.emit()
                msg = "Virtual keyboard toggled"
            elif aid == "toggle_airwrite":
                self.set_airwrite(not self.airwrite)
                msg = "Air writing " + ("ON" if self.airwrite else "OFF")
            elif meta.get("confirm"):
                self.pending = {"aid": aid, "params": params, "until": time.time() + CONFIRM_TIMEOUT,
                                "label": meta["label"]}
                self.confirm_needed.emit("%s - show THUMB UP to confirm" % meta["label"])
                msg = "Waiting for confirmation (thumb up)"
            else:
                msg = actions.execute(aid, params)
        except Exception as e:
            msg = "Error: %s" % e
        self.log_event.emit(entry.get("label", gname), meta["label"], msg)

    def _confirm_now(self):
        p = self.pending
        if p and time.time() < p["until"]:
            self.pending = None
            self.confirm_cleared.emit()
            try:
                return "Confirmed: " + actions.execute(p["aid"], p["params"])
            except Exception as e:
                return "Error: %s" % e
        return "Nothing to confirm"

    def _check_pending(self, now):
        if self.pending and time.time() > self.pending["until"]:
            self.pending = None
            self.confirm_cleared.emit()
            self.log_event.emit("-", "Confirm", "Confirmation expired")

    # ------------------------------------------------------------ air writing
    def _airwrite_step(self, hs, raw, pinch, now):
        # pen is down only while the fingers are really touching (not during the release grace period)
        if pinch == "index" and hs.off_cnt == 0:
            mid = (raw[4][:2] + raw[8][:2]) / 2.0
            if not self.pen_down:
                self.pen_down, self.stroke = True, []
            self.stroke.append(mid.copy())
        elif self.pen_down:
            self._finish_stroke()

    def _finish_stroke(self):
        self.pen_down = False
        stroke, self.stroke = self.stroke, []
        if len(stroke) > 14:
            stroke = stroke[1:-2]               # drop the pinch-close / pinch-release transients
        self.last_stroke, self.last_stroke_time = stroke, time.time()
        if len(stroke) < 8:
            self.log_event.emit("Air writing", "Draw", "Stroke too short")
            return
        if self.teach_letter:
            letter = self.teach_letter
            self.teach_letter = None
            if self.writer.teach(letter, stroke):
                n = len(self.writer.templates.get(letter, []))
                self.teach_done.emit(letter, n)
                self.log_event.emit("Air writing", "Teach", "Learned a new sample of '%s'" % letter)
            return
        letter, score = self.writer.recognize(stroke)
        if letter:
            self.last_letter = letter
            if self.control_enabled and not self.paused:
                pyautogui.write(letter.lower())
            self.letter_recognized.emit(letter, score)
            self.log_event.emit("Air writing", "Type letter", "Recognised '%s' (score %.2f)" % (letter, score))
        else:
            self.log_event.emit("Air writing", "Draw", "Letter not recognised (score %.2f)" % score)

    # ---------------------------------------------------------------- overlay
    def _draw_hand(self, frame, hs, now):
        h, w = frame.shape[:2]
        pts = hs.sm
        if pts is None:
            return
        primary = hs.role == "primary"
        col = PRIMARY_COL if primary else SECOND_COL
        P = [(int(p[0] * w), int(p[1] * h)) for p in pts]
        if self.settings.get("show_landmarks", True):
            for a, b in HAND_CONNECTIONS:
                cv2.line(frame, P[a], P[b], col, 2)
            for i, pt in enumerate(P):
                cv2.circle(frame, pt, 5 if i in FINGERTIPS else 3, (255, 255, 255) if i in FINGERTIPS else col, -1)
        tag = ("MOUSE HAND (%s)" if primary else "2ND HAND (%s)") % (hs.label or "?")
        cv2.putText(frame, tag, (P[0][0] - 40, min(h - 8, P[0][1] + 24)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, col, 2)

        # --- pinch indicator: line thumb tip <-> fingertip, big ring + text when it counts as a pinch
        t_pt = P[4]
        f_name = hs.pinch_finger or "index"
        f_pt = P[TIP[f_name]]
        mid = ((t_pt[0] + f_pt[0]) // 2, (t_pt[1] + f_pt[1]) // 2)
        if hs.pinch_finger:
            state = "DRAG" if hs.drag_active else ("PINCH" if primary else "PINCH")
            ring = (0, 140, 255) if hs.drag_active else (0, 255, 255)
            cv2.line(frame, t_pt, f_pt, ring, 4)
            cv2.circle(frame, mid, 22, ring, 3)
            cv2.circle(frame, mid, 8, ring, -1)
            cv2.putText(frame, state, (mid[0] + 26, mid[1] - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.8, ring, 2)
        elif hs.pinch_dist < hs.enter * 1.7:
            cv2.line(frame, t_pt, f_pt, (255, 255, 255), 1)
            cv2.circle(frame, mid, 12, (255, 255, 255), 1)

    def _draw_overlay(self, frame, now):
        h, w = frame.shape[:2]
        p, sec = self.hands["primary"], self.hands["secondary"]
        if not self.control_enabled:
            mode, col = "PREVIEW ONLY", (200, 200, 200)
        elif self.paused:
            mode, col = "PAUSED", (0, 165, 255)
        elif self.airwrite:
            mode, col = "AIR WRITING", (255, 200, 0)
        else:
            mode, col = "ACTIVE", (0, 220, 0)

        for hs in (sec, p):
            if hs.present:
                self._draw_hand(frame, hs, now)

        cv2.rectangle(frame, (0, 0), (w, 30), (25, 25, 25), -1)
        label = self.profile["gestures"].get(self.current_gesture, {}).get("label", self.current_gesture)
        cv2.putText(frame, "%s | %s" % (mode, label), (8, 21), cv2.FONT_HERSHEY_SIMPLEX, 0.6, col, 2)
        if p.finger_debug:
            cv2.putText(frame, "fingers " + p.finger_debug, (w - 150, 21),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (180, 180, 180), 1)

        # cursor control area: its edges are the edges of your screen
        if self.control_enabled and not self.paused and not self.airwrite:
            a = self._area()
            x0, y0, x1, y1 = int((0.5 - a / 2) * w), int((0.5 - a / 2) * h), int((0.5 + a / 2) * w), int((0.5 + a / 2) * h)
            cv2.rectangle(frame, (x0, y0), (x1, y1), (255, 0, 255), 1)
            cv2.putText(frame, "screen area", (x0 + 4, y0 + 16), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 0, 255), 1)
            if not p.present:
                want = self.settings.get("control_hand", "Right").upper()
                cv2.putText(frame, "Show your %s hand to control the mouse" % want, (10, h - 12),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 200, 255), 2)

        if p.present and self.control_enabled:     # pinch strength meter (helps tuning)
            enter = p.enter
            frac = max(0.0, min(1.0, 1.0 - (p.pinch_dist - enter) / (enter * 1.6)))
            cv2.rectangle(frame, (8, 56), (128, 66), (60, 60, 60), -1)
            cv2.rectangle(frame, (8, 56), (8 + int(120 * frac), 66), (0, 255, 255) if p.pinch_finger else (200, 200, 200), -1)
            cv2.putText(frame, "pinch", (134, 66), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (220, 220, 220), 1)

        for hs in (p, sec):
            if hs.hold_progress > 0 and not hs.hold_fired:
                cv2.rectangle(frame, (8, 38), (8 + int(160 * hs.hold_progress), 48), (0, 165, 255), -1)
                cv2.rectangle(frame, (8, 38), (168, 48), (255, 255, 255), 1)

        if time.time() < self.flash_until and self.flash_text:
            cv2.putText(frame, self.flash_text, (w // 2 - 70, 80), cv2.FONT_HERSHEY_SIMPLEX, 1.4, (0, 255, 255), 3)

        if self.airwrite:
            stroke = self.stroke if self.pen_down else (self.last_stroke if now - self.last_stroke_time < 2 else [])
            if len(stroke) > 1:
                poly = np.array([[int(q[0] * w), int(q[1] * h)] for q in stroke], dtype=np.int32)
                cv2.polylines(frame, [poly], False, (255, 255, 0), 3)
            if self.last_letter and now - self.last_stroke_time < 2:
                cv2.putText(frame, self.last_letter, (w - 90, h - 30), cv2.FONT_HERSHEY_SIMPLEX, 2.5, (0, 255, 255), 4)
            hint = "Teaching '%s'..." % self.teach_letter if self.teach_letter else "Pinch thumb+index to write"
            cv2.putText(frame, hint, (8, h - 12), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 0), 2)

        if self.pending:
            left = max(0, int(self.pending["until"] - time.time()))
            cv2.rectangle(frame, (0, h - 64), (w, h - 30), (0, 0, 160), -1)
            cv2.putText(frame, "%s? THUMB UP to confirm (%ds)" % (self.pending["label"], left),
                        (8, h - 40), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
