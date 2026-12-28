"""Связка ассистента с окном программы (этап 3).

Studio вызывает отсюда три точки: выбор моделей для реплики, карточку заданий
перед выполнением и поиск в сети. Вся работа с данными — в Qt-free модулях.
"""
from __future__ import annotations

EXECUTING = ('create_bundle', 'create_text', 'revise_saved', 'research')
NO_CARD = ('inspect', 'cancel_pending', 'open_document', 'rename_document', 'project_control',
           'resume', 'answer_clarification')


def should_extract(operation, models) -> bool:
    """Extraction costs a model call: cloud turns always, local turns only for new work."""
    if operation in NO_CARD or not models:
        return False
    return bool(models.get('cloud')) or operation in EXECUTING


def run_extraction(message, snapshot, plan, models):
    """Called in DialogueWorker; never raises — a failed card is reported, not fatal."""
    if not should_extract(plan.action['operation'], models):
        return None
    rules = list(models.get('rules') or [])  # read on the UI thread before the worker starts
    try:
        from task_extraction import extract_task_card
        return extract_task_card(message, snapshot.get('project') or {}, model=models.get('task_extractor') or models['extractor'], rules=rules)
    except Exception as exc:
        return {'tasks': [], 'requirements': [], 'error': str(exc)[:300]}


def task_without_model(utterance, *, failed):
    """The single task to save when the chat model failed on «добавь задачу …»; otherwise None."""
    if not failed:
        return None
    from task_extraction import is_single_task_request, task_from_utterance
    return task_from_utterance(utterance) if is_single_task_request(utterance) else None


