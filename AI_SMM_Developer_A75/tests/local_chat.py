"""Локальная модель чата (решение Q34, 26.12.2026).

Qt-free. Разговор в чате и выделение поручений всегда идут на локальной модели
Ollama, даже когда проекту разрешено облако. Облако пишет и проверяет документы.
Если локальная модель не уверена, она переспрашивает (clarify), а не зовёт облако.

Модель выбирает владелец в настройках или по замеру (chat_benchmark.py).
Выбор хранится в файле chat_model.json в папке данных программы.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

DEFAULT_MODEL = 'qwen3:8b'
SETTINGS_FILE = 'chat_model.json'

# Кандидаты для замера на ПК с 8 ГБ видеопамяти (проверено на Hugging Face 26.12.2026).
# Модели не из библиотеки Ollama Ollama скачивает прямо с Hugging Face (hf.co/...).
CANDIDATES = (
    {'model': 'qwen3:8b', 'title': 'Qwen3 8B (сейчас)', 'size_gb': 5.2},
    {'model': 'hf.co/google/gemma-4-E4B-it-qat-q4_0-gguf', 'title': 'Gemma 4 E4B (Google)', 'size_gb': 5.2},
    {'model': 'hf.co/openbmb/MiniCPM5-15B-A2.5B-GGUF:Q4_K_M', 'title': 'MiniCPM5 15B-A2.5B (OpenBMB)', 'size_gb': 9.1},
    {'model': 'gpt-oss:20b', 'title': 'gpt-oss 20B (OpenAI, открытая)', 'size_gb': 13.0},
    {'model': 'hf.co/ai-sage/GigaChat3.1-10B-A1.8B-GGUF:Q4_K_M', 'title': 'GigaChat 3.1 10B-A1.8B (Сбер)', 'size_gb': 6.5},
)


def data_root() -> Path:
    if os.environ.get('AI_SMM_TEST_ROOT'):
        return Path(os.environ['AI_SMM_TEST_ROOT']).expanduser().resolve()
    return Path.home() / 'Documents' / 'AI SMM Studio'


def _is_local(name: str) -> bool:
    return bool(name) and not name.startswith(('openai/', 'anthropic/', 'kie/', 'deepinfra/'))


def chat_model(environ=None, root=None) -> str:
    """Модель чата: переменная окружения, затем выбор владельца, затем qwen3:8b."""
    env = os.environ if environ is None else environ
    explicit = str(env.get('AI_SMM_LOCAL_DIALOGUE_MODEL') or '').strip()
    if explicit:
        # A cloud name here is a misconfiguration: fail closed, never send the chat out.
        if not _is_local(explicit):
            raise ValueError('Локальная модель диалога должна быть моделью Ollama')
        return explicit
    try:
        saved = json.loads((Path(root or data_root()) / SETTINGS_FILE).read_text(encoding='utf-8'))
        name = str(saved.get('model') or '').strip()
        if _is_local(name):
            return name
    except (OSError, ValueError, AttributeError):
        pass
    return DEFAULT_MODEL


def set_chat_model(name: str, root=None) -> Path:
    name = str(name or '').strip()
    if not _is_local(name):
        raise ValueError('Для чата можно выбрать только локальную модель Ollama')
    path = Path(root or data_root()) / SETTINGS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps({'model': name}, ensure_ascii=False), encoding='utf-8')
    os.replace(tmp, path)
    return path
