"""Process-local, explicit provider credentials; never mutate os.environ.

Passing an explicit environment mapping is a testable isolated dependency and
must not accidentally consult the process-global session key.

Lookup order for a provider key (решение Q14):
1. ключ, введённый в этой сессии программы (только в памяти);
2. переменная среды (OPENAI_API_KEY, ANTHROPIC_API_KEY, KIE_AI_API_KEY);
3. диспетчер учётных данных Windows через keyring, только если приложение
   явно включило хранилище вызовом enable_keyring_store().

Keys are never written to project files, logs or reports.
"""
from __future__ import annotations
import os
from threading import RLock

_LOCK = RLock()
_OPENAI_KEY: str | None = None
_SESSION_KEYS: dict[str, str] = {}
_KEYRING_ENABLED = False

KEYRING_SERVICE = 'AI SMM Manager'
PROVIDER_ENV = {'openai': 'OPENAI_API_KEY', 'anthropic': 'ANTHROPIC_API_KEY',
                'kie': 'KIE_AI_API_KEY', 'deepinfra': 'DEEPINFRA_API_KEY', 'jamendo': 'JAMENDO_CLIENT_ID'}
PROVIDER_TITLES = {'openai': 'OpenAI', 'anthropic': 'Anthropic (Claude)',
                   'kie': 'Kie.ai', 'deepinfra': 'DeepInfra', 'jamendo': 'Jamendo (музыка)'}


def _clean_key(key, provider_title):
    value = str(key or '').strip()
    if not value or '\n' in value or '\r' in value:
        raise ValueError(f'Нужен непустой ключ {provider_title} без переносов строк')
    return value


def _provider(provider):
    name = str(provider or '').strip().casefold()
    if name not in PROVIDER_ENV:
        raise ValueError('Неизвестный провайдер ключа: ' + str(provider))
    return name


def set_openai_key(key: str) -> None:
    value = _clean_key(key, 'OpenAI')
    global _OPENAI_KEY
    with _LOCK:
        _OPENAI_KEY = value


def clear_openai_key() -> None:
    global _OPENAI_KEY
    with _LOCK:
        _OPENAI_KEY = None


def get_openai_key(*, environ=None) -> str:
    if environ is not None:
        return str(environ.get('OPENAI_API_KEY', '') or '').strip()
    with _LOCK:
        if _OPENAI_KEY is not None:
            return _OPENAI_KEY
    value = str(os.environ.get('OPENAI_API_KEY', '') or '').strip()
    return value or _keyring_get('openai')


# --- keyring (Windows Credential Manager) -------------------------------

def enable_keyring_store(enabled: bool = True) -> bool:
    """Called once by the application. Tests and tools never touch the OS store."""
    global _KEYRING_ENABLED
    with _LOCK:
        _KEYRING_ENABLED = bool(enabled) and str(
            os.environ.get('AI_SMM_DISABLE_KEYRING', '')).strip() != '1'
        return _KEYRING_ENABLED


def keyring_available() -> bool:
    if not _KEYRING_ENABLED:
        return False
    try:
        import keyring
        from keyring.backends import fail
        return not isinstance(keyring.get_keyring(), fail.Keyring)
    except Exception:
        return False


def _keyring_get(provider) -> str:
    if not keyring_available():
        return ''
    try:
        import keyring
        return str(keyring.get_password(KEYRING_SERVICE, provider) or '').strip()
    except Exception:
        return ''


# --- generic API ---------------------------------------------------------

def set_api_key(provider: str, key: str, *, remember: bool = False) -> bool:
    """Set a session key; with remember=True also store it in the OS vault.

    Returns True when the key was stored persistently.
    """
    name = _provider(provider)
    value = _clean_key(key, PROVIDER_TITLES[name])
    with _LOCK:
        if name == 'openai':
            set_openai_key(value)
        else:
            _SESSION_KEYS[name] = value
    if not remember:
        return False
    if not keyring_available():
        raise RuntimeError('Хранилище учётных данных Windows недоступно; ключ действует до закрытия программы')
    import keyring
    keyring.set_password(KEYRING_SERVICE, name, value)
    return True


def clear_api_key(provider: str, *, forget: bool = False) -> None:
    """Remove the session key; with forget=True also delete the stored key."""
    name = _provider(provider)
    with _LOCK:
        if name == 'openai':
            clear_openai_key()
        else:
            _SESSION_KEYS.pop(name, None)
    if forget and keyring_available():
        try:
            import keyring
            keyring.delete_password(KEYRING_SERVICE, name)
        except Exception:
            pass


def get_api_key(provider: str, *, environ=None) -> str:
    name = _provider(provider)
    if name == 'openai':
        return get_openai_key(environ=environ)
    env_name = PROVIDER_ENV[name]
    if environ is not None:
        return str(environ.get(env_name, '') or '').strip()
    with _LOCK:
        if _SESSION_KEYS.get(name):
            return _SESSION_KEYS[name]
    value = str(os.environ.get(env_name, '') or '').strip()
    return value or _keyring_get(name)


def key_source(provider: str) -> str:
    """'session', 'environment', 'keyring' or '' — for the settings screen."""
    name = _provider(provider)
    with _LOCK:
        session = _OPENAI_KEY if name == 'openai' else _SESSION_KEYS.get(name)
    if session:
        # A key saved with «Запомнить» is both in the session and in the
        # vault: show where it will be found after a restart.
        return 'keyring' if _keyring_get(name) == session else 'session'
    if str(os.environ.get(PROVIDER_ENV[name], '') or '').strip():
        return 'environment'
    if _keyring_get(name):
        return 'keyring'
    return ''


def mask_key(key: str) -> str:
    value = str(key or '')
    if len(value) <= 8:
        return '•' * len(value)
    return value[:4] + '…' + value[-4:]