class AssistantController:
    def __init__(self, studio):
        self.studio = studio
        self.research_worker = None

    # --- before the turn ---
    def models_for_turn(self, project_id):
        from assistant_cloud import assistant_models, consent_needed, set_cloud_consent
        studio = self.studio
        if consent_needed(studio.db, project_id):
            from assistant_ui import ask_cloud_consent
            name = studio.db.execute('SELECT name FROM projects WHERE id=?', (project_id,)).fetchone()
            set_cloud_consent(studio.db, project_id, ask_cloud_consent(studio, name[0] if name else project_id))
            mode = getattr(studio, 'ai_mode', None)
            if mode is not None:
                mode.refresh()
        models = assistant_models(studio.db, project_id)
        models['rules'] = self.rules_for(project_id)
        return models

    def rules_for(self, project_id):
        from project_rules import list_rules
        return [r['text'] for r in list_rules(self.studio.db, project_id)]

    # --- after the plan, before execution ---
    def card_gate(self, plan, card, models) -> bool:
        """Return True to continue with the plan, False when the turn is settled here."""
        from task_extraction import card_needs_confirmation
        launcher = getattr(self.studio, 'launcher', None)
        if launcher is not None and launcher.owns(plan.turn_id):
            return True  # шаг «Запуска проекта» уже подтверждён карточкой комплекта
        chain = getattr(self.studio, 'task_chain', None)
        if chain is not None and chain.owns(plan.turn_id):
            return True  # задача цепочки уже подтверждена карточкой «Выполнить задачи»
        op = plan.action['operation']
        from task_extraction import asks_to_add_tasks, task_from_utterance, is_single_task_request
        if (op == 'create_text' and plan.action.get('artifact_kind') == 'tasks'
                and is_single_task_request(plan.utterance)):
            # Owner run 1.2-rc6: «Добавь задачу снять сторис…» was planned as a new tasks
            # document; the cloud rewrote the whole document (paid) and the task itself was
            # never added. One task is a list entry, not a document to write.
            op = 'respond'
        add_request = (op not in EXECUTING and op not in NO_CARD
                       and op not in ('image_edit', 'video_trim', 'video_edit')
                       and asks_to_add_tasks(plan.utterance))
        if add_request and not (card or {}).get('tasks'):
            # The card model returned nothing (local mode in the owner 1.1.1-rc1 run) and the
            # dialogue model answered «Задача добавлена» with nothing saved: take the task
            # from the words themselves.
            task = task_from_utterance(plan.utterance)
            if task is not None:
                card = dict(card or {}, tasks=[task], requirements=list((card or {}).get('requirements') or []))
                card.pop('error', None)
        if card is None or op in NO_CARD or not card_needs_confirmation(card, op, plan.utterance):
            return True
        if card.get('error') and not card.get('tasks') and not card.get('requirements') and op not in EXECUTING:
            return True
        executes = op in EXECUTING or op in ('image_edit', 'video_trim', 'video_edit')
        from assistant_ui import EDIT, RUN, SAVE, TaskCardDialog
        tasks = list(card.get('tasks') or [])
        cost = ''
        if models and models.get('cloud') and executes:
            from usage_ledger import estimate_document_cost
            from claude_route import billing_provider
            # Measured price of a written and reviewed document; a bundle is two documents.
            estimate = estimate_document_cost(billing_provider(), 2 if op == 'create_bundle' else 1)
            cost = f'Оценка стоимости: около ${estimate:.2f}' + (' + поиск в сети' if op == 'research' else '')
        dialog = TaskCardDialog(card, executes=executes, primary_title=tasks[0]['title'] if tasks else '',
                                cost_text=cost, parent=self._parent())
        dialog.exec()
        choice = dialog.choice
        studio = self.studio
        project_id, turn_id = plan.project_id, plan.turn_id
        from project_rules import add_rules
        from assistant_tasks import add_tasks
        saved_rules = add_rules(studio.db, project_id, dialog.selected_requirements(), source_turn=turn_id) \
            if choice in (RUN, SAVE) else []
        selected = dialog.selected_tasks()
        if not executes:
            saved = False
            if choice in (RUN, SAVE) and selected:
                # «Сохранить отмеченное» on a plain answer: the tasks were dropped before 1.1.1.
                # SAVE counts too (owner 1.1.1-rc2 run: the voice step chose «save» and lost the task).
                add_tasks(studio.db, project_id, selected, source_turn=turn_id)
                self.sync_tasks_document(project_id)
                saved = True
            if add_request:
                # The program, not the model, reports what was saved.
                if saved:
                    reply = 'Сохранено в «Задачи»: ' + '; '.join(t['title'] for t in selected) + '.'
                else:
                    reply = 'Задача не сохранена.'
                if saved_rules:
                    reply += ' В правилах проекта: ' + '; '.join(saved_rules) + '.'
                self._settle(plan, reply, status='saved_to_tasks' if saved else 'not_saved')
                return False
            if saved:
                studio.append_chat('Система', f'Сохранено в «Задачи»: {len(selected)}.')
            if saved_rules:
                studio.append_chat('Система', 'Сохранено в правилах проекта: ' + '; '.join(saved_rules))
            # The answer that follows was written before the save: it must not deny it.
            studio._card_saved_turn = turn_id if (saved or saved_rules) else None
            return True
        if choice == RUN:
            rest = selected[1:] if selected and tasks and selected[0] == tasks[0] else selected
            if rest:
                add_tasks(studio.db, project_id, rest, source_turn=turn_id)
                self.sync_tasks_document(project_id)
                studio.append_chat('Система', f'Сохранено в «Задачи»: {len(rest)}.')
            if saved_rules:
                studio.append_chat('Система', 'Сохранено в правилах проекта: ' + '; '.join(saved_rules))
            return True
        if choice == SAVE:
            add_tasks(studio.db, project_id, selected, source_turn=turn_id)
            self.sync_tasks_document(project_id)
            reply = f'Сохранено в «Задачи»: {len(selected)}.'
            if saved_rules:
                reply += ' В правилах проекта: ' + '; '.join(saved_rules) + '.'
            self._settle(plan, reply, status='saved_to_tasks')
            return False
        # EDIT: nothing runs; the text goes back to the composer.
        studio.message.setPlainText(plan.utterance)
        self._settle(plan, 'Поручение не запущено. Текст возвращён в поле ввода: исправьте и отправьте снова.',
                     status='returned_for_edit')
        return False

    def _parent(self):
        from PySide6.QtWidgets import QWidget
        return self.studio if isinstance(self.studio, QWidget) else None

    def _settle(self, plan, reply, *, status):
        studio = self.studio
        studio._dialogue_reply(reply, complete_turn=True)
        studio._record_dialogue_projection(studio.core.workspace(plan.project_id), plan.turn_id,
                                           status=status, side_effects=False)
        studio.ai_status.setText('Готов')

    def save_task_without_model(self, project_id, turn_id, task):
        """«Добавь задачу …» when the chat model did not answer: the owner's words are the task."""
        from assistant_tasks import add_tasks
        studio = self.studio
        add_tasks(studio.db, project_id, [task], source_turn=turn_id)
        self.sync_tasks_document(project_id)
        studio._dialogue_reply('Сохранено в «Задачи»: ' + task['title'] + '. (Модель чата не ответила вовремя, '
                               'поэтому задача записана дословно по вашей фразе.)', complete_turn=True)
        studio._record_dialogue_projection(studio.core.workspace(project_id), turn_id,
                                           status='saved_to_tasks_without_model', side_effects=False)
        studio.ai_status.setText('Готов')

    def sync_tasks_document(self, project_id):
        from assistant_tasks import sync_document
        studio = self.studio
        try:
            sync_document(studio.core, studio.db, studio._export_document_files, project_id, _now())
            if project_id == studio.current_project:
                studio.load_manager_documents()
        except Exception as exc:
            studio.append_chat('Система', 'Задания сохранены, но документ «Задачи» не обновлён: ' + str(exc))

    # --- web research ---
    def start_research(self, plan, models):
        from assistant_ui import ResearchWorker
        studio = self.studio
        project = plan.snapshot.get('project') or {}
        worker = ResearchWorker(plan.utterance, project, model=models.get('research') or 'claude-sonnet-5-5',
                                rules=self.rules_for(plan.project_id))
        self.research_worker = worker
        studio.task_worker = worker
        worker.done.connect(lambda result, p=plan: self._research_done(p, result))
        worker.failed.connect(lambda error, p=plan: self._research_failed(p, error))
        studio._track_background(worker)
        studio.send_button.setEnabled(False)
        studio.ai_status.setText('Ищу в сети примеры и практики…')
        worker.start()

    def _release(self):
        studio = self.studio
        self.research_worker = None
        studio.task_worker = None
        studio.send_button.setEnabled(True)

    def _research_done(self, plan, result):
        from assistant_research import format_reply
        studio = self.studio
        self._release()
        try:
            studio._dialogue_reply(format_reply(result), complete_turn=True)
            studio._record_dialogue_projection(studio.core.workspace(plan.project_id), plan.turn_id,
                                               status='research_answered', sources=len(result.get('sources') or []))
            studio.ai_status.setText('Готов')
        except Exception as exc:
            self._research_failed(plan, str(exc))

    def _research_failed(self, plan, error):
        studio = self.studio
        self._release()
        studio._fail_dialogue_intake(plan.project_id, plan.turn_id)
        studio.append_chat('Система', 'Поиск в сети не выполнен: ' + str(error))
        studio.ai_status.setText('Ошибка поиска')


def _now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()
