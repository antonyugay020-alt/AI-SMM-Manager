"""Stage 10 UI: «Что дальше» panel, «Принять проект» wizard and reminders.

``app.py`` only creates :class:`ProjectManagement` and calls its hooks; the
logic lives in :mod:`project_advisor` and :mod:`project_intake`.
"""
from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QThread, QTimer, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QHeaderView,
                               QLabel, QMessageBox, QPlainTextEdit, QPushButton, QStackedWidget, QStyle,
                               QSystemTrayIcon, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

import project_advisor as advisor
import project_intake as intake

NOTIFY_INTERVAL_MS = 30 * 60 * 1000


class _Job(QThread):
    done = Signal(object, object)       # result, error text

    _alive = set()

    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        # Keep the thread object until it has fully stopped: owners drop their
        # reference inside the done slot while run() is still unwinding, and a
        # QThread collected in that window aborts the whole program.
        _Job._alive.add(self)
        self.finished.connect(self._release)

    def run(self):
        try:
            self.done.emit(self.fn(), None)
        except Exception as error:      # shown to the owner, never crashes the UI
            self.done.emit(None, str(error) or error.__class__.__name__)

    def _release(self):
        self.wait()
        _Job._alive.discard(self)


def _project(studio):
    pid = getattr(studio, 'current_project', None)
    if not pid:
        return None, {}
    row = studio.db.execute('SELECT name,category,description FROM projects WHERE id=?', (pid,)).fetchone()
    return pid, {'name': row[0], 'category': row[1] or '', 'description': row[2] or ''} if row else {}


# --------------------------------------------------------------------------
# «Что дальше»
# --------------------------------------------------------------------------

class WhatNextPanel(QFrame):
    def __init__(self, management):
        super().__init__()
        self.m = management
        self.setObjectName('whatNext')
        # Colours come from the window theme (themes.py, 1.2 UI step 3).
        self.setStyleSheet('QLabel{background:transparent;}')
        lay = QVBoxLayout(self)
        head = QHBoxLayout()
        title = QLabel('ЧТО ДАЛЬШЕ')
        title.setStyleSheet('font-weight:700;')
        head.addWidget(title)
        head.addStretch()
        self.refresh_ai_button = QPushButton('✨ Обновить советы')
        self.refresh_ai_button.setToolTip('Попросить ассистента о советах по содержанию: идеи, раскадровка, анализ')
        self.refresh_ai_button.clicked.connect(lambda: self.m.refresh_ai(manual=True))
        head.addWidget(self.refresh_ai_button)
        self.intake_button = QPushButton('📥 Принять проект…')
        self.intake_button.setToolTip('Собрать документы, медиа, архив Instagram и ссылки проекта, '
                                      'который уже ведётся')
        self.intake_button.clicked.connect(self.m.open_intake)
        head.addWidget(self.intake_button)
        lay.addLayout(head)
        self.status = QLabel('')
        self.status.setObjectName('muted')
        lay.addWidget(self.status)
        self.cards = QVBoxLayout()
        lay.addLayout(self.cards)
        self.items = []

    def show_items(self, items, status=''):
        self.items = list(items)
        while self.cards.count():
            w = self.cards.takeAt(0).widget()
            if w:
                w.hide()
                w.deleteLater()
        if not items:
            empty = QLabel('Срочного нет. Нажмите «Обновить советы», чтобы получить идеи от ассистента.')
            empty.setObjectName('muted')
            empty.setWordWrap(True)
            self.cards.addWidget(empty)
        for item in items:
            self.cards.addWidget(self._card(item))
        self.status.setText(status)

    def _card(self, item):
        card = QFrame()
        card.setObjectName('adviceCard')
        col = QVBoxLayout(card)
        col.setContentsMargins(12, 9, 12, 9)
        text = QLabel(f'{item.icon} {item.text}')
        text.setWordWrap(True)
        text.setToolTip(item.text)
        col.addWidget(text)
        row = QHBoxLayout()
        row.addStretch()
        for label, fn in (('Сделать', self.m.do), ('Позже', self.m.later), ('Не напоминать', self.m.never)):
            b = QPushButton(label)
            b.setProperty('adviceKey', item.key)
            b.setStyleSheet('padding:5px 12px;text-align:center;')
            b.clicked.connect(lambda checked=False, a=item, f=fn: f(a))
            row.addWidget(b)
        col.addLayout(row)
        return card


