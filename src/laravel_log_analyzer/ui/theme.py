"""Modern Dark & Light Qt stylesheets for Laravel Log Analyzer."""

from __future__ import annotations

DARK_PALETTE = {
    "bg": "#0f172a",
    "surface": "#1e293b",
    "surface_alt": "#162032",
    "surface_hover": "#273549",
    "border": "#334155",
    "text": "#f1f5f9",
    "text_muted": "#94a3b8",
    "accent": "#6366f1",
    "accent_hover": "#818cf8",
    "selection": "#312e81",
    "danger": "#ef4444",
    "success": "#22c55e",
    "code_bg": "#0b1220",
}

LIGHT_PALETTE = {
    "bg": "#f1f5f9",
    "surface": "#ffffff",
    "surface_alt": "#f8fafc",
    "surface_hover": "#e2e8f0",
    "border": "#cbd5e1",
    "text": "#0f172a",
    "text_muted": "#475569",
    "accent": "#4f46e5",
    "accent_hover": "#4338ca",
    "selection": "#e0e7ff",
    "danger": "#dc2626",
    "success": "#16a34a",
    "code_bg": "#f8fafc",
}


def build_stylesheet(dark: bool = True) -> str:
    p = DARK_PALETTE if dark else LIGHT_PALETTE
    return f"""
QMainWindow, QDialog {{
    background-color: {p['bg']};
    color: {p['text']};
    font-family: "Segoe UI", "Inter", sans-serif;
    font-size: 13px;
}}

QWidget {{
    color: {p['text']};
}}

QToolBar {{
    background-color: {p['surface']};
    border-bottom: 1px solid {p['border']};
    spacing: 6px;
    padding: 6px 10px;
}}

QToolBar QToolButton, QPushButton {{
    background-color: {p['surface_alt']};
    color: {p['text']};
    border: 1px solid {p['border']};
    border-radius: 6px;
    padding: 5px 11px;
    font-weight: 500;
}}

QToolBar QToolButton:hover, QPushButton:hover {{
    background-color: {p['surface_hover']};
    border-color: {p['accent']};
}}

QToolBar QToolButton:checked, QPushButton:checked {{
    background-color: {p['accent']};
    color: #ffffff;
    border-color: {p['accent']};
}}

QPushButton#primaryBtn {{
    background-color: {p['accent']};
    color: #ffffff;
    border: 1px solid {p['accent']};
}}

QPushButton#primaryBtn:hover {{
    background-color: {p['accent_hover']};
}}

QPushButton#liveBtn:checked {{
    background-color: {p['success']};
    color: #ffffff;
    border-color: {p['success']};
}}

QFrame#filterBar, QFrame#card, QFrame#detailHeader {{
    background-color: {p['surface']};
    border: 1px solid {p['border']};
    border-radius: 8px;
}}

QLineEdit, QComboBox, QDateTimeEdit, QSpinBox {{
    background-color: {p['code_bg']};
    color: {p['text']};
    border: 1px solid {p['border']};
    border-radius: 6px;
    padding: 5px 8px;
    selection-background-color: {p['accent']};
}}

QLineEdit:focus, QComboBox:focus, QDateTimeEdit:focus, QSpinBox:focus {{
    border-color: {p['accent']};
}}

QLineEdit[invalid="true"] {{
    border: 1.5px solid {p['danger']};
}}

QComboBox::drop-down {{
    border: none;
    width: 22px;
}}

QComboBox QAbstractItemView {{
    background-color: {p['surface']};
    color: {p['text']};
    border: 1px solid {p['border']};
    selection-background-color: {p['selection']};
}}

QMenu {{
    background-color: #ffffff;
    color: #000000;
    border: 1px solid {p['border']};
    border-radius: 6px;
    padding: 4px;
}}

QMenu::item {{
    background-color: transparent;
    color: #000000;
    padding: 6px 18px;
    border-radius: 4px;
}}

QMenu::item:selected {{
    background-color: #e0e7ff;
    color: #000000;
}}

QToolTip {{
    background-color: {p['surface']};
    color: {p['text']};
    border: 1px solid {p['border']};
    padding: 4px 8px;
    border-radius: 4px;
}}

QCalendarWidget QWidget {{
    background-color: {p['surface']};
    color: {p['text']};
}}

QTabWidget::pane {{
    border: 1px solid {p['border']};
    border-radius: 8px;
    background-color: {p['surface']};
    top: -1px;
}}

QTabBar::tab {{
    background-color: {p['surface_alt']};
    color: {p['text_muted']};
    border: 1px solid {p['border']};
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    padding: 7px 15px;
    margin-right: 3px;
    font-weight: 500;
}}

QTabBar::tab:selected {{
    background-color: {p['surface']};
    color: {p['text']};
    border-bottom: 2px solid {p['accent']};
}}

QTabBar::tab:hover:!selected {{
    background-color: {p['surface_hover']};
    color: {p['text']};
}}

QTableView, QTableWidget {{
    background-color: {p['surface']};
    alternate-background-color: {p['surface_alt']};
    color: {p['text']};
    gridline-color: {p['border']};
    border: none;
    selection-background-color: {p['selection']};
    selection-color: {p['text']};
}}

QHeaderView::section {{
    background-color: {p['surface_alt']};
    color: {p['text_muted']};
    padding: 6px 8px;
    border: none;
    border-right: 1px solid {p['border']};
    border-bottom: 1px solid {p['border']};
    font-weight: 600;
    font-size: 12px;
}}

QPlainTextEdit, QTextEdit {{
    background-color: {p['code_bg']};
    color: {p['text']};
    border: 1px solid {p['border']};
    border-radius: 6px;
    font-family: "Cascadia Code", "Consolas", "Courier New", monospace;
    font-size: 12px;
    padding: 6px;
}}

QTextBrowser {{
    background-color: {p['code_bg']};
    color: {p['text']};
    border: 1px solid {p['border']};
    border-radius: 6px;
    font-family: "Segoe UI", "Inter", sans-serif;
    font-size: 13px;
    padding: 10px;
}}

QSplitter::handle {{
    background-color: {p['border']};
}}

QSplitter::handle:hover {{
    background-color: {p['accent']};
}}

QStatusBar {{
    background-color: {p['surface']};
    color: {p['text_muted']};
    border-top: 1px solid {p['border']};
}}

QProgressBar {{
    background-color: {p['code_bg']};
    border: 1px solid {p['border']};
    border-radius: 4px;
    text-align: center;
    height: 14px;
}}

QProgressBar::chunk {{
    background-color: {p['accent']};
    border-radius: 3px;
}}

QCheckBox {{
    spacing: 6px;
}}

QScrollBar:vertical {{
    background: {p['bg']};
    width: 10px;
    margin: 0;
}}

QScrollBar::handle:vertical {{
    background: {p['border']};
    border-radius: 5px;
    min-height: 24px;
}}

QScrollBar::handle:vertical:hover {{
    background: {p['text_muted']};
}}

QScrollBar:horizontal {{
    background: {p['bg']};
    height: 10px;
    margin: 0;
}}

QScrollBar::handle:horizontal {{
    background: {p['border']};
    border-radius: 5px;
    min-width: 24px;
}}

QScrollBar::add-line, QScrollBar::sub-line {{
    width: 0;
    height: 0;
}}
"""
