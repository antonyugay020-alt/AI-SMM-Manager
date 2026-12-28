"""Задачи цепочкой (версия 1.3, решение Q35).

«Выполнить задачи» берёт отложенные задания проекта (раздел «Задачи», таблица assistant_tasks),
делит их на те, что ассистент делает сам (документы, подписи, обработка уже загруженных фото и
видео), и те, что остаются владельцу (съёмка, звонки, публикация), показывает одну карточку
с общей оценкой стоимости и выполняет свои задания по очереди обычным путём чата.

Платные шаги оплачиваются из одобренной оценки: если цена шага больше оценки этого шага более
чем в 1,5 раза (или шаг оценивался как бесплатный), программа спрашивает, как обычно; отказ
останавливает цепочку.

Верхняя часть модуля без Qt; очередь (`TaskChain`) повторяет устройство «Запуска проекта».
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

PRICE_MARGIN = 1.5
# 10 s of Kling 3.0 Omni Transformation at 720p ($0.076/s), the usual fragment of a Reels edit.
VIDEO_STEP_ESTIMATE_USD = 0.76
PHOTO_STEP_FALLBACK_USD = 0.05

DOCUMENT_SECTIONS = ('strategy', 'plans', 'calendar', 'analytics')

# What only the owner can do: shoot, call, meet, publish, buy, pay.
_OWNER = re.compile(
    r'\bсним\w*|\bсня\w*|\bснять\b|съ[её]мк|сфотограф|фотосесс|запиш\w*\s+(видео|ролик|голос)|позвон|созвон|'
    r'встрет|встреч|опубликов|выложи|выложить|запост|купи|купить|закаж|заказать|договор|согласу|оплат|'
    r'напечат|распечат|раздай|раздать|приглас|отправ\w*\s+(клиент|партн|поставщ)|ответ\w*\s+(клиент|подписчик)',
    re.IGNORECASE)
# What the assistant can do itself.
_SELF = re.compile(
    r'сдела|напиш|написа|состав|подготов|придума|обнов|продл|обработ|обреж|обрез|смонтир|подбер|подобра|'
    r'переведи|перевест|проанализ|собер|собра|предлож|оформ|переделай|перепиши|улучш|сократ|расшир|'
    r'кадрир|сделай\s+фото|цветокор|убер|удали\s+(фон|объект)|замени|субтитр|хэштег|хештег|подпис',
    re.IGNORECASE)
_DOCUMENT = re.compile(r'стратег|план|отч[её]т|анализ|аналитик|рубрик|бриф|текст|сценари|раскадров|'
                       r'подпис|хэштег|хештег|пост', re.IGNORECASE)
_MEDIA = re.compile(r'фото|снимок|картин|изображ|видео|ролик|reels|рилс|клип|сторис', re.IGNORECASE)
_VIDEO = re.compile(r'видео|ролик|reels|рилс|клип', re.IGNORECASE)
# Paid generative edits (Kie): restyle, add or replace, background. Colour, crop, trim stay local.
_PAID = re.compile(r'в\s+стил|фон\b|фона\b|фоне\b|замени|добав\w*\s+(на|в|объект|предмет|человек)|'
                   r'нейросет|сгенерир|акварел|мульт|аниме|ИИ[-\s]правк', re.IGNORECASE)


@dataclass(frozen=True)
class ChainTask:
    id: int
    title: str
    section: str
    details: str
    who: str            # 'self' or 'owner'
    kind: str           # 'document', 'photo', 'video', 'text'
    paid: bool
    estimate: float     # USD, 0 when free

    @property
    def message(self) -> str:
        details = ' '.join(self.details.split())
        return self.title if not details or details in self.title else f'{self.title}. {details}'


def who_does(task) -> str:
    """'owner' for work only a person can do, 'self' for work the assistant does itself."""
    text = f"{task.get('title') or ''} {task.get('details') or ''}"
    if _OWNER.search(text):
        return 'owner'
    # Media tasks without owner words are edits of files already in the project.
    if task.get('section') in DOCUMENT_SECTIONS + ('media',) or _SELF.search(text):
        return 'self'
    return 'owner'


def kind_of(task) -> str:
    text = f"{task.get('title') or ''} {task.get('details') or ''}"
    if task.get('section') in DOCUMENT_SECTIONS:
        return 'document'
    if _MEDIA.search(text) and not _DOCUMENT.search(text):
        return 'video' if _VIDEO.search(text) else 'photo'
    if task.get('section') == 'media' and _MEDIA.search(text):
        return 'video' if _VIDEO.search(text) else 'photo'
    if _DOCUMENT.search(text) or task.get('section') in ('tasks', 'other'):
        return 'document' if re.search(r'стратег|план|отч[её]т|бриф|рубрикатор|сценари|раскадров', text, re.I) else 'text'
    return 'text'


def _photo_price():
    try:
        import photo_tools as pt
        price = pt.kie_edit_price()
    except Exception:
        price = None
    return float(price) if price is not None else PHOTO_STEP_FALLBACK_USD


def estimate(kind, paid, provider='kie') -> float:
    """Expected price of one task on the current route."""
    from usage_ledger import estimate_document_cost
    if kind == 'document':
        return estimate_document_cost(provider, 1)
    if kind == 'photo':
        return round(_photo_price(), 2) if paid else 0.0
    if kind == 'video':
        return VIDEO_STEP_ESTIMATE_USD if paid else 0.0
    return 0.0   # a short answer in the chat: the local chat model, free


def plan_chain(tasks, *, provider='kie', local=False):
    """Split stored tasks into the assistant's and the owner's, with estimates (local mode: free text)."""
    mine, theirs = [], []
    for task in tasks:
        who = who_does(task)
        kind = kind_of(task)
        text = f"{task.get('title') or ''} {task.get('details') or ''}"
        paid = kind in ('photo', 'video') and bool(_PAID.search(text))
        cost = 0.0 if (local and kind == 'document') else estimate(kind, paid, provider)
        item = ChainTask(int(task['id']), str(task.get('title') or ''), str(task.get('section') or 'other'),
                         str(task.get('details') or ''), who, kind, paid, cost)
        (mine if who == 'self' else theirs).append(item)
    return mine, theirs


def total(tasks) -> float:
    return round(sum(t.estimate for t in tasks), 2)


def covered(step_estimate, price) -> bool:
    """A paid step goes without a question when it is within 1.5 × its own estimate."""
    try:
        price = float(price)
    except (TypeError, ValueError):
        return False
    return step_estimate > 0 and price <= step_estimate * PRICE_MARGIN + 1e-9


def card_text(mine, theirs, *, local=False, pending_consent=False) -> str:
    lines = [f'Ассистент выполнит по очереди ({len(mine)}):']
    for i, t in enumerate(mine, 1):
        price = f' — около ${t.estimate:.2f}' if t.estimate else ''
        lines.append(f'{i}. {t.title}{price}')
    if theirs:
        lines += ['', f'Остаются вам ({len(theirs)}): ' + '; '.join(t.title for t in theirs[:8])
                  + (' …' if len(theirs) > 8 else '')]
    lines.append('')
    if local:
        lines.append('Режим «Локально»: документы пишет модель на вашем ПК, бесплатно и медленнее.')
    cost = total(mine)
    lines.append(f'Оценка стоимости: около ${cost:.2f}.' if cost else 'Платных шагов не ожидается.')
    margin = f'{PRICE_MARGIN:g}'.replace('.', ',')
    lines.append(f'Если шаг выйдет дороже своей оценки больше чем в {margin} раза, программа '
                 'остановится и спросит.')
    if pending_consent:
        lines.append('Программа спросит разрешение на отправку данных проекта.')
    return '\n'.join(lines)


def turn_operation(workspace, turn_id):
    """The operation the dialogue chose for a turn (from its saved record), or None."""
    if not turn_id:
        return None
    path = Path(workspace) / 'drafts' / f'dialogue_turn_{turn_id}.json'
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    decision = data.get('decision') or {}
    return decision.get('operation') if isinstance(decision, dict) else None


def latest_turn(db, project_id):
    row = db.execute('SELECT dialogue_turn_id,state FROM ai_task_intake WHERE project_id=? '
                     'ORDER BY rowid DESC LIMIT 1', (project_id,)).fetchone()
    return (row[0], row[1]) if row else (None, None)


_RUN = re.compile(r'^\s*(выполни|сделай|запусти)\w*\s+(все\s+|мои\s+|отложенн\w+\s+)?(задач|задани)\w*\s*[.!]?\s*$',
                  re.IGNORECASE)
_STOP = re.compile(r'^\s*(останови|прекрати|отмени|стоп)\w*\s+(выполнение\s+)?(задач|задани|цепоч)\w*\s*[.!]?\s*$',
                   re.IGNORECASE)


def is_run_request(text) -> bool:
    return bool(_RUN.match(str(text or '')))


def is_stop_request(text) -> bool:
    return bool(_STOP.match(str(text or '')))


# --- Qt: карточка и очередь ---------------------------------------------------------

RUN, CANCEL = 'run', 'cancel'


def make_dialog(text, mine, parent=None):
    from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

    class ChainDialog(QDialog):
        def __init__(self):
            super().__init__(parent)
            self.setWindowTitle('Выполнить задачи')
            self.choice = CANCEL
            lay = QVBoxLayout(self)
            self.boxes = []
            head = QLabel('Отметьте задачи, которые ассистент выполнит по очереди:')
            head.setWordWrap(True)
            lay.addWidget(head)
            for t in mine:
                box = QCheckBox(t.title + (f' — около ${t.estimate:.2f}' if t.estimate else ''))
                box.setChecked(True)
                lay.addWidget(box)
                self.boxes.append((box, t))
            note = QLabel(text.split('\n\n', 1)[1] if '\n\n' in text else '')
            note.setWordWrap(True)
            lay.addWidget(note)
            row = QHBoxLayout()
            for label, choice in (('Выполнить', RUN), ('Не сейчас', CANCEL)):
                button = QPushButton(label)
                button.clicked.connect(lambda _=False, c=choice: self._finish(c))
                row.addWidget(button)
            lay.addLayout(row)

        def _finish(self, choice):
            self.choice = choice
            self.accept()

        def selected(self):
            return [t for box, t in self.boxes if box.isChecked()]

    return ChainDialog()


class TaskChain:
    """Runs the owner's stored tasks one by one through the ordinary chat path."""

    POLL_MS = 1500
    IDLE_POLLS = 4

    def __init__(self, studio):
        self.studio = studio
        self.project_id = None
        self.tasks = []
        self.index = 0
        self.turn_id = None
        self.waiting = None     # turn id after which the owner's answer is awaited
        self.idle = 0
        self.timer = None
        self.done = []
        self._sending = False

    @property
    def active(self):
        return self.project_id is not None

    @property
    def current(self):
        return self.tasks[self.index] if self.active and 0 <= self.index < len(self.tasks) else None

    def owns(self, turn_id):
        """The chain card already confirmed this turn: no second task card."""
        return self.active and turn_id is not None and turn_id == self.turn_id

    def covers(self, price) -> bool:
        """A paid step of the current task within its approved estimate."""
        task = self.current
        if task is None or self.turn_id is None:
            return False
        if covered(task.estimate, price):
            self.studio.append_chat('Система', f'Платный шаг задачи «{task.title}»: ${float(price):.2f} — '
                                    'в пределах одобренной оценки цепочки.')
            return True
        return False

    # --- entry points ---
    def intercept(self, message) -> bool:
        studio = self.studio
        if self.active and is_stop_request(message):
            studio.append_chat('Вы', message)
            studio.message.clear()
            self.stop('Выполнение задач остановлено по вашей просьбе. Невыполненные задачи остались в «Задачи».')
            return True
        if not is_run_request(message) or not getattr(studio, 'current_project', None):
            return False
        studio.append_chat('Вы', message)
        studio.message.clear()
        if self.active:
            studio.append_chat('Система', f'Задачи уже выполняются: {self.index + 1} из {len(self.tasks)}. '
                               'Остановить: «останови задачи».')
            return True
        self.offer(studio.current_project)
        return True

    def _mode(self, project_id):
        try:
            from ai_mode_panel import current_mode
            mode = current_mode(self.studio.db, project_id)
            return bool(mode.local), mode.code == 'pending'
        except Exception:
            return False, False

    def plan(self, project_id):
        from assistant_tasks import list_tasks
        from claude_route import billing_provider
        local, _pending = self._mode(project_id)
        return plan_chain(list_tasks(self.studio.db, project_id), provider=billing_provider(), local=local)

    def offer(self, project_id):
        studio = self.studio
        launcher = getattr(studio, 'launcher', None)
        if self.active or (launcher is not None and launcher.active):
            studio.append_chat('Система', 'Сейчас идёт другая цепочка заданий. Дождитесь её окончания.')
            return None
        mine, theirs = self.plan(project_id)
        if not mine:
            rest = ('Остаются вам: ' + '; '.join(t.title for t in theirs[:8]) + '.') if theirs else ''
            studio.append_chat('Система', 'В «Задачи» нет заданий, которые ассистент может выполнить сам. ' + rest)
            return None
        local, pending = self._mode(project_id)
        dialog = make_dialog(card_text(mine, theirs, local=local, pending_consent=pending), mine,
                             parent=self._parent())
        self._exec(dialog)
        chosen = dialog.selected()
        if dialog.choice == RUN and chosen:
            self.start(project_id, chosen)
        else:
            studio.append_chat('Система', 'Выполнение задач отложено. Их можно запустить из «Что дальше» '
                               'или фразой «выполни задачи».')
        return dialog.choice

    def _exec(self, dialog):
        dialog.exec()

    def start(self, project_id, tasks):
        if self.active or not tasks:
            return False
        self.project_id, self.tasks, self.index, self.done = project_id, list(tasks), 0, []
        self.turn_id, self.waiting, self.idle = None, None, 0
        self.studio.append_chat('Система', '▶ Выполняю задачи: ' + ' → '.join(t.title for t in self.tasks) + '.')
        self._start_timer()
        self._send_current()
        return True

    def _start_timer(self):
        if self.timer is not None:
            return
        try:
            from PySide6.QtCore import QObject, QTimer
            self.timer = QTimer(self.studio) if isinstance(self.studio, QObject) else QTimer()
            self.timer.timeout.connect(self.poll)
            self.timer.start(self.POLL_MS)
        except Exception:
            self.timer = None   # тесты вызывают poll() вручную

    def _set_status(self, task, status):
        from assistant_tasks import set_status
        set_status(self.studio.db, self.project_id, task.id, status)
        assistant = getattr(self.studio, 'assistant', None)
        if assistant is not None:
            try:
                assistant.sync_tasks_document(self.project_id)
            except Exception:
                pass

    def _send_current(self):
        studio = self.studio
        from project_operation_guard import project_operation_busy
        if project_operation_busy(studio) or studio.db.in_transaction:
            return False
        task = self.current
        self.idle = 0
        studio.last_task_error = ''   # a failure reported later belongs to this task
        self._set_status(task, 'doing')
        draft = studio.message.toPlainText()
        previous = getattr(studio, 'task_dialogue_turn_id', None)
        self._sending = True
        studio.message.setPlainText(task.message)
        studio._chat_display_override = f'▶ Задача {self.index + 1} из {len(self.tasks)}: {task.title}'
        try:
            studio.send_message()
        finally:
            self._sending = False
            studio._chat_display_override = None
        turn = getattr(studio, 'task_dialogue_turn_id', None)
        studio.message.setPlainText(draft if draft != task.message else '')
        if turn and turn != previous:
            self.turn_id = turn
            return True
        self.turn_id = None
        return False

    def _operation(self, turn_id):
        try:
            workspace = self.studio.core.workspace(self.project_id)
        except Exception:
            return None
        return turn_operation(workspace, turn_id)

    def poll(self):
        if not self.active:
            return
        studio = self.studio
        if studio.current_project != self.project_id:
            self.stop('Выполнение задач остановлено: выбран другой проект. Невыполненные задачи остались в «Задачи».')
            return
        from project_operation_guard import project_operation_busy
        if project_operation_busy(studio) or studio.db.in_transaction:
            return
        if self.turn_id is None:
            self._send_current()
            return
        from project_launch import turn_state
        if self.waiting is not None:
            turn, state = latest_turn(studio.db, self.project_id)
            if turn in (None, self.waiting) or state in ('received', 'resolving'):
                return
            if state == 'failed':
                self._failed()
                return
            if self._operation(turn) == 'clarify':
                self.waiting = turn
                return
            self._done()
            return
        state = turn_state(studio.db, self.project_id, self.turn_id)
        if state in ('received', 'resolving'):
            self.idle += 1
            if self.idle < self.IDLE_POLLS:
                return
            state = 'failed'
        self.idle = 0
        if state == 'failed':
            self._failed()
            return
        if state != 'resolved':
            return
        if self._operation(self.turn_id) == 'clarify':
            self.waiting = self.turn_id
            studio.append_chat('Система', f'Задача «{self.current.title}» ждёт вашего ответа: ответьте ассистенту '
                               'в чате, и выполнение продолжится. Остановить: «останови задачи».')
            return
        self._done()

    def _done(self):
        task = self.current
        self._set_status(task, 'done')
        self.done.append(task)
        self.studio.append_chat('Система', f'✅ Задача выполнена: {task.title}.')
        self.index += 1
        self.turn_id, self.waiting = None, None
        if self.index >= len(self.tasks):
            self._finish(f'▶ Задачи выполнены: {len(self.done)} из {len(self.tasks)}.')
            return
        self._send_current()

    def _failed(self):
        task = self.current
        self._set_status(task, 'todo')
        error = getattr(self.studio, 'last_task_error', '') or ''
        why = f' Причина: {error}' if error else ''
        self.stop(f'Задача «{task.title}» не выполнена, выполнение остановлено.{why} '
                  'Она и оставшиеся задачи остались в «Задачи».')

    def stop(self, reason):
        if not self.active:
            return
        task = self.current
        if task is not None and self.turn_id is not None and task not in self.done:
            try:
                from assistant_tasks import list_tasks
                still = {t['id'] for t in list_tasks(self.studio.db, self.project_id, status='doing')}
                if task.id in still:
                    self._set_status(task, 'todo')
            except Exception:
                pass
        self._finish(reason)

    def _finish(self, text):
        self.studio.append_chat('Система', text)
        self.project_id, self.tasks, self.index, self.turn_id, self.waiting = None, [], 0, None, None
        if self.timer is not None:
            self.timer.stop()
            self.timer = None
        refresh = getattr(getattr(self.studio, 'management', None), 'refresh', None)
        if callable(refresh):
            try:
                refresh()
            except Exception:
                pass

    def _parent(self):
        try:
            from PySide6.QtCore import QObject
            return self.studio if isinstance(self.studio, QObject) else None
        except Exception:
            return None
