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
# 1.2-rc5 owner run: the dialogue call asked for num_ctx 32768 and the task extraction for the default,
# so Ollama reloaded the model before almost every call (≈6.5 s each). Both now use the same settings,
# and the model stays in memory between messages.
CHAT_NUM_CTX = 32768
CHAT_KEEP_ALIVE = '30m'
COLD_EXTRA_TIMEOUT = 420  # a first load from disk took 80–180+ s on the owner's PC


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


def chat_options(**extra):
    return {'num_ctx': CHAT_NUM_CTX, 'temperature': 0, **extra}


def local_payload(payload):
    """The same memory size and keep-alive for every chat-model call, so Ollama keeps one copy loaded."""
    options = dict(payload.get('options') or {})
    options['num_ctx'] = CHAT_NUM_CTX
    return {**payload, 'options': options, 'keep_alive': CHAT_KEEP_ALIVE}


def is_loaded(model, *, timeout=2):
    """True when Ollama already holds the model in memory (/api/ps); None when Ollama is unreachable."""
    import json
    import urllib.request
    try:
        with urllib.request.urlopen(OLLAMA + '/api/ps', timeout=timeout) as response:
            data = json.loads(response.read().decode('utf-8'))
    except Exception:
        return None
    names = {str(m.get('name') or m.get('model') or '') for m in data.get('models') or []}
    wanted = str(model or '')
    return any(n == wanted or n.split(':')[0] == wanted.split(':')[0] for n in names)


def cold_start_seconds(model) -> float:
    """Extra time a turn needs when its local chat model is not in memory yet (0 for a cloud model)."""
    name = str(model or '')
    if not _is_local(name):
        return 0.0
    return 0.0 if is_loaded(name) else float(COLD_EXTRA_TIMEOUT)


def call_timeout(model, base):
    """More time for a call that first has to load the model from disk."""
    return base if is_loaded(model) else base + COLD_EXTRA_TIMEOUT


def warm_up(model=None, *, timeout=600):
    """Load the chat model in the background (an empty generate request), with the chat settings."""
    import json
    import urllib.request
    name = model or chat_model()
    if not name or name.startswith(('openai/', 'anthropic/', 'kie/', 'deepinfra/')):
        return False
    body = json.dumps({'model': name, 'keep_alive': CHAT_KEEP_ALIVE,
                       'options': {'num_ctx': CHAT_NUM_CTX}}).encode('utf-8')
    request = urllib.request.Request(OLLAMA + '/api/generate', data=body,
                                     headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            response.read()
        return True
    except Exception:
        return False


def warm_up_in_background(model=None):
    import os
    import threading
    if os.environ.get('QT_QPA_PLATFORM') == 'offscreen' or os.environ.get('AI_SMM_NO_WARMUP'):
        return None
    thread = threading.Thread(target=warm_up, args=(model,), name='chat-model-warm-up', daemon=True)
    thread.start()
    return thread
