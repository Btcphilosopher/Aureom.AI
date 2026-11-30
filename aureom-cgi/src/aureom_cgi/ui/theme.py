"""AUREOM CGI visual identity: charcoal & graphite surfaces, ivory text,
cobalt selection, amber keyframes, restrained copper accents."""
from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QPalette

C = {
    "bg0": "#121316",        # deepest charcoal (viewport surround, title bars)
    "bg1": "#191b1f",        # charcoal panels
    "bg2": "#212429",        # graphite surfaces
    "bg3": "#2a2e34",        # raised graphite: inputs, buttons
    "bg4": "#343941",        # hover
    "line": "#3a3f47",       # borders / separators
    "text": "#ece6d9",       # ivory
    "text_dim": "#b3ad9f",
    "text_muted": "#7b776f",
    "cobalt": "#2f63dc",     # selection
    "cobalt_hi": "#4f82f5",
    "cobalt_dim": "#203f86",
    "amber": "#f2a93b",      # keyframes
    "amber_dim": "#9c6c22",
    "copper": "#c47b4b",     # accent (sparingly)
    "copper_dim": "#7f4e2f",
    "ok": "#79b67c",
    "warn": "#e0b341",
    "error": "#e0675a",
    "axis_x": "#c0574d",
    "axis_y": "#86a84d",
    "axis_z": "#4f7fd6",
}


def qc(name: str, alpha: int | None = None) -> QColor:
    c = QColor(C[name])
    if alpha is not None:
        c.setAlpha(alpha)
    return c


def palette() -> QPalette:
    p = QPalette()
    p.setColor(QPalette.Window, qc("bg1"))
    p.setColor(QPalette.WindowText, qc("text"))
    p.setColor(QPalette.Base, qc("bg2"))
    p.setColor(QPalette.AlternateBase, qc("bg1"))
    p.setColor(QPalette.ToolTipBase, qc("bg3"))
    p.setColor(QPalette.ToolTipText, qc("text"))
    p.setColor(QPalette.Text, qc("text"))
    p.setColor(QPalette.Button, qc("bg3"))
    p.setColor(QPalette.ButtonText, qc("text"))
    p.setColor(QPalette.BrightText, qc("copper"))
    p.setColor(QPalette.Highlight, qc("cobalt"))
    p.setColor(QPalette.HighlightedText, QColor("#ffffff"))
    p.setColor(QPalette.Link, qc("cobalt_hi"))
    p.setColor(QPalette.PlaceholderText, qc("text_muted"))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, qc("text_muted"))
    return p


