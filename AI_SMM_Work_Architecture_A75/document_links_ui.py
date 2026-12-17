"""Qt adapter for linked documents (decision Q21, stage 5).

* a yellow bar over a stale document: «⚠ Устарел: изменился План …» with
  [Предложить обновление] [Оставить как есть];
* the proposal opens as «было → стало»: every change has its own checkbox,
  and only the ticked ones are saved;
* «🔗 Связи» shows what the document is built on and what is built on it;
* «🕘 Версии» lists earlier texts and restores one (the current text is kept
  as a version too, so a restore can itself be undone).
"""
from __future__ import annotations

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFrame, QHBoxLayout,
                               QInputDialog, QLabel, QListWidget, QListWidgetItem, QMessageBox,
                               QPushButton, QScrollArea, QTextBrowser, QVBoxLayout, QWidget)

import document_links as dl
import document_sync as ds
from sqlite_transaction_core import own


class _ProposalWorker(QThread):
    ready = Signal(object)
    failed = Signal(str)

    def __init__(self, stale: dl.StaleLink, child_content, parent_before, parent_after, model, rules):
        super().__init__()
        self.stale, self.child_content = stale, child_content
        self.parent_before, self.parent_after = parent_before, parent_after
        self.model, self.rules = model, rules

    def run(self):
        try:
            result = ds.propose_update(child_title=self.stale.child_title, child_content=self.child_content,
                                       parent_title=self.stale.parent_title,
                                       parent_before=self.parent_before, parent_after=self.parent_after,
                                       model=self.model, rules=self.rules)
            proposal = ds.Proposal(self.stale.child_id, self.stale.parent_id, self.child_content,
                                   result['content'], result['summary'], self.model)
            proposal.hunks = ds.hunks(proposal.old_content, proposal.new_content)
            self.ready.emit(proposal)
        except Exception as exc:
            self.failed.emit(str(exc))


