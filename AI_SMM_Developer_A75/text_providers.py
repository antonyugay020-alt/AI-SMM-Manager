"""Opt-in cloud text models for randomized acceptance.

Cloud models are never discovered or called unless they are explicitly listed
in AI_SMM_CLOUD_MODELS and their provider key is present in the environment.
OpenRouter models must be pinned to a `:free` model id; this prevents its
dynamic free router from silently changing the model during a comparison.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from provider_errors import ProviderHTTPError

_KEYS = {'groq': 'GROQ_API_KEY', 'openrouter': 'OPENROUTER_API_KEY',
         'gemini': 'GEMINI_API_KEY', 'openai': 'OPENAI_API_KEY',
         'anthropic': 'ANTHROPIC_API_KEY', 'kie': 'KIE_AI_API_KEY',
         'deepinfra': 'DEEPINFRA_API_KEY'}
# Version 1.1 (Q30, owner decision 25.12.2026): DeepInfra serves cheap text
# chores and the second text reviewer. Only models checked on the reviewer
# controls are accepted; the list grows only after a measured comparison.
DEEPINFRA_TEXT_MODELS = frozenset({'deepseek-ai/DeepSeek-V4.1-Flash', 'deepseek-ai/DeepSeek-V3.2',
                                   'Qwen/Qwen3.8-Flash', 'Qwen/Qwen4-35B-A3B'})
# Решения Q10/Q11: автор текстов — Claude Sonnet 5.5, проверяющий — Claude Haiku 5.5.
ANTHROPIC_AUTHOR_MODEL = 'anthropic/claude-sonnet-5-5'
ANTHROPIC_REVIEWER_MODEL = 'anthropic/claude-haiku-5-5'
# Models whose refusals can be re-run server-side on a fallback model.
_ANTHROPIC_SERVER_FALLBACK = frozenset({'claude-sonnet-5-5', 'claude-opus-5-5'})
_ANTHROPIC_MAX_TOKENS = 16000
# Owner rc15 run (23.12.2026): Claude Sonnet 5.5 spent almost all 16 000 tokens on
# its (hidden) adaptive thinking and stopped at max_tokens after 1 552 characters
# of the shooting-tasks document. Writers get room for thinking plus a long
# document; only the tokens actually used are billed.
_ANTHROPIC_WRITER_MAX_TOKENS = 64000
_ANTHROPIC_WRITERS = frozenset({'claude-sonnet-5-5', 'claude-opus-5-5', 'claude-sonnet-5'})


def anthropic_max_tokens(model_id: str) -> int:
    return _ANTHROPIC_WRITER_MAX_TOKENS if model_id in _ANTHROPIC_WRITERS else _ANTHROPIC_MAX_TOKENS
_GROQ_FREE_MODELS = frozenset({'openai/gpt-oss-20b','openai/gpt-oss-120b',
                               'qwen/qwen3.8-27b'})
_GEMINI_FREE_MODELS = frozenset({'gemini-3.1-flash-lite'})


def parse_cloud_model(model: str):
    value = str(model or '').strip()
    provider, sep, model_id = value.partition('/')
    provider = provider.casefold()
    if not sep or provider not in _KEYS or not model_id.strip():
        return None
    model_id = model_id.strip()
    if provider == 'openrouter' and not model_id.endswith(':free'):
        raise ValueError('Для бесплатного OpenRouter задавайте только точную модель с суффиксом :free')
    if provider == 'groq' and model_id not in _GROQ_FREE_MODELS:
        raise ValueError('Для бесплатного Groq задавайте модель из текущего Free Plan allowlist')
    if provider == 'anthropic' and not model_id.startswith('claude-'):
        raise ValueError('Для Anthropic задавайте модель Claude, например anthropic/claude-sonnet-5-5')
    if provider == 'kie':
        from claude_route import KIE_TEXT_MODELS
        if model_id not in KIE_TEXT_MODELS:
            raise ValueError('Для Kie задавайте проверенную текстовую модель, например kie/gpt-6-2-sol')
    if provider == 'deepinfra' and model_id not in DEEPINFRA_TEXT_MODELS:
        raise ValueError('Для DeepInfra задавайте проверенную модель, например deepinfra/deepseek-ai/DeepSeek-V4.1-Flash')
    if provider == 'gemini' and model_id not in _GEMINI_FREE_MODELS:
        raise ValueError('Для бесплатного Gemini разрешена только gemini-3.1-flash-lite')
    return provider, model_id


def is_ollama_cloud_tag(model: str) -> bool:
    """Classify Ollama-hosted cloud tags separately from API-key providers.

    Ollama exposes cloud models through the same local `/api/tags` inventory,
    with tags such as `gemma4:cloud` and `gpt-oss:20b-cloud`. They do not use
    this module's Groq/OpenRouter/Gemini API-key routes.
    """
    name=str(model or '').strip().casefold()
    return name.endswith(':cloud') or name.endswith('-cloud')


def configured_cloud_models(env=None):
    """Return only explicitly allowed free-cloud model ids with configured keys."""
    env = os.environ if env is None else env
    raw = str(env.get('AI_SMM_CLOUD_MODELS', '') or '')
    result, seen = [], set()
    for item in raw.replace(';', ',').split(','):
        name = item.strip()
        if not name:
            continue
        parsed = parse_cloud_model(name)
        if parsed is None:
            raise ValueError('Облачная модель должна иметь вид anthropic/model, openai/model, groq/model, openrouter/vendor/model:free или gemini/model')
        provider, _ = parsed
        ack_name={'groq':'AI_SMM_GROQ_FREE_TIER_ACK','gemini':'AI_SMM_GEMINI_FREE_TIER_ACK'}.get(provider)
        if ack_name and str(env.get(ack_name, '')).strip() != '1':
            continue
        if provider == 'openai' and (
                str(env.get('AI_SMM_ENABLE_OPENAI_API', '')).strip() != '1' or
                str(env.get('AI_SMM_ENABLE_OPENAI_ACCEPTANCE', '')).strip() != '1'):
            continue
        if provider == 'anthropic' and str(env.get('AI_SMM_ENABLE_ANTHROPIC_API', '')).strip() != '1':
            continue
        if provider == 'anthropic' and env is os.environ:
            from claude_route import claude_credentials
            available_key = claude_credentials()[1]
        elif provider == 'kie' and env is os.environ:
            from cloud_credentials import get_api_key
            available_key = get_api_key('kie')
        elif provider == 'openai' and env is os.environ:
            # Runtime access and model selection must use the same explicit,
            # process-local credential source; do not export the key to child processes.
            from cloud_credentials import get_openai_key
            from direct_fallback import allowed
            available_key = get_openai_key() if allowed() else ''
        else:
            available_key = str(env.get(_KEYS[provider], '') or '').strip()
        if not available_key:
            continue
        if name.casefold() not in seen:
            seen.add(name.casefold())
            result.append(name)
    return result


class ProviderRefusal(RuntimeError):
    """The model declined the request (stop_reason == 'refusal')."""
    def __init__(self, provider, category=''):
        self.provider = provider
        self.category = str(category or '')
        detail = f' ({self.category})' if self.category else ''
        super().__init__(f'{provider}: модель отказалась выполнять запрос{detail}')


def _make_anthropic_client(api_key, timeout, route='direct'):
    from claude_route import make_client
    return make_client(api_key, timeout, route)


def _anthropic_messages(messages, response_format=None):
    """Convert OpenAI-style chat messages to Anthropic system + alternating turns."""
    system_parts, turns = [], []
    for item in messages or []:
        if not isinstance(item, dict):
            continue
        role = item.get('role')
        content = str(item.get('content') or '').strip()
        if not content:
            continue
        if role == 'system':
            system_parts.append(content)
            continue
        role = 'assistant' if role == 'assistant' else 'user'
        if turns and turns[-1]['role'] == role:
            turns[-1]['content'] += '\n\n' + content
        else:
            turns.append({'role': role, 'content': content})
    if turns and turns[0]['role'] != 'user':
        turns.insert(0, {'role': 'user', 'content': 'Продолжи.'})
    if not turns:
        raise ValueError('Пустой запрос к модели')
    if response_format == 'json_object':
        system_parts.append('Ответь только одним JSON-объектом, без пояснений и без markdown.')
    return '\n\n'.join(system_parts), turns


def _anthropic_request(model_id, messages, timeout, api_key, response_format=None, route='direct'):
    from claude_route import final_message
    system, turns = _anthropic_messages(messages, response_format)
    client = _make_anthropic_client(api_key, timeout, route)
    params = {'model': model_id, 'max_tokens': anthropic_max_tokens(model_id), 'messages': turns}
    if system:
        params['system'] = system
    # No temperature: current Claude models reject non-default sampling values.
    # Streamed: Kie cuts a non-streamed reply off after about a minute.
    if model_id in _ANTHROPIC_SERVER_FALLBACK:
        response = final_message(client.beta.messages,
            betas=['server-side-fallback-2026-07-01'], fallbacks='default', **params)
    else:
        response = final_message(client.messages, **params)
    from diagnostic_report import record_model_event
    record_model_event('cloud_transport_metadata', provider='anthropic', route=route,
                       stop_reason=str(getattr(response, 'stop_reason', '') or ''))
    if getattr(response, 'stop_reason', None) == 'refusal':
        details = getattr(response, 'stop_details', None)
        raise ProviderRefusal('anthropic', getattr(details, 'category', '') if details else '')
    text = '\n'.join(str(getattr(block, 'text', '') or '')
                     for block in (getattr(response, 'content', None) or [])
                     if getattr(block, 'type', '') == 'text').strip()
    if not text:
        raise ValueError('anthropic вернул ответ без текста')
    if response_format == 'json_object' and not text.startswith('{'):
        # Drop a markdown fence or a lead-in sentence around the JSON object.
        start, end = text.find('{'), text.rfind('}')
        if 0 <= start < end:
            text = text[start:end + 1]
    raw_usage = getattr(response, 'usage', None)
    usage = {}
    for field in ('input_tokens', 'output_tokens', 'cache_read_input_tokens',
                  'cache_creation_input_tokens'):
        value = getattr(raw_usage, field, None) if raw_usage is not None else None
        if isinstance(value, int):
            usage[field] = value
    served = str(getattr(response, 'model', '') or model_id)
    if served != model_id:
        usage['served_model'] = served
    return text, usage


def _anthropic_failure(exc):
    """Map SDK errors to the shared provider errors without leaking bodies or keys."""
    import anthropic
    if isinstance(exc, anthropic.APIStatusError):
        safe_code = ''
        body = getattr(exc, 'body', None)
        error = body.get('error', {}) if isinstance(body, dict) else {}
        code = error.get('type') if isinstance(error, dict) else None
        if isinstance(code, str) and len(code) <= 80 and code.replace('_', '').isalnum():
            safe_code = code
        from diagnostic_report import record_model_event
        record_model_event('cloud_provider_error', provider='anthropic', status=exc.status_code)
        failure = ProviderHTTPError('anthropic API', exc.status_code)
        failure.provider_error_code = safe_code
        suffix = f' ({safe_code})' if safe_code else ''
        failure.args = (f'anthropic: API HTTP {exc.status_code}{suffix}; запрос не завершён',)
        return failure
    if isinstance(exc, anthropic.APITimeoutError):
        return TimeoutError('anthropic: превышено время ожидания ответа')
    if isinstance(exc, anthropic.APIConnectionError):
        # Same class as the urllib transports, so existing retry/fallback loops handle it.
        return urllib.error.URLError('anthropic: нет соединения с API')
    return None


def _chat_request(provider, model_id, messages, timeout, api_key, temperature,
                  response_format=None, route='direct'):
    if provider == 'kie':
        from claude_route import kie_responses_request
        return kie_responses_request(model_id, messages, timeout, api_key, response_format)
    if provider == 'anthropic':
        try:
            return _anthropic_request(model_id, messages, timeout, api_key, response_format, route)
        except ImportError:
            raise RuntimeError('Не установлен пакет anthropic; выполните установку зависимостей') from None
        except Exception as exc:
            failure = _anthropic_failure(exc)
            if failure is None:
                raise
            raise failure from None
    if provider == 'gemini':
        system = '\n'.join(str(m.get('content') or '') for m in messages
                           if isinstance(m, dict) and m.get('role') == 'system')
        inputs = [str(m.get('content') or '') for m in messages
                  if isinstance(m, dict) and m.get('role') != 'system' and m.get('content')]
        body = {'model': model_id, 'input': '\n\n'.join(inputs), 'store': False,
                'generation_config': {'temperature': temperature}}
        if system:
            body['system_instruction'] = system
        req = urllib.request.Request(
            'https://generativelanguage.googleapis.com/v1beta/interactions',
            data=json.dumps(body, ensure_ascii=False).encode('utf-8'),
            headers={'x-goog-api-key': api_key, 'Content-Type': 'application/json'},
            method='POST')
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw_response=response.read()
            from diagnostic_report import record_model_event
            record_model_event('cloud_transport_metadata',provider=provider,bytes_received=len(raw_response))
            result=json.loads(raw_response)
        text = str(result.get('output_text') or '').strip() if isinstance(result, dict) else ''
        if not text and isinstance(result, dict):
            parts = []
            for item in result.get('output', []):
                if not isinstance(item, dict) or item.get('type') != 'model_output':
                    continue
                for part in item.get('content', []):
                    if isinstance(part, dict) and part.get('type') in ('text', 'output_text') and part.get('text'):
                        parts.append(str(part['text']))
            text = '\n'.join(parts).strip()
        if not text:
            raise ValueError('gemini вернул ответ без текста')
        usage = result.get('usage') if isinstance(result, dict) else None
        return text, usage if isinstance(usage, dict) else {}
    if provider == 'openai':
        url = 'https://api.openai.com/v1/chat/completions'
    elif provider == 'groq':
        url = 'https://api.groq.com/openai/v1/chat/completions'
    elif provider == 'deepinfra':
        url = 'https://api.deepinfra.com/v1/openai/chat/completions'
    else:
        url = 'https://openrouter.ai/api/v1/chat/completions'
    body = {'model': model_id, 'messages': messages}
    # OpenAI reasoning models reject sampling parameters such as temperature
    # when reasoning is enabled. Omitting it lets the model use its native
    # reasoning defaults and works across both reasoning and non-reasoning
    # chat models.
    if provider != 'openai':
        body['temperature'] = temperature
    if provider in ('openai', 'deepinfra') and response_format == 'json_object':
        body['response_format'] = {'type': 'json_object'}
    headers = {'Authorization': 'Bearer ' + api_key,
               'Content-Type': 'application/json'}
    if provider == 'openrouter':
        headers['HTTP-Referer'] = 'https://ai-smm-manager.local'
        headers['X-Title'] = 'AI SMM Manager acceptance test'
    req = urllib.request.Request(url, data=json.dumps(body, ensure_ascii=False).encode('utf-8'),
                                 headers=headers, method='POST')
    with urllib.request.urlopen(req, timeout=timeout) as response:
        raw_response=response.read()
        from diagnostic_report import record_model_event
        record_model_event('cloud_transport_metadata',provider=provider,bytes_received=len(raw_response))
        result=json.loads(raw_response)
    choices = result.get('choices') if isinstance(result, dict) else None
    if not isinstance(choices, list) or not choices:
        raise ValueError(f'{provider} вернул пустой ответ')
    message = choices[0].get('message') if isinstance(choices[0], dict) else None
    content = message.get('content') if isinstance(message, dict) else None
    if isinstance(content, list):
        content = '\n'.join(str(x.get('text') or '') for x in content if isinstance(x, dict))
    if not isinstance(content, str) or not content.strip():
        raise ValueError(f'{provider} вернул ответ без текста')
    usage = result.get('usage') if isinstance(result, dict) else None
    return content.strip(), usage if isinstance(usage, dict) else {}


KIE_OUTAGE_STATUSES = (429, 500, 502, 503, 504, 529)
KIE_OUTAGE_PAUSE = 20.0
# Owner runs (21.12.2026) saw Claude through Kie return HTTP 500 for 3-4
# minutes at a time. Content work waits it out; the chat passes a short
# schedule so it can fall back to the local model quickly instead.
KIE_OUTAGE_PAUSES = (KIE_OUTAGE_PAUSE, 60.0, 120.0)


# Owner rc12 run (23.12.2026): Kie streamed an «api_error» event inside an HTTP 200
# response; the SDK reports it with status 200. That is a provider-side failure too.
_STREAM_OUTAGE_CODES = ('api_error', 'overloaded_error')


def is_provider_outage(exc) -> bool:
    status = getattr(exc, 'status_code', None)
    if status in KIE_OUTAGE_STATUSES:
        return True
    return status == 200 and getattr(exc, 'provider_error_code', '') in _STREAM_OUTAGE_CODES


def _kie_outage_fallback(provider, route, exc, environ):
    """Claude through Kie failed on the provider side (owner run 21.12.2026:
    HTTP 500 for about three minutes). The direct Anthropic key, when saved,
    takes the request at once; otherwise Kie gets one more try after a pause.
    Returns (route, key, pause seconds) or None to keep the error."""
    if provider != 'anthropic' or route != 'kie':
        return None
    if not is_provider_outage(exc):
        return None
    from claude_route import _key
    from direct_fallback import allowed
    direct = _key('anthropic', environ) if allowed(environ) else ''
    if direct:
        from diagnostic_report import record_model_event
        record_model_event('cloud_route_fallback', provider='anthropic', status=exc.status_code)
        return 'direct', direct, 0.0
    kie = _key('kie', environ)
    return ('kie', kie, KIE_OUTAGE_PAUSE) if kie else None


def _kie_backup_model(model_id, messages, timeout, api_key, temperature, response_format):
    """Try the same-family Claude backup on Kie once. Returns (text, usage) or None."""
    from claude_route import CLAUDE_KIE_BACKUPS
    backup = CLAUDE_KIE_BACKUPS.get(model_id)
    if not backup:
        return None
    from diagnostic_report import record_model_event
    record_model_event('cloud_backup_model', provider='anthropic', route='kie', model=model_id, backup=backup)
    try:
        text, usage = _chat_request('anthropic', backup, messages, timeout, api_key, temperature,
                                    response_format=response_format, route='kie')
    except ProviderHTTPError as exc:
        if not is_provider_outage(exc):
            raise
        return None
    except (urllib.error.URLError, TimeoutError, OSError):
        return None
    usage = dict(usage or {})
    usage['served_model'] = backup
    return text, usage


def _retry_after_outage(provider, model_id, messages, timeout, api_key, temperature, response_format,
                        route, pause, outage_pauses, exc):
    pauses = (tuple(KIE_OUTAGE_PAUSES if outage_pauses is None else outage_pauses)
              if pause else (0.0,)) or (0.0,)
    for number, wait in enumerate(pauses, 1):
        if wait:
            from diagnostic_report import record_model_event
            record_model_event('cloud_outage_retry', provider=provider, route=route,
                               attempt=number, pause_s=wait, status=exc.status_code)
            time.sleep(wait)
        try:
            return _chat_request(provider, model_id, messages, timeout, api_key,
                                 temperature, response_format=response_format, route=route)
        except ProviderHTTPError as again:
            if number == len(pauses) or not is_provider_outage(again):
                raise
            exc = again


DEEPINFRA_FALLBACK_MODEL = 'kie/gpt-6-2-sol'


def call_text(model, messages, *, timeout=180, temperature=0.2, response_format=None,
              environ=None, outage_pauses=None):
    parsed = parse_cloud_model(model)
    if parsed is not None and parsed[0] == 'deepinfra':
        try:
            return _call_text(model, messages, timeout=timeout, temperature=temperature,
                              response_format=response_format, environ=environ,
                              outage_pauses=outage_pauses)
        except (ProviderHTTPError, OSError) as exc:
            # DeepInfra outage, rate limit or empty balance: the same request
            # goes to GPT on Kie, which is also another family than Claude.
            from cloud_credentials import get_api_key
            if not get_api_key('kie', environ=environ):
                raise
            from diagnostic_report import record_model_event
            record_model_event('cloud_backup_model', provider='deepinfra', model=model,
                               backup=DEEPINFRA_FALLBACK_MODEL, error_type=type(exc).__name__)
            return _call_text(DEEPINFRA_FALLBACK_MODEL, messages, timeout=timeout,
                              temperature=temperature, response_format=response_format,
                              environ=environ, outage_pauses=outage_pauses)
    return _call_text(model, messages, timeout=timeout, temperature=temperature,
                      response_format=response_format, environ=environ,
                      outage_pauses=outage_pauses)


def get_api_key_safe(provider, environ=None):
    try:
        from cloud_credentials import get_api_key
        return get_api_key(provider, environ=environ)
    except Exception:
        return ''


def _call_text(model, messages, *, timeout=180, temperature=0.2, response_format=None,
               environ=None, outage_pauses=None):
    parsed = parse_cloud_model(model)
    if parsed is None:
        raise ValueError('Неизвестный формат облачной модели')
    provider, model_id = parsed
    env = os.environ if environ is None else environ
    key_name = _KEYS[provider]
    route = 'direct'
    if provider == 'openai':
        # rc16: no text request reaches OpenAI unless it is switched on explicitly.
        from direct_fallback import NOT_ALLOWED_HINT, allowed
        if str(env.get('AI_SMM_ENABLE_OPENAI_API', '')).strip() != '1':
            raise RuntimeError('Обращения к OpenAI выключены (AI_SMM_ENABLE_OPENAI_API); облачный запрос не отправлен')
        if not allowed(environ):
            raise RuntimeError('OpenAI: облачный запрос не отправлен. ' + NOT_ALLOWED_HINT)
        from cloud_credentials import get_openai_key
        api_key = get_openai_key(environ=environ)
    elif provider == 'anthropic':
        from claude_route import claude_credentials
        route, api_key = claude_credentials(environ)
        if not api_key:
            from direct_fallback import NOT_ALLOWED_HINT
            raise RuntimeError('Нет ключа Kie для Claude; облачный запрос не отправлен'
                               + ('. ' + NOT_ALLOWED_HINT if get_api_key_safe('anthropic', environ) else ''))
    elif provider in ('kie', 'deepinfra'):
        from cloud_credentials import get_api_key
        api_key = get_api_key(provider, environ=environ)
    else:
        api_key = str(env.get(key_name, '') or '').strip()
    if not api_key:
        raise RuntimeError(f'Не задан {key_name}; облачный запрос не отправлен')
    try:
        # Only Claude has a route; other transports keep the original call shape.
        extra = {'route': route} if provider == 'anthropic' else {}
        try:
            text, usage = _chat_request(provider, model_id, messages, timeout, api_key,
                                        temperature, response_format=response_format, **extra)
        except ProviderHTTPError as exc:
            fallback = _kie_outage_fallback(provider, route, exc, environ)
            if fallback is None:
                raise
            backup = None
            if fallback[0] == 'kie':
                # A same-family Claude model on Kie answers at once more often
                # than the same model after a pause (owner request 23.12.2026).
                backup = _kie_backup_model(model_id, messages, timeout, fallback[1], temperature,
                                           response_format)
            if backup is not None:
                text, usage = backup
            else:
                route, api_key, pause = fallback
                text, usage = _retry_after_outage(provider, model_id, messages, timeout, api_key, temperature,
                                                  response_format, route, pause, outage_pauses, exc)
    except urllib.error.HTTPError as exc:
        # Keep only non-sensitive structured identifiers; never return provider
        # messages, response bodies, prompts, or authorization material.
        safe_code=''
        try:
            response_body=exc.read().decode('utf-8','replace')
            from diagnostic_report import record_model_event
            record_model_event('cloud_provider_error',provider=provider,status=exc.code)
            payload=json.loads(response_body)
            error=payload.get('error',{}) if isinstance(payload,dict) else {}
            if isinstance(error,dict):
                code=error.get('code')
                if isinstance(code,str) and len(code)<=80 and code.replace('_','').replace('-','').isalnum():
                    safe_code=code
        except Exception:
            pass
        finally:
            exc.close()
        suffix=f' ({safe_code})' if safe_code else ''
        failure=ProviderHTTPError(provider+' API',exc.code)
        failure.provider_error_code=safe_code
        failure.args=(f'{provider}: API HTTP {exc.code}{suffix}; запрос не завершён',)
        raise failure from None
    try:
        from usage_ledger import record_text_usage
        # Claude through Kie is billed by Kie, so the ledger shows it there.
        record_text_usage('kie' if route == 'kie' else provider, model_id, usage)
    except Exception:
        pass
    return {'message': {'content': text}, 'done_reason': 'stop',
            'provider': provider, 'model': model_id, 'usage': usage}
