"""One «Настройки» window (1.2 UI step 2).

Before 1.2 the settings were spread over the left panel («Папки проектов», «AI-движки», «Проверить
GPU», «Проверить AI-компоненты»), the AI-mode menu in the chat header and the right-click menu of the
microphone. They are gathered here; every button calls the same studio method as before.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QDialog, QHBoxLayout, QLabel, QListWidget, QPushButton,
                               QRadioButton, QStackedWidget, QVBoxLayout, QWidget)

PAGES = ('AI и ключи', 'Голос', 'Папки', 'Оформление', 'Диагностика', 'О программе')


def _call(studio, name, *args):
    method = getattr(studio, name, None)
    if callable(method):
        return method(*args)
    return None


def open_settings(studio, page: str | None = None):
    dialog = SettingsDialog(studio)
    if page:
        dialog.show_page(page)
    studio._settings_dialog = dialog   # the self-test and tests reach it here
    dialog.exec()
    studio._settings_dialog = None
    return dialog


class SettingsDialog(QDialog):
    def __init__(self, studio):
        super().__init__(studio)
        self.studio = studio
        self.setWindowTitle('Настройки')
        self.resize(720, 480)
        outer = QHBoxLayout(self)
        self.pages = QListWidget()
        self.pages.addItems(PAGES)
        self.pages.setFixedWidth(170)
        self.stack = QStackedWidget()
        outer.addWidget(self.pages)
        outer.addWidget(self.stack, 1)
        self.buttons = {}
        for title in PAGES:
            self.stack.addWidget(self._page(title))
        self.pages.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.pages.setCurrentRow(0)

    # --- pages ---
    def _box(self, title, lines=()):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setAlignment(Qt.AlignTop)
        heading = QLabel(title)
        heading.setObjectName('pageTitle')
        layout.addWidget(heading)
        for line in lines:
            label = QLabel(line)
            label.setWordWrap(True)
            label.setObjectName('muted')
            layout.addWidget(label)
        return page, layout

    def _button(self, layout, key, text, slot, tip=''):
        button = QPushButton(text)
        button.setToolTip(tip)
        button.clicked.connect(slot)
        layout.addWidget(button)
        self.buttons[key] = button
        return button

    def _page(self, title):
        studio = self.studio
        if title == 'AI и ключи':
            mode = getattr(studio, 'ai_mode', None)
            page, layout = self._box(title, [
                'Тексты пишут и проверяют облачные модели через Kie.ai; чат и разбор поручений работают '
                'на локальной модели и в облако не уходят.',
                'Сейчас: ' + (mode.text() if mode is not None else '—')])
            self._button(layout, 'keys', 'Ключи API и расходы…', lambda: _call(studio, 'show_api_keys'))
            if mode is not None and hasattr(mode, 'choose_chat_model'):
                self._button(layout, 'chat_model', 'Модель чата (локальная)…', mode.choose_chat_model)
            if mode is not None and hasattr(mode, 'allow_action'):
                self._button(layout, 'allow', 'Разрешить облако для этого проекта', mode.allow_action.trigger)
                self._button(layout, 'deny', 'Работать локально в этом проекте', mode.deny_action.trigger)
                self.buttons['allow'].setEnabled(mode.allow_action.isEnabled())
                self.buttons['deny'].setEnabled(mode.deny_action.isEnabled())
            self._button(layout, 'engines', 'Обработка фото: локально или облако…',
                         lambda: _call(studio, 'show_engines'))
            return page
        if title == 'Голос':
            page, layout = self._box(title, ['Кнопка 🎤 или F9: удерживайте, говорите, отпустите. '
                                             '«Разговор»: ассистент слушает и отвечает голосом.'])
            voice = getattr(studio, 'voice', None)
            if voice is not None:
                from voice_ui import show_voice_settings
                self._button(layout, 'voice', 'Настройки голоса…', lambda: show_voice_settings(studio, voice))
            self._button(layout, 'dictation', 'Диктовка Windows (Win+H)', lambda: _call(studio, 'start_dictation'))
            return page
        if title == 'Папки':
            root = getattr(studio, 'data_root', None)
            page, layout = self._box(title, ['Проекты, медиа и отчёты хранятся на этом компьютере.'] +
                                     ([f'Данные программы: {root}'] if root else []))
            self._button(layout, 'storage', 'Папки проектов…', lambda: _call(studio, 'configure_storage'))
            self._button(layout, 'project_folder', 'Открыть папку текущего проекта',
                         lambda: _call(studio, 'open_project_folder'))
            return page
        if title == 'Оформление':
            import themes
            page, layout = self._box(title, ['Выбор сохраняется и применяется сразу.'])
            current = getattr(studio, 'theme_key', themes.DEFAULT_THEME)
            self.theme_group = QButtonGroup(self)
            self.theme_buttons = {}
            for key, item in themes.THEMES.items():
                radio = QRadioButton(f'{item.title} — {item.note}')
                radio.setChecked(key == current)
                radio.toggled.connect(lambda on, k=key: on and self.choose_theme(k))
                self.theme_group.addButton(radio)
                self.theme_buttons[key] = radio
                layout.addWidget(radio)
            return page
        if title == 'Диагностика':
            page, layout = self._box(title, ['Проверки ничего не меняют и не скачивают без вашего согласия.'])
            self._button(layout, 'components', 'Проверить AI-компоненты', lambda: _call(studio, 'check_components'))
            self._button(layout, 'gpu', 'Проверить видеокарту', lambda: _call(studio, 'check_gpu'))
            self._button(layout, 'cuda', 'Проверить CUDA / PyTorch', lambda: _call(studio, 'check_cuda'))
            return page
        from version_info import APP_VERSION
        page, layout = self._box(title, [f'AI SMM Manager, версия {APP_VERSION}.',
                                         'AI-ассистент SMM полного цикла: стратегия, планы, контент, '
                                         'обработка фото и видео, публикации.'])
        return page

    # --- actions ---
    def show_page(self, title):
        if title in PAGES:
            self.pages.setCurrentRow(PAGES.index(title))

    def choose_theme(self, key):
        import themes
        themes.save_theme(key)
        _call(self.studio, 'apply_workspace_theme', key)
