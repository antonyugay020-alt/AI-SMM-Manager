"""Режим ассистента в шапке чата: Claude или локальная модель (rc3).

Владелец всегда видит, на чём работает ассистент в выбранном проекте, и из
той же кнопки открывает ключи API и меняет разрешение на облако для проекта
(решения Q10 и Q14). Логика режима Qt-free; кнопка — внизу модуля.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AiMode:
    code: str      # cloud | pending | denied | no_key
    label: str
    hint: str

    @property
    def local(self):
        return self.code in ('denied', 'no_key')


def current_mode(db, project_id, environ=None) -> AiMode:
    from assistant_cloud import cloud_consent
    from claude_route import claude_route, route_label
    route = claude_route(environ)
    if route is None:
        return AiMode('no_key', '💻 Локально (нет ключа)',
                      'Ключ Kie не сохранён (прямой Claude — только как разрешённый резерв): тексты пишет локальная модель. '
                      'Нажмите, чтобы добавить ключ.')
    via = ' (Kie)' if route == 'kie' else ''
    if not project_id:
        return AiMode('pending', '☁ Claude' + via, 'Claude доступен ' + route_label(route) + '.')
    decision = cloud_consent(db, project_id)
    if decision == 'granted':
        second = 'GPT' if route == 'kie' else 'Opus'
        return AiMode('cloud', '☁ Claude' + via,
                      f'Тексты пишет Claude Sonnet {route_label(route)}, проверяют Haiku и {second}. '
                      'Голос, фото и видео обрабатываются на этом ПК.')
    if decision == 'denied':
        return AiMode('denied', '💻 Локально',
                      'Для этого проекта отправка данных в Claude запрещена. Нажмите, чтобы разрешить.')
    return AiMode('pending', '☁ Claude' + via + '?',
                  'Ключ Claude сохранён; при первом задании программа спросит разрешение для проекта.')


def local_warning(mode: AiMode) -> str:
    """A line for cards that start long text work."""
    if not mode.local:
        return ''
    why = 'нет ключа Claude или Kie' if mode.code == 'no_key' else 'облако для проекта запрещено'
    return ('⚠ Работа пойдёт на локальной модели (' + why + '). Для проверки текстов нужна вторая '
            'локальная модель другого семейства (например, ollama pull gemma3:4b). Надёжнее и быстрее — '
            'включить Claude кнопкой режима в шапке чата.')


def make_button(studio):
    from PySide6.QtWidgets import QMenu, QToolButton

    class AiModeButton(QToolButton):
        def __init__(self):
            super().__init__()
            self.setObjectName('ai_mode_button')
            self.setPopupMode(QToolButton.InstantPopup)
            menu = QMenu(self)
            self.keys_action = menu.addAction('Ключи API и расходы…', self.open_keys)
            menu.addSeparator()
            self.allow_action = menu.addAction('Разрешить Claude для этого проекта',
                                               lambda: self.set_consent(True))
            self.deny_action = menu.addAction('Работать локально в этом проекте',
                                              lambda: self.set_consent(False))
            self.setMenu(menu)
            self.mode = None
            self.refresh()

        def refresh(self):
            try:
                self.mode = current_mode(studio.db, getattr(studio, 'current_project', None))
            except Exception as exc:  # хранилище ключей недоступно — показать, а не упасть
                self.mode = AiMode('no_key', '💻 Локально', 'Режим не определён: ' + str(exc)[:160])
            self.setText(self.mode.label)
            self.setToolTip(self.mode.hint)
            has_project = bool(getattr(studio, 'current_project', None))
            self.allow_action.setEnabled(has_project and self.mode.code in ('denied', 'pending'))
            self.deny_action.setEnabled(has_project and self.mode.code in ('cloud', 'pending'))
            return self.mode

        def open_keys(self):
            studio.show_api_keys()
            self.refresh()

        def set_consent(self, granted):
            from assistant_cloud import set_cloud_consent
            project_id = getattr(studio, 'current_project', None)
            if not project_id or studio.db.in_transaction:
                return
            set_cloud_consent(studio.db, project_id, granted)
            mode = self.refresh()
            studio.append_chat('Система', 'Режим проекта: ' + ('Claude.' if granted else 'локальная модель.'))

    return AiModeButton()
