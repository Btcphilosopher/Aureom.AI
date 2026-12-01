"""London Cipher visual identity: midnight navy, graphite panels, ivory
type, cobalt actions and restrained brass accents.

Status is never conveyed by colour alone: every status uses a glyph *and*
an explicit word (VALID, FAILED, WARNING ...)."""

NAVY = "#0B1630"
NAVY_DEEP = "#071026"
GRAPHITE = "#1E232B"
GRAPHITE_2 = "#262C35"
GRAPHITE_3 = "#313844"
BORDER = "#3A4250"
IVORY = "#F3EEDF"
IVORY_DIM = "#CFC8B6"
MUTED = "#958F82"
COBALT = "#2F5BD3"
COBALT_HOVER = "#3C6BEA"
COBALT_PRESSED = "#2547A8"
BRASS = "#B8955A"
BRASS_DIM = "#8C7246"
OK = "#4FAE78"
BAD = "#D8645B"
WARN = "#DDAA4A"
INFO = "#7FA2F0"

MONO = "'DejaVu Sans Mono', 'Menlo', 'Consolas', monospace"
SERIF = "'DejaVu Serif', 'Georgia', serif"

# glyph + colour per status kind (the word is always rendered too)
STATUS_STYLE = {
    "ok": ("✔", OK),        # heavy check mark
    "bad": ("✖", BAD),      # heavy multiplication x
    "warn": ("⚠", WARN),    # warning sign
    "info": ("ℹ", INFO),    # information source
    "neutral": ("○", MUTED),  # white circle
}

STYLESHEET = f"""
* {{ color: {IVORY}; font-size: 13px; }}
QMainWindow, QDialog {{ background: {NAVY}; }}
QWidget#Page {{ background: {NAVY}; }}
QWidget#Nav {{ background: {NAVY_DEEP}; border-right: 1px solid {BRASS_DIM}; }}
QLabel#Brand {{ color: {IVORY}; font-family: {SERIF}; font-size: 19px; letter-spacing: 3px; }}
QLabel#BrandSub {{ color: {BRASS}; font-size: 11px; letter-spacing: 2px; }}
QLabel#PageTitle {{ font-family: {SERIF}; font-size: 24px; color: {IVORY}; }}
QLabel#PageSubtitle {{ color: {IVORY_DIM}; }}
QLabel#Section {{ color: {BRASS}; font-size: 11px; letter-spacing: 2px; font-weight: bold; }}
QLabel#Muted {{ color: {MUTED}; }}
QLabel#Fingerprint, QLineEdit#Fingerprint {{ font-family: {MONO}; font-size: 13px; color: {IVORY}; }}
QFrame#Card {{ background: {GRAPHITE}; border: 1px solid {BORDER}; border-radius: 6px; }}
QFrame#BrassRule {{ background: {BRASS}; max-height: 1px; min-height: 1px; }}
QFrame#Banner {{ background: #2A2416; border: 1px solid {BRASS}; border-radius: 6px; }}
QListWidget#NavList {{ background: transparent; border: none; outline: 0; }}
QListWidget#NavList::item {{ padding: 10px 14px; margin: 1px 8px; border-radius: 4px; color: {IVORY_DIM}; }}
QListWidget#NavList::item:selected {{ background: {GRAPHITE_2}; color: {IVORY}; border-left: 3px solid {BRASS}; }}
QListWidget#NavList::item:hover {{ background: {GRAPHITE}; }}
QPushButton {{ background: {GRAPHITE_3}; border: 1px solid {BORDER}; border-radius: 4px; padding: 6px 14px; }}
QPushButton:hover {{ border-color: {BRASS_DIM}; }}
QPushButton:disabled {{ color: {MUTED}; background: {GRAPHITE}; }}
QPushButton#Primary {{ background: {COBALT}; border: 1px solid {COBALT}; color: white; font-weight: bold; }}
QPushButton#Primary:hover {{ background: {COBALT_HOVER}; }}
QPushButton#Primary:pressed {{ background: {COBALT_PRESSED}; }}
QPushButton#Primary:disabled {{ background: {GRAPHITE_3}; border-color: {BORDER}; color: {MUTED}; }}
QPushButton#Danger {{ background: #4A1F1C; border: 1px solid {BAD}; }}
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox, QDateEdit {{
    background: {GRAPHITE_2}; border: 1px solid {BORDER}; border-radius: 4px; padding: 5px;
    selection-background-color: {COBALT}; }}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{ border-color: {COBALT}; }}
QPlainTextEdit#Mono {{ font-family: {MONO}; }}
QTableWidget, QTreeWidget, QListWidget {{ background: {GRAPHITE}; border: 1px solid {BORDER}; gridline-color: {BORDER};
    alternate-background-color: {GRAPHITE_2}; selection-background-color: #24407F; }}
QHeaderView::section {{ background: {GRAPHITE_3}; color: {IVORY_DIM}; border: none; border-right: 1px solid {BORDER};
    padding: 5px; font-weight: bold; }}
QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 4px; top: -1px; background: {GRAPHITE}; }}
QTabBar::tab {{ background: {GRAPHITE_2}; padding: 7px 16px; border: 1px solid {BORDER}; border-bottom: none;
    border-top-left-radius: 4px; border-top-right-radius: 4px; color: {IVORY_DIM}; }}
QTabBar::tab:selected {{ background: {GRAPHITE}; color: {IVORY}; border-top: 2px solid {BRASS}; }}
QProgressBar {{ background: {GRAPHITE_2}; border: 1px solid {BORDER}; border-radius: 4px; text-align: center; height: 16px; }}
QProgressBar::chunk {{ background: {COBALT}; }}
QCheckBox, QRadioButton {{ spacing: 8px; }}
QGroupBox {{ border: 1px solid {BORDER}; border-radius: 6px; margin-top: 14px; padding-top: 10px; background: {GRAPHITE}; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; color: {BRASS}; padding: 0 4px; }}
QStatusBar {{ background: {NAVY_DEEP}; color: {IVORY_DIM}; border-top: 1px solid {BRASS_DIM}; }}
QToolTip {{ background: {GRAPHITE_3}; color: {IVORY}; border: 1px solid {BRASS_DIM}; }}
QScrollArea {{ border: none; background: transparent; }}
QSplitter::handle {{ background: {BORDER}; }}
QScrollBar:vertical {{ background: {NAVY}; width: 11px; margin: 0; }}
QScrollBar:horizontal {{ background: {NAVY}; height: 11px; margin: 0; }}
QScrollBar::handle {{ background: {GRAPHITE_3}; border: 1px solid {BORDER}; border-radius: 5px; min-height: 24px; min-width: 24px; }}
QScrollBar::handle:hover {{ background: {BRASS_DIM}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
QAbstractScrollArea#Scroll, QWidget#ScrollBody {{ background: transparent; }}
QFrame#DropZone {{ background: {GRAPHITE}; border: 2px dashed {BRASS_DIM}; border-radius: 10px; }}
QFrame#DropZone[active="true"] {{ border-color: {COBALT}; background: #18243F; }}
"""
