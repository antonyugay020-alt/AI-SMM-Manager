"""Задания, выделенные ассистентом из разговора (решение Q20).

Qt-free. Хранит задания, которые владелец отложил («Только сохранить в Задачи»)
или которые остались после запуска первого. Раздел «Задачи» показывает их
документом «Задания из разговора»; доска задач появится на этапе 6.
"""
from __future__ import annotations

import time

SECTIONS = ('strategy', 'plans', 'calendar', 'tasks', 'analytics', 'media', 'other')
SECTION_TITLES = {'strategy': 'Стратегия', 'plans': 'Планы и схемы', 'calendar': 'Контент-план',
                  'tasks': 'Задачи', 'analytics': 'Аналитика', 'media': 'Обработка контента',
                  'other': 'Другое'}
DOCUMENT_TITLE = 'Задания из разговора'


def _ensure(db):
    db.execute('CREATE TABLE IF NOT EXISTS assistant_tasks(id INTEGER PRIMARY KEY AUTOINCREMENT,'
               'project_id TEXT NOT NULL,title TEXT NOT NULL,section TEXT NOT NULL,details TEXT NOT NULL,'
               "status TEXT NOT NULL DEFAULT 'todo',source_turn TEXT,created_at TEXT NOT NULL)")


def add_tasks(db, project_id, tasks, *, source_turn=None):
    _ensure(db)
    stamp = time.strftime('%Y-%m-%dT%H:%M:%S')
    saved = []
    with db:
        for task in tasks or []:
            title = ' '.join(str(task.get('title') or '').split())[:200]
            if not title:
                continue
            section = task.get('section') if task.get('section') in SECTIONS else 'other'
            details = str(task.get('details') or '')[:2000]
            cur = db.execute('INSERT INTO assistant_tasks(project_id,title,section,details,status,source_turn,created_at) '
                             "VALUES(?,?,?,?, 'todo',?,?)", (project_id, title, section, details, source_turn, stamp))
            saved.append({'id': cur.lastrowid, 'title': title, 'section': section, 'details': details})
    return saved


def list_tasks(db, project_id, *, status='todo'):
    _ensure(db)
    rows = db.execute('SELECT id,title,section,details,status,created_at FROM assistant_tasks '
                      'WHERE project_id=? AND (? IS NULL OR status=?) ORDER BY id',
                      (project_id, status, status))
    return [dict(zip(('id', 'title', 'section', 'details', 'status', 'created_at'), r)) for r in rows]


def set_status(db, project_id, task_id, status):
    if status not in ('todo', 'doing', 'done', 'dropped'):
        raise ValueError('Неизвестный статус задания')
    _ensure(db)
    with db:
        db.execute('UPDATE assistant_tasks SET status=? WHERE project_id=? AND id=?', (status, project_id, task_id))


def render_document(tasks) -> str:
    """Markdown for the «Задачи» section."""
    if not tasks:
        return f'# {DOCUMENT_TITLE}\n\nОтложенных заданий нет.\n'
    lines = [f'# {DOCUMENT_TITLE}', '',
             'Задания, которые ассистент выделил из ваших сообщений. Чтобы запустить задание, '
             'отправьте его текст в чат.', '']
    for task in tasks:
        mark = 'x' if task.get('status') == 'done' else ' '
        doing = ' (в работе)' if task.get('status') == 'doing' else ''
        lines.append(f"- [{mark}] **{task['title']}** — {SECTION_TITLES.get(task['section'], 'Другое')}{doing}")
        if task.get('details'):
            lines.append(f"  {task['details']}")
    return '\n'.join(lines) + '\n'


def sync_document(core, db, exporter, project_id, timestamp):
    """Create or update the «Задания из разговора» document in «Задачи»."""
    from uuid import uuid4
    # 1.2: cards moved on the board keep their column (they were reset to «К работе»).
    content = render_document([t for t in list_tasks(db, project_id, status=None) if t['status'] != 'dropped'])
    row = db.execute("SELECT id FROM manager_documents WHERE project_id=? AND kind='tasks' AND title=?",
                     (project_id, DOCUMENT_TITLE)).fetchone()
    if row is None:
        return core.create_document(exporter, project_id=project_id, document_id=uuid4().hex,
                                    kind='tasks', title=DOCUMENT_TITLE, content=content,
                                    created_at=timestamp)
    return core.save_document(exporter, project_id=project_id, document_id=row[0], kind='tasks',
                              title=DOCUMENT_TITLE, content=content, updated_at=timestamp,
                              diagram_png=None)


_BOARD_STATUS = {'К работе': 'todo', 'В работе': 'doing', 'Готово': 'done', None: 'dropped'}


def apply_board_change(db, project_id, card_title, status):
    """Mirror a board move (or a deletion, status None) of a «Задания из разговора» card.

    Returns the task id that changed, or None when no stored task matches the card.
    """
    wanted = ' '.join(str(card_title or '').split()).casefold()
    for task in list_tasks(db, project_id, status=None):
        label = f"{task['title']} — {SECTION_TITLES.get(task['section'], 'Другое')}"
        if ' '.join(label.split()).casefold() == wanted or ' '.join(task['title'].split()).casefold() == wanted:
            set_status(db, project_id, task['id'], _BOARD_STATUS[status])
            return task['id']
    return None
