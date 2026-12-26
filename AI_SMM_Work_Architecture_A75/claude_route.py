"""Маршрут к Claude и дешёвым моделям через Kie (решение Q29, rc5).

Qt-free. Claude доступен двумя путями:
- через Kie (ключ Kie): тот же формат Anthropic Messages на https://api.kie.ai/claude,
  примерно в 2,5 раза дешевле прямого API; по умолчанию, когда ключ Kie сохранён;
- напрямую (ключ Anthropic): только резерв, который владелец разрешил в этой сессии
  (direct_fallback, решение 26.12.2026); сохранённый ключ сам по себе согласием не считается.
AI_SMM_CLAUDE_ROUTE=direct|kie выбирает путь явно, когда сохранены оба ключа.

Kie обрывает запрос без потоковой передачи примерно через 60 секунд (HTTP 500),
поэтому все вызовы Claude идут потоком: final_message() собирает ответ целиком.

Дешёвая модель другого разработчика (GPT через Kie, Responses API) пишет хэштеги
и служит вторым независимым проверяющим вместо Opus.
"""
from __future__ import annotations

import json
import os
import urllib.request

KIE_CLAUDE_BASE_URL = 'https://api.kie.ai/claude'
KIE_RESPONSES_URL = 'https://api.kie.ai/codex/v1/responses'
KIE_LIGHT_MODEL = 'kie/gpt-6-2-sol'
# Chat backup when Claude through Kie does not answer (owner request 23.12.2026).
KIE_CHAT_BACKUP_MODEL = 'kie/gpt-6-3-astra'
KIE_TEXT_MODELS = frozenset({'gpt-6-2-sol', 'gpt-6-3-astra'})
# Same-family backups for Claude through Kie: a document written by the backup is
# still reviewed by models of other families (Q11), so the review rules hold.
CLAUDE_KIE_BACKUPS = {
    'claude-sonnet-5-5': 'claude-sonnet-5',
    'claude-opus-5-5': 'claude-sonnet-5-5',
    'claude-haiku-5-5': 'claude-haiku-4-5',
}
ROUTE_ENV = 'AI_SMM_CLAUDE_ROUTE'


def _key(provider, environ):
    from cloud_credentials import get_api_key
    return get_api_key(provider, environ=environ)


def claude_credentials(environ=None):
    """('kie' | 'direct', key) for Claude, or (None, '') when no key may be used.

    Kie first. The owner's Anthropic key only as a reserve the owner allowed
    in this session (direct_fallback); a saved key alone is not consent."""
    from direct_fallback import allowed
    env = os.environ if environ is None else environ
    kie, direct = _key('kie', environ), _key('anthropic', environ)
    direct = direct if direct and allowed(environ) else ''
    wanted = str(env.get(ROUTE_ENV, '') or '').strip().casefold()
    if wanted == 'direct' and direct:
        return 'direct', direct
    if kie:
        return 'kie', kie
    if direct:
        return 'direct', direct
    return None, ''


def claude_route(environ=None):
    return claude_credentials(environ)[0]


def claude_available(environ=None) -> bool:
    return claude_route(environ) is not None


def route_label(route) -> str:
    return {'kie': 'через Kie', 'direct': 'напрямую'}.get(route, '')


def make_client(api_key, timeout, route='direct'):
    import anthropic
    if route == 'kie':
        # Kie takes the key as a Bearer token on an Anthropic-compatible path.
        return anthropic.Anthropic(base_url=KIE_CLAUDE_BASE_URL, auth_token=api_key, api_key=None,
                                   timeout=timeout, max_retries=2)
    return anthropic.Anthropic(api_key=api_key, timeout=timeout, max_retries=2)


def final_message(api, **params):
    """Create a message through the stream helper and return the whole reply.

    `api` is client.messages or client.beta.messages. A client without
    stream() (older SDK, test doubles) falls back to a plain create().
    """
    stream = getattr(api, 'stream', None)
    if stream is None:
        return api.create(**params)
    with stream(**params) as running:
        return running.get_final_message()


def responses_body(model_id, messages, response_format=None):
    parts = []
    for item in messages or []:
        if not isinstance(item, dict):
            continue
        content = str(item.get('content') or '').strip()
        if not content:
            continue
        role = item.get('role') if item.get('role') in ('system', 'user', 'assistant') else 'user'
        kind = 'output_text' if role == 'assistant' else 'input_text'
        parts.append({'role': role, 'content': [{'type': kind, 'text': content}]})
    if response_format == 'json_object':
        parts.append({'role': 'system', 'content': [{'type': 'input_text', 'text':
                      'Ответь только одним JSON-объектом, без пояснений и без markdown.'}]})
    if not parts:
        raise ValueError('Пустой запрос к модели')
    return {'model': model_id, 'stream': False, 'input': parts}


def responses_text(result):
    """Text and usage (with Kie credits) from a Responses API reply."""
    if not isinstance(result, dict):
        raise ValueError('kie вернул ответ без текста')
    code = result.get('code')
    if isinstance(code, int) and code != 200 and not result.get('output'):
        # Kie answers some failures with HTTP 200 and a code in the body.
        from provider_errors import ProviderHTTPError
        failure = ProviderHTTPError('kie API', code)
        failure.provider_error_code = ''
        failure.args = (f'kie: API HTTP {code}; запрос не завершён',)
        raise failure
    text = ''
    for item in result.get('output') or []:
        for block in (item.get('content') or []) if isinstance(item, dict) else []:
            if isinstance(block, dict) and block.get('type') in ('output_text', 'text'):
                text += str(block.get('text') or '')
    text = (text or str(result.get('output_text') or '')).strip()
    if not text:
        raise ValueError('kie вернул ответ без текста')
    raw = result.get('usage') if isinstance(result.get('usage'), dict) else {}
    usage = {k: raw[k] for k in ('input_tokens', 'output_tokens') if isinstance(raw.get(k), int)}
    credits = result.get('credits_consumed', raw.get('credits_consumed'))
    if isinstance(credits, (int, float)) and not isinstance(credits, bool):
        usage['credits'] = credits
    return text, usage


def kie_responses_request(model_id, messages, timeout, api_key, response_format=None):
    body = responses_body(model_id, messages, response_format)
    req = urllib.request.Request(KIE_RESPONSES_URL, data=json.dumps(body, ensure_ascii=False).encode('utf-8'),
                                 headers={'Authorization': 'Bearer ' + api_key,
                                          'Content-Type': 'application/json'}, method='POST')
    with urllib.request.urlopen(req, timeout=timeout) as response:
        raw = response.read()
    from diagnostic_report import record_model_event
    record_model_event('cloud_transport_metadata', provider='kie', bytes_received=len(raw))
    text, usage = responses_text(json.loads(raw))
    if response_format == 'json_object' and not text.startswith('{'):
        start, end = text.find('{'), text.rfind('}')
        if 0 <= start < end:
            text = text[start:end + 1]
    return text, usage


def billing_provider(environ=None) -> str:
    """Price list for Claude estimates: Kie rates when Kie is the route."""
    return 'kie' if claude_route(environ) == 'kie' else 'anthropic'
