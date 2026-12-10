"""Tamna tema aplikacije (inspirisana "one dark" izgledom): paleta, QSS i podešavanje QApplication.

Sve boje su na jednom mjestu (COLORS), da ih widgeti (graf, log, banner) koriste
umjesto svojih fiksnih vrijednosti.
"""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import QApplication

APP_NAME = "E-Monitoring"
ASSETS = Path(__file__).resolve().parent / "assets"

COLORS = {
    "bg_window": "#1b1e23",
    "bg_panel": "#21252b",
    "bg_elevated": "#2c313c",
    "bg_input": "#1e2229",
    "bg_hover": "#343b48",
    "border": "#2f3542",
    "border_strong": "#3c4454",
    "text": "#c3ccdf",
    "text_muted": "#8a95aa",
    "text_strong": "#e6eaf2",
    "accent": "#568af2",
    "accent_hover": "#6c9bf5",
    "accent_pressed": "#3f6fd1",
    "success": "#4cc38a",
    "warning": "#e5a33b",
    "danger": "#ef5f5a",
    "orange": "#f28c28",
    "unknown": "#8a95aa",
}

# Boja statusa uređaja u listi (tačka ispred naziva).
DEVICE_STATUS_COLORS = {
    "Dostupan": COLORS["success"],
    "Nedostupan": COLORS["danger"],
    "Nepoznato": COLORS["unknown"],
}


def status_color(status: str) -> str:
    return DEVICE_STATUS_COLORS.get(status, COLORS["text_muted"])


def dot_icon(color: str, size: int = 12) -> QIcon:
    pixmap = QPixmap(size, size)
    pixmap.fill(QColor(0, 0, 0, 0))
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QColor(0, 0, 0, 0))
    painter.setBrush(QColor(color))
    painter.drawEllipse(1, 1, size - 2, size - 2)
    painter.end()
    return QIcon(pixmap)


def app_icon() -> QIcon:
    return QIcon(str(ASSETS / "app_icon.svg"))


def _asset_url(name: str) -> str:
    return (ASSETS / name).as_posix()


