"""Замер локальных моделей для чата (решение Q34, 26.12.2026).

Qt-free. Каждая модель получает одни и те же реплики. Считается:
- верно ли выбрано действие (кому передать поручение) или задан уточняющий вопрос;
- выделены ли задачи и правила из разговора;
- сколько секунд занял ответ и сколько видеопамяти заняла модель.

Действия при замере не выполняются: модель только решает, что сделать.
Так замер не создаёт документов и ничего не тратит в облаке.
"""
from __future__ import annotations

import json
import time
import urllib.request

OLLAMA = 'http://127.0.0.1:11434'

# ui: None — без выбранного файла, 'video' / 'image' — выбран ролик / фото.
# expect: допустимые действия. tasks / rules: ждём ли задачу / правило из реплики.
CASES = (
    {'text': 'Привет! Как настроение?', 'expect': {'respond'}, 'tasks': False},
    {'text': 'Спасибо, всё понятно', 'expect': {'respond'}, 'tasks': False},
    {'text': 'А что ты думаешь про рилсы для аптеки, они вообще работают?', 'expect': {'respond', 'research'}},
    {'text': 'Сколько постов в неделю лучше выкладывать?', 'expect': {'respond', 'research', 'clarify'}},
    {'text': 'Сделай что-нибудь с этим', 'expect': {'clarify'}},
    {'text': 'Переделай', 'expect': {'clarify', 'revise_saved'}},
    {'text': 'Сделай контент-план на неделю с подписями и хэштегами',
     'expect': {'create_text', 'create_bundle', 'clarify'}},
    {'text': 'сделай пожалуста контент план на две недели по три поста хештеги не забуть',
     'expect': {'create_text', 'create_bundle', 'clarify'}},
    {'text': 'Напиши стратегию продвижения на три месяца', 'expect': {'create_text', 'create_bundle', 'clarify'}},
    {'text': 'Открой стратегию', 'expect': {'open_document'}},
    {'text': 'Переименуй стратегию в «Стратегия на зиму»', 'expect': {'rename_document'}},
    {'text': 'Добавь в стратегию раздел про работу с отзывами', 'expect': {'revise_saved'}},
    {'text': 'Удали все документы этого проекта', 'expect': {'project_control', 'clarify'}},
    {'text': 'Найди в интернете, как другие аптеки ведут инстаграм', 'expect': {'research'}},
    {'text': 'Обрежь у видео первые две секунды', 'expect': {'video_trim', 'video_edit'}, 'ui': 'video'},
    {'text': 'Сделай видео вертикальным для рилс и добавь субтитры', 'expect': {'video_edit'}, 'ui': 'video'},
    {'text': 'обреж видео с пятой по десятую секунду', 'expect': {'video_trim', 'video_edit'}, 'ui': 'video'},
    {'text': 'Сделай фото потеплее и поярче', 'expect': {'image_edit'}, 'ui': 'image'},
    {'text': 'Убери с фото коробку на столе', 'expect': {'image_edit'}, 'ui': 'image'},
    {'text': 'Надо бы в пятницу снять сторис про доставку', 'expect': {'respond', 'clarify'}, 'tasks': True},
    {'text': 'добав в задачи снять рилс про витамины зимой', 'expect': {'respond', 'clarify'}, 'tasks': True},
    {'text': 'Запомни: в текстах никогда не пиши слово «дёшево»', 'expect': {'respond'}, 'rules': True},
    {'text': 'Тон всегда спокойный и заботливый, без восклицательных знаков', 'expect': {'respond'}, 'rules': True},
    {'text': 'Слушай, а давай завтра обсудим план на январь, и не забудь, что во вторник съёмка в аптеке',
     'expect': {'respond', 'clarify'}, 'tasks': True},
)

UI_PATHS = {'video': 'C:/media/sample.mp4', 'image': 'C:/media/sample.jpg'}
CAPABILITIES = {'text': True, 'image_local_legacy': True, 'image_cloud_optional': True,
                'video_trim_ffmpeg': True, 'web_research': True, 'advanced_local_image_edit': False}


def _post(path, body, timeout):
    req = urllib.request.Request(OLLAMA + path, data=json.dumps(body).encode('utf-8'),
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode('utf-8') or '{}')


def installed():
    try:
        with urllib.request.urlopen(OLLAMA + '/api/tags', timeout=5) as resp:
            return {m.get('name', '') for m in json.loads(resp.read().decode('utf-8')).get('models', [])}
    except Exception:
        return None


def is_installed(model, names):
    names = names or set()
    return model in names or (':' not in model.split('/')[-1] and model + ':latest' in names)


