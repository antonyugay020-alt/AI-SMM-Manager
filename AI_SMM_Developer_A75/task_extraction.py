"""Выделение заданий и требований из реплики владельца (решения Q20, п. 4).

Qt-free. Смысл реплики понимает модель, а не поиск слов: программа только
проверяет структуру ответа. Результат показывается владельцу карточкой и
ничего не запускает сам.
"""
from __future__ import annotations

import json

import re
from assistant_tasks import SECTIONS

MAX_TASKS = 10
MAX_REQUIREMENTS = 10

SYSTEM = (
    'Ты помощник SMM-менеджера. Прочитай реплику владельца проекта и выдели из неё:\n'
    '1) tasks — отдельные работы, которые владелец поручает или хочет сделать (пост, серия постов, '
    'стратегия, план, обработка фото или видео, анализ и т. п.). Каждая работа — один элемент: '
    'title (коротко, по-русски), section (одно из: ' + ', '.join(SECTIONS) + '), details '
    '(важные условия этой работы: сроки, количество, площадка).\n'
    '2) requirements — постоянные требования и пожелания к работе по проекту в целом '
    '(тон, запреты, фирменные цвета, что нельзя обещать). Требование — короткая самостоятельная фраза.\n'
    'Не выдумывай того, чего в реплике нет. Вопросы, приветствия и обсуждение без поручения дают '
    'пустые списки. Если не хватает деталей, всё равно запиши задание, а в details отметь, что уточнить.\n'
    'Ответь одним JSON-объектом: {"tasks": [...], "requirements": [...]}.')


class ExtractionError(ValueError):
    pass


def validate_card(value) -> dict:
    if not isinstance(value, dict):
        raise ExtractionError('Модель вернула не объект')
    tasks, requirements = value.get('tasks', []), value.get('requirements', [])
    if not isinstance(tasks, list) or not isinstance(requirements, list):
        raise ExtractionError('Поля tasks и requirements должны быть списками')
    clean_tasks = []
    for item in tasks[:MAX_TASKS]:
        if not isinstance(item, dict):
            continue
        title = ' '.join(str(item.get('title') or '').split())[:200]
        if not title:
            continue
        section = item.get('section') if item.get('section') in SECTIONS else 'other'
        clean_tasks.append({'title': title, 'section': section,
                            'details': ' '.join(str(item.get('details') or '').split())[:1000]})
    clean_requirements = []
    for item in requirements[:MAX_REQUIREMENTS]:
        text = ' '.join(str(item or '').split())[:500] if not isinstance(item, (dict, list)) else ''
        if text and text.casefold() not in {r.casefold() for r in clean_requirements}:
            clean_requirements.append(text)
    return {'tasks': clean_tasks, 'requirements': clean_requirements}


def _parse(raw):
    text = str(raw or '').strip()
    if text.startswith('```'):
        text = text.strip('`')
        text = text[text.find('{'):] if '{' in text else text
    start, end = text.find('{'), text.rfind('}')
    if start < 0 or end < start:
        raise ExtractionError('В ответе модели нет JSON-объекта')
    try:
        return json.loads(text[start:end + 1])
    except ValueError as exc:
        raise ExtractionError('Некорректный JSON в ответе модели') from exc


def extract_task_card(message, project, *, model, rules=(), timeout=120, report=None) -> dict:
    """Return {'tasks': [...], 'requirements': [...], 'model': model}."""
    payload = {'utterance': str(message),
               'project': {k: project.get(k) for k in ('name', 'category', 'description')} if isinstance(project, dict) else {},
               'already_saved_requirements': list(rules)}
    messages = [{'role': 'system', 'content': SYSTEM},
                {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)}]
    from text_providers import call_text, parse_cloud_model
    if parse_cloud_model(model) is not None:
        response = call_text(model, messages, timeout=timeout, response_format='json_object')
    else:
        from ollama_resilience import request_chat
        from local_chat import call_timeout, local_payload
        # The same settings as the dialogue call: Ollama keeps one loaded copy (1.2-rc5 owner run).
        response = request_chat(local_payload({'model': model, 'stream': False, 'think': False, 'format': 'json',
                                               'messages': messages, 'options': {'temperature': 0}}),
                                stage='AI: выделение заданий и требований', timeout=call_timeout(model, timeout),
                                attempts=1, report=report)
    card = validate_card(_parse((response.get('message') or {}).get('content', '')))
    known = {str(r).casefold() for r in rules}
    card['requirements'] = [r for r in card['requirements'] if r.casefold() not in known]
    card['model'] = model
    return card


