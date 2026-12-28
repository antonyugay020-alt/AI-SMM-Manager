"""Pieces of the left sidebar (1.2 UI step 2), kept out of app.py."""
from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QPushButton, QToolButton, QVBoxLayout


def section_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName('sidebarHeader')
    return label


def header(version: str) -> QVBoxLayout:
    box = QVBoxLayout()
    box.setSpacing(0)
    title = QLabel('AI SMM Manager')
    title.setObjectName('appTitle')
    sub = QLabel(f'версия {version}')
    sub.setObjectName('muted')
    box.addWidget(title)
    box.addWidget(sub)
    return box


def project_row(layout, combo, studio):
    """[проект ▾] [+] [⋯]: the folder actions are in the ⋯ menu and in «Настройки → Папки»."""
    row = QHBoxLayout()
    row.setSpacing(4)
    row.addWidget(combo, 1)
    new = QPushButton('+')
    new.setObjectName('iconButton')
    new.setFixedSize(29, 29)
    new.setToolTip('Новый проект')
    new.clicked.connect(studio.add_project)
    row.addWidget(new)
    more = QToolButton()
    more.setText('⋯')
    more.setFixedSize(29, 29)
    more.setToolTip('Действия с проектом')
    more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    menu = QMenu(more)
    menu.addAction('📂 Открыть папку проекта', studio.open_project_folder)
    menu.addAction('Папки проектов…', studio.configure_storage)
    menu.addSeparator()
    menu.addAction('⚙ Настройки…', lambda: studio.open_settings())
    more.setMenu(menu)
    row.addWidget(more)
    layout.addLayout(row)
    return new, more