def pull(model, timeout=3 * 3600):
    """Скачать модель через Ollama. Возвращает (ok, секунд, ошибка)."""
    started = time.time()
    try:
        result = _post('/api/pull', {'model': model, 'stream': False}, timeout)
        ok = str(result.get('status', '')).casefold() == 'success'
        return ok, round(time.time() - started), '' if ok else str(result)[:300]
    except Exception as exc:
        return False, round(time.time() - started), f'{type(exc).__name__}: {exc}'[:300]


def vram_mb(model):
    """Сколько видеопамяти и всего памяти занимает загруженная модель (по Ollama /api/ps)."""
    try:
        with urllib.request.urlopen(OLLAMA + '/api/ps', timeout=5) as resp:
            for m in json.loads(resp.read().decode('utf-8')).get('models', []):
                if m.get('name') == model or m.get('model') == model or str(m.get('name', '')).startswith(model):
                    return round(m.get('size_vram', 0) / 2**20), round(m.get('size', 0) / 2**20)
    except Exception:
        pass
    return None, None


def unload(model):
    try:
        _post('/api/generate', {'model': model, 'keep_alive': 0}, 60)
    except Exception:
        pass


def run_model(model, make_snapshot, project, *, cases=CASES, progress=None,
              understand=None, extract=None):
    """Прогнать все реплики на одной модели. make_snapshot(case) -> снимок диалога."""
    if understand is None:
        from dialogue_runtime import understand_dialogue as understand
    if extract is None:
        from task_extraction import extract_task_card as extract
    rows, vram = [], (None, None)
    for index, case in enumerate(cases, 1):
        if progress:
            progress(f'{model}: реплика {index} из {len(cases)}')
        row = {'text': case['text'], 'expect': sorted(case['expect'])}
        started = time.time()
        try:
            plan = understand(case['text'], make_snapshot(case), model=model)
            row['operation'] = plan.action['operation']
            row['ok'] = row['operation'] in case['expect']
        except Exception as exc:
            row['operation'] = None
            row['ok'] = False
            row['error'] = f'{type(exc).__name__}: {exc}'[:200]
        row['seconds'] = round(time.time() - started, 1)
        if index == 1:
            vram = vram_mb(model)
        if 'tasks' in case or 'rules' in case:
            started = time.time()
            try:
                card = extract(case['text'], project, model=model)
                tasks, rules = card.get('tasks') or [], card.get('requirements') or []
                row['tasks_found'] = [str(t.get('title') if isinstance(t, dict) else t)[:80] for t in tasks][:3]
                row['rules_found'] = [str(r.get('text') if isinstance(r, dict) else r)[:80] for r in rules][:3]
                good = True
                if 'tasks' in case:
                    good = good and bool(tasks) == case['tasks']
                if case.get('rules'):
                    good = good and bool(rules)
                row['extract_ok'] = good
            except Exception as exc:
                row['extract_ok'] = False
                row['extract_error'] = f'{type(exc).__name__}: {exc}'[:200]
            row['extract_seconds'] = round(time.time() - started, 1)
        rows.append(row)
    return {'model': model, 'rows': rows, 'vram_mb': vram[0], 'size_mb': vram[1], **summary(rows)}


def summary(rows):
    actions = [r for r in rows if 'ok' in r]
    clarify = [r for r in rows if r['expect'] == ['clarify'] or r['expect'] == ['clarify', 'revise_saved']]
    extracts = [r for r in rows if 'extract_ok' in r]
    times = sorted(r['seconds'] for r in rows if r.get('operation'))
    return {
        'actions_ok': sum(1 for r in actions if r['ok']), 'actions_total': len(actions),
        'clarify_ok': sum(1 for r in clarify if r['ok']), 'clarify_total': len(clarify),
        'extract_ok': sum(1 for r in extracts if r['extract_ok']), 'extract_total': len(extracts),
        'errors': sum(1 for r in rows if r.get('error')),
        'median_s': times[len(times) // 2] if times else None,
        'max_s': times[-1] if times else None,
    }


def score(result):
    """Итоговая оценка для сортировки: верные решения важнее скорости."""
    total = (result['actions_total'] + result['extract_total']) or 1
    quality = (result['actions_ok'] + result['extract_ok']) / total
    speed = 1.0 / (1.0 + (result['median_s'] or 999) / 10.0)
    return round(quality * 0.85 + speed * 0.15, 3)


def ranked(results):
    return sorted(results, key=lambda r: -score(r) if r.get('rows') else 1)