class ProposalDialog(QDialog):
    """«было → стало» with one checkbox per change."""

    def __init__(self, proposal: ds.Proposal, title: str, reason: str, parent=None):
        super().__init__(parent)
        self.proposal = proposal
        self.setWindowTitle('Обновление: ' + title)
        self.resize(900, 640)
        layout = QVBoxLayout(self)
        head = QLabel(f'<b>{title}</b> — {reason}<br>{proposal.summary or ""}'
                      f'<br><span style="color:#666">Подготовил: {proposal.model}. '
                      'Отметьте изменения, которые нужно сохранить.</span>')
        head.setWordWrap(True)
        layout.addWidget(head)
        body = QWidget()
        rows = QVBoxLayout(body)
        self.boxes = []
        for number, hunk in enumerate(proposal.hunks, 1):
            box = QCheckBox(f'Изменение {number}')
            box.setChecked(True)
            view = QTextBrowser()
            view.setHtml(ds.hunk_html(hunk))
            view.setMaximumHeight(160)
            rows.addWidget(box)
            rows.addWidget(view)
            self.boxes.append((box, hunk))
        rows.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        layout.addWidget(scroll, 1)
        buttons = QDialogButtonBox()
        self.apply_button = buttons.addButton('Применить отмеченные', QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton('Оставить как есть', QDialogButtonBox.ButtonRole.DestructiveRole).clicked.connect(
            self._keep)
        buttons.addButton('Отмена', QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.keep = False

    def _keep(self):
        self.keep = True
        self.accept()

    def selected_hunks(self):
        return [hunk for box, hunk in self.boxes if box.isChecked()]

    def result_text(self) -> str:
        return ds.apply_hunks(self.proposal.old_content, self.selected_hunks())


class LinkedDocuments:
    """Owns the stale bar and the links/versions dialogs of one Studio."""

    def __init__(self, studio, toolbar, detail_layout):
        self.studio = studio
        self.worker = None
        self.bar = QFrame()
        self.bar.setStyleSheet('QFrame { background:#fff4ce; border:1px solid #e0c46c; border-radius:6px; }')
        bar_layout = QHBoxLayout(self.bar)
        bar_layout.setContentsMargins(10, 6, 10, 6)
        self.bar_label = QLabel()
        self.bar_label.setWordWrap(True)
        bar_layout.addWidget(self.bar_label, 1)
        self.propose_button = QPushButton('Предложить обновление')
        self.propose_button.clicked.connect(self.propose)
        bar_layout.addWidget(self.propose_button)
        keep = QPushButton('Оставить как есть')
        keep.clicked.connect(self.keep_as_is)
        bar_layout.addWidget(keep)
        self.bar.hide()
        detail_layout.insertWidget(2, self.bar)
        links = QPushButton('🔗 Связи')
        links.setToolTip('На чём построен документ и что построено на нём')
        links.clicked.connect(self.show_links)
        toolbar.addWidget(links)
        history = QPushButton('🕘 Версии')
        history.setToolTip('Прежние версии документа и восстановление')
        history.clicked.connect(self.show_versions)
        toolbar.addWidget(history)

    # ---------------------------------------------------------------- data
    @property
    def db(self):
        return self.studio.db

    def _doc(self):
        return getattr(self.studio, 'current_project', None), getattr(self.studio, 'active_document_id', None)

    def _stale(self, doc_id):
        try:
            return dl.stale_parents_of(self.db, doc_id)
        except Exception:
            return []

    # ----------------------------------------------------------------- bar
    def _mark_list(self, doc_id, stale: bool):
        ids = getattr(self.studio, 'document_ids', None) or []
        if doc_id not in ids:
            return
        item = self.studio.document_list.item(ids.index(doc_id))
        if item is None:
            return
        text = item.text()
        bare = text[2:] if text.startswith('⚠ ') else text
        item.setText(('⚠ ' if stale else '') + bare)

    def refresh(self, doc_id=None):
        doc_id = doc_id or self._doc()[1]
        stale = self._stale(doc_id) if doc_id else []
        if doc_id:
            self._mark_list(doc_id, bool(stale))
        if not stale:
            self.bar.hide()
            return
        reasons = '; '.join(s.reason() for s in stale)
        self.bar_label.setText('⚠ Документ устарел: ' + reasons)
        self.propose_button.setEnabled(self.worker is None)
        self.bar.show()

    def stale_child_ids(self, project_id) -> set:
        """Stale documents of the project; the status bar names them, because
        the document list shows only the open section."""
        try:
            ids = {s.child_id for s in dl.stale_links(self.db, project_id)}
        except Exception:
            return set()
        summary = self.project_summary(project_id)
        if summary:
            self.studio.statusBar().showMessage(summary, 15000)
        return ids

    def project_summary(self, project_id) -> str:
        try:
            stale = dl.stale_links(self.db, project_id)
        except Exception:
            return ''
        names = sorted({s.child_title for s in stale})
        if not names:
            return ''
        return f'Устарели связанные документы ({len(names)}): ' + ', '.join(f'«{n}»' for n in names[:5])

    def keep_as_is(self):
        project_id, doc_id = self._doc()
        if not doc_id or self.db.in_transaction:
            return
        with own(self.db):
            for stale in self._stale(doc_id):
                dl.mark_synced(self.db, stale.parent_id, doc_id)
        self.refresh(doc_id)

    # ------------------------------------------------------------ proposal
    def propose(self):
        project_id, doc_id = self._doc()
        stale = self._stale(doc_id)
        if not stale or self.worker is not None:
            return
        if self.studio.save_document_if_changed() is False:
            return
        target = stale[0]
        child = self.studio.core.data.document(project_id, doc_id)
        parent = self.studio.core.data.document(project_id, target.parent_id)
        if child is None or parent is None:
            return
        before = dl.parent_text_at_link(self.db, target)
        models = self._models(project_id)
        self.worker = _ProposalWorker(target, child[2], before, parent[2], models['author'],
                                      models.get('rules', ()))
        self.worker.ready.connect(self._proposal_ready)
        self.worker.failed.connect(self._proposal_failed)
        self.worker.finished.connect(self._worker_done)
        self.propose_button.setEnabled(False)
        self.studio.ai_status.setText('AI готовит обновление связанного документа…')
        tracker = getattr(self.studio, '_track_background', None)
        if tracker:
            tracker(self.worker)
        self.worker.start()

    def _models(self, project_id):
        assistant = getattr(self.studio, 'assistant', None)
        models = {}
        if assistant is not None:
            try:
                models = assistant.models_for_turn(project_id) or {}
            except Exception:
                models = {}
        if not models.get('author'):
            from assistant_cloud import LOCAL_MODEL
            models['author'] = LOCAL_MODEL
        return models

    def _worker_done(self):
        self.worker = None
        self.refresh()

    def _proposal_failed(self, message):
        self.studio.ai_status.setText('Обновление не подготовлено')
        self.studio.append_chat('Система', 'Не удалось подготовить обновление связанного документа: ' + message)

    def _proposal_ready(self, proposal: ds.Proposal):
        project_id, doc_id = self._doc()
        self.studio.ai_status.setText('Обновление готово: проверьте изменения')
        stale = [s for s in self._stale(proposal.child_id) if s.parent_id == proposal.parent_id]
        reason = stale[0].reason() if stale else ''
        title = stale[0].child_title if stale else 'документ'
        if proposal.unchanged:
            answer = QMessageBox.question(self.studio, 'Обновление',
                                          'Изменения родителя этот документ не затрагивают. '
                                          'Отметить документ актуальным?')
            if answer == QMessageBox.StandardButton.Yes:
                self._mark(proposal)
            return
        current = self.studio.core.data.document(project_id, proposal.child_id)
        if current is None or current[2] != proposal.old_content:
            QMessageBox.warning(self.studio, 'Обновление', 'Документ изменился, пока готовилось '
                                'обновление. Запросите обновление ещё раз.')
            return
        dialog = ProposalDialog(proposal, title, reason, self.studio)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if dialog.keep:
            self._mark(proposal)
            return
        if not dialog.selected_hunks():
            return
        new_text = dialog.result_text()
        saved = self.studio.save_manager_document(doc_id_override=proposal.child_id,
                                                  title_override=current[1], content_override=new_text)
        if saved is False:
            return
        self._mark(proposal)
        if proposal.child_id == doc_id:
            self.studio._loading_document = True
            try:
                self.studio.document_editor.setPlainText(new_text)
            finally:
                self.studio._loading_document = False
        self.studio.statusBar().showMessage('Обновление сохранено; прежняя версия — в «🕘 Версии»', 9000)

    def _mark(self, proposal):
        if self.db.in_transaction:
            return
        with own(self.db):
            dl.mark_synced(self.db, proposal.parent_id, proposal.child_id)
        self.refresh(proposal.child_id)

    # ---------------------------------------------------------------- links
    def show_links(self):
        project_id, doc_id = self._doc()
        if not doc_id:
            QMessageBox.information(self.studio, 'Связи', 'Выберите документ.')
            return
        dialog = QDialog(self.studio)
        dialog.setWindowTitle('Связи документа')
        dialog.resize(560, 420)
        layout = QVBoxLayout(dialog)
        listing = QListWidget()
        layout.addWidget(listing)
        stale_ids = {s.parent_id for s in self._stale(doc_id)}

        def fill():
            listing.clear()
            links = dl.links_of(self.db, doc_id)
            for direction, rows in (('построен на', links['parents']), ('на нём построен', links['children'])):
                for ident, kind, title, origin in rows:
                    mark = ' ⚠ изменился' if direction == 'построен на' and ident in stale_ids else ''
                    item = QListWidgetItem(f'{direction}: {dl.KIND_TITLES.get(kind, kind)} «{title}»{mark}')
                    item.setData(256, (direction, ident))
                    listing.addItem(item)
            if listing.count() == 0:
                listing.addItem('Связей нет. Добавьте документ, на котором построен этот.')

        def add():
            rows = self.db.execute('SELECT id, kind, title FROM manager_documents WHERE project_id=? AND id<>? '
                                   'ORDER BY kind, title', (project_id, doc_id)).fetchall()
            if not rows:
                return
            labels = [f'{dl.KIND_TITLES.get(k, k)} «{t}»' for _i, k, t in rows]
            label, ok = QInputDialog.getItem(dialog, 'Связать', 'На каком документе построен этот?',
                                             labels, 0, False)
            if not ok:
                return
            parent_id = rows[labels.index(label)][0]
            try:
                with own(self.db):
                    dl.link(self.db, project_id, parent_id, doc_id, origin='manual')
            except ValueError as exc:
                QMessageBox.warning(dialog, 'Связать', str(exc))
            fill()

        def remove():
            item = listing.currentItem()
            data = item.data(256) if item else None
            if not data:
                return
            direction, other = data
            parent, child = (other, doc_id) if direction == 'построен на' else (doc_id, other)
            with own(self.db):
                dl.unlink(self.db, parent, child)
            fill()

        fill()
        row = QHBoxLayout()
        for text, handler in (('Добавить связь…', add), ('Убрать связь', remove), ('Закрыть', dialog.accept)):
            button = QPushButton(text)
            button.clicked.connect(handler)
            row.addWidget(button)
        layout.addLayout(row)
        dialog.exec()
        self.refresh(doc_id)

    # -------------------------------------------------------------- versions
    def show_versions(self):
        project_id, doc_id = self._doc()
        if not doc_id:
            QMessageBox.information(self.studio, 'Версии', 'Выберите документ.')
            return
        if self.studio.save_document_if_changed() is False:
            return
        current = self.studio.core.data.document(project_id, doc_id)
        rows = dl.versions(self.db, doc_id)
        dialog = QDialog(self.studio)
        dialog.setWindowTitle('Версии документа')
        dialog.resize(860, 560)
        layout = QHBoxLayout(dialog)
        listing = QListWidget()
        listing.addItem('Текущая версия')
        for _vid, title, _content, saved_at, replaced_at in rows:
            listing.addItem(f'{saved_at[:16].replace("T", " ")} — «{title}»')
        layout.addWidget(listing, 1)
        right = QVBoxLayout()
        view = QTextBrowser()
        right.addWidget(view, 1)
        restore = QPushButton('Восстановить эту версию')
        right.addWidget(restore)
        layout.addLayout(right, 2)

        def show(index):
            if index <= 0 or current is None:
                view.setPlainText(current[2] if current else '')
                restore.setEnabled(False)
                return
            old = rows[index - 1][2]
            changes = ds.hunks(current[2], old)
            view.setHtml('<p><b>Чем эта версия отличается от текущей:</b></p>' +
                         '<hr>'.join(ds.hunk_html(h) for h in changes) if changes
                         else 'Текст совпадает с текущим.')
            restore.setEnabled(bool(changes) or rows[index - 1][1] != current[1])

        def do_restore():
            index = listing.currentRow()
            if index <= 0:
                return
            _vid, title, content, _s, _r = rows[index - 1]
            if QMessageBox.question(dialog, 'Восстановить',
                                    'Восстановить выбранную версию? Текущий текст сохранится в истории.'
                                    ) != QMessageBox.StandardButton.Yes:
                return
            if self.studio.save_manager_document(doc_id_override=doc_id, title_override=title,
                                                 content_override=content) is not False:
                self.studio._loading_document = True
                try:
                    self.studio.document_title.setText(title)
                    self.studio.document_editor.setPlainText(content)
                finally:
                    self.studio._loading_document = False
                dialog.accept()

        listing.currentRowChanged.connect(show)
        restore.clicked.connect(do_restore)
        listing.setCurrentRow(0)
        dialog.exec()
        self.refresh(doc_id)
