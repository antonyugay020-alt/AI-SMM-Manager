"""Mouse and keyboard actions on the objects of every section (1.2, owner request 26.12.2026).

Right-click menus, several selected documents at once, Del / F2 / Ctrl+D / Ctrl+C /
Ctrl+V, Ctrl+drag to copy and the project trash. Studio only wires this in: the
logic of copying and of the trash lives in object_actions.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QDialogButtonBox, QHBoxLayout,
                               QInputDialog, QLabel, QListWidget, QListWidgetItem, QMenu, QMessageBox,
                               QPushButton, QVBoxLayout)

import object_actions as oa

DOC_MIME = 'application/x-ai-smm-document'
SECTIONS = tuple(oa.KIND_TITLES.items())


def encode_ids(ids):
    return ','.join(ids).encode('ascii')


def decode_ids(raw):
    text = bytes(raw).decode('ascii')
    return [part for part in text.split(',') if part]


class MouseActions:
    def __init__(self, studio):
        self.studio = studio
        self.clipboard = None   # (project_id, [document ids]) copied with Ctrl+C

    # ------------------------------------------------------------ install
    def install(self):
        s = self.studio
        docs = s.document_list
        docs.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        docs.setToolTip('Правый клик — действия с документом. Ctrl или Shift — выбрать несколько.\n'
                        'Перетащите на раздел слева, чтобы перенести; с Ctrl — скопировать.\n'
                        'Del — в корзину, F2 — переименовать, Ctrl+D — дублировать, Ctrl+C / Ctrl+V — копировать.')
        for keys, slot in (('Del', self.delete_selected), ('F2', self.rename), ('Ctrl+D', self.duplicate),
                           ('Ctrl+C', self.copy), ('Ctrl+V', self.paste)):
            shortcut = QShortcut(QKeySequence(keys), docs)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
            shortcut.activated.connect(slot)
        assets = getattr(s, 'assets', None)
        if assets is not None:
            assets.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            assets.customContextMenuRequested.connect(self.asset_menu)
        chat = getattr(s, 'chat', None)
        if chat is not None:
            chat.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            chat.customContextMenuRequested.connect(self.chat_menu)
        projects = getattr(s, 'projects', None)
        if projects is not None:
            projects.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            projects.customContextMenuRequested.connect(self.project_menu)
        try:
            oa.install(s.db)
            oa.purge_expired(s.db)
        except Exception as exc:   # the trash must never stop the program from starting
            s.statusBar().showMessage('Корзина недоступна: ' + str(exc), 9000)

    # ---------------------------------------------------------- documents
    def selected_ids(self):
        s = self.studio
        ids = [item.data(Qt.ItemDataRole.UserRole) for item in s.document_list.selectedItems()]
        ids = [i for i in ids if i]
        if not ids and s.active_document_id:
            ids = [s.active_document_id]
        return ids

    def document_menu(self, point):
        s = self.studio
        docs = s.document_list
        item = docs.itemAt(point)
        if item is not None and not item.isSelected():
            docs.clearSelection()
            item.setSelected(True)
            docs.setCurrentItem(item)
        ids = self.selected_ids() if item is not None else []
        many = len(ids) > 1
        menu = QMenu(s)
        if ids:
            if not many:
                menu.addAction('Переименовать\tF2', self.rename)
            menu.addAction(('Дублировать' + (f' ({len(ids)})' if many else '')) + '\tCtrl+D', self.duplicate)
            menu.addAction('Копировать\tCtrl+C', self.copy)
        paste = menu.addAction('Вставить\tCtrl+V', self.paste)
        paste.setEnabled(bool(self.clipboard))
        if ids:
            move = menu.addMenu('Переместить в раздел')
            for kind, title in SECTIONS:
                move.addAction(title, lambda k=kind: self.move_to(ids, k))
            others = [(pid, name) for pid, name in self.projects() if pid != s.current_project]
            target = menu.addMenu('Копировать в проект')
            target.setEnabled(bool(others))
            for pid, name in others:
                target.addAction(name, lambda p=pid, n=name: self.copy_to_project(ids, p, n))
            if not many:
                menu.addAction('Скопировать текст документа', self.copy_text)
            menu.addSeparator()
            menu.addAction(('Удалить в корзину' + (f' ({len(ids)})' if many else '')) + '\tDel',
                           self.delete_selected)
        else:
            menu.addAction('Новый документ', s.create_manager_document)
        menu.addSeparator()
        menu.addAction('Корзина…', self.show_trash)
        popup(menu, docs.mapToGlobal(point))

    def projects(self):
        s = self.studio
        ids = list(getattr(s, 'project_ids', []))
        return [(ids[i], s.projects.itemText(i)) for i in range(min(len(ids), s.projects.count()))]

    def _ready(self):
        s = self.studio
        if not s.current_project:
            QMessageBox.information(s, 'Проект', 'Сначала выберите проект.')
            return False
        return s.save_document_if_changed() is not False

    def _reload(self, select=None):
        s = self.studio
        s.load_manager_documents()
        if select and select[0] in s.document_ids:
            s.document_list.setCurrentRow(s.document_ids.index(select[0]))

    def rename(self):
        if len(self.selected_ids()) == 1:
            self.studio.rename_manager_document()

    def duplicate(self):
        ids = self.selected_ids()
        if not ids or not self._ready():
            return
        s = self.studio
        try:
            created = oa.copy_documents(s.core, s._export_document_files, s.current_project, ids)
        except Exception as exc:
            QMessageBox.warning(s, 'Дублировать', 'Копия не создана: ' + str(exc))
            return
        self._reload(created)
        s.statusBar().showMessage(f'Создано копий: {len(created)}', 7000)

    def copy(self):
        ids = self.selected_ids()
        if ids and self.studio.current_project:
            self.clipboard = (self.studio.current_project, ids)
            self.studio.statusBar().showMessage(
                f'Скопировано документов: {len(ids)}. Вставьте их в другом проекте или разделе (Ctrl+V).', 7000)

    def paste(self):
        s = self.studio
        if not self.clipboard or not self._ready():
            return
        source, ids = self.clipboard
        section = s.active_section if s.active_section in oa.KINDS else None
        try:
            created = oa.copy_documents(s.core, s._export_document_files, source, ids,
                                        target_project=s.current_project, kind=section)
        except Exception as exc:
            QMessageBox.warning(s, 'Вставить', 'Документы не вставлены: ' + str(exc))
            return
        self._reload(created)
        s.statusBar().showMessage(f'Вставлено документов: {len(created)}', 7000)

    def copy_to_project(self, ids, project_id, name):
        s = self.studio
        if not self._ready():
            return
        try:
            created = oa.copy_documents(s.core, s._export_document_files, s.current_project, ids,
                                        target_project=project_id)
        except Exception as exc:
            QMessageBox.warning(s, 'Копировать в проект', 'Документы не скопированы: ' + str(exc))
            return
        s.statusBar().showMessage(f'Скопировано в проект «{name}»: {len(created)}', 8000)

    def move_to(self, ids, kind):
        s = self.studio
        if not self._ready():
            return False
        moved = 0
        for doc_id in ids:
            row = s.core.data.document(s.current_project, doc_id)
            if row is None or row[0] == kind:
                continue
            if s.save_manager_document(doc_id_override=doc_id, kind_override=kind,
                                       title_override=row[1], content_override=row[2]) is False:
                break
            moved += 1
        if moved:
            s.show_section(kind)
            if ids[0] in s.document_ids:
                s.document_list.setCurrentRow(s.document_ids.index(ids[0]))
            s.statusBar().showMessage(f'Перемещено в «{oa.KIND_TITLES[kind]}»: {moved}', 7000)
        return bool(moved)

    def drop_on_section(self, ids, kind, copy):
        """A document dragged onto a section button: move, or copy with Ctrl held."""
        s = self.studio
        if not ids or not s.current_project:
            return False
        if not copy:
            return self.move_to(ids, kind)
        if not self._ready():
            return False
        try:
            created = oa.copy_documents(s.core, s._export_document_files, s.current_project, ids, kind=kind)
        except Exception as exc:
            QMessageBox.warning(s, 'Копировать', 'Копия не создана: ' + str(exc))
            return False
        s.show_section(kind)
        self._reload(created)
        s.statusBar().showMessage(f'Скопировано в «{oa.KIND_TITLES[kind]}»: {len(created)}', 7000)
        return True

    def copy_text(self):
        s = self.studio
        ids = self.selected_ids()
        row = s.core.data.document(s.current_project, ids[0]) if ids and s.current_project else None
        if row:
            QApplication.clipboard().setText(row[2])
            s.statusBar().showMessage('Текст документа скопирован в буфер обмена', 5000)

    def delete_selected(self):
        s = self.studio
        ids = self.selected_ids()
        if not ids or not self._ready():
            return
        titles = [s.core.data.document(s.current_project, i)[1] for i in ids
                  if s.core.data.document(s.current_project, i)]
        listing = '\n'.join('• ' + t for t in titles[:10]) + ('\n…' if len(titles) > 10 else '')
        answer = QMessageBox.question(
            s, 'Удалить в корзину',
            f'Переместить в корзину ({len(ids)}):\n{listing}\n\n'
            f'Их можно восстановить {oa.TRASH_DAYS} дней: правый клик → «Корзина…».',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.trash(ids)

    def trash(self, ids):
        s = self.studio
        try:
            receipt = oa.trash_documents(s.core, s.current_project, ids)
        except Exception as exc:
            QMessageBox.warning(s, 'Документ не удалён', str(exc))
            return None
        s.active_document_id = None
        s.load_manager_documents()
        s.statusBar().showMessage(f'В корзине: {len(ids)}. Резервная копия: {receipt.backup}', 9000)
        return receipt

    def snapshot(self, ids):
        s = self.studio
        try:
            return oa.snapshot_documents(s.db, s.current_project, ids)
        except Exception:
            return None

    def remember(self, rows, receipt):
        s = self.studio
        try:
            oa.remember(s.db, s.current_project, rows, receipt.backup)
        except Exception as exc:
            s.statusBar().showMessage('Документ удалён, но в корзину не попал: ' + str(exc), 9000)

    # -------------------------------------------------------------- trash
    def show_trash(self):
        s = self.studio
        if not s.current_project:
            return
        TrashDialog(self, s).exec()

    # -------------------------------------------------------------- board
    def board_task_changed(self, item, status):
        """Cards of «Задания из разговора» are stored tasks: mirror the change there."""
        s = self.studio
        from assistant_tasks import DOCUMENT_TITLE, apply_board_change
        if s.current_project and s.document_title.text().strip() == DOCUMENT_TITLE:
            try:
                apply_board_change(s.db, s.current_project, item.title, status)
            except Exception as exc:
                s.statusBar().showMessage('Задание в базе не обновлено: ' + str(exc), 9000)

    # ------------------------------------------------------------- assets
    def asset_menu(self, point):
        s = self.studio
        row = s.assets.indexAt(point).row()
        if not 0 <= row < len(getattr(s, 'asset_paths', [])):
            return
        path = s.asset_paths[row]
        menu = QMenu(s)
        menu.addAction('Добавить в рабочую область', lambda: s.add_working_sources([path]))
        menu.addAction('Показать в папке', lambda: show_in_folder(path))
        menu.addAction('Скопировать путь', lambda: QApplication.clipboard().setText(str(path)))
        popup(menu, s.assets.mapToGlobal(point))

    # --------------------------------------------------------------- chat
    def chat_menu(self, point):
        s = self.studio
        chat = s.chat
        menu = chat.createStandardContextMenu(point)
        text = chat.textCursor().selectedText().replace('\u2029', '\n').strip()
        if not text:
            cursor = chat.cursorForPosition(point)
            text = cursor.block().text().strip()
        text = text[:2000]
        if text and s.current_project:
            menu.addSeparator()
            short = (text[:40] + '…') if len(text) > 40 else text
            menu.addAction(f'Сделать задачей: «{short}»', lambda: self.chat_to_task(text))
            menu.addAction('Сделать правилом проекта', lambda: self.chat_to_rule(text))
            new_doc = menu.addMenu('Создать документ из текста')
            for kind, title in SECTIONS:
                new_doc.addAction(title, lambda k=kind: self.chat_to_document(text, k))
        popup(menu, chat.viewport().mapToGlobal(point))

    def chat_to_task(self, text):
        s = self.studio
        from assistant_tasks import add_tasks
        title = text.splitlines()[0][:200]
        details = text if len(text) > len(title) else ''
        saved = add_tasks(s.db, s.current_project, [{'title': title, 'details': details, 'section': 'other'}],
                          source_turn='chat_menu')
        sync = getattr(getattr(s, 'assistant', None), 'sync_tasks_document', None)
        if callable(sync):
            sync(s.current_project)
        if saved:
            s.statusBar().showMessage(f'Задача добавлена в «Задачи»: {saved[0]["title"]}', 8000)

    def chat_to_rule(self, text):
        s = self.studio
        from project_rules import add_rules
        saved = add_rules(s.db, s.current_project, [text], source_turn='chat_menu')
        s.statusBar().showMessage('Правило сохранено в правилах проекта' if saved
                                  else 'Такое правило уже есть', 8000)

    def chat_to_document(self, text, kind):
        s = self.studio
        title, ok = QInputDialog.getText(s, 'Новый документ', 'Название:', text=text.splitlines()[0][:80])
        if not ok or not title.strip():
            return
        from uuid import uuid4
        doc_id = uuid4().hex
        try:
            s.core.create_document(s._export_document_files, project_id=s.current_project, document_id=doc_id,
                                   kind=kind, title=title.strip(), content=text, created_at=oa._now())
        except Exception as exc:
            QMessageBox.warning(s, 'Новый документ', 'Документ не создан: ' + str(exc))
            return
        s.show_section(kind)
        self._reload([doc_id])
        s.statusBar().showMessage(f'Документ «{title.strip()}» создан в «{oa.KIND_TITLES[kind]}»', 8000)

    # ----------------------------------------------------------- projects
    def project_menu(self, point):
        s = self.studio
        menu = QMenu(s)
        menu.addAction('+ Новый проект', s.add_project)
        menu.addAction('Открыть папку проекта', s.open_project_folder)
        menu.addSeparator()
        menu.addAction('Корзина проекта…', self.show_trash)
        popup(menu, s.projects.mapToGlobal(point))


class TrashDialog(QDialog):
    def __init__(self, actions, studio):
        super().__init__(studio)
        self.actions, self.studio = actions, studio
        self.setWindowTitle('Корзина проекта')
        self.resize(560, 420)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f'Удалённые документы хранятся здесь {oa.TRASH_DAYS} дней. '
                                'Выберите один или несколько.'))
        self.listing = QListWidget()
        self.listing.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        layout.addWidget(self.listing, 1)
        row = QHBoxLayout()
        self.restore_button = QPushButton('Восстановить')
        self.restore_button.clicked.connect(self.restore)
        self.purge_button = QPushButton('Удалить навсегда')
        self.purge_button.clicked.connect(self.purge)
        self.empty_button = QPushButton('Очистить корзину')
        self.empty_button.clicked.connect(self.empty)
        for button in (self.restore_button, self.purge_button, self.empty_button):
            row.addWidget(button)
        layout.addLayout(row)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        layout.addWidget(close)
        self.listing.itemDoubleClicked.connect(lambda _item: self.restore())
        self.reload()

    def reload(self):
        self.listing.clear()
        for entry in oa.list_trash(self.studio.db, self.studio.current_project):
            when = entry['deleted_at'].replace('T', ' ')[:16]
            item = QListWidgetItem(f"{entry['title']}  —  {oa.KIND_TITLES.get(entry['section'], entry['section'])}"
                                   f", удалён {when}")
            item.setData(Qt.ItemDataRole.UserRole, entry['id'])
            self.listing.addItem(item)
        if not self.listing.count():
            self.listing.addItem(QListWidgetItem('Корзина пуста'))
            self.listing.item(0).setFlags(Qt.ItemFlag.NoItemFlags)
        has = any(self.listing.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.listing.count()))
        for button in (self.restore_button, self.purge_button, self.empty_button):
            button.setEnabled(has)

    def chosen(self):
        return [i.data(Qt.ItemDataRole.UserRole) for i in self.listing.selectedItems()
                if i.data(Qt.ItemDataRole.UserRole)]

    def restore(self):
        s = self.studio
        restored = []
        for tid in self.chosen():
            try:
                restored.append(oa.restore(s.core, s._export_document_files, s.current_project, tid))
            except Exception as exc:
                QMessageBox.warning(self, 'Восстановление', 'Документ не восстановлен: ' + str(exc))
                break
        if restored:
            self.actions._reload(restored)
            s.statusBar().showMessage(f'Восстановлено документов: {len(restored)}', 7000)
        self.reload()

    def purge(self):
        ids = self.chosen()
        if ids and QMessageBox.question(self, 'Удалить навсегда',
                                        f'Удалить навсегда ({len(ids)})? Восстановить их из корзины будет нельзя.',
                                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                        QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            oa.purge(self.studio.db, self.studio.current_project, ids)
            self.reload()

    def empty(self):
        if QMessageBox.question(self, 'Очистить корзину', 'Удалить навсегда всё содержимое корзины проекта?',
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            oa.purge(self.studio.db, self.studio.current_project)
            self.reload()


def popup(menu, position):
    """Show a context menu (tests replace this function)."""
    return menu.exec(position)


def show_in_folder(path):
    path = Path(path)
    if os.name == 'nt':
        subprocess.Popen(['explorer', '/select,', str(path)])
    else:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))
