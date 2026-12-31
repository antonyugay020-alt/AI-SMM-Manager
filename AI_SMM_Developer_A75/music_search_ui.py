"""Окно «Найти музыку» в монтаже (версия 1.5).

Поиск треков с лицензией CC0 / общественное достояние / CC BY (Openverse и,
если есть ключ, Jamendo), прослушивание, скачивание в проект и постановка на
дорожку «Музыка». Генерация трека в Kie — только после подтверждения цены.
Сеть и скачивание идут в фоне через очередь задач монтажа (editor.run_job).
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtWidgets import (QApplication, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout)

import music_search as ms


def _length_text(seconds):
    seconds = int(round(seconds or 0))
    return f'{seconds // 60}:{seconds % 60:02d}'


class MusicSearchDialog(QDialog):
    def __init__(self, editor, query='', seconds=None):
        super().__init__(editor)
        self.editor = editor
        self.tracks = []
        self.seconds = float(seconds) if seconds else None
        self.setWindowTitle('Найти музыку')
        self.resize(720, 520)
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.query = QLineEdit(str(query or ''))
        self.query.setPlaceholderText('Настроение, жанр, инструмент: «спокойная пианино», «бодрая электронная»')
        self.query.returnPressed.connect(self.search)
        self.find_button = QPushButton('Найти')
        self.find_button.clicked.connect(self.search)
        row.addWidget(self.query, 1)
        row.addWidget(self.find_button)
        layout.addLayout(row)
        info = ('Только лицензии для коммерческого использования: CC0, общественное достояние и CC BY '
                '(для CC BY программа подготовит подпись автора для текста поста).')
        if self.length:
            info += f' Длина ролика {_length_text(self.length)}: сначала треки не короче её.'
        hint = QLabel(info)
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.results = QListWidget()
        self.results.itemDoubleClicked.connect(lambda *_: self.add_selected())
        layout.addWidget(self.results, 1)
        buttons = QHBoxLayout()
        self.play_button = QPushButton('▶ Прослушать')
        self.stop_button = QPushButton('■ Стоп')
        self.add_button = QPushButton('Добавить в ролик')
        self.play_button.clicked.connect(self.preview)
        self.stop_button.clicked.connect(self.stop)
        self.add_button.clicked.connect(self.add_selected)
        for button in (self.play_button, self.stop_button, self.add_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        price = ms.generation_price()
        self.generate_button = QPushButton('Сгенерировать в Kie' + (f' (≈${price:.2f})' if price else ''))
        self.generate_button.setToolTip('Нейросеть напишет инструментальный трек по описанию из строки поиска: '
                                        'два варианта, платно, только после подтверждения цены')
        self.generate_button.clicked.connect(lambda *_: self.generate())
        buttons.addWidget(self.generate_button)
        layout.addLayout(buttons)
        self.message = QLabel('')
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.player = self.audio = None
        try:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
            self.player = QMediaPlayer(self)
            self.audio = QAudioOutput(self)
            self.player.setAudioOutput(self.audio)
        except Exception:
            self.play_button.setEnabled(False)
            self.stop_button.setEnabled(False)

    # ------------------------------------------------------------ helpers
    @property
    def length(self):
        """Длина из запроса владельца, иначе текущая длина ролика на шкале."""
        return self.seconds or (self.editor.project.duration() or None)

    def status(self, text):
        self.message.setText(text)

    def folder(self):
        studio = self.editor.studio
        pid = self.editor.project_id or getattr(studio, 'current_project', None)
        if studio is None or not pid:
            return None
        return Path(studio.core.workspace(pid)) / 'music'

    def current(self):
        item = self.results.currentItem()
        if item is None:
            return None
        index = item.data(Qt.UserRole)
        return self.tracks[index] if isinstance(index, int) and 0 <= index < len(self.tracks) else None

    def show_tracks(self, tracks, *, first=False):
        self.tracks = list(tracks) + self.tracks if first else list(tracks)
        self.results.clear()
        for index, track in enumerate(self.tracks):
            item = QListWidgetItem(track.label())
            item.setData(Qt.UserRole, index)
            tip = [track.page_url or track.audio_url]
            if track.tags:
                tip.append(', '.join(track.tags))
            if track.credit:
                tip.append('Подпись: ' + track.credit)
            item.setToolTip('\n'.join(t for t in tip if t))
            self.results.addItem(item)
        if self.tracks:
            self.results.setCurrentRow(0)

    def _busy(self, job):
        if job is None:
            self.status('Дождитесь окончания текущей операции монтажа.')
            return True
        return False

    # ------------------------------------------------------------ search
    def search(self):
        query = self.query.text().strip()
        if not query:
            self.status('Опишите музыку: настроение, жанр или инструмент.')
            return None
        try:
            from cloud_credentials import get_api_key
            jamendo = get_api_key('jamendo')
        except Exception:
            jamendo = ''
        length = self.length
        self.status('Ищу треки…')
        job = self.editor.run_job(lambda job: ms.search(query, length=length, jamendo_key=jamendo),
                                  self._found, 'Поиск музыки')
        self._busy(job)
        return job

    def _found(self, result):
        tracks, notes = result
        self.show_tracks(tracks)
        text = f'Найдено треков: {len(tracks)}. Выберите трек, прослушайте и нажмите «Добавить в ролик».' if tracks else ''
        self.status(' '.join([text] + list(notes)).strip())

    # ------------------------------------------------------------ preview
    def preview(self):
        track = self.current()
        if track is None or self.player is None:
            return
        source = QUrl.fromLocalFile(track.local_path) if track.local_path else QUrl(track.audio_url)
        self.player.setSource(source)
        self.player.play()
        self.status('Звучит: ' + track.title)

    def stop(self):
        if self.player is not None:
            self.player.stop()

    def closeEvent(self, event):
        self.stop()
        super().closeEvent(event)

    # ------------------------------------------------------------ add
    def add_selected(self):
        track = self.current()
        if track is None:
            self.status('Выберите трек в списке.')
            return None
        if track.local_path:
            self._place(track, track.local_path)
            return True
        folder = self.folder()
        if folder is None:
            QMessageBox.information(self, 'Найти музыку', 'Сначала выберите проект.')
            return None
        self.status('Скачиваю трек в проект…')
        job = self.editor.run_job(lambda job: ms.download(track, folder), lambda path: self._place(track, path),
                                  'Скачивание трека')
        self._busy(job)
        return job

    def _place(self, track, path):
        track.local_path = str(path)
        added = self.editor.add_files([str(path)], row='music', at=self.editor.timeline.playhead)
        if not added:
            self.status('Трек не встал на дорожку: ' + self.editor.message.text())
            return
        added[-1].credit = track.credit
        self.editor.after_change()
        if track.credit:
            QApplication.clipboard().setText(track.credit)
            self.status('Трек на дорожке «Музыка». Подпись автора скопирована — вставьте её в текст поста: '
                        + track.credit)
            studio = self.editor.studio
            if studio is not None and hasattr(studio, 'append_chat'):
                studio.append_chat('Система', 'В ролик добавлена музыка по лицензии CC BY. Укажите в тексте поста: '
                                   + track.credit)
        else:
            self.status('Трек на дорожке «Музыка»: ' + track.title)

    # ------------------------------------------------------------ generate
    def generate(self, *, confirm=None):
        description = self.query.text().strip()
        if not description:
            self.status('Опишите музыку в строке поиска: настроение, жанр, инструмент.')
            return None
        folder = self.folder()
        if folder is None:
            QMessageBox.information(self, 'Найти музыку', 'Сначала выберите проект.')
            return None
        try:
            from cloud_credentials import get_api_key
            has_key = bool(get_api_key('kie'))
        except Exception:
            has_key = False
        if not has_key:
            QMessageBox.information(self, 'Генерация музыки', 'Нужен ключ Kie.ai: «Настройки → Ключи API».')
            return None
        price = ms.generation_price()
        length = f', длина около {_length_text(self.length)}' if self.length else ''
        question = (f'Сгенерировать в Kie инструментальный трек «{description}»{length}?\n'
                    f'Будет два варианта. Стоимость ≈ ${price:.2f} со счёта Kie.')
        ok = confirm(question) if confirm is not None else (
            QMessageBox.question(self, 'Генерация музыки', question) == QMessageBox.Yes)
        if not ok:
            self.status('Генерация отменена.')
            return None
        seconds = self.length
        self.status('Kie пишет музыку… обычно 20–60 секунд.')
        job = self.editor.run_job(lambda job: ms.generate(description, folder, seconds=seconds, approved_usd=price),
                                  self._generated, 'Генерация музыки')
        self._busy(job)
        return job

    def _generated(self, tracks):
        self.show_tracks(tracks, first=True)
        self.status('Готово: варианты сверху списка. Прослушайте и нажмите «Добавить в ролик».')