class ProjectManagement:
    """Owns the panel, the tray reminders and the intake wizard."""

    def __init__(self, studio):
        self.studio = studio
        self.panel = WhatNextPanel(self)
        self.job = None
        self.tray = None
        self.briefed = set()
        self.timer = QTimer(studio)
        self.timer.setInterval(NOTIFY_INTERVAL_MS)
        self.timer.timeout.connect(self.check_reminders)
        self.timer.start()

    # -- refresh -----------------------------------------------------------
    def items(self, today=None):
        pid, _ = _project(self.studio)
        if not pid:
            return []
        return advisor.advice(self.studio.db, pid, today=today)

    def refresh(self, today=None):
        pid, _ = _project(self.studio)
        if not pid:
            self.panel.show_items([], 'Выберите проект слева.')
            return []
        if self.studio.db.in_transaction:      # never commit someone else's transaction
            return self.panel.items
        items = self.items(today)
        ai = 'советы ассистента за сегодня получены' if advisor.has_ai_today(self.studio.db, pid, today=today) else ''
        self.panel.show_items(items, ai)
        return items

    def project_opened(self, today=None):
        """Called when a project becomes active: briefing once per session,
        the daily AI advice when cloud use is allowed, reminders."""
        items = self.refresh(today)
        pid, _ = _project(self.studio)
        if not pid or self.studio.db.in_transaction:
            return
        if pid not in self.briefed:
            self.briefed.add(pid)
            text = advisor.briefing(items)
            if text:
                self.studio.append_chat('AI-менеджер', text)   # spoken when «Разговор» is on
        from assistant_cloud import assistant_models
        if assistant_models(self.studio.db, pid).get('cloud') and not advisor.has_ai_today(self.studio.db, pid,
                                                                                          today=today):
            self.refresh_ai(manual=False)
        self.check_reminders(today)

    # -- owner's buttons ---------------------------------------------------
    def do(self, item):
        s = self.studio
        if item.action == 'publishing':
            s.show_section('publishing')
            panel = getattr(s, 'pub_plan_panel', None)
            tabs = getattr(s, 'pub_tabs', None)
            if panel is not None and tabs is not None:
                tabs.setCurrentWidget(panel)
                select = getattr(panel, 'select_post', None)
                if callable(select):
                    select(item.payload)
        elif item.action == 'documents':
            record = s.db.execute('SELECT kind FROM manager_documents WHERE project_id=? AND id=?',
                                  (s.current_project, item.payload)).fetchone()
            if record:
                s.show_section(record[0])
                if item.payload in s.document_ids:
                    s.document_list.setCurrentRow(s.document_ids.index(item.payload))
        elif item.action == 'launch':
            launcher = getattr(s, 'launcher', None)
            if launcher is not None:
                launcher.offer(s.current_project, force=True)
        elif item.action == 'chain':
            chain = getattr(s, 'task_chain', None)
            if chain is not None:
                chain.offer(s.current_project)
        elif item.action == 'ask':
            s.message.setPlainText(item.payload)
            s.send_message()
        elif item.action:
            s.show_section(item.action)

    def later(self, item):
        if self.studio.db.in_transaction:
            return
        advisor.postpone(self.studio.db, self.studio.current_project, item.key)
        self.refresh()

    def never(self, item):
        if self.studio.db.in_transaction:
            return
        advisor.dismiss(self.studio.db, self.studio.current_project, item.key)
        self.refresh()

    # -- AI advice -----------------------------------------------------------
    def refresh_ai(self, manual=True):
        pid, _ = _project(self.studio)
        if not pid or (self.job is not None and self.job.isRunning()):
            return
        models = self.studio.assistant.models_for_turn(pid) if manual else None
        if models is None:
            from assistant_cloud import assistant_models
            models = assistant_models(self.studio.db, pid)
        model = models.get('author')
        snap = advisor.snapshot(self.studio.db, pid)
        self.panel.refresh_ai_button.setEnabled(False)
        self.panel.status.setText('Ассистент готовит советы…')
        self.job = _Job(lambda: advisor.ask_model(snap, model=model))
        self.job.done.connect(lambda result, error, p=pid, m=model: self._ai_done(p, m, result, error))
        self.job.start()

    def _ai_done(self, pid, model, result, error):
        self.panel.refresh_ai_button.setEnabled(True)
        if error:
            self.panel.status.setText('Советы не получены: ' + error[:200])
            return
        advisor.store_ai(self.studio.db, pid, result or [], model=model or '')
        if pid == self.studio.current_project:
            self.refresh()

    # -- Windows notifications ---------------------------------------------
    def _tray(self):
        if self.tray is None and QSystemTrayIcon.isSystemTrayAvailable():
            icon = self.studio.windowIcon()
            if icon.isNull():
                icon = self.studio.style().standardIcon(QStyle.StandardPixmap.SP_MessageBoxInformation)
            self.tray = QSystemTrayIcon(icon, self.studio)
            self.tray.setToolTip('AI SMM Manager')
            self.tray.messageClicked.connect(self._raise)
            self.tray.activated.connect(lambda *_: self._raise())
            self.tray.show()
        return self.tray

    def _raise(self):
        self.studio.showNormal()
        self.studio.raise_()
        self.studio.activateWindow()
        self.studio.show_section('overview')

    def check_reminders(self, today=None):
        """Every 30 minutes: red items of every project, once per day each."""
        db = self.studio.db
        sent = []
        if db.in_transaction:
            return sent
        for pid, name in db.execute('SELECT id,name FROM projects').fetchall():
            try:
                fresh = advisor.to_notify(db, pid, advisor.advice(db, pid, today=today, ai_items=[]), today=today)
            except Exception:
                continue
            sent.extend((name, a) for a in fresh)
        if sent:
            tray = self._tray()
            body = '\n'.join(f'{name}: {a.text}' for name, a in sent[:4])
            if tray is not None:
                tray.showMessage('AI SMM Manager · срочно', body, QSystemTrayIcon.Information, 15000)
        return sent

    # -- intake ------------------------------------------------------------
    def open_intake(self):
        pid, project = _project(self.studio)
        if not pid:
            QMessageBox.information(self.studio, 'Принять проект', 'Сначала выберите или создайте проект.')
            return None
        dialog = IntakeDialog(self.studio, pid, project)
        dialog.applied.connect(lambda *_: (self.studio.update_dashboard(), self.refresh()))
        dialog.show()
        return dialog


