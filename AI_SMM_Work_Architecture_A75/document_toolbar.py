"""1.3 UI step 1: a short document toolbar.

The main row keeps only what is used all the time. Every other document action moves into the
«⋯ Ещё» menu. The original buttons stay alive in a hidden holder, so code and tests that call them
keep working, and the menu always shows their current text and enabled state.
"""
from __future__ import annotations

import re

from PySide6.QtWidgets import QMenu, QPushButton, QToolButton, QVBoxLayout, QWidget


class MoreMenu:
    def __init__(self, main_layout, buttons, parent=None):
        self.holder = QWidget(parent)
        holder_layout = QVBoxLayout(self.holder)
        holder_layout.setContentsMargins(0, 0, 0, 0)
        self.buttons = []
        for button in buttons:
            self.add(button)
        self.holder.hide()
        self.button = QToolButton()
        self.button.setText('⋯ Ещё')
        self.button.setToolTip('Экспорт, перенос в другой раздел, переименование, удаление, связи и версии.\n'
                               'Переименовать, перенести и удалить можно и правой кнопкой мыши на документе в списке.')
        self.button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.menu = QMenu(self.button)
        self.menu.aboutToShow.connect(self.rebuild)
        self.button.setMenu(self.menu)
        self.button.setMinimumHeight(30)
        main_layout.addWidget(self.button)

    def add(self, button):
        """Move a button from the toolbar into the menu (it stays usable from code)."""
        self.holder.layout().addWidget(button)
        self.buttons.append(button)

    def take_layout(self, layout):
        """Move every button of a toolbar row into the menu, including ones added to it later."""
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if isinstance(widget, QPushButton):
                self.add(widget)

    def rebuild(self):
        self.menu.clear()
        for button in self.buttons:
            if button.isHidden():
                continue
            action = self.menu.addAction(button.text())
            action.setToolTip(button.toolTip())
            action.setEnabled(button.isEnabled())
            action.triggered.connect(button.click)
        self.menu.setToolTipsVisible(True)
        return self.menu


def short_title(title: str, project_name: str) -> str:
    """«Стратегия — Аптека «Здоровье рядом» (автотест)» → «Стратегия» when that project is open."""
    title = str(title or '').strip()
    name = str(project_name or '').strip()
    if not name or not title:
        return title
    pattern = r'\s*(?:[—–-]|:)\s*' + re.escape(name) + r'\s*$'
    short = re.sub(pattern, '', title, flags=re.IGNORECASE).strip()
    if short == title:
        short = re.sub(r'\s*\(\s*' + re.escape(name) + r'\s*\)\s*$', '', title, flags=re.IGNORECASE).strip()
    return short or title
