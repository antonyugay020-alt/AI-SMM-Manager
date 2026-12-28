"""Home page content (1.2 UI step 3): project title, key figures and section cards with counts."""
from __future__ import annotations

SECTIONS = (('strategy', 'Стратегии', 'Цели, аудитория, KPI'),
            ('plans', 'Планы и схемы', 'Этапы, сроки, блок-схемы'),
            ('calendar', 'Контент-планы', 'Посты, подписи, хэштеги'),
            ('content', 'Обработка контента', 'Фото, видео, Reels'),
            ('tasks', 'Задачи', 'Съёмки и сроки'),
            ('analytics', 'Аналитика', 'Результаты и отчёты'),
            ('library', 'Справочные материалы', 'Договоры, прайсы, реквизиты'))


def _plural(n: int, one: str, few: str, many: str) -> str:
    tail = n % 100
    if 11 <= tail <= 14:
        return many
    return {1: one, 2: few, 3: few, 4: few}.get(n % 10, many)


def documents_word(n: int) -> str:
    return f'{n} ' + _plural(n, 'документ', 'документа', 'документов')


def summary(data_runtime, db, project_id) -> dict:
    """Figures for the home page (read through the core's data runtime); empty without a project."""
    project_count, docs, name = data_runtime.counts(project_id)
    out = {'projects': project_count, 'name': name or '', 'documents': docs, 'by_kind': {}, 'tasks_open': 0}
    if not project_id:
        return out
    for _ident, _title, kind, *_rest in data_runtime.documents(project_id):
        out['by_kind'][kind] = out['by_kind'].get(kind, 0) + 1
    try:
        from assistant_tasks import list_tasks
        out['tasks_open'] = sum(len(list_tasks(db, project_id, status=s)) for s in ('todo', 'doing'))
    except Exception:
        out['tasks_open'] = 0
    return out


def metric_cards(data: dict) -> list[tuple[str, str]]:
    if not data.get('name'):
        return [('Проектов', str(data['projects']))]
    return [('Документы проекта', str(data['documents'])),
            ('Задачи в работе', str(data['tasks_open'])),
            ('Всего проектов', str(data['projects']))]


def card_text(key: str, title: str, description: str, data: dict) -> str:
    count = data.get('by_kind', {}).get(key)
    if key in ('content',) or not data.get('name'):
        return f'{title}\n{description}'
    if key == 'tasks' and data.get('tasks_open'):
        return f'{title}\n{data["tasks_open"]} в работе · {description}'
    return f'{title}\n{documents_word(count or 0) if count else "пока пусто"} · {description}'