# --------------------------------------------------------------------------
# «Принять проект»
# --------------------------------------------------------------------------

class IntakeDialog(QDialog):
    applied = Signal(object)

    def __init__(self, studio, project_id, project):
        super().__init__(studio)
        self.studio, self.pid, self.project = studio, project_id, project
        self.setWindowTitle(f'Принять проект «{project.get("name", "")}»')
        self.resize(980, 680)
        self.sources = []
        self.items = []
        self.archive_posts = []
        self.research_text = ''
        self.job = None
        lay = QVBoxLayout(self)
        self.pages = QStackedWidget()
        lay.addWidget(self.pages, 1)
        self.pages.addWidget(self._sources_page())
        self.pages.addWidget(self._review_page())

    # page 1 ---------------------------------------------------------------
    def _sources_page(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        intro = QLabel('Соберите всё, что есть по проекту. Оригиналы не изменяются и не удаляются: документы '
                       'читаются, медиа копируются в проект.')
        intro.setWordWrap(True)
        lay.addWidget(intro)
        row = QHBoxLayout()
        for label, fn in (('📄 Добавить файлы…', self.add_files), ('📁 Добавить папку…', self.add_folder),
                          ('📦 Архив Instagram…', self.add_archive)):
            b = QPushButton(label)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch()
        lay.addLayout(row)
        self.sources_label = QLabel('Источники не выбраны.')
        self.sources_label.setObjectName('muted')
        self.sources_label.setWordWrap(True)
        lay.addWidget(self.sources_label)
        archive_hint = QLabel('Архив Instagram: Центр аккаунтов Meta → Ваша информация и разрешения → '
                              'Скачать информацию (формат JSON).')
        archive_hint.setObjectName('muted')
        archive_hint.setWordWrap(True)
        lay.addWidget(archive_hint)
        lay.addWidget(QLabel('Ссылки: сайт, профиль, конкуренты (по одной в строке)'))
        self.links_edit = QPlainTextEdit()
        self.links_edit.setPlaceholderText('https://apteka.example\n@apteka_profile\nhttps://competitor.example')
        self.links_edit.setMaximumHeight(90)
        lay.addWidget(self.links_edit)
        lay.addWidget(QLabel('Расскажите о проекте: что за клиент, что уже было, что не сработало'))
        self.story_edit = QPlainTextEdit()
        self.story_edit.setPlaceholderText('Можно надиктовать: Win+H или кнопка 🎤 в чате.')
        lay.addWidget(self.story_edit, 1)
        self.research_box = QCheckBox('Изучить ссылки через поиск в сети (Claude, нужен ключ и согласие)')
        lay.addWidget(self.research_box)
        bottom = QHBoxLayout()
        self.scan_status = QLabel('')
        self.scan_status.setObjectName('muted')
        bottom.addWidget(self.scan_status, 1)
        self.scan_button = QPushButton('Разобрать →')
        self.scan_button.setObjectName('accentButton')
        self.scan_button.clicked.connect(self.start_scan)
        bottom.addWidget(self.scan_button)
        lay.addLayout(bottom)
        return page

    def _add(self, paths):
        for p in paths:
            if p and Path(p) not in self.sources:
                self.sources.append(Path(p))
        names = ', '.join(p.name for p in self.sources[:8]) + (f' и ещё {len(self.sources) - 8}'
                                                               if len(self.sources) > 8 else '')
        self.sources_label.setText(f'Источники ({len(self.sources)}): {names}' if self.sources
                                   else 'Источники не выбраны.')

    def add_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, 'Файлы проекта')
        self._add(paths)

    def add_folder(self):
        self._add([QFileDialog.getExistingDirectory(self, 'Папка проекта')])

    def add_archive(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Архив Instagram', '', 'Архив (*.zip);;Все файлы (*)')
        self._add([path])

    def start_scan(self):
        links = intake.parse_links(self.links_edit.toPlainText())
        story = self.story_edit.toPlainText().strip()
        if not (self.sources or links or story):
            QMessageBox.information(self, 'Принять проект', 'Добавьте файлы, ссылки или расскажите о проекте.')
            return
        models = self.studio.assistant.models_for_turn(self.pid)
        research = self.research_box.isChecked() and links and models.get('cloud')
        if self.research_box.isChecked() and links and not models.get('cloud'):
            self.scan_status.setText('Поиск в сети недоступен без ключа Claude и согласия; ссылки войдут в отчёт.')
        sources, project, rules = list(self.sources), dict(self.project), models.get('rules') or []
        model = models.get('extractor') if models.get('cloud') else None

        def work():
            items = intake.scan(sources)
            posts = []
            from publication_results import read_archive
            for item in items:
                if item.kind == 'archive':
                    try:
                        found = read_archive(item.path)
                        item.note = f'Публикаций: {len(found)}'
                        posts.extend(found)
                    except Exception as error:
                        item.include = False
                        item.note = f'Не прочитан: {error}'
            if model:
                intake.classify_with_model(items, model=model)
            text = ''
            if research:
                from assistant_research import research as web
                question = ('Изучи эти ссылки (сайт клиента, профиль, конкуренты) и кратко опиши: чем занимается '
                            'бизнес, как ведут соцсети конкуренты, что стоит перенять. Ссылки: ' + ', '.join(links)
                            + ('\nРассказ владельца: ' + story[:3000] if story else ''))
                text = web(question, project, model=models['research'], rules=rules).get('text', '')
            return items, posts, text

        self.scan_button.setEnabled(False)
        self.scan_status.setText('Разбираю файлы…')
        self.job = _Job(work)
        self.job.done.connect(self._scanned)
        self.job.start()

    def _scanned(self, result, error):
        self.scan_button.setEnabled(True)
        if error:
            self.scan_status.setText('Ошибка разбора: ' + error[:300])
            return
        self.items, self.archive_posts, self.research_text = result
        self.fill_review()
        self.pages.setCurrentIndex(1)
        self.offer_ocr()

    # scans (1.3, decision Q36) --------------------------------------------
    def _root(self):
        return getattr(self.studio, 'data_root', None)

    def offer_ocr(self):
        """Scans found: read them on this PC (the model is downloaded once, with the owner's consent)."""
        import ocr_reader
        scans = [i for i in self.items if i.needs_ocr and i.duplicate_of is None]
        root = self._root()
        if not scans or root is None:
            return False
        if not ocr_reader.models_ready(root):
            answer = QMessageBox.question(
                self, 'Распознавание сканов',
                f'Среди файлов есть сканы или фото документов: {len(scans)}.\n\n'
                f'Скачать модель распознавания текста (около {ocr_reader.MODEL_MB} МБ, один раз)? '
                'Распознавание идёт на вашем ПК, файлы никуда не отправляются.')
            if answer != QMessageBox.StandardButton.Yes:
                return False
        items = self.items

        def work():
            engine = ocr_reader.load_engine(root)
            return intake.ocr_items(items, lambda path: ocr_reader.read_local(path, engine))

        self._status('Распознаю сканы…')
        self._run_ocr(work, 'Сканы распознаны')
        return True

    def _status(self, text):
        self.scan_status.setText(text)
        self.review_status.setText(text)

    def _run_ocr(self, work, done_text):
        self.apply_button.setEnabled(False)
        self.job = _Job(work)

        def finished(result, error):
            self.apply_button.setEnabled(True)
            self._status(('Ошибка распознавания: ' + error[:300]) if error else done_text)
            self.fill_review()
        self.job.done.connect(finished)
        self.job.start()

    def poor_scans(self):
        return [i for i in self.items if i.kind == 'document' and (i.ocr_poor or i.needs_ocr)
                and i.duplicate_of is None]

    def read_in_cloud(self):
        """Scans read poorly (or not at all) are read again by Claude through Kie, priced and agreed."""
        import ocr_reader
        scans = self.poor_scans()
        if not scans:
            return False
        pages = sum(max(1, ocr_reader.cloud_pages(i.path)) for i in scans)
        price = ocr_reader.cloud_estimate(pages)
        answer = QMessageBox.question(
            self, 'Прочитать сканы через облако',
            f'Отправить {pages} стр. из {len(scans)} файлов в Claude через Kie.ai?\n\n'
            f'Примерная цена: ${price:.2f}. Страницы уходят в облако только для распознавания.')
        if answer != QMessageBox.StandardButton.Yes:
            return False

        def work():
            got = 0
            for item in scans:
                text = ocr_reader.read_cloud(item.path)
                if text.strip():
                    item.text, item.include, item.needs_ocr, item.ocr_poor = text, True, False, False
                    item.target = intake.classify_document(item.path.name, text)
                    item.note = 'Скан прочитан через облако'
                    got += 1
            return got

        self._status('Облако читает сканы…')
        self._run_ocr(work, 'Сканы прочитаны через облако')
        return True

    # page 2 ---------------------------------------------------------------
    def _review_page(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.addWidget(QLabel('Проверьте раскладку. Снимите галочку, чтобы не переносить файл; раздел можно сменить.'))
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(['Взять', 'Файл', 'Куда', 'Примечание'])
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 52)
        self.table.setColumnWidth(2, 190)
        lay.addWidget(self.table, 2)
        self.review_status = QLabel('')
        self.review_status.setWordWrap(True)
        lay.addWidget(self.review_status)
        lay.addWidget(QLabel('Пробелы и противоречия'))
        self.gaps_view = QPlainTextEdit()
        self.gaps_view.setReadOnly(True)
        lay.addWidget(self.gaps_view, 1)
        row = QHBoxLayout()
        back = QPushButton('← Назад')
        back.clicked.connect(lambda: self.pages.setCurrentIndex(0))
        row.addWidget(back)
        row.addStretch()
        self.cloud_ocr_button = QPushButton('Прочитать плохие сканы через облако')
        self.cloud_ocr_button.clicked.connect(self.read_in_cloud)
        self.cloud_ocr_button.setVisible(False)
        row.addWidget(self.cloud_ocr_button)
        self.apply_button = QPushButton('Принять проект')
        self.apply_button.setObjectName('accentButton')
        self.apply_button.clicked.connect(self.apply)
        row.addWidget(self.apply_button)
        lay.addLayout(row)
        return page

    def fill_review(self):
        self.table.setRowCount(0)
        self.boxes, self.combos = [], []
        for item in self.items:
            r = self.table.rowCount()
            self.table.insertRow(r)
            box = QCheckBox()
            box.setChecked(item.include)
            box.setEnabled(item.kind != 'other')
            self.table.setCellWidget(r, 0, box)
            cell = QTableWidgetItem(self._shown(item.path))
            cell.setToolTip(str(item.path))
            self.table.setItem(r, 1, cell)
            combo = None
            if item.kind == 'document':
                combo = QComboBox()
                for key, label in intake.KINDS.items():
                    combo.addItem(label, key)
                combo.setCurrentIndex(list(intake.KINDS).index(item.target or 'strategy'))
                self.table.setCellWidget(r, 2, combo)
            else:
                where = {'media': 'Обработка контента', 'archive': 'Публикации и аналитика'}.get(item.kind, '—')
                self.table.setItem(r, 2, QTableWidgetItem(where))
            self.table.setItem(r, 3, QTableWidgetItem(item.note))
            self.boxes.append(box)
            self.combos.append(combo)
        self.update_gaps()
        try:
            from cloud_credentials import get_api_key
            has_key = bool(get_api_key('kie'))
        except Exception:
            has_key = False
        self.cloud_ocr_button.setVisible(bool(self.poor_scans()) and has_key)
        for box, combo in zip(self.boxes, self.combos):
            box.toggled.connect(lambda *_: self.update_gaps())
            if combo is not None:
                combo.currentIndexChanged.connect(lambda *_: self.update_gaps())

    def _shown(self, path):
        for root in self.sources:
            try:
                return str(Path(root.name) / path.relative_to(root)) if root.is_dir() else path.name
            except ValueError:
                continue
        return path.name

    def _sync(self):
        for item, box, combo in zip(self.items, self.boxes, self.combos):
            item.include = box.isChecked()
            if combo is not None:
                item.target = combo.currentData()

    def update_gaps(self):
        self._sync()
        state = intake.project_state(self.studio.db, self.pid, self.items, self.archive_posts)
        if self.story_edit.toPlainText().strip():
            state.description = True
        self.gaps = intake.find_gaps(state)
        self.gaps_view.setPlainText('\n'.join('• ' + g for g in self.gaps) or 'Явных пробелов не найдено.')

    def apply(self):
        """Create documents, import media, use the archive, write the report."""
        self.update_gaps()
        s, pid = self.studio, self.pid
        from datetime import datetime, timezone

        def _now():
            return datetime.now(timezone.utc).isoformat()
        created = []

        def create(kind, title, content):
            doc_id = uuid4().hex
            s.core.create_document(s._export_document_files, project_id=pid, document_id=doc_id, kind=kind,
                                   title=title, content=content, created_at=_now())
            created.append(doc_id)
            return doc_id

        for item in self.items:
            if item.kind == 'document' and item.include and item.text.strip():
                create(item.target or 'strategy', item.title or item.name, intake.document_content(item))
        media = [str(it.path) for it in self.items if it.kind == 'media' and it.include]
        if media:
            s.import_asset_paths(media, select_new=False)
        story = self.story_edit.toPlainText().strip()
        if story:
            row = s.db.execute('SELECT description FROM projects WHERE id=?', (pid,)).fetchone()
            old = (row[0] or '').strip() if row else ''
            with s.db:
                s.db.execute('UPDATE projects SET description=? WHERE id=?',
                             ((old + '\n\n' if old else '') + 'Рассказ владельца при приёме проекта:\n' + story, pid))
        matched = []
        if self.archive_posts:
            rows = ['| Дата | Тип | Подпись |', '|---|---|---|']
            rows += [f'| {p.taken:%d.%m.%Y} | {p.kind} | {(p.caption or "").replace(chr(10), " ").replace("|", "/")[:200]} |'
                     for p in sorted(self.archive_posts, key=lambda p: p.taken, reverse=True)[:300]]
            create('analytics', 'История публикаций (архив Instagram)', '\n'.join(rows))
            try:
                from publication_posts import content_plans, plan_posts
                from publication_results import apply_archive
                posts = [p for doc, _ in content_plans(s.db, pid) for p in plan_posts(s.db, pid, doc)]
                matched = apply_archive(s.db, pid, posts, self.archive_posts)
            except Exception:
                matched = []
        report = intake.build_report(self.project.get('name', ''), self.items, archive_posts=self.archive_posts,
                                     links=intake.parse_links(self.links_edit.toPlainText()), story=story,
                                     gaps=self.gaps, research_text=self.research_text)
        report_id = create('analytics', 'Отчёт о приёме проекта', report)
        s.append_chat('AI-менеджер', f'Проект принят: документов {len(created) - 1}, медиафайлов {len(media)}'
                      + (f', отмечено опубликованных постов {len(matched)}' if matched else '')
                      + '. Отчёт с пробелами и планом — в разделе «Аналитика».')
        self.result = {'documents': created, 'media': media, 'report': report_id, 'matched': len(matched)}
        self.applied.emit(self.result)
        s.show_section('analytics')
        if report_id in s.document_ids:
            s.document_list.setCurrentRow(s.document_ids.index(report_id))
        self.accept()
        return self.result
