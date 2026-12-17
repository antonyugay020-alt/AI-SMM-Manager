"""Hashtags of a publication (stage 9, decision Q8).

Qt-free.  A post keeps its hashtags in a separate ``hashtags`` field: the
project's brand set from the project settings plus 5-10 tags picked by the
model for this post.  Not more than 30 tags, no repeats (case-insensitive,
``#Кофе`` and ``#кофе`` are one tag).  The model only proposes tags; the host
normalizes them, drops repeats of the brand set and enforces the limits.
"""
from __future__ import annotations

import json
import re
import time

MAX_TAGS = 30
AI_MIN, AI_MAX = 5, 10
TAG_MAX_LEN = 60

_TAG_BODY = re.compile(r'[^\w]+', re.UNICODE)
_SPLIT = re.compile(r'[\s,;]+')


def normalize_tag(value) -> str:
    """'#кофе', 'кофе', ' #Кофе с собой ' → '#кофе', '#кофе', '#Кофесобой'.

    Only letters, digits and '_' stay in a tag (Instagram's own rule); an
    empty or numbers-only tag is not a tag and gives ''."""
    text = str(value or '').strip().lstrip('#')
    body = _TAG_BODY.sub('', text)[:TAG_MAX_LEN]
    if not body or body.replace('_', '').isdigit():
        return ''
    return '#' + body


def parse_tags(text) -> list[str]:
    """Tags from free text: '#a #b', 'a, b', one per line; order kept, repeats dropped."""
    if isinstance(text, (list, tuple)):
        items = text
    else:
        items = _SPLIT.split(str(text or '').replace('#', ' #'))
    return unique(normalize_tag(item) for item in items)


def unique(tags) -> list[str]:
    seen, out = set(), []
    for tag in tags:
        tag = normalize_tag(tag)
        key = tag.casefold()
        if tag and key not in seen:
            seen.add(key)
            out.append(tag)
    return out


def combine(brand, picked, *, limit=MAX_TAGS) -> list[str]:
    """Brand set first, then the picked tags; repeats dropped, at most ``limit``."""
    return unique([*parse_tags(brand), *parse_tags(picked)])[:limit]


def format_tags(tags) -> str:
    return ' '.join(unique(tags))


def check(tags) -> list[str]:
    """Problems of a ready set, shown to the owner (empty list: fine)."""
    issues = []
    raw = list(tags or [])
    clean = unique(raw)
    if len(clean) > MAX_TAGS:
        issues.append(f'хэштегов {len(clean)}, Instagram принимает не больше {MAX_TAGS}')
    if len(clean) < len([t for t in raw if normalize_tag(t)]):
        issues.append('есть повторы')
    return issues


# --------------------------------------------------------------------------
# Brand set of the project (project settings)
# --------------------------------------------------------------------------

def _ensure(db):
    db.execute('CREATE TABLE IF NOT EXISTS project_hashtag_sets(project_id TEXT PRIMARY KEY,'
               'tags TEXT NOT NULL,updated_at TEXT NOT NULL,'
               'FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE)')


install = _ensure


def brand_tags(db, project_id) -> list[str]:
    _ensure(db)
    row = db.execute('SELECT tags FROM project_hashtag_sets WHERE project_id=?', (project_id,)).fetchone()
    return parse_tags(row[0]) if row else []


def set_brand_tags(db, project_id, tags) -> list[str]:
    clean = parse_tags(tags)[:MAX_TAGS]
    _ensure(db)
    with db:
        if clean:
            db.execute('INSERT OR REPLACE INTO project_hashtag_sets(project_id,tags,updated_at) VALUES(?,?,?)',
                       (project_id, format_tags(clean), time.strftime('%Y-%m-%dT%H:%M:%S')))
        else:
            db.execute('DELETE FROM project_hashtag_sets WHERE project_id=?', (project_id,))
    return clean


# --------------------------------------------------------------------------
# Tags picked by the model
# --------------------------------------------------------------------------

SYSTEM = (
    'Ты SMM-редактор Instagram. Подбери хэштеги для одной публикации. '
    f'Верни JSON {{"hashtags": [...]}} из {AI_MIN}–{AI_MAX} хэштегов на языке публикации: '
    'смесь узких тематических и средних по частоте, без брендов конкурентов, без запрещённых и '
    'бессмысленных тегов, без повторов фирменного набора проекта. Только сами хэштеги, без пояснений.')


class HashtagError(ValueError):
    pass


def _parse(raw) -> list[str]:
    text = str(raw or '').strip()
    start, end = text.find('{'), text.rfind('}')
    if start < 0 or end < start:
        raise HashtagError('В ответе модели нет JSON-объекта')
    try:
        value = json.loads(text[start:end + 1])
    except ValueError as exc:
        raise HashtagError('Некорректный JSON в ответе модели') from exc
    tags = value.get('hashtags') if isinstance(value, dict) else None
    if not isinstance(tags, list):
        raise HashtagError('Модель не вернула список hashtags')
    return parse_tags([str(t) for t in tags])


def picked_from_response(raw, brand=()) -> list[str]:
    """Normalize the model's answer: brand tags and repeats out, at most AI_MAX."""
    brand_keys = {t.casefold() for t in parse_tags(brand)}
    picked = [t for t in _parse(raw) if t.casefold() not in brand_keys][:AI_MAX]
    if len(picked) < AI_MIN:
        raise HashtagError(f'Модель подобрала только {len(picked)} новых хэштегов, нужно {AI_MIN}–{AI_MAX}')
    return picked


def suggest(post, *, model, brand=(), project=None, timeout=90, report=None) -> list[str]:
    """Ask ``model`` (``anthropic/...`` in the cloud, else an Ollama tag) for
    5-10 tags for ``post`` (a dict with topic, format, caption, cta)."""
    payload = {
        'publication': {k: str((post or {}).get(k) or '')[:2500]
                        for k in ('topic', 'format', 'caption', 'cta')},
        'project': {k: (project or {}).get(k) for k in ('name', 'category', 'description')},
        'brand_hashtags_already_added': parse_tags(brand),
    }
    messages = [{'role': 'system', 'content': SYSTEM},
                {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)}]
    from text_providers import call_text, parse_cloud_model
    if parse_cloud_model(model) is not None:
        response = call_text(model, messages, timeout=timeout, response_format='json_object')
    else:
        from ollama_resilience import request_chat
        response = request_chat({'model': model, 'stream': False, 'think': False, 'format': 'json',
                                 'messages': messages, 'options': {'temperature': 0.3}},
                                stage='AI: подбор хэштегов', timeout=timeout, attempts=1, report=report)
    return picked_from_response((response.get('message') or {}).get('content', ''), brand)
