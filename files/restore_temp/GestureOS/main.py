"""GestureOS - AI-Powered Touchless Desktop Control System.

Run:  python main.py
"""
import sys

from PySide6.QtWidgets import QApplication

from ui import MainWindow, STYLE


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("GestureOS")
    app.setStyleSheet(STYLE)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
