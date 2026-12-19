"""theme.py - WebShare's dark look (one style sheet for the whole form)."""

ACCENT = "#3b82f6"
GREEN = "#22c55e"
RED = "#ef4444"

STYLE = """
QMainWindow, QWidget#centralwidget { background: #14171c; }
QWidget { color: #e6e9ef; font-size: 10pt; }
QLabel { background: transparent; color: #a7afbd; }
QLabel#titleLabel { color: #ffffff; font-size: 18pt; font-weight: 600; }
QLabel#subtitleLabel { color: #8b93a1; }
QLabel#statusLabel { font-weight: 600; }
QLineEdit, QSpinBox, QPlainTextEdit {
    background: #1d2128; border: 1px solid #2a2f38; border-radius: 6px;
    padding: 4px 8px; selection-background-color: #3b82f6; color: #e6e9ef;
}
QLineEdit:focus, QSpinBox:focus { border-color: #3b82f6; }
QLineEdit[readOnly="true"] { color: #e6e9ef; }
QPlainTextEdit { font-family: "DejaVu Sans Mono", "Consolas", monospace; font-size: 9pt; color: #c6ccd6; }
QPushButton {
    background: #262b34; border: 1px solid #333944; border-radius: 6px; padding: 4px 12px; color: #e6e9ef;
}
QPushButton:hover { background: #2f3540; }
QPushButton:pressed { background: #20242c; }
QPushButton:disabled { color: #5c6370; background: #1d2128; }
QPushButton#startButton {
    background: #3b82f6; border: none; color: white; font-size: 12pt; font-weight: 600;
}
QPushButton#startButton:hover { background: #4f8ff7; }
QPushButton#startButton[running="true"] { background: #ef4444; }
QPushButton#startButton[running="true"]:hover { background: #f25c5c; }
QCheckBox { background: transparent; spacing: 6px; }
QCheckBox::indicator { width: 16px; height: 16px; border-radius: 4px; border: 1px solid #3a404c; background: #1d2128; }
QCheckBox::indicator:checked { background: #3b82f6; border-color: #3b82f6; }
QToolTip { background: #1d2128; color: #e6e9ef; border: 1px solid #2a2f38; }
"""
