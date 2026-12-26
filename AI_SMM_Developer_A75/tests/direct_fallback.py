"""Direct Anthropic and OpenAI only as an agreed reserve (owner decision 26.12.2026).

Every model call goes through Kie.ai (and DeepInfra for the second reviewer).
The owner's own Anthropic or OpenAI key is used only when Kie does not answer
and the owner has allowed this reserve for the current session in
«Ключи API». Without that consent no request reaches api.anthropic.com or
api.openai.com, even when a key is saved. Qt-free.
"""
from __future__ import annotations

import os
from threading import RLock

_LOCK = RLock()
_ALLOWED = False
ENV = 'AI_SMM_ALLOW_DIRECT_FALLBACK'
NOT_ALLOWED_HINT = ('Прямой резерв Claude/OpenAI не включён: откройте «AI-движки» → «Ключи API» и '
                    'отметьте «Разрешить резерв в этой сессии», если согласны на оплату по своему ключу.')


def allow(enabled: bool = True) -> None:
    """The owner's consent for this session; never saved to disk."""
    global _ALLOWED
    with _LOCK:
        _ALLOWED = bool(enabled)


def allowed(environ=None) -> bool:
    env = os.environ if environ is None else environ
    if str(env.get(ENV, '') or '').strip() == '1':
        return True
    with _LOCK:
        return _ALLOWED
