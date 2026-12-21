"""GestureOS - PySide6 desktop interface (dashboard, mapping, training, profiles, settings, log)."""
import csv
import re
from datetime import datetime

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QFrame, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
                               QProgressBar, QPushButton, QSizePolicy, QSpinBox, QStackedWidget,
                               QTableWidget, QTableWidgetItem, QTextEdit, QVBoxLayout, QWidget)

import actions
import config
from engine import GestureEngine
from keyboard_overlay import VirtualKeyboard

STYLE = """
QWidget { background: #12151c; color: #e8ecf4; font-size: 13px; }
QGroupBox { border: 1px solid #2a3145; border-radius: 8px; margin-top: 14px; padding: 12px 8px 8px 8px; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 5px; color: #8fb3ff; font-weight: 600; }
QPushButton { background: #2a3350; border: none; border-radius: 6px; padding: 9px 14px; }
QPushButton:hover { background: #3a4670; }
QPushButton:disabled { color: #6b7288; background: #1d2234; }
QPushButton#primary { background: #2f6be0; font-weight: 600; }
QPushButton#primary:hover { background: #4a82f0; }
QPushButton#danger { background: #a83a3a; }
QPushButton#danger:hover { background: #c24a4a; }
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox { background: #1b2030; border: 1px solid #2f3752;
    border-radius: 5px; padding: 5px; min-height: 20px; }
QLineEdit:disabled { color: #5d6479; }
QComboBox QAbstractItemView { background: #1b2030; selection-background-color: #2f6be0; }
QTableWidget { background: #161a26; gridline-color: #262d42; border: 1px solid #262d42; }
QHeaderView::section { background: #1f2536; padding: 6px; border: none; font-weight: 600; }
QListWidget { background: #161a26; border: 1px solid #262d42; border-radius: 6px; }
QListWidget#nav { background: #0d1016; border: none; font-size: 14px; }
QListWidget#nav::item { padding: 15px 18px; }
QListWidget#nav::item:selected { background: #1f2a48; color: #8fb3ff; border-left: 3px solid #4f8cff; }
QLabel#title { font-size: 22px; font-weight: 700; }
QLabel#brand { font-size: 20px; font-weight: 800; color: #8fb3ff; padding: 18px 12px 8px 18px; }
QLabel#muted { color: #8b93a8; }
QLabel#preview { background: #000000; border: 1px solid #2a3145; border-radius: 8px; }
QFrame#confirm { background: #7a2020; border-radius: 8px; }
QProgressBar { border: 1px solid #2f3752; border-radius: 5px; text-align: center; background: #1b2030; }
QProgressBar::chunk { background: #2f6be0; }
QTextEdit { background: #161a26; border: 1px solid #262d42; border-radius: 6px; }
"""

PARAM_HINT = {
    "app": "App / website, e.g. notepad  or  https://google.com",
    "hotkey": "Shortcut, e.g. ctrl+shift+t",
    "text": "Text to type",
}


def make_action_combo():
    c = QComboBox()
    for aid, meta in actions.ACTIONS.items():
        c.addItem(meta["label"], aid)
    return c


def set_param_state(edit, aid):
    kind = actions.ACTIONS.get(aid, {}).get("param")
    edit.setEnabled(bool(kind))
    edit.setPlaceholderText(PARAM_HINT.get(kind, "-"))
    if not kind:
        edit.blockSignals(True)
        edit.clear()
        edit.blockSignals(False)


def title(text):
    lbl = QLabel(text)
    lbl.setObjectName("title")
    return lbl


def muted(text):
    lbl = QLabel(text)
    lbl.setObjectName("muted")
    lbl.setWordWrap(True)
    return lbl


class Preview(QLabel):
    def __init__(self, text="Camera is off"):
        super().__init__(text)
        self.setObjectName("preview")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(320, 240)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self._idle_text = text

    def set_image(self, img):
        pm = QPixmap.fromImage(img).scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                           Qt.TransformationMode.SmoothTransformation)
        self.setPixmap(pm)

    def show_idle(self):
        self.clear()
        self.setText(self._idle_text)