def stylesheet() -> str:
    c = C
    return f"""
QWidget {{ color: {c['text']}; font-size: 10pt; }}
QMainWindow, QDialog {{ background: {c['bg1']}; }}
QMainWindow::separator {{ background: {c['bg0']}; width: 4px; height: 4px; }}
QMainWindow::separator:hover {{ background: {c['cobalt_dim']}; }}
QMenuBar {{ background: {c['bg0']}; border-bottom: 1px solid {c['line']}; padding: 2px 4px; }}
QMenuBar::item {{ padding: 4px 10px; border-radius: 4px; background: transparent; }}
QMenuBar::item:selected {{ background: {c['bg3']}; }}
QMenu {{ background: {c['bg2']}; border: 1px solid {c['line']}; padding: 4px; }}
QMenu::item {{ padding: 5px 26px 5px 22px; border-radius: 4px; }}
QMenu::item:selected {{ background: {c['cobalt']}; color: white; }}
QMenu::item:disabled {{ color: {c['text_muted']}; }}
QMenu::separator {{ height: 1px; background: {c['line']}; margin: 4px 8px; }}
QDockWidget {{ titlebar-close-icon: none; color: {c['text_dim']}; }}
QDockWidget::title {{ background: {c['bg0']}; padding: 5px 8px; text-align: left; border-bottom: 1px solid {c['line']};
    font-weight: 600; letter-spacing: 0.5px; }}
QToolTip {{ background: {c['bg3']}; color: {c['text']}; border: 1px solid {c['line']}; padding: 4px; }}
QPushButton, QToolButton {{ background: {c['bg3']}; border: 1px solid {c['line']}; border-radius: 5px; padding: 4px 10px; }}
QToolButton {{ padding: 4px; }}
QPushButton:hover, QToolButton:hover {{ background: {c['bg4']}; border-color: #4a505a; }}
QPushButton:pressed, QToolButton:pressed {{ background: {c['bg2']}; }}
QPushButton:checked, QToolButton:checked {{ background: {c['cobalt_dim']}; border-color: {c['cobalt']}; }}
QPushButton:disabled, QToolButton:disabled {{ color: {c['text_muted']}; background: {c['bg2']}; border-color: {c['bg3']}; }}
QPushButton#primary {{ background: {c['cobalt']}; border-color: {c['cobalt_hi']}; color: white; font-weight: 600; }}
QPushButton#primary:hover {{ background: {c['cobalt_hi']}; }}
QPushButton#accent {{ background: {c['copper_dim']}; border-color: {c['copper']}; color: {c['text']}; font-weight: 600; }}
QPushButton#accent:hover {{ background: {c['copper']}; }}
QPushButton#danger:enabled {{ border-color: {c['error']}; color: {c['error']}; }}
QPushButton#accent:disabled, QPushButton#primary:disabled {{ background: {c['bg2']}; border-color: {c['bg3']};
    color: {c['text_muted']}; font-weight: 400; }}
QToolButton#tile {{ background: {c['bg2']}; border: 1px solid {c['bg3']}; border-radius: 6px; padding: 6px 2px 4px 2px; }}
QToolButton#tile:hover {{ background: {c['bg3']}; border-color: {c['cobalt_dim']}; }}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {{
    background: {c['bg2']}; border: 1px solid {c['line']}; border-radius: 4px; padding: 3px 6px;
    selection-background-color: {c['cobalt']}; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{ border-color: {c['cobalt']}; }}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{ color: {c['text_muted']}; background: {c['bg1']}; }}
QSpinBox, QDoubleSpinBox {{ font-family: "DejaVu Sans Mono", "Menlo", "Consolas", monospace; padding: 2px 4px; }}
QAbstractSpinBox QLineEdit {{ border: none; padding: 0px; margin: 0px; background: transparent; }}
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button {{ width: 0px; border: none; }}
QComboBox::drop-down {{ border: none; width: 18px; }}
QComboBox QAbstractItemView {{ background: {c['bg2']}; border: 1px solid {c['line']}; selection-background-color: {c['cobalt']}; }}
QCheckBox {{ spacing: 6px; }}
QCheckBox::indicator {{ width: 14px; height: 14px; border-radius: 3px; border: 1px solid {c['line']}; background: {c['bg2']}; }}
QCheckBox::indicator:checked {{ background: {c['cobalt']}; border-color: {c['cobalt_hi']}; }}
QCheckBox::indicator:disabled {{ background: {c['bg1']}; }}
QTreeWidget, QTreeView, QListWidget, QTableWidget {{ background: {c['bg2']}; alternate-background-color: #1e2125;
    border: 1px solid {c['line']}; border-radius: 4px; outline: none; }}
QTreeView::item, QListWidget::item {{ padding: 3px 2px; }}
QTreeView::item:selected, QListWidget::item:selected, QTableWidget::item:selected {{ background: {c['cobalt']}; color: white; }}
QTreeView::item:hover, QListWidget::item:hover {{ background: {c['bg3']}; }}
QHeaderView::section {{ background: {c['bg1']}; color: {c['text_dim']}; border: none; border-bottom: 1px solid {c['line']}; padding: 4px; }}
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ background: transparent; color: {c['text_dim']}; padding: 6px 12px; border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {c['text']}; border-bottom: 2px solid {c['copper']}; }}
QTabBar::tab:hover {{ color: {c['text']}; }}
QTabBar#workspaces::tab {{ padding: 6px 16px; font-weight: 600; letter-spacing: 0.4px; }}
QTabBar#workspaces::tab:selected {{ border-bottom: 2px solid {c['cobalt_hi']}; background: {c['bg2']}; }}
QGroupBox {{ border: 1px solid {c['line']}; border-radius: 6px; margin-top: 14px; padding: 8px 6px 6px 6px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 8px; padding: 0 4px; color: {c['text_dim']}; font-weight: 600; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: {c['bg1']}; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {c['bg4']}; border-radius: 4px; min-height: 24px; }}
QScrollBar:horizontal {{ background: {c['bg1']}; height: 10px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {c['bg4']}; border-radius: 4px; min-width: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QProgressBar {{ background: {c['bg2']}; border: 1px solid {c['line']}; border-radius: 4px; text-align: center; height: 14px; }}
QProgressBar::chunk {{ background: {c['cobalt']}; border-radius: 3px; }}
QSlider::groove:horizontal {{ height: 4px; background: {c['bg3']}; border-radius: 2px; }}
QSlider::handle:horizontal {{ width: 12px; margin: -5px 0; border-radius: 6px; background: {c['text_dim']}; }}
QStatusBar {{ background: {c['bg0']}; border-top: 1px solid {c['line']}; color: {c['text_dim']}; }}
QLabel#sectionTitle {{ color: {c['text_dim']}; font-weight: 600; letter-spacing: 0.6px; text-transform: uppercase; font-size: 8.5pt; }}
QLabel#unit {{ color: {c['text_muted']}; font-size: 8.5pt; }}
QLabel#hint {{ color: {c['text_muted']}; font-size: 9pt; }}
QLabel#badgeWarn {{ color: {c['warn']}; }}
QLabel#badgeError {{ color: {c['error']}; font-weight: 600; }}
QLabel#badgeOk {{ color: {c['ok']}; }}
QFrame#topbar {{ background: {c['bg0']}; border-bottom: 1px solid {c['line']}; }}
QFrame#card {{ background: {c['bg2']}; border: 1px solid {c['line']}; border-radius: 6px; }}
"""


def ui_font() -> QFont:
    f = QFont()
    f.setStyleHint(QFont.SansSerif)
    f.setPointSizeF(10.0)
    return f
