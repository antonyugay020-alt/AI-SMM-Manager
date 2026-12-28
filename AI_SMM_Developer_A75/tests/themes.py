"""Visual themes of the main window (1.2 UI step 3): one stylesheet built from a small palette.

The owner chooses a theme in «Настройки → Оформление»; the choice is stored in QSettings.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Palette:
    key: str
    title: str
    note: str
    bg: str          # window background
    panel: str       # sidebar, cards, inputs
    raised: str      # buttons
    hover: str
    border: str
    text: str
    muted: str
    accent: str      # main action button
    accent_text: str
    active: str      # selected section / list item
    active_border: str
    user_bubble: str = '#204f52'
    ai_bubble: str = '#252d39'
    bubble_text: str = '#f2f5f7'
    bubble_meta: str = '#a8bdc8'
    radius: int = 9


THEMES = {
    'graphite': Palette('graphite', 'Графит', 'Тёмная, спокойная: бирюзовый акцент, как сейчас',
                        bg='#0c0d0f', panel='#17191c', raised='#1c1e22', hover='#292d31', border='#2b2e33',
                        text='#e8eaed', muted='#969ba4', accent='#176b69', accent_text='#ffffff',
                        active='#213b3a', active_border='#327b79'),
    'light': Palette('light', 'Светлая', 'Белый фон и синий акцент: удобно днём и при печати',
                     bg='#f4f6f9', panel='#ffffff', raised='#ffffff', hover='#e9eef6', border='#d5dbe3',
                     text='#1b2430', muted='#5f6b7a', accent='#2563eb', accent_text='#ffffff',
                     active='#dbe7fd', active_border='#7ea4f4',
                     user_bubble='#dbe7fd', ai_bubble='#ffffff', bubble_text='#1b2430', bubble_meta='#5f6b7a'),
    'midnight': Palette('midnight', 'Полночь', 'Тёмно-синяя: фиолетовый акцент, мягкие карточки',
                        bg='#0f1222', panel='#171b31', raised='#1c2140', hover='#262c52', border='#2c3360',
                        text='#e6e8f5', muted='#9aa0c3', accent='#7c5cff', accent_text='#ffffff',
                        active='#2b2766', active_border='#7c5cff', radius=12,
                        user_bubble='#3a2f8f', ai_bubble='#1f2547', bubble_meta='#b4b0e6'),
}
DEFAULT_THEME = 'midnight'
SETTINGS_KEY = 'ui/theme'


def palette(key: str | None) -> Palette:
    return THEMES.get(str(key or ''), THEMES[DEFAULT_THEME])


def stylesheet(key: str | None = None) -> str:
    p = palette(key)
    r = p.radius
    return f'''
    QMainWindow, QWidget {{ background: {p.bg}; color: {p.text};
        font-family: "Segoe UI"; font-size: 12px; }}
    QDialog {{ background: {p.bg}; }}
    QLabel#pageTitle {{ font-size: 25px; font-weight: 700; }}
    QLabel#muted, QLabel#sidebarHeader {{ color: {p.muted}; }}
    QLabel#sidebarHeader {{ font-size: 10px; font-weight: 600; letter-spacing: 1px; padding-top: 6px; }}
    QLabel#appTitle {{ font-size: 13px; font-weight: 700; }}
    QWidget#sidebar {{ background: {p.panel}; border-right: 1px solid {p.border}; }}
    QLabel#metricCard {{ background: {p.panel}; border: 1px solid {p.border};
        border-radius: {r + 3}px; padding: 14px; font-size: 15px; }}
    QFrame#whatNext {{ background: {p.panel}; border: 1px solid {p.border}; border-radius: {r + 3}px; }}
    QFrame#adviceCard {{ background: {p.raised}; border: 1px solid {p.border}; border-radius: {r}px; }}
    QFrame#homeCard {{ background: {p.panel}; border: 1px solid {p.border}; border-radius: {r + 3}px; }}
    QPushButton {{ background: {p.raised}; color: {p.text}; border: 1px solid {p.border};
        border-radius: {r}px; padding: 8px 12px; text-align: left; }}
    QPushButton:hover {{ background: {p.hover}; border-color: {p.active_border}; }}
    QPushButton:disabled {{ color: {p.muted}; }}
    QPushButton[active="true"] {{ background: {p.active}; border-color: {p.active_border}; font-weight: 600; }}
    QPushButton#navButton {{ background: transparent; border: 1px solid transparent; }}
    QPushButton#navButton:hover {{ background: {p.hover}; }}
    QPushButton#navButton[active="true"] {{ background: {p.active}; border-color: {p.active_border}; }}
    QPushButton#accentButton {{ background: {p.accent}; color: {p.accent_text}; border-color: {p.accent};
        font-weight: 600; text-align: center; }}
    QPushButton#dashboardCard {{ background: {p.panel}; border-radius: {r + 4}px;
        padding: 17px; font-size: 15px; font-weight: 600; }}
    QPushButton#dashboardCard:hover {{ background: {p.hover}; }}
    QToolButton {{ background: {p.raised}; color: {p.text}; border: 1px solid {p.border};
        border-radius: {r}px; padding: 6px 9px; }}
    QToolButton:hover {{ background: {p.hover}; }}
    QToolButton#viewButton {{ border-radius: 12px; padding: 4px 11px; color: {p.muted}; }}
    QToolButton#viewButton:hover {{ color: {p.text}; border-color: {p.active_border}; }}
    QToolButton#viewButton:checked {{ background: {p.accent}; color: {p.accent_text}; border-color: {p.accent}; }}
    QPushButton#iconButton {{ padding: 0; text-align: center; font-size: 15px; }}
    QLineEdit, QTextEdit, QPlainTextEdit, QListWidget, QComboBox, QSpinBox, QTableWidget {{
        background: {p.panel}; color: {p.text}; border: 1px solid {p.border};
        border-radius: {r - 1}px; padding: 7px; selection-background-color: {p.accent};
        selection-color: {p.accent_text}; }}
    QListWidget::item {{ padding: 7px; border-radius: {r - 3}px; }}
    QListWidget::item:selected {{ background: {p.active}; color: {p.text}; }}
    QTabWidget::pane {{ border: 1px solid {p.border}; border-radius: {r}px; }}
    QTabBar::tab {{ background: {p.raised}; color: {p.muted}; padding: 7px 12px;
        border: 1px solid {p.border}; border-bottom: none; }}
    QTabBar::tab:selected {{ color: {p.text}; background: {p.active}; }}
    QRadioButton, QCheckBox {{ spacing: 8px; }}
    QRadioButton::indicator, QCheckBox::indicator {{ width: 14px; height: 14px; border: 1px solid {p.muted};
        background: {p.panel}; }}
    QRadioButton::indicator {{ border-radius: 8px; }}
    QCheckBox::indicator {{ border-radius: 3px; }}
    QRadioButton::indicator:checked, QCheckBox::indicator:checked {{ background: {p.accent}; border-color: {p.accent}; }}
    QMenu {{ background: {p.panel}; color: {p.text}; border: 1px solid {p.border}; }}
    QMenu::item:selected {{ background: {p.active}; }}
    QSplitter::handle {{ background: {p.border}; }}
    QScrollBar {{ background: {p.bg}; }}
    QStatusBar {{ color: {p.muted}; }}
    '''


def saved_theme() -> str:
    try:
        from PySide6.QtCore import QSettings
        value = QSettings('AI SMM Manager', 'Studio').value(SETTINGS_KEY, DEFAULT_THEME)
    except Exception:
        return DEFAULT_THEME
    return value if value in THEMES else DEFAULT_THEME


def save_theme(key: str) -> None:
    if key not in THEMES:
        raise ValueError(key)
    from PySide6.QtCore import QSettings
    QSettings('AI SMM Manager', 'Studio').setValue(SETTINGS_KEY, key)
