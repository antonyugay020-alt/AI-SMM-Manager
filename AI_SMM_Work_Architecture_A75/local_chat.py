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

# Owner choice 27.12.2026 after the 1.2-rc2 comparison: Gemma 4 E4B answers in ~9 s
# (Qwen3 8B ~57 s) with the best score. Qwen3 8B stays the fallback while Gemma is not downloaded.
DEFAULT_MODEL = 'hf.co/google/gemma-4-E4B-it-qat-q4_0-gguf'
FALLBACK_MODEL = 'qwen3:8b'
_INSTALLED_CACHE = {'at': 0.0, 'names': None}
SETTINGS_FILE = 'chat_model.json'

# Кандидаты для замера на ПК с 8 ГБ видеопамяти (проверено на Hugging Face 26.12.2026).
# Модели не из библиотеки Ollama Ollama скачивает прямо с Hugging Face (hf.co/...).
CANDIDATES = (
    {'model': 'hf.co/google/gemma-4-E4B-it-qat-q4_0-gguf', 'title': 'Gemma 4 E4B (Google, по умолчанию)', 'size_gb': 5.2},
    {'model': 'qwen3:8b', 'title': 'Qwen3 8B', 'size_gb': 5.2},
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
    """Модель чата: переменная окружения, затем выбор владельца, затем Gemma 4 E4B
    (а пока она не скачана — qwen3:8b)."""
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
    return default_model()


OLLAMA = 'http://127.0.0.1:11434'


def installed_models():
    """Names of the models Ollama has, or None when Ollama does not answer."""
    import urllib.request
    try:
        with urllib.request.urlopen(OLLAMA + '/api/tags', timeout=5) as resp:
            return {m.get('name', '') for m in json.loads(resp.read().decode('utf-8')).get('models', [])}
    except Exception:
        return None


def is_installed(model, names):
    names = names or set()
    return model in names or (':' not in model.split('/')[-1] and model + ':latest' in names)


def _installed_names():
    """Ollama models, cached for a minute so every chat turn does not ask Ollama again."""
    import time
    now = time.monotonic()
    if _INSTALLED_CACHE['names'] is None or now - _INSTALLED_CACHE['at'] > 60:
        _INSTALLED_CACHE.update(at=now, names=installed_models())
    return _INSTALLED_CACHE['names']


def default_model() -> str:
    """Gemma 4 E4B when Ollama has it; otherwise the model every install already has.
    When Ollama does not answer, keep Gemma: the chat then reports Ollama itself, not a wrong model."""
    names = _installed_names()
    if names is not None and not is_installed(DEFAULT_MODEL, names) and is_installed(FALLBACK_MODEL, names):
        return FALLBACK_MODEL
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