_ADD_TO_TASKS = re.compile(r'(добав|запиш|внеси|занеси|постав)\w*\b.{0,40}?\bзадач|\bв\s+задачи\b', re.I | re.S)


def asks_to_add_tasks(utterance) -> bool:
    """The owner explicitly asks to put something into «Задачи» (owner 1.1 run:
    «Добавь задачу снять рилс в пятницу» got «такого действия нет»)."""
    return bool(_ADD_TO_TASKS.search(str(utterance or '')))


_ADD_PREFIX = re.compile(r'^\W*(пожалуйста\W+)?(добав|запиш|внеси|занеси|постав)\w*\s+(мне\s+)?(в\s+)?(задач\w*|список\s+задач)\s*[:,\-–—]?\s*', re.I)


def task_from_utterance(utterance) -> dict | None:
    """One task straight from «Добавь задачу …» when the model card has none."""
    text = ' '.join(str(utterance or '').split())
    title = _ADD_PREFIX.sub('', text).strip(' .!?;:')
    if not title or title.casefold() == text.strip(' .!?;:').casefold() and not asks_to_add_tasks(text):
        return None
    return {'title': (title[:1].upper() + title[1:])[:200], 'section': 'tasks', 'details': ''}


_WHOLE_DOCUMENT = re.compile(r'документ|раскадров|список\s+задач\s+на\s+(съ[её]мк|недел|месяц)|'
                             r'(состав|сдела|напиш|подготов|созда)\w*\s+(\w+\s+){0,2}задач', re.I)


def is_single_task_request(utterance) -> bool:
    """«Добавь задачу …» names one task to put into the list, not a tasks document to write."""
    text = str(utterance or '')
    return asks_to_add_tasks(text) and not _WHOLE_DOCUMENT.search(text) and task_from_utterance(text) is not None


def card_needs_confirmation(card, operation, utterance=None) -> bool:
    """Show the card for new work, several tasks or new requirements (Q20).

    Continuations of already confirmed work, plain answers and free navigation
    run without a card.
    """
    if operation in ('create_bundle', 'create_text', 'revise_saved', 'research'):
        return True
    if not isinstance(card, dict):
        return False
    if card.get('tasks') and asks_to_add_tasks(utterance):
        return True
    return len(card.get('tasks') or []) >= 2 or bool(card.get('requirements'))


# 1.2-rc11 (owner self-test rc10): the local chat model took «сделай короткую стратегию … на месяц» for a
# strategy-plus-calendar bundle and then asked for a posting schedule. A bundle is only what the owner
# asked for in words: the set itself, or a strategy together with a calendar / content plan.
_BUNDLE_WORDS = re.compile(r'комплект|пакет\s+документ|все\s+документ|стратеги\w*\s+и\s+'
                           r'(контент|календар|план\s+публикац)', re.IGNORECASE)
_STRATEGY = re.compile(r'стратеги', re.IGNORECASE)
_CALENDAR = re.compile(r'контент[-\s]?план|календар|план\s+публикац|рубрикатор', re.IGNORECASE)


# A document named only as the basis of another («контент-план по нашей стратегии», «опираясь на
# контент-план») is not asked for itself (review 28.12.2026).
_BASIS = re.compile(r'(?<!\w)(?:по|на\s+основе|на\s+базе|согласно|опираясь\s+на|исходя\s+из|в\s+рамках|'
                    r'с\s+учётом|с\s+учетом|под)\s+(?:\w+\s+){0,2}?'
                    r'(?:стратеги\w*|контент[-\s]?план\w*|календар\w*|план\w*\s+публикац\w*|рубрикатор\w*)',
                    re.IGNORECASE)


def _without_basis(text: str) -> str:
    return _BASIS.sub(' ', text)


def asks_for_bundle(utterance) -> bool:
    """True when the owner's own words ask for the strategy-and-calendar set, not a single document."""
    text = str(utterance or '')
    if _BUNDLE_WORDS.search(text):
        return True
    text = _without_basis(text)
    return bool(_STRATEGY.search(text) and _CALENDAR.search(text))


def names_one_document(utterance) -> bool:
    """The owner named exactly one of strategy / calendar and did not ask for the set."""
    text = str(utterance or '')
    if asks_for_bundle(text):
        return False
    text = _without_basis(text)
    return bool(_STRATEGY.search(text)) != bool(_CALENDAR.search(text))


def single_document_kind(utterance, model_kind):
    """The one document the owner asked for when a bundle was not asked for."""
    text = _without_basis(str(utterance or ''))
    if _CALENDAR.search(text):
        return 'calendar'
    if _STRATEGY.search(text):
        return 'strategy'
    return model_kind if model_kind not in ('none', 'bundle') else 'strategy'