# ================================================================ Dashboard
class DashboardPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        root = QHBoxLayout(self)

        left = QVBoxLayout()
        left.addWidget(title("Dashboard"))
        self.preview = Preview("Press  Start Gesture Control  to turn on the camera")
        left.addWidget(self.preview, 1)

        self.confirm_bar = QFrame()
        self.confirm_bar.setObjectName("confirm")
        cb = QHBoxLayout(self.confirm_bar)
        self.confirm_label = QLabel("")
        btn_ok = QPushButton("Confirm")
        btn_ok.setObjectName("primary")
        btn_ok.clicked.connect(lambda: self.win.engine.confirm_pending())
        cb.addWidget(self.confirm_label, 1)
        cb.addWidget(btn_ok)
        self.confirm_bar.hide()
        left.addWidget(self.confirm_bar)

        row = QHBoxLayout()
        self.btn_start = QPushButton("Start Gesture Control")
        self.btn_start.setObjectName("primary")
        self.btn_start.clicked.connect(self.toggle_run)
        self.btn_pause = QPushButton("Pause")
        self.btn_pause.clicked.connect(self.toggle_pause)
        self.btn_kb = QPushButton("Virtual Keyboard")
        self.btn_kb.clicked.connect(lambda: self.win.keyboard.toggle())
        self.btn_air = QPushButton("Air Writing: OFF")
        self.btn_air.clicked.connect(self.toggle_air)
        for b in (self.btn_start, self.btn_pause, self.btn_kb, self.btn_air):
            row.addWidget(b)
        left.addLayout(row)
        root.addLayout(left, 3)

        right = QVBoxLayout()
        box = QGroupBox("Status")
        form = QFormLayout(box)
        self.l_engine = QLabel("Stopped")
        self.l_control = QLabel("-")
        self.l_profile = QLabel(win.profile["name"])
        self.l_gesture = QLabel("-")
        self.l_action = QLabel("-")
        self.l_action.setWordWrap(True)
        self.l_letter = QLabel("-")
        self.l_fps = QLabel("-")
        self.l_hands = QLabel("-")
        self.l_hands.setWordWrap(True)
        for name, w in (("Camera", self.l_engine), ("Control", self.l_control), ("Profile", self.l_profile),
                        ("Gesture", self.l_gesture), ("Last action", self.l_action),
                        ("Hands", self.l_hands), ("Last letter", self.l_letter), ("FPS", self.l_fps)):
            form.addRow(name + ":", w)
        right.addWidget(box)

        guide_box = QGroupBox("Active gestures")
        gl = QVBoxLayout(guide_box)
        self.guide = QTextEdit()
        self.guide.setReadOnly(True)
        gl.addWidget(self.guide)
        right.addWidget(guide_box, 1)
        root.addLayout(right, 2)
        self.refresh_guide()

    def refresh_guide(self):
        rows = []
        for g in self.win.profile["gestures"].values():
            if g.get("enabled", True) and g.get("action") not in (None, "none"):
                rows.append("<b>%s</b><br><span style='color:#8b93a8'>&rarr; %s</span><br>" %
                            (g["label"], actions.ACTIONS.get(g["action"], {}).get("label", g["action"])))
        self.guide.setHtml("<br>".join(rows) if rows else "No gestures enabled.")
        self.l_profile.setText(self.win.profile["name"])

    def toggle_run(self):
        eng = self.win.engine
        if eng.isRunning() and eng.control_enabled:
            self.win.stop_engine()
        else:
            self.win.start_engine(control=True)

    def toggle_pause(self):
        eng = self.win.engine
        eng.paused = not eng.paused
        eng.log_event.emit("Dashboard", "Pause", "Gesture control " + ("PAUSED" if eng.paused else "RESUMED"))

    def toggle_air(self):
        eng = self.win.engine
        if not eng.isRunning():
            QMessageBox.information(self, "GestureOS", "Start gesture control first.")
            return
        eng.set_airwrite(not eng.airwrite)

    def update_status(self, st):
        running, control = st["running"], st["control"]
        self.l_engine.setText("Running (%s)" % ("control on" if control else "preview only") if running else "Stopped")
        if not running:
            self.l_control.setText("-")
            self.preview.show_idle()
        else:
            self.l_control.setText("PAUSED" if st["paused"] else ("Air writing" if st["airwrite"] else "Active"))
        self.l_gesture.setText(st["gesture"])
        self.l_fps.setText("%.0f" % st["fps"] if running else "-")
        self.l_hands.setText(st.get("hands", "-") if running else "-")
        self.btn_start.setText("Stop Gesture Control" if (running and control) else "Start Gesture Control")
        self.btn_pause.setText("Resume" if st["paused"] else "Pause")
        self.btn_air.setText("Air Writing: ON" if st["airwrite"] else "Air Writing: OFF")

    def show_confirm(self, text):
        self.confirm_label.setText(text)
        self.confirm_bar.show()

    def hide_confirm(self):
        self.confirm_bar.hide()


