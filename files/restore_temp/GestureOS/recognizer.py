"""GestureOS - gesture recognition.

1. Rule based static poses (finger geometry on MediaPipe's 21 landmarks)
2. Swipe detection (hand velocity over a short time window)
3. Machine learning for custom gestures (k-Nearest-Neighbours on normalised landmarks)
4. Air-writing letter recognition ($P point-cloud template matcher)
"""
import json
import math
from collections import deque
from pathlib import Path

import numpy as np

TIP = {"thumb": 4, "index": 8, "middle": 12, "ring": 16, "pinky": 20}
PIP = {"thumb": 3, "index": 6, "middle": 10, "ring": 14, "pinky": 18}
MCP = {"thumb": 2, "index": 5, "middle": 9, "ring": 13, "pinky": 17}
FINGERS = ("index", "middle", "ring", "pinky")

EXT_RATIO = 1.10      # tip/pip distance from wrist above this -> finger is straight


def d2(a, b):
    return float(math.hypot(a[0] - b[0], a[1] - b[1]))


def hand_size(p):
    """Wrist -> middle finger knuckle. Used to make every measure scale free."""
    return d2(p[0], p[9]) + 1e-6


def finger_ratio(p, name):
    """How straight a finger is: distance(tip, wrist) / distance(pip, wrist)."""
    return d2(p[TIP[name]], p[0]) / (d2(p[PIP[name]], p[0]) + 1e-6)


def angle(a, b, c):
    """Angle at joint b (degrees) between the segments b->a and b->c."""
    v1 = (a[0] - b[0], a[1] - b[1])
    v2 = (c[0] - b[0], c[1] - b[1])
    n = math.hypot(*v1) * math.hypot(*v2)
    if n < 1e-9:
        return 180.0
    cos = (v1[0] * v2[0] + v1[1] * v2[1]) / n
    return math.degrees(math.acos(max(-1.0, min(1.0, cos))))


def open_amount(p, name):
    """How far a fingertip is from its own knuckle (0 = fully curled into the palm)."""
    return d2(p[TIP[name]], p[MCP[name]]) / hand_size(p)


def thumb_extended(p):
    """The thumb counts as extended only if it is straight AND pointing away from the palm.

    The old test used distances only, which flips randomly when the thumb wraps over
    the fingers in a fist. Joint angles are stable: a wrapped thumb is always bent."""
    size = hand_size(p)
    straight = angle(p[2], p[3], p[4]) > 140 and angle(p[1], p[2], p[3]) > 135
    away = d2(p[4], p[5]) / size > 0.45 and d2(p[4], p[17]) > d2(p[3], p[17])
    return bool(straight and away)


def finger_states(p):
    """[thumb, index, middle, ring, pinky] -> True when the finger is extended."""
    return [thumb_extended(p)] + [finger_ratio(p, n) > EXT_RATIO for n in FINGERS]


def classify_static(p):
    """Return the name of a built-in static pose, or None."""
    t, i, m, r, k = finger_states(p)
    size = hand_size(p)
    thumb_far = d2(p[4], p[5]) / size
    n = i + m + r + k
    if n == 0:
        if t and p[4][1] < p[5][1] - 0.3 * size and p[4][1] < p[3][1]:
            return "thumb_up"
        return "fist"
    if n == 4:
        return "open_palm" if t else "four_fingers"
    if i and not (m or r or k):
        return "l_shape" if (t and thumb_far > 0.55) else "index_point"
    if i and m and not (r or k):
        return "two_fingers"
    if i and m and r and not k:
        return "three_fingers"
    if k and not (i or m or r):
        return "shaka" if (t and thumb_far > 0.55) else "pinky_only"
    if i and k and not (m or r):
        return "rock"
    return None


def features(p):
    """Landmarks -> 42 numbers, relative to the wrist and divided by hand size."""
    rel = (np.asarray(p)[:, :2] - np.asarray(p)[0, :2]) / hand_size(p)
    return rel.flatten()