def stylesheet() -> str:
    c = COLORS
    down = _asset_url("chevron_down.svg")
    up = _asset_url("chevron_up.svg")
    return f"""
* {{
    font-family: "Segoe UI", "Inter", sans-serif;
    font-size: 10pt;
}}
QMainWindow, QDialog, QMessageBox, QInputDialog {{
    background: {c['bg_window']};
}}
QWidget {{
    color: {c['text']};
}}
QToolTip {{
    background: {c['bg_elevated']};
    color: {c['text_strong']};
    border: 1px solid {c['border_strong']};
    padding: 4px 6px;
    border-radius: 4px;
}}

/* --- meni --- */
QMenuBar {{
    background: {c['bg_panel']};
    border-bottom: 1px solid {c['border']};
    padding: 2px 6px;
}}
QMenuBar::item {{
    background: transparent;
    padding: 5px 12px;
    border-radius: 5px;
}}
QMenuBar::item:selected {{ background: {c['bg_hover']}; color: {c['text_strong']}; }}
QMenu {{
    background: {c['bg_panel']};
    border: 1px solid {c['border_strong']};
    border-radius: 8px;
    padding: 6px;
}}
QMenu::item {{ padding: 6px 22px 6px 14px; border-radius: 5px; }}
QMenu::item:selected {{ background: {c['accent']}; color: white; }}
QMenu::separator {{ height: 1px; background: {c['border']}; margin: 5px 8px; }}

/* --- zaglavlje --- */
#headerBar {{
    background: {c['bg_panel']};
    border-bottom: 1px solid {c['border']};
}}
#appTitle {{ color: {c['text_strong']}; font-size: 15pt; font-weight: 600; }}
#appSubtitle {{ color: {c['text_muted']}; }}
QLabel#chip {{
    background: {c['bg_elevated']};
    color: {c['text']};
    border: 1px solid {c['border_strong']};
    border-radius: 11px;
    padding: 3px 12px;
}}
QLabel#chip[state="ok"] {{
    color: {c['success']};
    border-color: {c['success']};
}}
QLabel#chip[state="off"] {{
    color: {c['text_muted']};
}}

/* --- paneli (kartice) --- */
QGroupBox {{
    background: {c['bg_panel']};
    border: 1px solid {c['border']};
    border-radius: 10px;
    margin-top: 14px;
    padding: 14px 10px 10px 10px;
    font-weight: 600;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 14px;
    padding: 2px 8px;
    color: {c['accent']};
    background: {c['bg_window']};
    border-radius: 4px;
}}
QDialog QGroupBox {{ font-weight: normal; }}

/* --- dugmad --- */
QPushButton, QToolButton {{
    background: {c['bg_elevated']};
    color: {c['text_strong']};
    border: 1px solid {c['border_strong']};
    border-radius: 6px;
    padding: 6px 14px;
    font-weight: normal;
}}
QPushButton:hover, QToolButton:hover {{ background: {c['bg_hover']}; border-color: {c['accent']}; }}
QPushButton:pressed, QToolButton:pressed {{ background: {c['accent_pressed']}; }}
QPushButton:disabled {{ color: #5c6578; background: {c['bg_panel']}; border-color: {c['border']}; }}
QPushButton:default, QPushButton[accent="true"] {{
    background: {c['accent']};
    border-color: {c['accent']};
    color: white;
}}
QPushButton:default:hover, QPushButton[accent="true"]:hover {{ background: {c['accent_hover']}; }}
QPushButton[danger="true"]:hover {{ background: {c['danger']}; border-color: {c['danger']}; color: white; }}

/* --- unos --- */
QLineEdit, QSpinBox, QComboBox, QDateTimeEdit, QPlainTextEdit {{
    background: {c['bg_input']};
    border: 1px solid {c['border_strong']};
    border-radius: 6px;
    padding: 5px 8px;
    selection-background-color: {c['accent']};
    selection-color: white;
}}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QDateTimeEdit:focus {{ border-color: {c['accent']}; }}
QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled {{ color: #5c6578; background: {c['bg_panel']}; }}
QPlainTextEdit {{ font-family: "Cascadia Mono", "Consolas", monospace; font-size: 9pt; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox::down-arrow {{ image: url({down}); width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{
    background: {c['bg_panel']};
    border: 1px solid {c['border_strong']};
    selection-background-color: {c['accent']};
    selection-color: white;
    outline: none;
    padding: 4px;
}}
QSpinBox::up-button, QDateTimeEdit::up-button,
QSpinBox::down-button, QDateTimeEdit::down-button {{
    border: none; width: 18px; background: transparent;
}}
QSpinBox::up-arrow, QDateTimeEdit::up-arrow {{ image: url({up}); width: 10px; height: 10px; }}
QSpinBox::down-arrow, QDateTimeEdit::down-arrow {{ image: url({down}); width: 10px; height: 10px; }}

/* --- liste i tabele --- */
QListWidget, QTableWidget, QTableView {{
    background: {c['bg_input']};
    alternate-background-color: #22262e;
    border: 1px solid {c['border']};
    border-radius: 8px;
    gridline-color: {c['border']};
    outline: none;
}}
QListWidget::item {{
    padding: 8px 8px;
    margin: 2px 4px;
    border-radius: 6px;
}}
QListWidget::item:hover {{ background: {c['bg_hover']}; }}
QListWidget::item:selected {{ background: {c['accent']}; color: white; }}
QTableWidget::item {{ padding: 4px 6px; }}
QTableWidget::item:selected {{ background: {c['accent']}; color: white; }}
QHeaderView::section {{
    background: {c['bg_elevated']};
    color: {c['text_muted']};
    border: none;
    border-right: 1px solid {c['border']};
    padding: 6px 8px;
    font-weight: 600;
}}
QTableCornerButton::section {{ background: {c['bg_elevated']}; border: none; }}

/* --- tabovi --- */
QTabWidget::pane {{ border: none; top: -1px; }}
QTabBar::tab {{
    background: transparent;
    color: {c['text_muted']};
    padding: 7px 16px;
    margin-right: 4px;
    border-bottom: 2px solid transparent;
}}
QTabBar::tab:hover {{ color: {c['text_strong']}; }}
QTabBar::tab:selected {{ color: {c['text_strong']}; border-bottom: 2px solid {c['accent']}; }}

/* --- graf --- */
QGraphicsView {{
    background: {c['bg_window']};
    border: 1px solid {c['border']};
    border-radius: 8px;
}}

/* --- skrol, spliter, statusna traka --- */
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle {{ background: {c['border_strong']}; border-radius: 4px; min-height: 24px; min-width: 24px; }}
QScrollBar::handle:hover {{ background: {c['accent']}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QSplitter::handle {{ background: transparent; }}
QSplitter::handle:hover {{ background: {c['border_strong']}; }}
QStatusBar {{
    background: {c['bg_panel']};
    border-top: 1px solid {c['border']};
    color: {c['text_muted']};
}}
QStatusBar::item {{ border: none; }}
QCheckBox, QRadioButton {{ spacing: 8px; }}
"""


def palette() -> QPalette:
    c = COLORS
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(c["bg_window"]))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(c["text"]))
    pal.setColor(QPalette.ColorRole.Base, QColor(c["bg_input"]))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#22262e"))
    pal.setColor(QPalette.ColorRole.Text, QColor(c["text"]))
    pal.setColor(QPalette.ColorRole.Button, QColor(c["bg_elevated"]))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(c["text_strong"]))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(c["accent"]))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(c["bg_elevated"]))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(c["text_strong"]))
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor("#5c6578"))
    pal.setColor(QPalette.ColorRole.Link, QColor(c["accent"]))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText):
        pal.setColor(QPalette.ColorGroup.Disabled, role, QColor("#5c6578"))
    return pal


def _set_windows_app_id() -> None:
    """Bez ovoga Windows notifikacije i taskbar prikazuju "Python" umjesto naziva aplikacije."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_NAME)
    except Exception:  # noqa: BLE001 -- samo kozmetika
        pass


def setup_application(app: QApplication) -> None:
    """Naziv, ikona, prevod standardnih dugmadi (U redu/Odustani/Da/Ne...) i tamna tema."""
    _set_windows_app_id()
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setOrganizationName(APP_NAME)
    app.setWindowIcon(app_icon())

    # Qt nema prevod za bosanski/srpski; hrvatski daje "U redu", "Odustani", "Spremi", "Da", "Ne".
    translator = QTranslator(app)
    if translator.load("qtbase_hr", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(translator)
    QLocale.setDefault(QLocale(QLocale.Language.Croatian, QLocale.Country.Croatia))

    app.setStyle("Fusion")
    app.setPalette(palette())
    app.setStyleSheet(stylesheet())
