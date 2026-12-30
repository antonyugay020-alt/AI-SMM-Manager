"""Page shown instead of every work section while there is no project (version 1.4.1).

Owner screenshot after «удали проект»: no projects were left, yet the processing page and the
document pages still showed their buttons, and files dropped on them were silently refused. All
files, documents and results live inside a project, so without one there is nothing to work on:
this page says so and offers the only useful step.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

TITLE = 'Нет проекта'
TEXT = ('Документы, фото, видео и результаты хранятся внутри проекта.\n'
        'Создайте проект, и все разделы станут доступны.\n\n'
        'Проект уже идёт? Создайте его, затем на «Главной» нажмите «📥 Принять проект…»: '
        'программа соберёт и разложит ваши документы, медиа и архив Instagram.')


def build(studio) -> QWidget:
    page = QWidget()
    page.setObjectName('noProjectPage')
    layout = QVBoxLayout(page)
    layout.addStretch(1)
    title = QLabel(TITLE)
    title.setAlignment(Qt.AlignmentFlag.AlignCenter)
    title.setStyleSheet('font-size:22px; font-weight:700;')
    layout.addWidget(title)
    text = QLabel(TEXT)
    text.setWordWrap(True)
    text.setAlignment(Qt.AlignmentFlag.AlignCenter)
    text.setMaximumWidth(620)
    layout.addWidget(text, 0, Qt.AlignmentFlag.AlignHCenter)
    create = QPushButton('+ Создать проект')
    create.setObjectName('accentButton')
    create.setMinimumHeight(40)
    create.setMinimumWidth(240)
    create.clicked.connect(lambda: studio.add_project())
    layout.addWidget(create, 0, Qt.AlignmentFlag.AlignHCenter)
    layout.addStretch(2)
    page.create_button = create
    return page


def show(studio, key) -> bool:
    """Show the page when there is no project; return True if it was shown."""
    if studio.current_project:
        return False
    studio.section_stack.setCurrentWidget(studio.no_project_page)
    studio.heading.setText(TITLE)
    studio.highlight_navigation(key)
    return True
