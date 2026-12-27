"""«Запуск проекта»: the step texts and what each step builds on (no Qt, no other project imports).

Kept apart from project_launch so that the dialogue runtime can recognise a launch step without an
import cycle.
"""
from __future__ import annotations

STEPS = (
    ('strategy', 'Стратегия на 3 месяца', 'strategy',
     'Сделай SMM-стратегию проекта на 3 месяца: цели и KPI, аудитории, рубрики, '
     'форматы (Reels, карусели, Истории) и частоту публикаций. Цели и KPI дай таблицей '
     '«Показатель | Месяц 1 | Месяц 2 | Месяц 3» с числовыми ориентирами (одно число в ячейке, '
     'например прирост в процентах к стартовому уровню).'),
    ('plans', 'План запуска на месяц с блок-схемой', 'plans',
     'Составь план запуска аккаунта на первый месяц по этапам: таблица этапов со сроками '
     '(срок в виде «Дни 1–3» или дат) и блок-схема. Опирайся на стратегию проекта.'),
    ('calendar', 'Контент-план на неделю с подписями и хэштегами', 'calendar',
     'Сделай контент-план на ближайшую неделю, начиная с завтрашнего дня: посты с подписями, '
     'призывом к действию и хэштегами, по рубрикам и этапам плана запуска. Начни с таблицы '
     '«День | Формат | Тема | Подпись | Призыв к действию | Хэштеги»: одна строка на пост, '
     'в столбце «День» — «День 1», «День 2» и так далее.'),
    ('tasks', 'Задачи на съёмки с раскадровкой', 'tasks',
     'Составь задачи на съёмки к постам контент-плана: для каждого Reels и поста — '
     'раскадровка таблицей кадров с описанием, планом и длительностью. Начни со сводной таблицы '
     'задач «Задача | Срок | Статус»: одна строка на съёмку, срок в виде «День N», статус «К работе».'),
)
TASKS_DOCUMENT_TITLE = 'Задания из разговора'  # служебный документ раздела «Задачи»


# 1.2-rc4: each launch step builds on the documents made before it (owner run 1.2-rc3: the shooting
# tasks were written without the content plan, and the reviewers rightly said so).
STEP_BASIS = {'plans': ('strategy',), 'calendar': ('strategy', 'plans'), 'tasks': ('calendar', 'plans')}
BASIS_CHARS = 14000


def step_for_request(request):
    value = str(request or '')
    return next((key for key, _title, _kind, message in STEPS if value.startswith(message)), None)


def launch_basis(db, project_id, request):
    """Earlier launch documents for a launch step, as derived (not factual) context for the author."""
    key = step_for_request(request)
    out = []
    for kind in STEP_BASIS.get(key, ()):
        row = db.execute('SELECT id,title,content FROM manager_documents WHERE project_id=? AND kind=? '
                         "AND content<>'' AND title<>? ORDER BY updated_at DESC LIMIT 1",
                         (project_id, kind, TASKS_DOCUMENT_TITLE)).fetchone()
        if row is None:
            continue
        content = row[2] if len(row[2]) <= BASIS_CHARS else row[2][:BASIS_CHARS] + '\n…'
        out.append({'kind': kind, 'title': row[1], 'content': content, 'document_id': row[0],
                    'authority': 'derived_project_document_not_factual_evidence',
                    'use': 'Основа этого шага запуска: опирайся на этот документ (посты, этапы, сроки).'})
    return out


def chat_line(text):
    """A saved launch-step message, shown short when the chat history is loaded again."""
    value = str(text or '')
    for _key, title, _kind, message in STEPS:
        if value.startswith(message):
            return f'🚀 Запуск проекта: {title}'
    return value
