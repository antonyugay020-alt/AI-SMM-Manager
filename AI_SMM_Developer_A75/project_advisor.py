"""«Что дальше»: the project's advice and reminders (stage 10, decision Q22).

Qt-free.  Urgent items (deadlines, gaps, publications without media) are
computed locally and for free.  Content advice (storyboards, ideas, analysis)
comes from the assistant's model at most once a day or on «Обновить советы»;
it is cached per project and day.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta

LEVELS = {'red': 0, 'yellow': 1, 'green': 2}
ICONS = {'red': '🔴', 'yellow': '🟡', 'green': '🟢'}
MAX_ITEMS = 5
STORIES_GAP_DAYS = 14


@dataclass
class Advice:
    key: str            # stable id: «Позже» / «Не напоминать» are stored by it
    level: str          # 'red', 'yellow', 'green'
    text: str
    action: str = ''    # section key ('publishing', 'calendar', 'documents', ...) or 'ask'
    payload: str = ''   # what [Сделать] sends: a document id, a post key or a chat request
    source: str = 'local'

    @property
    def icon(self) -> str:
        return ICONS.get(self.level, '•')


def _ensure(db):
    db.execute('CREATE TABLE IF NOT EXISTS project_advice_state(project_id TEXT NOT NULL,key TEXT NOT NULL,'
               'state TEXT NOT NULL,until TEXT,PRIMARY KEY(project_id,key),'
               'FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE)')
    db.execute('CREATE TABLE IF NOT EXISTS project_advice_cache(project_id TEXT NOT NULL,day TEXT NOT NULL,'
               'items TEXT NOT NULL,model TEXT,PRIMARY KEY(project_id,day),'
               'FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE)')
    db.execute('CREATE TABLE IF NOT EXISTS project_notified(project_id TEXT NOT NULL,key TEXT NOT NULL,'
               'day TEXT NOT NULL,PRIMARY KEY(project_id,key,day),'
               'FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE)')


install = _ensure


# --------------------------------------------------------------------------
# Owner's decisions on advice
# --------------------------------------------------------------------------

def postpone(db, project_id, key, *, days=1, today: date | None = None):
    until = (today or date.today()) + timedelta(days=days)
    _ensure(db)
    with db:
        db.execute('INSERT OR REPLACE INTO project_advice_state(project_id,key,state,until) VALUES(?,?,?,?)',
                   (project_id, key, 'later', until.isoformat()))


def dismiss(db, project_id, key):
    _ensure(db)
    with db:
        db.execute('INSERT OR REPLACE INTO project_advice_state(project_id,key,state,until) VALUES(?,?,?,NULL)',
                   (project_id, key, 'never'))


def hidden_keys(db, project_id, *, today: date | None = None) -> set:
    today = (today or date.today()).isoformat()
    _ensure(db)
    return {k for k, state, until in db.execute(
        'SELECT key,state,until FROM project_advice_state WHERE project_id=?', (project_id,))
        if state == 'never' or (state == 'later' and until and until > today)}


# --------------------------------------------------------------------------
# Local, free checks
# --------------------------------------------------------------------------

def _posts(db, project_id):
    from publication_posts import content_plans, plan_posts
    posts, seen = [], set()
    for doc_id, _title in content_plans(db, project_id):   # newest plan first
        for post in plan_posts(db, project_id, doc_id):
            same = (post.day, (post.topic or post.slot).casefold()) if post.day else None
            if same in seen:
                continue   # an extended plan repeats the weeks of the old one: remind once
            if same:
                seen.add(same)
            posts.append(post)
    return posts


def _is_story(fmt) -> bool:
    low = (fmt or '').lower()
    return 'stor' in low or 'сторис' in low or 'истори' in low


def _name(post) -> str:
    return f'«{post.topic}»' if post.topic else post.slot or 'пост'


def urgent_items(db, project_id, *, today: date | None = None) -> list[Advice]:
    today = today or date.today()
    out = []
    kinds = {k for (k,) in db.execute('SELECT DISTINCT kind FROM manager_documents WHERE project_id=?',
                                      (project_id,))}
    try:
        posts = _posts(db, project_id)
    except Exception:
        posts = []
    try:
        from publication_results import publications
        published = publications(db, project_id)
    except Exception:
        published = {}
    try:
        from post_media import all_links
        media = all_links(db, project_id)
    except Exception:
        media = {}

    upcoming = [p for p in posts if p.day and today <= p.day <= today + timedelta(days=1)
                and p.key not in published]
    for p in upcoming:
        when = 'Сегодня' if p.day == today else 'Завтра'
        if not media.get(p.key):
            kind = 'видео' if p.media_kind == 'video' else 'фото'
            out.append(Advice(f'nomedia:{p.key}:{p.day}', 'red',
                              f'{when} публикация {_name(p)} ({p.format or "пост"}), но к ней нет {kind}.',
                              'publishing', p.key))
        else:
            out.append(Advice(f'publish:{p.key}:{p.day}', 'red' if p.day == today else 'yellow',
                              f'{when} публикация {_name(p)} ({p.format or "пост"}): пакет готов, не забудьте выложить.',
                              'publishing', p.key))
    overdue = [p for p in posts if p.day and today - timedelta(days=7) <= p.day < today and p.key not in published]
    if overdue:
        names = ', '.join(_name(p) for p in overdue[:3]) + (f' и ещё {len(overdue) - 3}' if len(overdue) > 3 else '')
        out.append(Advice(f'overdue:{today - timedelta(days=today.weekday())}', 'red',
                          f'Пропущено {len(overdue)} публикаций: {names}. Выложить или перенести?',
                          'publishing', overdue[0].key))
    try:
        from publication_results import due_reminders, reminder_text
        due = due_reminders(db, project_id, today=today)
        if due:
            text = reminder_text(due, {p.key: p for p in posts})
            out.append(Advice(f'metrics:{today}', 'yellow', text, 'publishing', due[0].post_key))
    except Exception:
        pass
    try:
        from document_links import stale_links
        stale = stale_links(db, project_id)
        seen = set()
        for link in stale:
            if link.child_id in seen:
                continue
            seen.add(link.child_id)
            out.append(Advice(f'stale:{link.child_id}:{link.current_version}', 'yellow',
                              f'«{link.child_title}» устарел: изменился «{link.parent_title}». Предложить обновление?',
                              'documents', link.child_id))
    except Exception:
        pass
    try:
        # 1.3 (Q35): stored tasks the assistant can do itself are offered as one chain.
        from assistant_tasks import list_tasks
        from task_chain import who_does
        mine = [t for t in list_tasks(db, project_id) if who_does(t) == 'self']
        if mine:
            names = '; '.join(t['title'] for t in mine[:3]) + (' …' if len(mine) > 3 else '')
            out.append(Advice(f'chain:{today}:{len(mine)}', 'yellow',
                              f'В «Задачи» есть задания, которые ассистент может выполнить сам ({len(mine)}): '
                              f'{names}. Выполнить по очереди?', 'chain', ''))
    except Exception:
        pass
    if not ({'strategy', 'plans', 'calendar'} & set(kinds)):
        # Пустой проект: один пункт «Запустить проект» вместо россыпи пробелов.
        out.append(Advice('launch', 'yellow', 'Проект ещё не запущен. Сделать стартовый комплект: стратегия, '
                          'план с блок-схемой, контент-план и задачи на съёмки?', 'launch', ''))
        return out
    if 'strategy' not in kinds:
        out.append(Advice('gap:strategy', 'yellow', 'В проекте нет стратегии. Собрать её из того, что уже известно?',
                          'ask', 'Подготовь стратегию проекта на основе всего, что известно о проекте.'))
    if 'calendar' not in kinds:
        out.append(Advice('gap:calendar', 'yellow', 'Нет контент-плана. Сделать план на 2 недели?',
                          'ask', 'Сделай контент-план на ближайшие 2 недели.'))
    elif posts and not any(p.day and p.day >= today for p in posts):
        out.append(Advice(f'gap:future:{today:%Y-%W}', 'yellow',
                          'В контент-плане нет публикаций на будущее. Продлить план?',
                          'ask', 'Продли контент-план на следующие 2 недели.'))
    story_days = [p.day for p in posts if p.day and p.day <= today and _is_story(p.format)]
    if posts and (not story_days or (today - max(story_days)).days > STORIES_GAP_DAYS):
        out.append(Advice(f'stories:{today:%Y-%W}', 'green',
                          f'За {STORIES_GAP_DAYS} дней не было Историй. Сделать короткую серию?',
                          'ask', 'Предложи серию Историй на эту неделю.'))
    return out


def advice(db, project_id, *, today: date | None = None, ai_items=None) -> list[Advice]:
    """Up to :data:`MAX_ITEMS` items, most urgent first, minus hidden ones."""
    today = today or date.today()
    hidden = hidden_keys(db, project_id, today=today)
    items = urgent_items(db, project_id, today=today)
    if ai_items is None:
        ai_items = cached_ai(db, project_id, today=today)
    items += ai_items
    seen, out = set(), []
    for item in sorted(items, key=lambda a: LEVELS.get(a.level, 9)):
        if item.key in hidden or item.key in seen:
            continue
        seen.add(item.key)
        out.append(item)
    return out[:MAX_ITEMS]


def to_notify(db, project_id, items, *, today: date | None = None) -> list[Advice]:
    """Red items not yet sent as a Windows notification today; marks them sent."""
    day = (today or date.today()).isoformat()
    _ensure(db)
    sent = {k for (k,) in db.execute('SELECT key FROM project_notified WHERE project_id=? AND day=?',
                                     (project_id, day))}
    fresh = [a for a in items if a.level == 'red' and a.key not in sent]
    if fresh:
        with db:
            db.executemany('INSERT OR IGNORE INTO project_notified(project_id,key,day) VALUES(?,?,?)',
                           [(project_id, a.key, day) for a in fresh])
    return fresh


def briefing(items) -> str:
    """Short «что сегодня важно» line for the chat at start-up."""
    urgent = [a for a in items if a.level in ('red', 'yellow') and not a.key.startswith(('gap:', 'stories:'))]
    if not urgent:
        return ''
    parts = [a.text for a in urgent[:3]]
    return 'Сегодня важно: ' + ' '.join(f'{i}) {t}' for i, t in enumerate(parts, 1))


# --------------------------------------------------------------------------
# Content advice from the model (once a day or on demand)
# --------------------------------------------------------------------------

AI_SYSTEM = ('Ты опытный SMM-менеджер и наставник. По снимку проекта дай 2–3 практичных совета на ближайшие дни: '
             'идеи публикаций, раскадровку съёмки (кадры по пунктам), что улучшить по результатам. '
             'Соблюдай правила проекта. Ответь JSON: {"advice": [{"title": "...", "text": "...", '
             '"request": "что поручить ассистенту, если владелец нажмёт Сделать"}]}.')


def snapshot(db, project_id, *, today: date | None = None) -> dict:
    today = today or date.today()
    row = db.execute('SELECT name,category,description FROM projects WHERE id=?', (project_id,)).fetchone() or ('', '', '')
    docs = [{'kind': k, 'title': t, 'start': (c or '')[:800]} for k, t, c in db.execute(
        'SELECT kind,title,content FROM manager_documents WHERE project_id=? ORDER BY updated_at DESC LIMIT 8',
        (project_id,))]
    try:
        posts = [{'day': str(p.day), 'format': p.format, 'topic': p.topic}
                 for p in _posts(db, project_id) if p.day and abs((p.day - today).days) <= 14][:20]
    except Exception:
        posts = []
    try:
        from publication_results import statistics
        stats = statistics(db, project_id)
        stats = json.loads(json.dumps(stats, default=str, ensure_ascii=False))
    except Exception:
        stats = None
    try:
        import project_rules
        rules = [r['text'] for r in project_rules.list_rules(db, project_id)]
    except Exception:
        rules = []
    return {'today': today.isoformat(), 'project': {'name': row[0], 'category': row[1], 'description': row[2]},
            'documents': docs, 'posts_near_today': posts, 'statistics': stats, 'rules': rules,
            'urgent': [a.text for a in urgent_items(db, project_id, today=today)]}


def parse_ai(raw) -> list[Advice]:
    try:
        data = json.loads(raw[raw.find('{'):raw.rfind('}') + 1])
    except (ValueError, AttributeError):
        return []
    out = []
    for item in (data.get('advice') or [])[:3]:
        if not isinstance(item, dict):
            continue
        title = str(item.get('title') or '').strip()
        text = str(item.get('text') or '').strip()
        if not (title or text):
            continue
        body = f'{title}: {text}' if title and text else title or text
        key = 'ai:' + hashlib.sha1(body.encode('utf-8')).hexdigest()[:12]
        out.append(Advice(key, 'green', body[:600], 'ask', str(item.get('request') or body)[:1000], 'ai'))
    return out


def cached_ai(db, project_id, *, today: date | None = None) -> list[Advice]:
    day = (today or date.today()).isoformat()
    _ensure(db)
    row = db.execute('SELECT items FROM project_advice_cache WHERE project_id=? AND day=?', (project_id, day)).fetchone()
    if not row:
        return []
    try:
        return [Advice(**a) for a in json.loads(row[0])]
    except (TypeError, ValueError):
        return []


def has_ai_today(db, project_id, *, today: date | None = None) -> bool:
    day = (today or date.today()).isoformat()
    _ensure(db)
    return db.execute('SELECT 1 FROM project_advice_cache WHERE project_id=? AND day=?',
                      (project_id, day)).fetchone() is not None


def store_ai(db, project_id, items, *, model='', today: date | None = None) -> bool:
    """Cache the day's advice. False when the project was deleted while the model
    was answering (owner 1.1.1-rc2 run: FOREIGN KEY failure after «Удали этот проект»)."""
    day = (today or date.today()).isoformat()
    _ensure(db)
    if db.execute('SELECT 1 FROM projects WHERE id=?', (project_id,)).fetchone() is None:
        return False
    with db:
        db.execute('INSERT OR REPLACE INTO project_advice_cache(project_id,day,items,model) VALUES(?,?,?,?)',
                   (project_id, day, json.dumps([asdict(a) for a in items], ensure_ascii=False), model))
    return True


def ask_model(snap: dict, *, model, timeout=180, report=None) -> list[Advice]:
    """Call ``model`` (``anthropic/...`` or an Ollama tag) for content advice."""
    messages = [{'role': 'system', 'content': AI_SYSTEM},
                {'role': 'user', 'content': json.dumps(snap, ensure_ascii=False, default=str)}]
    from text_providers import call_text, parse_cloud_model
    if parse_cloud_model(model) is not None:
        response = call_text(model, messages, timeout=timeout, response_format='json_object')
    else:
        from ollama_resilience import request_chat
        response = request_chat({'model': model, 'stream': False, 'think': False, 'format': 'json',
                                 'messages': messages, 'options': {'temperature': 0.5}},
                                stage='AI: советы по проекту', timeout=timeout, attempts=1, report=report)
    return parse_ai((response.get('message') or {}).get('content', ''))


def now_stamp() -> str:
    return datetime.now().strftime('%Y-%m-%dT%H:%M:%S')
