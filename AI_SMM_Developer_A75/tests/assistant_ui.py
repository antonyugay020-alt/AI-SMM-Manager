"""Окна ассистента: согласие на облако, карточка заданий, поиск в сети.

Qt-адаптер. Логика — в assistant_cloud, task_extraction, project_rules,
assistant_tasks и assistant_research.
"""
from __future__ import annotations

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QVBoxLayout)

from assistant_tasks import SECTION_TITLES

RUN, SAVE, EDIT = 'run', 'save', 'edit'


def ask_cloud_consent(parent, project_name) -> bool:
    box = QMessageBox(parent)
    box.setWindowTitle('Облачный ассистент Claude')
    from claude_route import claude_route
    via_kie = claude_route() == 'kie'
    where = 'в Claude через сервис Kie.ai' if via_kie else 'в Claude (Anthropic)'
    box.setText(f'Разрешить отправлять данные проекта «{project_name}» {where}?')
    extra = (' Короткие задачи (хэштеги) и вторую проверку текстов выполняет GPT через тот же Kie.'
             if via_kie else '')
    box.setInformativeText(
        'Claude понимает ваши сообщения, пишет тексты и ищет примеры в сети. В облако уходят '
        'описание проекта, сообщения чата и тексты документов. Фото и видео не отправляются.'
        + extra + '\n\n'
        'Если откажетесь, ассистент будет работать локально (qwen3:8b), без интернета и без расходов. '
        'Решение можно изменить в настройках проекта.')
    allow = box.addButton('Разрешить', QMessageBox.AcceptRole)
    box.addButton('Работать локально', QMessageBox.RejectRole)
    box.exec()
    return box.clickedButton() is allow


class TaskCardDialog(QDialog):
    """Карточка «Нашёл N заданий и M требований» (решение Q20)."""

    def __init__(self, card, *, executes, primary_title='', cost_text='', parent=None):
        super().__init__(parent)
        self.setWindowTitle('Задания из сообщения')
        self.choice = EDIT
        tasks, requirements = card.get('tasks') or [], card.get('requirements') or []
        layout = QVBoxLayout(self)
        parts = []
        if tasks:
            parts.append(f'заданий: {len(tasks)}')
        if requirements:
            parts.append(f'требований: {len(requirements)}')
        layout.addWidget(QLabel('📋 Нашёл ' + (', '.join(parts) if parts else 'поручение') + '.'))
        self.task_boxes, self.requirement_boxes = [], []
        for index, task in enumerate(tasks, 1):
            text = f"{index}. {task['title']} → {SECTION_TITLES.get(task['section'], 'Другое')}"
            if task.get('details'):
                text += f"\n    {task['details']}"
            box = QCheckBox(text)
            box.setChecked(True)
            layout.addWidget(box)
            self.task_boxes.append((box, task))
        for requirement in requirements:
            box = QCheckBox('⚠️ Требование: ' + requirement + ' (сохранить в правилах проекта)')
            box.setChecked(True)
            layout.addWidget(box)
            self.requirement_boxes.append((box, requirement))
        if executes:
            note = 'Выполнить: ' + (primary_title or 'поручение из сообщения') + '.'
            if len(tasks) > 1:
                note += f'\nОстальные задания ({len(tasks) - 1}) будут сохранены в разделе «Задачи».'
            layout.addWidget(QLabel(note))
        if cost_text:
            layout.addWidget(QLabel(cost_text))
        buttons = QHBoxLayout()
        if executes:
            run = QPushButton('Выполнить')
            run.clicked.connect(lambda: self._finish(RUN))
            buttons.addWidget(run)
            edit = QPushButton('Изменить')
            edit.clicked.connect(lambda: self._finish(EDIT))
            buttons.addWidget(edit)
            save = QPushButton('Только сохранить в Задачи')
            save.clicked.connect(lambda: self._finish(SAVE))
            buttons.addWidget(save)
        else:
            ok = QPushButton('Сохранить отмеченное')
            ok.clicked.connect(lambda: self._finish(RUN))
            buttons.addWidget(ok)
            skip = QPushButton('Не сохранять')
            skip.clicked.connect(lambda: self._finish(EDIT))
            buttons.addWidget(skip)
        layout.addLayout(buttons)

    def _finish(self, choice):
        self.choice = choice
        self.accept()

    def selected_tasks(self):
        return [task for box, task in self.task_boxes if box.isChecked()]

    def selected_requirements(self):
        return [text for box, text in self.requirement_boxes if box.isChecked()]


class ResearchWorker(QThread):
    done = Signal(dict)
    failed = Signal(str)

    def __init__(self, question, project, *, model, rules=()):
        super().__init__()
        self.question, self.project, self.model, self.rules = question, project, model, list(rules)

    def run(self):
        try:
            from assistant_research import research
            self.done.emit(research(self.question, self.project, model=self.model, rules=self.rules))
        except Exception as exc:
            self.failed.emit(str(exc))