# ============================================================ Gesture Mapping
class MappingPage(QWidget):
    COLS = ["On", "Gesture", "How to do it", "Action", "Parameter", ""]

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.edits = {}
        lay = QVBoxLayout(self)
        lay.addWidget(title("Gesture Mapping"))
        lay.addWidget(muted("Choose what each gesture does. Changes apply immediately and are saved to the "
                            "active profile. Untick a gesture to disable it."))
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(40)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        lay.addWidget(self.table, 1)

        row = QHBoxLayout()
        btn_restore = QPushButton("Restore Default Gestures")
        btn_restore.setObjectName("danger")
        btn_restore.clicked.connect(self.restore)
        row.addWidget(btn_restore)
        row.addStretch(1)
        lay.addLayout(row)
        self.refresh()

    def refresh(self):
        gestures = self.win.profile["gestures"]
        self.edits = {}
        self.table.setRowCount(0)
        self.table.setRowCount(len(gestures))
        for r, (key, g) in enumerate(gestures.items()):
            chk = QCheckBox()
            chk.setChecked(g.get("enabled", True))
            chk.toggled.connect(lambda v, k=key: self._on_enable(k, v))
            holder = QWidget()
            hl = QHBoxLayout(holder)
            hl.setContentsMargins(10, 0, 10, 0)
            hl.addWidget(chk)
            self.table.setCellWidget(r, 0, holder)

            for col, text in ((1, g["label"]), (2, g.get("description", ""))):
                item = QTableWidgetItem(text)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(r, col, item)

            combo = make_action_combo()
            combo.setCurrentIndex(max(0, combo.findData(g["action"])))
            combo.currentIndexChanged.connect(lambda _i, k=key, c=combo: self._on_action(k, c))
            self.table.setCellWidget(r, 3, combo)

            edit = QLineEdit(g.get("params", {}).get("text", ""))
            set_param_state(edit, g["action"])
            edit.textChanged.connect(lambda t, k=key: self._on_param(k, t))
            self.table.setCellWidget(r, 4, edit)
            self.edits[key] = edit

            if g.get("type") == "custom":
                btn = QPushButton("Delete")
                btn.setObjectName("danger")
                btn.clicked.connect(lambda _=False, k=key: self._delete(k))
                self.table.setCellWidget(r, 5, btn)

    def _save(self):
        self.win.save_profile()
        self.win.dashboard.refresh_guide()

    def _on_enable(self, key, value):
        self.win.profile["gestures"][key]["enabled"] = bool(value)
        self._save()

    def _on_action(self, key, combo):
        aid = combo.currentData()
        g = self.win.profile["gestures"][key]
        g["action"] = aid
        if not actions.ACTIONS.get(aid, {}).get("param"):
            g["params"] = {}
        set_param_state(self.edits[key], aid)
        self._save()

    def _on_param(self, key, text):
        self.win.profile["gestures"][key]["params"] = {"text": text}
        self._save()

    def _delete(self, key):
        g = self.win.profile["gestures"][key]
        if QMessageBox.question(self, "Delete gesture", "Delete custom gesture '%s'?" % g["label"]) \
                != QMessageBox.StandardButton.Yes:
            return
        del self.win.profile["gestures"][key]
        self.win.engine.reload_classifier()
        self._save()
        self.refresh()

    def restore(self):
        if QMessageBox.question(self, "Restore defaults",
                                "Reset all built-in gestures to their default actions?\n"
                                "(Your custom gestures are kept.)") != QMessageBox.StandardButton.Yes:
            return
        config.restore_defaults(self.win.profile)
        self._save()
        self.refresh()


