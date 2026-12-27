"""«Запуск проекта»: стартовый комплект одной командой (rc2).

Владелец создаёт проект или пишет «запусти ведение проекта». Ассистент
показывает карточку стартового комплекта (стратегия → план запуска с
блок-схемой → контент-план на неделю → задачи на съёмки с раскадровкой) и после
«Выполнить всё» делает документы по очереди обычным путём чата: каждый шаг —
отдельное поручение с той же проверкой качества и связями документов (Q21).
Без подтверждения ничего не запускается (Q20).

Логика шагов Qt-free; окно и таймер — в нижней части модуля.
"""
from __future__ import annotations

import re
import time
import unicodedata
from dataclasses import dataclass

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
STEP_KEYS = tuple(step[0] for step in STEPS)
SECTION_TITLES = {'strategy': 'Стратегии', 'plans': 'Планы и схемы', 'calendar': 'Контент-планы',
                  'tasks': 'Задачи'}
TASKS_DOCUMENT_TITLE = 'Задания из разговора'  # служебный документ раздела «Задачи»

_TRIGGERS = (
    r'\bзапуст(?:и|ите|им|ить|ишь)\s+(?:\w+\s+){0,2}(?:ведени\w*|проект\w*|аккаунт\w*)',
    r'(?:начн|нача|старту)\w*\s+(?:\w+\s+){0,2}(?:ведени\w*|вести\s+проект\w*)',
    r'(?:(?:сделай|подготовь|создай)\w*\s+)?стартов\w*\s+(?:комплект|набор|пакет)\w*',
    r'(?:сделай|подготовь|создай)\s+вс[её]\s+(?:необходимое\s+|нужное\s+)?(?:для\s+(?:старта|запуска)\w*'
    r'(?:\s+проекта)?|необходимое|нужное)',
)


def is_service_outage(error) -> bool:
    """A provider-side failure (HTTP 429/5xx, timeout) that is worth waiting out."""
    text = str(error or '')
    return bool(re.search(r'HTTP (429|5\d\d)\b', text)) or 'timed out' in text or 'таймаут' in text.casefold()


_MALFORMED_ANSWER = re.compile(
    r'Invalid control character|Expecting (?:value|property name|\',\' delimiter|\':\' delimiter)|'
    r'Unterminated string|Extra data|ответ без текста|Нет объекта|не соответствуют полям контракта', re.I)


def is_malformed_answer(error) -> bool:
    """The model answered, but the answer could not be read (broken JSON, empty text).

    1.1-rc4 (owner run 25.12.2026): one such answer stopped the whole launch.
    A new request usually comes back intact, so the step is retried once.
    """
    return bool(_MALFORMED_ANSWER.search(str(error or '')))


def _normal(text):
    raw = unicodedata.normalize('NFKC', str(text or '')).replace('ё', 'е').replace('Ё', 'Е')
    return ' '.join(raw.casefold().split())


def launch_phrase(text):
    """Return the matched launch phrase, or '' when the message is something else."""
    s = _normal(text)
    if not s or s.endswith('?') and not re.search(r'\b(?:сделай|запусти|начни)\b', s):
        return ''  # вопрос «как запустить проект?» — это разговор, а не поручение
    found = [m.group(0) for m in (re.search(p, s) for p in _TRIGGERS) if m]
    return max(found, key=len) if found else ''


def is_launch_request(text) -> bool:
    return bool(launch_phrase(text))


def is_stop_request(text) -> bool:
    return bool(re.search(r'(?:останов|отмен|прекрат|стоп)\w*\s+(?:\w+\s+)?запуск', _normal(text)))


def wishes_from(text):
    """Owner's extra wishes: the message without the launch phrase itself."""
    phrase = launch_phrase(text)
    s = _normal(text)
    if phrase:
        s = s.replace(phrase, ' ', 1)
    s = re.sub(r'^[\s,.;:!—–-]*(?:(?:пожалуйста|давай|и)[\s,.;:!—–-]+)*', '', s)
    s = s.strip(' ,.;:!—–-')
    return s if len(s) > 3 else ''


def existing_kinds(db, project_id):
    rows = db.execute('SELECT kind,title FROM manager_documents WHERE project_id=?', (project_id,))
    return {kind for kind, title in rows if not (kind == 'tasks' and title == TASKS_DOCUMENT_TITLE)}


