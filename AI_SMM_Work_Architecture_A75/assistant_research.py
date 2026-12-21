"""Поиск в сети и советы ассистента (п. 5 дополнений, решение Q18).

Qt-free. Claude ищет примеры и практики через серверный инструмент web_search
и отвечает советами со ссылками на источники. Вызывается только после согласия
проекта на облако; стоимость записывается в журнал расходов.
"""
from __future__ import annotations

from text_providers import ProviderRefusal, _anthropic_failure, _make_anthropic_client

WEB_SEARCH_TOOL = {'type': 'web_search_20260318', 'name': 'web_search', 'max_uses': 5}
WEB_SEARCH_USD = 0.01          # $10 per 1000 searches
MAX_RESUMES = 4
SYSTEM = (
    'Ты опытный SMM-менеджер и наставник. Владелец проекта просит совета. Найди в интернете '
    'актуальные примеры, практики и требования (для аптек, клиник и других регулируемых сфер — '
    'ограничения рекламы), затем дай практичные советы: что делать, в каком порядке, какие рубрики '
    'и форматы пробовать, чего избегать. Пиши по-русски, коротко и по делу, списками. Опирайся на '
    'найденные источники и не выдумывай факты; если данных мало — так и скажи. Учитывай правила '
    'проекта, если они даны.')


def _sources(content):
    seen, result = set(), []
    for block in content or []:
        kind = getattr(block, 'type', '')
        items = []
        if kind == 'web_search_tool_result':
            items = getattr(block, 'content', None) or []
            items = items if isinstance(items, list) else []
        elif kind == 'text':
            items = getattr(block, 'citations', None) or []
        for item in items:
            url = getattr(item, 'url', None)
            if url and url not in seen:
                seen.add(url)
                result.append({'url': str(url), 'title': str(getattr(item, 'title', '') or url)})
    return result


def research(question, project, *, model='claude-sonnet-5-5', rules=(), api_key=None, timeout=300):
    """Return {'text', 'sources', 'searches', 'cost_usd'}; raises provider errors."""
    from claude_route import claude_credentials, final_message
    route, key = ('direct', api_key) if api_key else claude_credentials()
    if not key:
        raise RuntimeError('Не задан ключ Claude (Kie или Anthropic); поиск в сети недоступен')
    brief = [f"Проект: {project.get('name', '')}", f"Сфера: {project.get('category', '')}"]
    if project.get('description'):
        brief.append('Описание: ' + str(project['description'])[:3000])
    if rules:
        brief.append('Правила проекта:\n' + '\n'.join('— ' + str(r) for r in rules))
    messages = [{'role': 'user', 'content': '\n'.join(brief) + '\n\nВопрос владельца: ' + str(question)}]
    client = _make_anthropic_client(key, timeout, route)
    params = {'model': model, 'max_tokens': 16000, 'system': SYSTEM, 'tools': [WEB_SEARCH_TOOL]}
    try:
        # Streamed: Kie cuts a non-streamed reply off after about a minute.
        response = final_message(client.beta.messages, betas=['server-side-fallback-2026-07-01'],
                                 fallbacks='default', messages=messages, **params)
        container = getattr(getattr(response, 'container', None), 'id', None)
        all_content = list(getattr(response, 'content', None) or [])
        searches = _search_count(response)
        tokens = _tokens(response)
        for _ in range(MAX_RESUMES):
            if getattr(response, 'stop_reason', None) != 'pause_turn':
                break
            messages.append({'role': 'assistant', 'content': response.content})
            extra = {'container': container} if container else {}
            response = final_message(client.beta.messages, betas=['server-side-fallback-2026-07-01'],
                                     fallbacks='default', messages=messages, **params, **extra)
            container = getattr(getattr(response, 'container', None), 'id', None) or container
            all_content.extend(getattr(response, 'content', None) or [])
            searches += _search_count(response)
            tokens = tuple(a + b for a, b in zip(tokens, _tokens(response)))
    except Exception as exc:
        failure = _anthropic_failure(exc)
        if failure is None:
            raise
        raise failure from None
    if getattr(response, 'stop_reason', None) == 'pause_turn':
        raise RuntimeError('Поиск в сети не завершился; попробуйте сузить вопрос')
    if getattr(response, 'stop_reason', None) == 'refusal':
        details = getattr(response, 'stop_details', None)
        raise ProviderRefusal('anthropic', getattr(details, 'category', '') if details else '')
    text = '\n'.join(str(getattr(b, 'text', '') or '') for b in (response.content or [])
                     if getattr(b, 'type', '') == 'text').strip()
    if not text:
        raise ValueError('Поиск не дал ответа')
    from usage_ledger import estimate_text_cost, record_usage
    # Kie bills web searches inside its token rate; the direct API charges per search.
    provider = 'kie' if route == 'kie' else 'anthropic'
    cost = (estimate_text_cost(provider, model, *tokens) or 0.0) + (
        0.0 if route == 'kie' else searches * WEB_SEARCH_USD)
    record_usage(provider, model, cost_usd=cost, purpose='поиск в сети',
                 input_tokens=tokens[0], output_tokens=tokens[1], web_searches=searches)
    return {'text': text, 'sources': _sources(all_content), 'searches': searches, 'cost_usd': round(cost, 4)}


def _tokens(response):
    usage = getattr(response, 'usage', None)
    return (int(getattr(usage, 'input_tokens', 0) or 0), int(getattr(usage, 'output_tokens', 0) or 0))


def _search_count(response):
    usage = getattr(response, 'usage', None)
    server = getattr(usage, 'server_tool_use', None)
    return int(getattr(server, 'web_search_requests', 0) or 0)


def format_reply(result) -> str:
    lines = [result['text']]
    if result.get('sources'):
        lines.append('\nИсточники:')
        lines.extend(f"{i}. {s['title']} — {s['url']}" for i, s in enumerate(result['sources'][:10], 1))
    lines.append(f"\n(Поиск в сети: запросов {result.get('searches', 0)}, оценка стоимости ${result.get('cost_usd', 0):.2f})")
    return '\n'.join(lines)
