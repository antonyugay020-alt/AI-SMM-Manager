"""Proposed updates of stale linked documents (decision Q21, stage 5).

The assistant rewrites a stale child only as a *proposal*: the owner sees it as
«было → стало», picks the changes to keep, and only the accepted text is
saved — through the normal document save, so the previous text lands in the
version history and the child's own children become stale in turn.
"""
from __future__ import annotations

import difflib
import json
from dataclasses import dataclass, field

SYSTEM = """Ты — редактор документов SMM-проекта. Документ-потомок был построен на основе
документа-родителя. Родитель изменился. Обнови потомка так, чтобы он соответствовал новой
версии родителя.

Правила:
- Меняй только то, что следует из изменений родителя. Всё остальное оставь дословно:
  структуру, формулировки, порядок разделов, ручные правки владельца.
- Не добавляй новых фактов, цифр, обещаний и источников, которых нет в родителе или в потомке.
- Соблюдай правила проекта из поля project_rules.
- Если изменения родителя потомка не касаются, верни его текст без изменений.

Ответ строго в JSON: {"content": "полный обновлённый текст потомка",
"summary": "1–3 коротких предложения: что изменено и почему"}"""

MAX_CHARS = 60000


class SyncError(RuntimeError):
    """The model did not return a usable proposal."""


@dataclass
class Proposal:
    child_id: str
    parent_id: str
    old_content: str
    new_content: str
    summary: str
    model: str
    hunks: list = field(default_factory=list)

    @property
    def unchanged(self) -> bool:
        return self.old_content == self.new_content


def _parse(raw) -> dict:
    text = str(raw or '').strip()
    start, end = text.find('{'), text.rfind('}')
    if start < 0 or end < start:
        raise SyncError('В ответе модели нет JSON-объекта')
    try:
        data = json.loads(text[start:end + 1])
    except ValueError as exc:
        raise SyncError('Некорректный JSON в ответе модели') from exc
    content = data.get('content')
    if not isinstance(content, str) or not content.strip():
        raise SyncError('Модель вернула пустой документ')
    return {'content': content, 'summary': str(data.get('summary') or '').strip()}


def propose_update(*, child_title, child_content, parent_title, parent_before, parent_after,
                   model, rules=(), timeout=600, call=None) -> dict:
    """Ask the model for an updated child text: {'content', 'summary'}."""
    payload = {
        'parent': {'title': parent_title, 'before': parent_before[:MAX_CHARS],
                   'after': parent_after[:MAX_CHARS],
                   'changes': unified(parent_before, parent_after)[:MAX_CHARS]},
        'child': {'title': child_title, 'content': child_content[:MAX_CHARS]},
        'project_rules': list(rules),
    }
    messages = [{'role': 'system', 'content': SYSTEM},
                {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)}]
    if call is not None:
        response = call(model, messages)
    else:
        from text_providers import call_text, parse_cloud_model
        if parse_cloud_model(model) is not None:
            response = call_text(model, messages, timeout=timeout, response_format='json_object')
        else:
            from ollama_resilience import request_chat
            response = request_chat({'model': model, 'stream': False, 'think': False, 'format': 'json',
                                     'messages': messages, 'options': {'temperature': 0}},
                                    stage='AI: обновление связанного документа', timeout=timeout,
                                    attempts=1)
    return _parse((response.get('message') or {}).get('content', ''))


# --------------------------------------------------------------------------
# «было → стало»
# --------------------------------------------------------------------------

@dataclass
class Hunk:
    """One changed place: lines ``old`` replaced by ``new`` at ``start``."""
    start: int
    end: int
    old: list
    new: list
    before: list  # a little unchanged context for the dialog
    after: list


def unified(old: str, new: str) -> str:
    return ''.join(difflib.unified_diff(old.splitlines(True), new.splitlines(True),
                                        'было', 'стало', n=1))


def hunks(old: str, new: str, context: int = 2) -> list[Hunk]:
    a, b = old.splitlines(), new.splitlines()
    result = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == 'equal':
            continue
        result.append(Hunk(i1, i2, a[i1:i2], b[j1:j2],
                           a[max(0, i1 - context):i1], a[i2:i2 + context]))
    return result


def apply_hunks(old: str, selected: list[Hunk]) -> str:
    """Build the text with only the chosen changes applied."""
    lines = old.splitlines()
    for hunk in sorted(selected, key=lambda h: h.start, reverse=True):
        lines[hunk.start:hunk.end] = hunk.new
    text = '\n'.join(lines)
    return text + ('\n' if old.endswith('\n') and text else '')


def hunk_html(hunk: Hunk) -> str:
    import html
    esc = lambda lines: '<br>'.join(html.escape(x) or '&nbsp;' for x in lines)
    parts = []
    if hunk.before:
        parts.append(f'<div style="color:#888">{esc(hunk.before)}</div>')
    if hunk.old:
        parts.append(f'<div style="background:#fde2e1;text-decoration:line-through">{esc(hunk.old)}</div>')
    if hunk.new:
        parts.append(f'<div style="background:#dcf5e3">{esc(hunk.new)}</div>')
    if hunk.after:
        parts.append(f'<div style="color:#888">{esc(hunk.after)}</div>')
    return ''.join(parts)