def needs_launch(db, project_id) -> bool:
    """A project without a strategy, a plan and a content plan is not started yet."""
    return not ({'strategy', 'plans', 'calendar'} & existing_kinds(db, project_id))


def suggested_keys(db, project_id):
    """Steps whose documents the project does not have yet (all of them for a new project)."""
    have = existing_kinds(db, project_id)
    keys = tuple(key for key in STEP_KEYS if key not in have)
    return keys or STEP_KEYS


@dataclass
class LaunchStep:
    key: str
    title: str
    kind: str
    message: str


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


def build_steps(keys, wishes=''):
    chosen = [s for s in STEPS if s[0] in set(keys or ())]
    extra = ' '.join(str(wishes or '').split())
    out = []
    for key, title, kind, message in chosen:
        text = message + (f'\nПожелания владельца: {extra}' if extra else '')
        out.append(LaunchStep(key, title, kind, text))
    return out


def documents_of(db, project_id, kind):
    """{id: updated_at} for a kind — the 'before' snapshot of a step."""
    return {doc_id: updated for doc_id, title, updated in db.execute(
        'SELECT id,title,updated_at FROM manager_documents WHERE project_id=? AND kind=?',
        (project_id, kind)) if not (kind == 'tasks' and title == TASKS_DOCUMENT_TITLE)}


def produced(db, project_id, kind, before):
    """Id of a document of this kind that appeared or changed since `before`, else None."""
    for doc_id, updated in documents_of(db, project_id, kind).items():
        if before.get(doc_id) != updated:
            return doc_id
    return None


def turn_state(db, project_id, turn_id):
    row = db.execute('SELECT state FROM ai_task_intake WHERE project_id=? AND dialogue_turn_id=?',
                     (project_id, turn_id)).fetchone()
    return row[0] if row else None


def estimate_text(db, project_id, count, environ=None):
    """A short cost line for the launch card (with a warning for the local mode)."""
    try:
        from ai_mode_panel import current_mode, local_warning
        from assistant_cloud import AUTHOR_MODEL
        from usage_ledger import estimate_prompt_cost
        mode = current_mode(db, project_id, environ)
    except Exception:
        return ''
    if mode.local:
        return local_warning(mode)
    # Автор + до двух кругов проверки: грубая оценка «сверху».
    from claude_route import billing_provider
    per_step = estimate_prompt_cost(billing_provider(environ), AUTHOR_MODEL.split('/', 1)[1], 12000, 6000) * 2
    note = ' Программа спросит разрешение на отправку данных проекта.' if mode.code == 'pending' else ''
    return f'Оценка стоимости Claude: около ${per_step * count:.2f} за {count} док.' + note


# --- Qt: карточка и очередь шагов -------------------------------------------------

RUN, SAVE, CANCEL = 'run', 'save', 'cancel'


def _qt():
    from PySide6.QtCore import QObject, QTimer
    from PySide6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QLabel, QLineEdit,
                                   QPushButton, QVBoxLayout)
    return QObject, QTimer, QCheckBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout


def make_dialog(project_name, keys, wishes, cost_text, parent=None):
    _, _, QCheckBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout = _qt()

    class LaunchDialog(QDialog):
        def __init__(self):
            super().__init__(parent)
            self.setWindowTitle('Запуск проекта')
            self.choice = CANCEL
            lay = QVBoxLayout(self)
            head = QLabel(f'🚀 Стартовый комплект для «{project_name}».\n'
                          'Документы делаются по очереди, каждый опирается на предыдущий и '
                          'связывается с ним.')
            head.setWordWrap(True)
            lay.addWidget(head)
            self.boxes = []
            for index, (key, title, kind, _message) in enumerate(STEPS, 1):
                box = QCheckBox(f'{index}. {title} → {SECTION_TITLES[kind]}')
                box.setChecked(key in keys)
                box.setObjectName('launch_' + key)
                lay.addWidget(box)
                self.boxes.append((box, key))
            lay.addWidget(QLabel('Пожелания ко всему комплекту (необязательно):'))
            self.wishes = QLineEdit(wishes)
            self.wishes.setPlaceholderText('например: упор на доставку, без медицинских обещаний')
            lay.addWidget(self.wishes)
            if cost_text:
                cost = QLabel(cost_text)
                cost.setWordWrap(True)
                lay.addWidget(cost)
            row = QHBoxLayout()
            for text, choice in (('Выполнить всё', RUN), ('Только сохранить в Задачи', SAVE), ('Не сейчас', CANCEL)):
                button = QPushButton(text)
                button.clicked.connect(lambda _=False, c=choice: self._finish(c))
                row.addWidget(button)
            lay.addLayout(row)

        def _finish(self, choice):
            self.choice = choice
            self.accept()

        def selected_keys(self):
            return tuple(key for box, key in self.boxes if box.isChecked())

        def wishes_text(self):
            return self.wishes.text().strip()

    return LaunchDialog()