# ============================================================ Custom Training
class TrainingPage(QWidget):
    TARGET = 30

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.samples = []
        self.countdown = 0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)

        root = QHBoxLayout(self)
        left = QVBoxLayout()
        left.addWidget(title("Custom Gesture Training"))
        left.addWidget(muted("Teach GestureOS a new hand pose. Capture samples, name the gesture and "
                             "choose what it should do. A k-Nearest-Neighbours model learns the pose."))

        box1 = QGroupBox("1. Name and action")
        f1 = QFormLayout(box1)
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("e.g. Peace sign")
        self.action_combo = make_action_combo()
        self.param_edit = QLineEdit()
        set_param_state(self.param_edit, self.action_combo.currentData())
        self.action_combo.currentIndexChanged.connect(
            lambda _i: set_param_state(self.param_edit, self.action_combo.currentData()))
        f1.addRow("Name:", self.name_edit)
        f1.addRow("Action:", self.action_combo)
        f1.addRow("Parameter:", self.param_edit)
        left.addWidget(box1)

        box2 = QGroupBox("2. Record samples")
        v2 = QVBoxLayout(box2)
        self.status = QLabel("Hold the pose in front of the camera, then press Record.")
        self.status.setWordWrap(True)
        self.progress = QProgressBar()
        self.progress.setRange(0, self.TARGET)
        self.count_label = QLabel("Samples collected: 0")
        r2 = QHBoxLayout()
        self.btn_record = QPushButton("Record %d samples" % self.TARGET)
        self.btn_record.setObjectName("primary")
        self.btn_record.clicked.connect(self.start_record)
        btn_clear = QPushButton("Clear samples")
        btn_clear.clicked.connect(self.clear_samples)
        r2.addWidget(self.btn_record)
        r2.addWidget(btn_clear)
        v2.addWidget(self.status)
        v2.addWidget(self.progress)
        v2.addWidget(self.count_label)
        v2.addLayout(r2)
        v2.addWidget(muted("Tip: record 2-3 rounds while slightly moving and tilting your hand, "
                           "so the model learns the pose and not one exact position."))
        left.addWidget(box2)

        box3 = QGroupBox("3. Save")
        v3 = QVBoxLayout(box3)
        btn_save = QPushButton("Save gesture to current profile")
        btn_save.setObjectName("primary")
        btn_save.clicked.connect(self.save_gesture)
        v3.addWidget(btn_save)
        left.addWidget(box3)

        box4 = QGroupBox("Air writing: teach a letter")
        f4 = QHBoxLayout(box4)
        self.letter_edit = QLineEdit()
        self.letter_edit.setMaxLength(1)
        self.letter_edit.setFixedWidth(50)
        self.letter_edit.setPlaceholderText("A")
        btn_teach = QPushButton("Teach this letter")
        btn_teach.clicked.connect(self.teach_letter)
        self.teach_status = QLabel("Pinch thumb + index, draw the letter, release.")
        self.teach_status.setWordWrap(True)
        f4.addWidget(self.letter_edit)
        f4.addWidget(btn_teach)
        f4.addWidget(self.teach_status, 1)
        left.addWidget(box4)
        left.addStretch(1)
        root.addLayout(left, 2)

        self.preview = Preview("Camera preview appears here when you record")
        root.addWidget(self.preview, 3)

    # ---- recording
    def start_record(self):
        self.win.ensure_camera()
        self.btn_record.setEnabled(False)
        self.progress.setValue(0)
        self.countdown = 3
        self.status.setText("Get ready... 3")
        self.timer.start(1000)

    def _tick(self):
        self.countdown -= 1
        if self.countdown > 0:
            self.status.setText("Get ready... %d" % self.countdown)
            return
        self.timer.stop()
        self.status.setText("Recording - hold the pose!")
        self.win.engine.request_capture(self.TARGET, 0.12)
        QTimer.singleShot(15000, self._timeout)

    def _timeout(self):
        if not self.btn_record.isEnabled():
            self.win.engine.cancel_capture()
            self.btn_record.setEnabled(True)
            self.status.setText("No hand seen for a while - make sure your hand is visible and try again.")

    def on_progress(self, n):
        self.progress.setValue(min(n, self.TARGET))

    def on_done(self, vecs):
        self.samples.extend(vecs)
        self.count_label.setText("Samples collected: %d" % len(self.samples))
        self.status.setText("Done. Record again from a slightly different angle, or save the gesture.")
        self.btn_record.setEnabled(True)

    def clear_samples(self):
        self.samples = []
        self.progress.setValue(0)
        self.count_label.setText("Samples collected: 0")

    def save_gesture(self):
        name = self.name_edit.text().strip()
        if not name:
            QMessageBox.warning(self, "GestureOS", "Give the gesture a name.")
            return
        if len(self.samples) < 15:
            QMessageBox.warning(self, "GestureOS", "Record at least 15 samples first.")
            return
        key = "custom_" + (re.sub(r"\W+", "_", name.lower()).strip("_") or "gesture")
        gestures = self.win.profile["gestures"]
        if key in gestures and QMessageBox.question(
                self, "GestureOS", "A custom gesture with this name exists. Replace it?") \
                != QMessageBox.StandardButton.Yes:
            return
        aid = self.action_combo.currentData()
        params = {"text": self.param_edit.text()} if actions.ACTIONS[aid].get("param") else {}
        gestures[key] = {"label": name, "description": "Custom gesture (%d samples)" % len(self.samples),
                         "action": aid, "params": params, "enabled": True, "type": "custom",
                         "hold": 0.6, "samples": list(self.samples)}
        self.win.save_profile()
        self.win.engine.reload_classifier()
        self.win.mapping.refresh()
        self.win.dashboard.refresh_guide()
        self.clear_samples()
        self.name_edit.clear()
        self.status.setText("Saved '%s'. Try it on the Dashboard (start gesture control)." % name)

    # ---- air writing
    def teach_letter(self):
        letter = self.letter_edit.text().strip().upper()
        if not letter.isalpha():
            QMessageBox.warning(self, "GestureOS", "Type one letter (A-Z) first.")
            return
        self.win.ensure_camera()
        self.win.engine.set_airwrite(True)
        self.win.engine.teach_letter = letter
        self.teach_status.setText("Draw '%s' now: pinch thumb + index, draw, release." % letter)

    def on_teach_done(self, letter, count):
        self.teach_status.setText("Learned '%s' (%d sample%s). Air writing is now off." %
                                  (letter, count, "" if count == 1 else "s"))
        self.win.engine.set_airwrite(False)


