"""GestureOS - on-screen virtual keyboard.

A frameless, always-on-top window that does NOT take keyboard focus, so the
text goes into whatever application you were typing in. Point at a key with
the index finger (mouse mode) and pinch to press it.
"""
import pyautogui
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget

ROWS = [
    list("1234567890"),
    list("qwertyuiop"),
    list("asdfghjkl;"),
    list("zxcvbnm,./"),
]

STYLE = """
QWidget#kb { background: #14171f; border: 2px solid #4f8cff; border-radius: 10px; }
QPushButton { background: #232838; color: #f0f3fa; border: 1px solid #3a4157;
              border-radius: 8px; font-size: 20px; font-weight: 600; }
QPushButton:hover { background: #4f8cff; border-color: #9cc0ff; }
QPushButton:pressed { background: #2f6be0; }
QPushButton#special { background: #2b3249; font-size: 15px; }
QPushButton#active { background: #4f8cff; }
"""


class VirtualKeyboard(QWidget):
    def __init__(self):
        flags = (Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint |
                 Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        super().__init__(None, flags)
        self.setObjectName("kb")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setStyleSheet(STYLE)
        self.shift = False
        self.letter_buttons = []

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(6)
        for row in ROWS:
            lay = QHBoxLayout()
            lay.setSpacing(6)
            for ch in row:
                lay.addWidget(self._key(ch, ch.upper(), 64, 56))
            root.addLayout(lay)

        bottom = QHBoxLayout()
        bottom.setSpacing(6)
        bottom.addWidget(self._special("Esc", "esc", 70))
        bottom.addWidget(self._special("Tab", "tab", 70))
        self.shift_btn = self._special("Shift", None, 90)
        self.shift_btn.clicked.disconnect()
        self.shift_btn.clicked.connect(self._toggle_shift)
        bottom.addWidget(self.shift_btn)
        space = self._special("Space", "space", 240)
        bottom.addWidget(space)
        bottom.addWidget(self._special("Bksp", "backspace", 90))
        bottom.addWidget(self._special("Enter", "enter", 90))
        close = self._special("Hide", None, 70)
        close.clicked.disconnect()
        close.clicked.connect(self.hide)
        bottom.addWidget(close)
        root.addLayout(bottom)

    # ------------------------------------------------------------- builders
    def _make(self, text, w, h, name=None):
        b = QPushButton(text)
        b.setFixedSize(w, h)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if name:
            b.setObjectName(name)
        return b

    def _key(self, key, text, w, h):
        b = self._make(text, w, h)
        b.clicked.connect(lambda _=False, k=key: self._press(k))
        self.letter_buttons.append((b, key))
        return b

    def _special(self, text, key, w):
        b = self._make(text, w, 56, "special")
        b.clicked.connect(lambda _=False, k=key: k and self._press(k, special=True))
        return b

    # ------------------------------------------------------------- behaviour
    def _toggle_shift(self):
        self.shift = not self.shift
        self._refresh_shift()

    def _refresh_shift(self):
        self.shift_btn.setObjectName("active" if self.shift else "special")
        self.shift_btn.style().unpolish(self.shift_btn)      # re-apply the stylesheet
        self.shift_btn.style().polish(self.shift_btn)

    def _press(self, key, special=False):
        try:
            if self.shift and not special:
                pyautogui.hotkey("shift", key)
                self.shift = False
                self._refresh_shift()
            else:
                pyautogui.press(key)
        except Exception:
            pass

    def toggle(self):
        if self.isVisible():
            self.hide()
        else:
            self.adjustSize()
            geo = QGuiApplication.primaryScreen().availableGeometry()
            self.move(geo.center().x() - self.width() // 2, geo.bottom() - self.height() - 12)
            self.show()
            self.raise_()