class ProjectLauncher:
    """Runs the launch steps one by one through the ordinary chat path."""

    POLL_MS = 1500
    IDLE_POLLS = 4  # шаг «в работе», но в окне ничего не выполняется ≈ 6 с: исполнение оборвалось
    OUTAGE_RETRY_S = 180  # сбой облачного сервиса: шаг повторяется один раз через 3 минуты
    OUTAGE_RETRIES = 1
    MALFORMED_RETRY_S = 10  # испорченный ответ модели: шаг повторяется один раз почти сразу

    def __init__(self, studio):
        self.studio = studio
        self.project_id = None
        self.steps = []
        self.index = 0
        self.turn_id = None
        self.before = {}
        self.waiting = False  # ассистент задал уточняющий вопрос; ждём документ
        self.done = []
        self.idle = 0
        self.timer = None
        self._offered = set()
        self.retry_at = None
        self.retries = {}

    # --- state ---
    @property
    def active(self):
        return self.project_id is not None

    def owns(self, turn_id):
        """The launch card already confirmed this turn: no second task card."""
        return self.active and turn_id is not None and turn_id == self.turn_id

    def pin_plan(self, plan):
        """A launch step always makes exactly its own document.

        The step text is written by the program, so its result is known in advance. The local
        chat model sometimes read «стратегия на 3 месяца» as a whole bundle with a 36-post
        calendar (owner run 1.2-rc1), which then ran out of time. The step pins the action.
        """
        if not self.owns(getattr(plan, 'turn_id', None)) or not 0 <= self.index < len(self.steps):
            return plan
        action = dict(plan.action)
        kind = self.steps[self.index].kind
        if action.get('operation') == 'create_text' and action.get('artifact_kind') == kind:
            return plan
        if action.get('operation') not in ('create_text', 'create_bundle', 'respond', 'clarify'):
            return plan
        import dataclasses
        change = {'field': 'operation', 'from': [action.get('operation'), action.get('artifact_kind')],
                  'to': ['create_text', kind], 'basis': 'project_launch_step'}
        action.update(operation='create_text', artifact_kind=kind, schedule=None, requested_media=False,
                      target_ids=[], source_id='current', control_scope='none')
        return dataclasses.replace(plan, action=action, normalizations=tuple(plan.normalizations) + (change,))

    # --- entry points ---
    def intercept(self, message) -> bool:
        """send_message hook: True when the message was a launch command handled here."""
        studio = self.studio
        if self.active and is_stop_request(message):
            studio.append_chat('Вы', message)
            studio.message.clear()
            self.stop('Запуск проекта остановлен по вашей просьбе. Оставшиеся шаги сохранены в «Задачи».',
                      save_rest=True)
            return True
        if self.active and is_launch_request(message):
            studio.append_chat('Вы', message)
            studio.message.clear()
            studio.append_chat('Система', f'Запуск проекта уже идёт: шаг {self.index + 1} из {len(self.steps)} '
                               f'«{self.steps[self.index].title}». Прервать: «останови запуск».')
            return True
        if self.active or not getattr(studio, 'current_project', None) or not is_launch_request(message):
            return False
        studio.append_chat('Вы', message)
        studio.message.clear()
        self.offer(studio.current_project, wishes=wishes_from(message), force=True)
        return True

    def offer(self, project_id, *, wishes='', force=False):
        """Show the launch card; without `force` only once per new empty project."""
        studio = self.studio
        if self.active or not project_id or project_id != getattr(studio, 'current_project', None):
            return None
        if not force and (project_id in self._offered or not needs_launch(studio.db, project_id)):
            return None
        self._offered.add(project_id)
        row = studio.db.execute('SELECT name FROM projects WHERE id=?', (project_id,)).fetchone()
        keys = suggested_keys(studio.db, project_id)
        dialog = make_dialog(row[0] if row else project_id, keys, wishes,
                             estimate_text(studio.db, project_id, len(keys)), parent=self._parent())
        self._exec(dialog)
        choice = dialog.choice
        chosen = dialog.selected_keys()
        if choice == RUN and chosen:
            self.start(project_id, build_steps(chosen, dialog.wishes_text()))
        elif choice == SAVE and chosen:
            self._save_to_tasks(project_id, build_steps(chosen, dialog.wishes_text()))
            studio.append_chat('Система', f'Стартовый комплект сохранён в «Задачи»: {len(chosen)}.')
        elif force:
            studio.append_chat('Система', 'Запуск проекта отложен. Его можно начать с главной '
                               '(«Что дальше») или фразой «запусти ведение проекта».')
        return choice

    def _exec(self, dialog):
        dialog.exec()

    def start(self, project_id, steps):
        if self.active or not steps:
            return False
        self.project_id, self.steps, self.index, self.done = project_id, list(steps), 0, []
        self.turn_id, self.waiting = None, False
        self._close_saved_tasks(project_id)
        titles = ' → '.join(step.title for step in self.steps)
        self.studio.append_chat('Система', f'🚀 Запуск проекта: {titles}.')
        self._start_timer()
        self._send_current()
        return True

    # --- the queue ---
    def _start_timer(self):
        if self.timer is not None:
            return
        try:
            _, QTimer, *_rest = _qt()
            self.timer = QTimer(self.studio) if self._is_qobject(self.studio) else QTimer()
            self.timer.timeout.connect(self.poll)
            self.timer.start(self.POLL_MS)
        except Exception:
            self.timer = None  # тесты вызывают poll() вручную

    @staticmethod
    def _is_qobject(obj):
        try:
            from PySide6.QtCore import QObject
            return isinstance(obj, QObject)
        except Exception:
            return False

    def _send_current(self):
        """Send the current step through the ordinary chat path once nothing else runs."""
        studio = self.studio
        from project_operation_guard import project_operation_busy
        if project_operation_busy(studio) or studio.db.in_transaction:
            return False  # повторим на следующем тике
        step = self.steps[self.index]
        self.before = documents_of(studio.db, self.project_id, step.kind)
        self.idle = 0
        draft = studio.message.toPlainText()
        studio.append_chat('Система', f'🚀 Шаг {self.index + 1} из {len(self.steps)}: {step.title}.')
        previous = getattr(studio, 'task_dialogue_turn_id', None)
        self._sending = True
        studio.message.setPlainText(step.message)
        # 1.3: the chat shows one short line, not the long instruction the program writes.
        studio._chat_display_override = f'🚀 Запуск проекта, шаг {self.index + 1} из {len(self.steps)}: {step.title}'
        try:
            studio.send_message()
        finally:
            self._sending = False
            studio._chat_display_override = None
        turn = getattr(studio, 'task_dialogue_turn_id', None)
        if turn and turn != previous:
            self.turn_id = turn
            if draft and draft != step.message:
                studio.message.setPlainText(draft)
            return True
        studio.message.setPlainText(draft)
        self.turn_id = None
        return False

    def poll(self):
        if not self.active:
            return
        studio = self.studio
        if studio.current_project != self.project_id:
            self.stop('Запуск проекта остановлен: выбран другой проект. Оставшиеся шаги сохранены в «Задачи».',
                      save_rest=True)
            return
        from project_operation_guard import project_operation_busy
        if project_operation_busy(studio) or studio.db.in_transaction:
            return
        if self.retry_at is not None:
            if time.monotonic() < self.retry_at:
                return
            self.retry_at = None
        if self.turn_id is None:
            self._send_current()
            return
        step = self.steps[self.index]
        doc_id = produced(studio.db, self.project_id, step.kind, self.before)
        if doc_id:
            self._step_done(step, doc_id)
            return
        state = turn_state(studio.db, self.project_id, self.turn_id)
        if state in ('received', 'resolving'):
            # Окно свободно, а поручение так и не закрыто: исполнение завершилось ошибкой.
            self.idle += 1
            if self.idle < self.IDLE_POLLS:
                return
            state = 'failed'
        self.idle = 0
        if state == 'failed':
            error = getattr(studio, 'last_task_error', '')
            malformed = is_malformed_answer(error)
            if ((is_service_outage(error) or malformed)
                    and self.retries.get(self.index, 0) < self.OUTAGE_RETRIES):
                self.retries[self.index] = self.retries.get(self.index, 0) + 1
                self.turn_id = None
                if malformed:
                    self.retry_at = time.monotonic() + self.MALFORMED_RETRY_S
                    studio.append_chat('Система', f'Модель вернула ответ, который не удалось прочитать. '
                                       f'Шаг «{step.title}» будет повторён через {self.MALFORMED_RETRY_S} с. '
                                       'Остановить: «останови запуск».')
                    return
                self.retry_at = time.monotonic() + self.OUTAGE_RETRY_S
                studio.append_chat('Система', f'Облачный сервис временно недоступен. Шаг «{step.title}» '
                                   f'будет повторён через {self.OUTAGE_RETRY_S // 60} мин. '
                                   'Остановить: «останови запуск».')
                return
            self.stop(f'Шаг «{step.title}» не выполнен. Запуск остановлен, этот и оставшиеся шаги '
                      'сохранены в «Задачи» — их можно отправить в чат позже.', save_rest=True)
            return
        # resolved без документа: ассистент ответил или задал уточняющий вопрос.
        if not self.waiting:
            self.waiting = True
            studio.append_chat('Система', f'Шаг «{step.title}» ждёт вашего ответа: ответьте ассистенту в чате, '
                               'и запуск продолжится, когда документ будет готов. Остановить: «останови запуск».')

    def _step_done(self, step, doc_id):
        self.done.append((step, doc_id))
        self.waiting = False
        self.studio.append_chat('Система', f'✅ Готово: {step.title}.')
        self.index += 1
        self.turn_id = None
        if self.index >= len(self.steps):
            titles = ', '.join(s.title for s, _ in self.done)
            self._finish(f'🚀 Запуск проекта завершён: {titles}. Документы связаны: если изменить '
                         'стратегию, зависимые документы будут помечены «⚠ устарел».')
            return
        self._send_current()

    def stop(self, reason, *, save_rest=False):
        if not self.active:
            return
        project_id = self.project_id
        rest = self.steps[self.index:]
        if save_rest and rest:
            self._save_to_tasks(project_id, rest)
        self._finish(reason)

    def _finish(self, text):
        self.studio.append_chat('Система', text)
        self.project_id, self.steps, self.index, self.turn_id = None, [], 0, None
        self.before, self.waiting = {}, False
        self.retry_at, self.retries = None, {}
        if self.timer is not None:
            self.timer.stop()
            self.timer = None
        refresh = getattr(getattr(self.studio, 'management', None), 'refresh', None)
        if callable(refresh):
            try:
                refresh()
            except Exception:
                pass

    def _close_saved_tasks(self, project_id):
        """Steps saved earlier with «Только сохранить в Задачи» are being run now: no duplicates."""
        from assistant_tasks import list_tasks, set_status
        titles = {step.title for step in self.steps}
        studio = self.studio
        closed = 0
        for task in list_tasks(studio.db, project_id):
            if task['title'] in titles:
                row = studio.db.execute('SELECT source_turn FROM assistant_tasks WHERE id=?', (task['id'],)).fetchone()
                if row and row[0] == 'project_launch':
                    set_status(studio.db, project_id, task['id'], 'done')
                    closed += 1
        if closed:
            assistant = getattr(studio, 'assistant', None)
            if assistant is not None:
                assistant.sync_tasks_document(project_id)

    def _save_to_tasks(self, project_id, steps):
        from assistant_tasks import add_tasks
        studio = self.studio
        add_tasks(studio.db, project_id, [{'title': s.title, 'section': s.kind, 'details': s.message}
                                          for s in steps], source_turn='project_launch')
        assistant = getattr(studio, 'assistant', None)
        if assistant is not None:
            assistant.sync_tasks_document(project_id)

    def _parent(self):
        return self.studio if self._is_qobject(self.studio) else None