# ------------------------------------------------------------------ swipes
class SwipeDetector:
    def __init__(self, window=0.5, cooldown=1.0):
        self.hist = deque()
        self.window = window
        self.cooldown = cooldown
        self.until = 0.0

    def reset(self):
        self.hist.clear()

    def update(self, x, y, now, thr):
        """Feed the palm position; returns 'left'/'right'/'up'/'down' or None."""
        self.hist.append((now, x, y))
        while self.hist and now - self.hist[0][0] > self.window:
            self.hist.popleft()
        if now < self.until or len(self.hist) < 4:
            return None
        dx = x - self.hist[0][1]
        dy = y - self.hist[0][2]
        res = None
        if abs(dx) > thr and abs(dx) > 1.8 * abs(dy):
            res = "right" if dx > 0 else "left"
        elif abs(dy) > thr * 1.1 and abs(dy) > 1.8 * abs(dx):
            res = "down" if dy > 0 else "up"
        if res:
            self.hist.clear()
            self.until = now + self.cooldown
        return res


# ---------------------------------------------------- custom gesture (ML)
class CustomClassifier:
    """k-NN over saved landmark samples, with a per-gesture rejection radius
    so that unknown hand shapes are NOT forced into a custom gesture."""

    def __init__(self):
        self.model = None
        self.radius = {}

    @property
    def ready(self):
        return self.model is not None

    def train(self, samples):
        """samples: {gesture_name: [feature_vector, ...]}"""
        X, y = [], []
        for name, vecs in samples.items():
            for v in vecs:
                X.append(v)
                y.append(name)
        if not X:
            self.model = None
            self.radius = {}
            return
        from sklearn.neighbors import KNeighborsClassifier
        self.model = KNeighborsClassifier(n_neighbors=min(3, len(X))).fit(np.array(X), y)
        self.radius = {}
        for name, vecs in samples.items():
            arr = np.array(vecs)
            spread = np.linalg.norm(arr - arr.mean(0), axis=1).mean()
            self.radius[name] = float(min(max(0.8, spread * 3.0), 2.0))

    def predict(self, vec):
        if self.model is None:
            return None
        v = np.asarray(vec).reshape(1, -1)
        label = self.model.predict(v)[0]
        dist = self.model.kneighbors(v, n_neighbors=1)[0][0][0]
        return label if dist <= self.radius.get(label, 1.0) else None


# ------------------------------------------------------------- air writing
N_POINTS = 32


def _resample(points, n=N_POINTS):
    pts = np.asarray(points, dtype=float)
    if len(pts) < 2:
        return None
    seg = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    total = seg.sum()
    if total < 1e-9:
        return None
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    t = np.linspace(0, total, n)
    return np.stack([np.interp(t, cum, pts[:, 0]), np.interp(t, cum, pts[:, 1])], axis=1)


def _normalize(pts):
    lo, hi = pts.min(0), pts.max(0)
    scale = max(float((hi - lo).max()), 1e-9)
    return (pts - (lo + hi) / 2) / scale


def _greedy(a, b, start):
    n = len(a)
    matched = np.zeros(n, dtype=bool)
    total = 0.0
    i = start
    while True:
        dist = np.linalg.norm(b - a[i], axis=1)
        dist[matched] = np.inf
        j = int(np.argmin(dist))
        matched[j] = True
        total += (1.0 - ((i - start + n) % n) / n) * dist[j]
        i = (i + 1) % n
        if i == start:
            break
    return total


def cloud_distance(a, b):
    n = len(a)
    step = max(1, int(math.floor(n ** 0.5)))
    best = float("inf")
    for s in range(0, n, step):
        best = min(best, _greedy(a, b, s), _greedy(b, a, s))
    return best


