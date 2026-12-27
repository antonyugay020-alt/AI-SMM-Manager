"""GPT-first central dialogue transport, independent from task generation.

Fallback is explicit and reported; content acceptance policies remain unchanged.
Only transport failures allow local fallback, never schema/contract violations.
"""
from __future__ import annotations
import os

# Cloud coordinators: OpenAI (legacy option) and Claude (решение Q10).
_CLOUD_PREFIXES = ('openai/', 'anthropic/')


def _unambiguously_casual(payload):
    """Only shortcut unmistakably casual turns; ambiguous/project requests use GPT."""
    import json
    messages = payload.get('messages') or []
    if not messages or not isinstance(messages[-1], dict):
        return False
    try:
        content = json.loads(messages[-1].get('content', ''))
    except (TypeError, ValueError):
        return False
    if not isinstance(content, dict) or not isinstance(content.get('utterance'), str):
        return False
    phrase = content['utterance'].strip().lower().strip(' .!?…')
    return phrase in {'привет', 'здравствуй', 'здравствуйте', 'добрый день',
                      'доброе утро', 'добрый вечер', 'как дела', 'спасибо',
                      'благодарю', 'hi', 'hello', 'thanks', 'thank you'}


def default_central_model(env=None):
    """Prefer the explicitly configured OpenAI model over a stale hardcoded ID.

    This selects a model, not an entitlement or successful API probe. Real
    request failures still follow the existing logged hybrid fallback policy.
    """
    env = os.environ if env is None else env
    explicit = str(env.get('AI_SMM_CENTRAL_MODEL') or '').strip()
    if explicit:
        return explicit
    if str(env.get('AI_SMM_ENABLE_OPENAI_API', '')).strip() == '1':
        raw = str(env.get('AI_SMM_CLOUD_MODELS') or '')
        for token in raw.replace(';', ',').split(','):
            model = token.strip()
            if model.casefold().startswith('openai/') and model[7:].strip():
                return model
    # rc16, owner decision 24.12.2026: without an explicit opt-in the chat never
    # goes to OpenAI. Local mode and the time before cloud consent use Ollama
    # (an OpenAI key saved for the photo editor had been billed for GPT-5 chat).
    from local_chat import chat_model, default_model
    try:
        return chat_model(env)
    except ValueError:  # misconfigured: stay local; the transport refuses it explicitly
        return default_model()


def request_central_dialogue(payload, *, stage, timeout=180, attempts=1, report=None):
    primary = str(payload.get('model') or default_central_model()).strip()
    mode = os.environ.get('AI_SMM_DIALOGUE_MODE', 'hybrid').strip().lower()
    if mode not in {'hybrid', 'gpt', 'local'}:
        raise ValueError('AI_SMM_DIALOGUE_MODE должен быть hybrid, gpt или local')
    from local_chat import chat_model
    local = chat_model()
    if mode == 'local' or (mode == 'hybrid' and primary.startswith(_CLOUD_PREFIXES) and _unambiguously_casual(payload)):
        if not local or local.startswith(_CLOUD_PREFIXES):
            raise ValueError('Локальная модель диалога должна быть моделью Ollama')
        if report:
            report('central_local_dialogue', model=local, reason='local_mode' if mode == 'local' else 'casual_turn')
        from ollama_resilience import request_chat
        from local_chat import call_timeout, local_payload
        return request_chat(local_payload({**payload, 'model': local}), stage=stage,
                            timeout=call_timeout(local, timeout), attempts=attempts, report=report)
    if not primary.startswith(_CLOUD_PREFIXES):
        from ollama_resilience import request_chat
        from local_chat import call_timeout, local_payload
        return request_chat(local_payload(payload), stage=stage, timeout=call_timeout(primary, timeout),
                            attempts=attempts, report=report)
    from text_providers import call_text
    messages = list(payload['messages'])
    if primary.startswith('anthropic/') and isinstance(payload.get('format'), dict):
        # Claude has no schema-free JSON mode: give it the exact plan schema.
        # The reply is still validated against DialogueContract.schema().
        import json
        messages.append({'role': 'system', 'content': 'JSON-схема ответа (верни объект строго по ней, все поля обязательны): '
                         + json.dumps(payload['format'], ensure_ascii=False)})
    cloud_payload = {'model': primary, 'messages': messages}
    try:
        # The model's JSON is *always* checked against DialogueContract.schema()
        # in understand_dialogue; a JSON-object transport is not acceptance.
        # A short outage wait: the chat falls back to the local model instead.
        return call_text(primary, cloud_payload['messages'], timeout=timeout,
                         temperature=0, response_format='json_object', outage_pauses=(10.0,))
    except (OSError, RuntimeError, ValueError) as exc:
        if os.environ.get('AI_SMM_CENTRAL_FALLBACK', '1').strip() == '0':
            raise
        cloud_backup = _kie_chat_backup(primary, messages, timeout, exc, report)
        if cloud_backup is not None:
            return cloud_backup
        backup = str(os.environ.get('AI_SMM_CENTRAL_FALLBACK_MODEL', 'qwen3:8b')).strip()
        if not backup or backup.startswith(_CLOUD_PREFIXES):
            raise RuntimeError('Некорректная локальная резервная модель') from exc
        if report:
            report('central_coordinator_fallback', primary=primary,
                   backup=backup, failure_type=type(exc).__name__,
                   http_status=getattr(exc, 'status_code', None),
                   provider_error_code=getattr(exc, 'provider_error_code', '') or '')
        from ollama_resilience import request_chat
        return request_chat({**payload, 'model': backup}, stage=stage,
                            timeout=timeout, attempts=attempts, report=report)


def _kie_chat_backup(primary, messages, timeout, exc, report):
    """Owner request 23.12.2026: when Claude through Kie does not answer, ask
    another Kie model (GPT 6.3 Astra) before falling back to the local model.
    The reply is still checked against DialogueContract by the caller."""
    if os.environ.get('AI_SMM_KIE_CHAT_BACKUP', '1').strip() == '0':
        return None
    # Only for Claude through Kie, which the owner allowed for this project.
    # Owner rc13 run: in local mode the primary was an unconfigured GPT model,
    # and the backup sent the chat to Kie. Local mode must stay local.
    if not primary.startswith('anthropic/'):
        return None
    from claude_route import claude_route
    if claude_route() != 'kie':
        return None
    from claude_route import KIE_CHAT_BACKUP_MODEL
    if primary == KIE_CHAT_BACKUP_MODEL:
        return None
    try:
        from cloud_credentials import get_api_key
        if not get_api_key('kie'):
            return None
    except Exception:
        return None
    if report:
        report('central_kie_backup', primary=primary, backup=KIE_CHAT_BACKUP_MODEL,
               failure_type=type(exc).__name__, http_status=getattr(exc, 'status_code', None))
    from text_providers import call_text
    try:
        return call_text(KIE_CHAT_BACKUP_MODEL, messages, timeout=timeout,
                         temperature=0, response_format='json_object', outage_pauses=(0.0,))
    except (OSError, RuntimeError, ValueError):
        return None