# ================================================================== Profiles
class ProfilesPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        lay = QVBoxLayout(self)
        lay.addWidget(title("Gesture Profiles"))
        lay.addWidget(muted("A profile stores every gesture mapping and custom gesture. "
                            "Make one for presentations, one for gaming, and so on."))
        self.list = QListWidget()
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        for text, fn, name in (("Activate", self.activate, "primary"), ("New profile", self.new, None),
                               ("Save current as...", self.save_as, None), ("Import...", self.import_, None),
                               ("Export...", self.export, None), ("Delete", self.delete, "danger")):
            b = QPushButton(text)
            if name:
                b.setObjectName(name)
            b.clicked.connect(fn)
            row.addWidget(b)
        lay.addLayout(row)
        self.refresh()

    def refresh(self):
        self.list.clear()
        for name in config.list_profiles():
            active = name == self.win.profile["name"]
            item = QListWidgetItem(name + ("    (active)" if active else ""))
            item.setData(Qt.ItemDataRole.UserRole, name)
            self.list.addItem(item)

    def _selected(self):
        item = self.list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _ask_name(self, caption):
        text, ok = QInputDialog.getText(self, "GestureOS", caption)
        name = config.safe_name(text) if ok and text.strip() else None
        if name and config.profile_path(name).exists():
            QMessageBox.warning(self, "GestureOS", "A profile called '%s' already exists." % name)
            return None
        return name

    def activate(self):
        name = self._selected()
        if name:
            self.win.load_profile(name)

    def new(self):
        name = self._ask_name("Name of the new profile (starts with default gestures):")
        if name:
            config.save_profile(config.default_profile(name))
            self.refresh()

    def save_as(self):
        name = self._ask_name("Save the current gestures as a new profile named:")
        if name:
            self.win.profile["name"] = name
            config.save_profile(self.win.profile)
            self.win.load_profile(name)

    def delete(self):
        name = self._selected()
        if not name:
            return
        if name == "Default" or name == self.win.profile["name"]:
            QMessageBox.information(self, "GestureOS", "The Default and the active profile cannot be deleted.")
            return
        if QMessageBox.question(self, "GestureOS", "Delete profile '%s'?" % name) == QMessageBox.StandardButton.Yes:
            config.delete_profile(name)
            self.refresh()

    def export(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export profile", self.win.profile["name"] + ".json",
                                              "JSON (*.json)")
        if path:
            config.export_profile(self.win.profile, path)

    def import_(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import profile", "", "JSON (*.json)")
        if not path:
            return
        try:
            prof = config.import_profile(path)
            prof["name"] = config.safe_name(prof["name"])
            if config.profile_path(prof["name"]).exists():
                prof["name"] += "_imported"
            config.save_profile(prof)
            self.refresh()
        except Exception as e:
            QMessageBox.warning(self, "GestureOS", "Could not import: %s" % e)


# ================================================================== Settings
class SettingsPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        lay = QVBoxLayout(self)
        lay.addWidget(title("Settings"))

        box = QGroupBox("Camera and tracking")
        f = QFormLayout(box)
        self.cam = QSpinBox()
        self.cam.setRange(0, 8)
        self.res = QComboBox()
        self.res.addItems(["640x480", "1280x720"])
        self.det = QDoubleSpinBox()
        self.det.setRange(0.3, 0.95)
        self.det.setSingleStep(0.05)
        self.trk = QDoubleSpinBox()
        self.trk.setRange(0.3, 0.95)
        self.trk.setSingleStep(0.05)
        self.landmarks = QCheckBox("Draw hand landmarks on the preview")
        self.hand = QComboBox()
        self.hand.addItems(["Right", "Left"])
        self.second = QComboBox()
        self.second.addItem("Shortcut gestures + click", "shortcuts")
        self.second.addItem("Ignore the second hand", "off")
        self.quality = QComboBox()
        self.quality.addItem("Accurate (recommended)", 1)
        self.quality.addItem("Fast (lighter on the CPU)", 0)
        f.addRow("Camera index:", self.cam)
        f.addRow("Resolution:", self.res)
        f.addRow("Mouse hand:", self.hand)
        f.addRow("Second hand:", self.second)
        f.addRow("Tracking quality:", self.quality)
        f.addRow("Detection confidence:", self.det)
        f.addRow("Tracking confidence:", self.trk)
        f.addRow("", self.landmarks)
        lay.addWidget(box)

        box2 = QGroupBox("Sensitivity")
        f2 = QFormLayout(box2)
        self.smooth = QSpinBox()
        self.smooth.setRange(1, 20)
        self.swipe = QSpinBox()
        self.swipe.setRange(1, 10)
        self.pinch = QSpinBox()
        self.pinch.setRange(1, 10)
        self.sens = QSpinBox()
        self.sens.setRange(1, 10)
        self.hold = QDoubleSpinBox()
        self.hold.setRange(0.2, 2.0)
        self.hold.setSingleStep(0.1)
        self.hold.setSuffix(" s")
        f2.addRow("Cursor sensitivity (higher = less hand movement):", self.sens)
        f2.addRow("Cursor smoothing (1 = instant, 20 = very smooth):", self.smooth)
        f2.addRow("Swipe sensitivity (higher = easier):", self.swipe)
        f2.addRow("Pinch sensitivity (higher = easier):", self.pinch)
        f2.addRow("Default hold time for poses:", self.hold)
        lay.addWidget(box2)

        row = QHBoxLayout()
        b_save = QPushButton("Save settings")
        b_save.setObjectName("primary")
        b_save.clicked.connect(self.save)
        b_reset = QPushButton("Reset to defaults")
        b_reset.clicked.connect(self.reset)
        row.addWidget(b_save)
        row.addWidget(b_reset)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(muted("Camera, resolution and confidence changes restart the camera automatically."))
        lay.addStretch(1)
        self.load()

    def load(self):
        s = self.win.settings
        self.cam.setValue(int(s["camera_index"]))
        self.res.setCurrentText(s["resolution"])
        self.det.setValue(float(s["detection_confidence"]))
        self.trk.setValue(float(s["tracking_confidence"]))
        self.landmarks.setChecked(bool(s["show_landmarks"]))
        self.smooth.setValue(int(s["smoothing"]))
        self.swipe.setValue(int(s["swipe_sensitivity"]))
        self.pinch.setValue(int(s["pinch_sensitivity"]))
        self.sens.setValue(int(s["cursor_sensitivity"]))
        self.hand.setCurrentText(s["control_hand"])
        self.second.setCurrentIndex(max(0, self.second.findData(s["second_hand"])))
        self.quality.setCurrentIndex(max(0, self.quality.findData(int(s["model_complexity"]))))
        self.hold.setValue(float(s["hold_time"]))

    def save(self):
        s = self.win.settings
        s.update({"camera_index": self.cam.value(), "resolution": self.res.currentText(),
                  "detection_confidence": self.det.value(), "tracking_confidence": self.trk.value(),
                  "show_landmarks": self.landmarks.isChecked(), "smoothing": self.smooth.value(),
                  "swipe_sensitivity": self.swipe.value(), "pinch_sensitivity": self.pinch.value(),
                  "cursor_sensitivity": self.sens.value(), "hold_time": self.hold.value(),
                  "control_hand": self.hand.currentText(), "second_hand": self.second.currentData(),
                  "model_complexity": self.quality.currentData()})
        config.save_settings(s)
        self.win.restart_if_running()

    def reset(self):
        keep = self.win.settings.get("last_profile", "Default")
        self.win.settings.clear()
        self.win.settings.update(config.DEFAULT_SETTINGS)
        self.win.settings["last_profile"] = keep
        config.save_settings(self.win.settings)
        self.load()
        self.win.restart_if_running()


# ================================================================ Activity Log
class LogPage(QWidget):
    MAX_ROWS = 500

    def __init__(self, win):
        super().__init__()
        self.win = win
        lay = QVBoxLayout(self)
        lay.addWidget(title("Activity Log"))
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Time", "Gesture", "Action", "Result"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        b_clear = QPushButton("Clear log")
        b_clear.clicked.connect(lambda: self.table.setRowCount(0))
        b_export = QPushButton("Export CSV...")
        b_export.clicked.connect(self.export)
        row.addWidget(b_clear)
        row.addWidget(b_export)
        row.addStretch(1)
        lay.addLayout(row)

    def add(self, gesture, action, msg):
        self.table.insertRow(0)
        for col, text in enumerate((datetime.now().strftime("%H:%M:%S"), gesture, action, msg)):
            self.table.setItem(0, col, QTableWidgetItem(text))
        while self.table.rowCount() > self.MAX_ROWS:
            self.table.removeRow(self.table.rowCount() - 1)

    def export(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export log", "gestureos_log.csv", "CSV (*.csv)")
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["Time", "Gesture", "Action", "Result"])
            for r in range(self.table.rowCount() - 1, -1, -1):
                w.writerow([self.table.item(r, c).text() for c in range(4)])


# ================================================================ Main window
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("GestureOS - AI-Powered Touchless Desktop Control System")
        self.resize(1240, 760)

        self.settings = config.load_settings()
        config.ensure_default_profile()
        self.profile = config.load_profile(self.settings.get("last_profile", "Default"))
        self.engine = GestureEngine(self.settings, self.profile)
        self.keyboard = VirtualKeyboard()

        self.dashboard = DashboardPage(self)
        self.mapping = MappingPage(self)
        self.training = TrainingPage(self)
        self.profiles = ProfilesPage(self)
        self.settings_page = SettingsPage(self)
        self.log = LogPage(self)

        central = QWidget()
        outer = QHBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        side = QVBoxLayout()
        side.setSpacing(0)
        brand = QLabel("GestureOS")
        brand.setObjectName("brand")
        side.addWidget(brand)
        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setFixedWidth(210)
        self.stack = QStackedWidget()
        for name, page in (("Dashboard", self.dashboard), ("Gesture Mapping", self.mapping),
                           ("Custom Training", self.training), ("Profiles", self.profiles),
                           ("Settings", self.settings_page), ("Activity Log", self.log)):
            self.nav.addItem(name)
            wrapper = QWidget()
            wl = QVBoxLayout(wrapper)
            wl.setContentsMargins(18, 12, 18, 14)
            wl.addWidget(page)
            self.stack.addWidget(wrapper)
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        side.addWidget(self.nav, 1)
        side_w = QWidget()
        side_w.setObjectName("sidebar")
        side_w.setLayout(side)
        side_w.setStyleSheet("QWidget#sidebar { background: #0d1016; }")
        outer.addWidget(side_w)
        outer.addWidget(self.stack, 1)
        self.setCentralWidget(central)
        self.nav.setCurrentRow(0)

        e = self.engine
        e.frame_ready.connect(self.on_frame)
        e.status_changed.connect(self.dashboard.update_status)
        e.log_event.connect(self.on_log)
        e.confirm_needed.connect(self.dashboard.show_confirm)
        e.confirm_cleared.connect(self.dashboard.hide_confirm)
        e.keyboard_toggled.connect(self.keyboard.toggle)
        e.sample_captured.connect(self.training.on_progress)
        e.capture_done.connect(self.training.on_done)
        e.teach_done.connect(self.training.on_teach_done)
        e.letter_recognized.connect(lambda letter, score: self.dashboard.l_letter.setText(letter))
        e.error.connect(self.on_error)

    # ---- engine control
    def start_engine(self, control=True):
        self.engine.control_enabled = control
        if not self.engine.isRunning():
            self.engine.start()

    def ensure_camera(self):
        """Camera preview without letting gestures control the computer (used for training)."""
        if not self.engine.isRunning():
            self.start_engine(control=False)

    def stop_engine(self):
        self.engine.control_enabled = False
        self.engine.stop()

    def restart_if_running(self):
        if self.engine.isRunning():
            control = self.engine.control_enabled
            self.engine.stop()
            self.start_engine(control)

    # ---- profiles
    def save_profile(self):
        config.save_profile(self.profile)

    def load_profile(self, name):
        self.profile = config.load_profile(name)
        self.profile["name"] = name
        self.engine.set_profile(self.profile)
        self.settings["last_profile"] = name
        config.save_settings(self.settings)
        self.mapping.refresh()
        self.profiles.refresh()
        self.dashboard.refresh_guide()

    # ---- slots
    def on_frame(self, img):
        page = self.stack.currentWidget().layout().itemAt(0).widget()
        if hasattr(page, "preview"):
            page.preview.set_image(img)

    def on_log(self, gesture, action, msg):
        self.log.add(gesture, action, msg)
        self.dashboard.l_action.setText("%s: %s" % (action, msg))

    def on_error(self, msg):
        QMessageBox.warning(self, "GestureOS", msg)

    def closeEvent(self, event):
        self.engine.control_enabled = False
        self.engine.stop()
        self.keyboard.close()
        event.accept()