def ordered_distance(a, b, closed=False):
    """Mean point-to-point distance, forward or reversed. Closed shapes (O) may start anywhere."""
    best = float("inf")
    shifts = range(0, len(a), 2) if closed else (0,)
    for bb in (b, b[::-1]):
        for sh in shifts:
            best = min(best, float(np.linalg.norm(a - np.roll(bb, sh, axis=0), axis=1).mean()))
    return best


def _arc(cx, cy, rx, ry, a0, a1, n=24):
    ang = np.radians(np.linspace(a0, a1, n))
    return [(cx + rx * math.cos(a), cy - ry * math.sin(a)) for a in ang]


# default letter shapes, drawn the way people usually write them (y points down)
DEFAULT_LETTERS = {
    "I": [(0.5, 0), (0.5, 1)],
    "L": [(0, 0), (0, 1), (0.7, 1)],
    "V": [(0, 0), (0.5, 1), (1, 0)],
    "A": [(0, 1), (0.5, 0), (1, 1)],
    "Z": [(0, 0), (1, 0), (0, 1), (1, 1)],
    "N": [(0, 1), (0, 0), (1, 1), (1, 0)],
    "M": [(0, 1), (0, 0), (0.5, 0.6), (1, 0), (1, 1)],
    "W": [(0, 0), (0.25, 1), (0.5, 0.4), (0.75, 1), (1, 0)],
    "J": [(0.8, 0), (0.8, 0.8), (0.5, 1), (0.2, 0.8)],
    "S": [(0.9, 0.15), (0.5, 0), (0.1, 0.15), (0.1, 0.35), (0.5, 0.5),
          (0.9, 0.65), (0.9, 0.85), (0.5, 1), (0.1, 0.85)],
    "O": _arc(0.5, 0.5, 0.5, 0.5, 90, 450, 40),
    "C": _arc(0.5, 0.5, 0.5, 0.5, 40, 320, 30),
    "U": [(0, 0), (0, 0.6)] + _arc(0.5, 0.6, 0.5, 0.4, 180, 360, 16) + [(1, 0.6), (1, 0)],
}


class AirWriter:
    """Recognises a letter drawn in the air. Users can teach extra letters."""
    THRESHOLD = 0.13     # average point distance; lower = stricter

    def __init__(self, path):
        self.path = Path(path)
        self.templates = {}
        self.closed = {"O"}
        for letter, poly in DEFAULT_LETTERS.items():
            c = self._prep(poly)
            if c is not None:
                self.templates[letter] = [c]
        self._load_user()

    @staticmethod
    def _prep(points):
        pts = np.asarray(points, dtype=float)
        if len(pts) > 12:                       # smooth tracking jitter (moving average)
            k = 5
            pad = np.pad(pts, ((k // 2, k // 2), (0, 0)), mode="edge")
            pts = np.stack([np.convolve(pad[:, c], np.ones(k) / k, mode="valid") for c in (0, 1)], axis=1)
        r = _resample(pts)
        return None if r is None else _normalize(r)

    def _load_user(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            for letter, lst in data.items():
                self.templates.setdefault(letter, []).extend(np.array(t) for t in lst)
        except Exception:
            pass

    def _save_user(self, letter, cloud):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            data = {}
        data.setdefault(letter, []).append(cloud.tolist())
        self.path.write_text(json.dumps(data), encoding="utf-8")

    def teach(self, letter, stroke):
        c = self._prep(stroke)
        if c is None:
            return False
        self.templates.setdefault(letter, []).append(c)
        self._save_user(letter, c)
        return True

    def recognize(self, stroke):
        """Returns (letter or None, score)."""
        c = self._prep(stroke)
        if c is None:
            return None, 1.0
        best, best_s = None, float("inf")
        for letter, tl in self.templates.items():
            for t in tl:
                s = 0.5 * cloud_distance(c, t) / N_POINTS + 0.5 * ordered_distance(c, t, letter in self.closed)
                if s < best_s:
                    best, best_s = letter, s
        return (best if best_s <= self.THRESHOLD else None), best_s
