"""Окно «Ключи API и расходы» (решения Q14 и Q18).

Ключи хранятся в диспетчере учётных данных Windows (если владелец отметил
«Запомнить») или только в памяти до закрытия программы. Значение ключа в окне
никогда не показывается целиком.
"""
from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QDialog, QGroupBox, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QVBoxLayout)

from cloud_credentials import (PROVIDER_TITLES, clear_api_key, get_api_key, key_source,
                               keyring_available, mask_key, set_api_key)

_SOURCE_TEXT = {'session': 'введён в этой сессии', 'environment': 'из переменной среды',
                'keyring': 'сохранён в диспетчере учётных данных Windows', '': 'не задан'}
_HINTS = {'anthropic': 'Прямой Claude — только резерв, если Kie не отвечает, и только с вашего разрешения ниже. Ключ: console.anthropic.com',
          'kie': 'Kie.ai — основной путь: Claude (тексты, ассистент, поиск), правки фото и видео. Ключ: kie.ai → API Key',
          'deepinfra': 'DeepInfra: дешёвый второй проверяющий текстов и простые задачи (хэштеги, разбор файлов). Ключ: deepinfra.com → API Keys',
          'openai': 'Прямой OpenAI — только резерв для текстов и только с вашего разрешения ниже.',
          'jamendo': 'Jamendo — поиск полноценных треков в «Найти музыку» (по желанию; без ключа ищем в Openverse). '
                     'Ключ: devportal.jamendo.com → Client ID. Бесплатный ключ Jamendo — для некоммерческого '
                     'использования; для коммерческого нужно их согласие.'}


def key_status_text(provider: str) -> str:
    source = key_source(provider)
    if not source:
        return 'Статус: ' + _SOURCE_TEXT['']
    return f"Статус: {mask_key(get_api_key(provider))} — {_SOURCE_TEXT[source]}"


def usage_summary_text() -> str:
    from usage_ledger import month_total
    total = month_total()
    parts = [f"{name}: ${cost:.2f}" for name, cost in sorted(total['by_provider'].items())]
    return f"Расходы за текущий месяц (оценка): ${total['total_usd']:.2f}" + (
        ' (' + ', '.join(parts) + ')' if parts else '')


class ApiKeysDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Ключи API и расходы')
        layout = QVBoxLayout(self)
        store = keyring_available()
        layout.addWidget(QLabel('Ключи не попадают в файлы проектов, логи и отчёты.'
                                + ('' if store else '\nХранилище Windows недоступно: ключ действует до закрытия программы.')))
        self.rows = {}
        for provider in ('anthropic', 'kie', 'deepinfra', 'openai', 'jamendo'):
            box = QGroupBox(PROVIDER_TITLES[provider])
            inner = QVBoxLayout(box)
            inner.addWidget(QLabel(_HINTS[provider]))
            status = QLabel(key_status_text(provider))
            inner.addWidget(status)
            field = QLineEdit()
            field.setEchoMode(QLineEdit.Password)
            field.setPlaceholderText('Вставьте новый ключ')
            inner.addWidget(field)
            remember = QCheckBox('Запомнить в диспетчере учётных данных Windows')
            remember.setChecked(store)
            remember.setEnabled(store)
            inner.addWidget(remember)
            buttons = QHBoxLayout()
            save = QPushButton('Сохранить ключ')
            delete = QPushButton('Удалить ключ')
            save.clicked.connect(lambda _=False, p=provider: self.save_key(p))
            delete.clicked.connect(lambda _=False, p=provider: self.delete_key(p))
            buttons.addWidget(save)
            buttons.addWidget(delete)
            inner.addLayout(buttons)
            layout.addWidget(box)
            self.rows[provider] = (status, field, remember)
        import direct_fallback
        self.reserve = QCheckBox('Разрешить резерв в этой сессии: если Kie не отвечает, использовать мои ключи '
                                 'Anthropic / OpenAI напрямую (оплата по их тарифам)')
        self.reserve.setChecked(direct_fallback.allowed())
        self.reserve.toggled.connect(direct_fallback.allow)
        layout.addWidget(self.reserve)
        layout.addWidget(QLabel('Без этой отметки программа обращается только к Kie.ai и DeepInfra. '
                                'Разрешение действует до закрытия программы.'))
        self.usage = QLabel(usage_summary_text())
        layout.addWidget(self.usage)
        close = QPushButton('Закрыть')
        close.clicked.connect(self.accept)
        layout.addWidget(close)

    def save_key(self, provider):
        status, field, remember = self.rows[provider]
        try:
            set_api_key(provider, field.text(), remember=remember.isChecked())
        except (ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, 'Ключ не сохранён', str(exc))
            return
        except Exception:
            QMessageBox.warning(self, 'Ключ не сохранён',
                                'Хранилище Windows отказало в записи; ключ действует до закрытия программы.')
        field.clear()
        status.setText(key_status_text(provider))

    def delete_key(self, provider):
        status, field, _ = self.rows[provider]
        clear_api_key(provider, forget=True)
        field.clear()
        status.setText(key_status_text(provider))
