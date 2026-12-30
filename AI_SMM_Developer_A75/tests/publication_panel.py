"""«Посты и пакет» tab of the «Публикации» section (stage 9).

The posts of a content plan as publication units: hashtags (Q8), the media of
each post with suggestions (Q7), the package for manual publishing (Q6), the
«Опубликовано» mark, the figures and their reminder, the Instagram archive
match and the statistics (Q24).  All data work is in the Qt-free modules
``publication_posts``, ``hashtags``, ``post_media``, ``publication_package``
and ``publication_results``; this widget collects input and shows results.

Nothing is published from here and nothing paid starts without the owner's
click: picking hashtags is one short model call, reading a screenshot is one
Claude call shown with its estimate first.
"""
from __future__ import annotations

import os
import subprocess
import sys
from datetime import date
from pathlib import Path

from PySide6.QtCore import QDate, QSize, QThread, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QIcon, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDialog,
                               QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
                               QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QStyle, QTableWidget,
                               QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

import hashtags as ht
import post_media as pm
import publication_package as pk
import publication_posts as pp
import publication_results as pr

NO_MEDIA = '#f08a6c'
DONE = '#7fd19b'


class _Job(QThread):
    done = Signal(object)
    failed = Signal(str)

    _alive = set()

    def __init__(self, fn):
        super().__init__()
        self._fn = fn
        # Keep the thread object until it has fully stopped: owners drop their
        # reference inside the done slot while run() is still unwinding, and a
        # QThread collected in that window aborts the whole program.
        _Job._alive.add(self)
        self.finished.connect(self._release)

    def run(self):
        try:
            self.done.emit(self._fn())
        except Exception as exc:  # shown to the owner, never swallowed
            self.failed.emit(str(exc) or type(exc).__name__)

    def _release(self):
        self.wait()
        _Job._alive.discard(self)


def open_path(path):
    try:
        if sys.platform == 'win32':
            os.startfile(str(path))  # noqa: S606 - the owner's own package
        elif sys.platform == 'darwin':
            subprocess.Popen(['open', str(path)])
        else:
            subprocess.Popen(['xdg-open', str(path)])
    except OSError:
        return False
    return True


class MetricsDialog(QDialog):
    def __init__(self, parent, title, values=None):
        super().__init__(parent)
        self.setWindowTitle('Цифры поста')
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(title))
        form = QFormLayout()
        self.fields = {}
        for key, label in pr.METRICS:
            edit = QLineEdit('' if (values or {}).get(key) is None else str(values[key]))
            edit.setPlaceholderText('например 1200 или 1,2 тыс.')
            form.addRow(label, edit)
            self.fields[key] = edit
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def values(self):
        return {k: e.text().strip() for k, e in self.fields.items()}


class PublicationPlanPanel(QWidget):
    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        self.posts = []
        self.links = {}
        self.pubs = {}
        self.job = None
        self.last_package = None
        self._build()

    # ------------------------------------------------------------------ UI
    def _build(self):
        outer = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel('Контент-план:'))
        self.plan = QComboBox()
        self.plan.setMinimumWidth(260)
        self.plan.currentIndexChanged.connect(lambda *_: self.load_plan())
        top.addWidget(self.plan, 1)
        self.start_label = QLabel('Начало плана:')
        top.addWidget(self.start_label)
        self.start = QDateEdit()
        self.start.setCalendarPopup(True)
        self.start.setDisplayFormat('dd.MM.yyyy')
        self.start.dateChanged.connect(self.change_start)
        top.addWidget(self.start)
        brand = QPushButton('# Фирменные хэштеги…')
        brand.clicked.connect(lambda *_: self.edit_brand_tags())
        top.addWidget(brand)
        outer.addLayout(top)
        actions = QHBoxLayout()
        self.build_button = QPushButton('📦 Собрать пакет')
        self.build_button.setObjectName('accentButton')
        self.build_button.clicked.connect(lambda *_: self.build_package())
        actions.addWidget(self.build_button)
        self.open_package_button = QPushButton('Открыть index.html')
        self.open_package_button.setEnabled(False)
        self.open_package_button.clicked.connect(lambda: self.last_package and open_path(self.last_package))
        actions.addWidget(self.open_package_button)
        archive = QPushButton('Загрузить архив Instagram…')
        archive.clicked.connect(lambda *_: self.load_archive())
        actions.addWidget(archive)
        actions.addStretch(1)
        self.summary = QLabel('')
        actions.addWidget(self.summary)
        outer.addLayout(actions)
        self.reminder = QLabel('')
        self.reminder.setWordWrap(True)
        self.reminder.setStyleSheet('color:#f0c36c;font-weight:600')
        self.reminder.setVisible(False)
        outer.addWidget(self.reminder)

        self.tabs = QTabWidget()
        outer.addWidget(self.tabs, 1)
        posts_page = QWidget()
        posts_lay = QHBoxLayout(posts_page)
        split = QSplitter(Qt.Orientation.Horizontal)
        posts_lay.addWidget(split)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(['Дата', 'Формат', 'Тема', 'Медиа', 'Хэштеги', 'Статус'])
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.currentCellChanged.connect(lambda *_: self.show_post())
        split.addWidget(self.table)
        split.addWidget(self._detail())
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        self.tabs.addTab(posts_page, 'Посты')
        stats_page = QWidget()
        stats_lay = QVBoxLayout(stats_page)
        self.stats_summary = QLabel('')
        self.stats_summary.setWordWrap(True)
        stats_lay.addWidget(self.stats_summary)
        self.stats = QTableWidget(0, 4 + len(pr.METRICS))
        self.stats.setHorizontalHeaderLabels(['Опубликовано', 'Формат', 'Тема',
                                              *[label for _k, label in pr.METRICS], 'Вовлечённость, %'])
        self.stats.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.stats.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        stats_lay.addWidget(self.stats, 1)
        self.tabs.addTab(stats_page, 'Статистика')

    def _detail(self):
        box = QWidget()
        lay = QVBoxLayout(box)
        self.post_title = QLabel('Выберите пост')
        self.post_title.setWordWrap(True)
        self.post_title.setStyleSheet('font-weight:700;font-size:15px')
        lay.addWidget(self.post_title)
        self.caption = QPlainTextEdit()
        self.caption.setReadOnly(True)
        self.caption.setMaximumHeight(120)
        lay.addWidget(self.caption)

        tags = QGroupBox('Хэштеги (фирменные + 5–10 подобранных, не больше 30)')
        tl = QVBoxLayout(tags)
        self.tags = QLineEdit()
        self.tags.setPlaceholderText('#тема #город …')
        self.tags.textChanged.connect(self.show_tag_count)
        tl.addWidget(self.tags)
        self.tag_info = QLabel('')
        tl.addWidget(self.tag_info)
        row = QHBoxLayout()
        self.pick_button = QPushButton('✦ Подобрать ИИ')
        self.pick_button.clicked.connect(lambda *_: self.pick_tags())
        row.addWidget(self.pick_button)
        self.save_tags_button = QPushButton('Сохранить в план')
        self.save_tags_button.clicked.connect(lambda *_: self.save_tags())
        row.addWidget(self.save_tags_button)
        tl.addLayout(row)
        lay.addWidget(tags)

        media = QGroupBox('Медиа поста')
        ml = QVBoxLayout(media)
        self.linked = QListWidget()
        self.linked.setIconSize(QSize(64, 64))
        self.linked.setMaximumHeight(150)
        ml.addWidget(self.linked)
        row = QHBoxLayout()
        for text, fn in (('↑', lambda: self.move_media(-1)), ('↓', lambda: self.move_media(1)),
                         ('Отвязать', self.unlink_media)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        ml.addLayout(row)
        sugg = QHBoxLayout()
        sugg.addWidget(QLabel('Подходящие файлы:'))
        self.all_files = QCheckBox('все файлы')
        self.all_files.toggled.connect(lambda *_: self.show_suggestions())
        sugg.addWidget(self.all_files)
        sugg.addStretch(1)
        ml.addLayout(sugg)
        self.candidates = QListWidget()
        self.candidates.setIconSize(QSize(64, 64))
        self.candidates.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.candidates.itemDoubleClicked.connect(lambda *_: self.link_media())
        ml.addWidget(self.candidates, 1)
        link = QPushButton('Привязать выбранные')
        link.clicked.connect(lambda *_: self.link_media())
        ml.addWidget(link)
        lay.addWidget(media, 1)

        pub = QGroupBox('Публикация и цифры')
        pl = QVBoxLayout(pub)
        self.pub_status = QLabel('')
        self.pub_status.setWordWrap(True)
        pl.addWidget(self.pub_status)
        row = QHBoxLayout()
        self.mark_button = QPushButton('✓ Опубликовано…')
        self.mark_button.clicked.connect(lambda *_: self.mark_published())
        row.addWidget(self.mark_button)
        self.unmark_button = QPushButton('Снять отметку')
        self.unmark_button.clicked.connect(lambda *_: self.unmark())
        row.addWidget(self.unmark_button)
        pl.addLayout(row)
        row = QHBoxLayout()
        self.metrics_button = QPushButton('Внести цифры…')
        self.metrics_button.clicked.connect(lambda *_: self.enter_metrics())
        row.addWidget(self.metrics_button)
        self.shot_button = QPushButton('Цифры со скриншота…')
        self.shot_button.clicked.connect(lambda *_: self.metrics_from_screenshot())
        row.addWidget(self.shot_button)
        self.quiet_button = QPushButton('Не напоминать')
        self.quiet_button.clicked.connect(lambda *_: self.stop_reminder())
        row.addWidget(self.quiet_button)
        pl.addLayout(row)
        lay.addWidget(pub)
        return box

    # ------------------------------------------------------------ data
    @property
    def pid(self):
        return self.studio.current_project

    @property
    def db(self):
        return self.studio.db

    def root(self):
        return self.studio.core.workspace(self.pid)

    def refresh(self):
        """Reload plans and posts of the current project (keeps the selection)."""
        keep = self.plan.currentData()
        self.plan.blockSignals(True)
        self.plan.clear()
        if self.pid:
            for doc_id, title in pp.content_plans(self.db, self.pid):
                self.plan.addItem(title, doc_id)
        index = self.plan.findData(keep) if keep else -1
        self.plan.setCurrentIndex(index if index >= 0 else (0 if self.plan.count() else -1))
        self.plan.blockSignals(False)
        self.load_plan()

    def current_post(self):
        row = self.table.currentRow()
        return self.posts[row] if 0 <= row < len(self.posts) else None

    def load_plan(self, keep_key=None):
        keep_key = keep_key or (self.current_post().key if self.current_post() else None)
        doc_id = self.plan.currentData()
        self.posts = pp.plan_posts(self.db, self.pid, doc_id) if (self.pid and doc_id) else []
        self.links = pm.all_links(self.db, self.pid) if self.pid else {}
        self.pubs = pr.publications(self.db, self.pid) if self.pid else {}
        week_slots = any(pp.is_week_slot(p.slot) for p in self.posts)
        self.start_label.setVisible(week_slots)
        self.start.setVisible(week_slots)
        if week_slots:
            created = self.db.execute('SELECT created_at FROM manager_documents WHERE project_id=? AND id=?',
                                      (self.pid, doc_id)).fetchone()
            start = pp.plan_start(self.db, self.pid, doc_id, created[0] if created else None)
            self.start.blockSignals(True)
            self.start.setDate(QDate(start.year, start.month, start.day))
            self.start.blockSignals(False)
        self.fill_table(keep_key)
        self.fill_stats()
        self.show_reminder()

    def fill_table(self, keep_key=None):
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        target = 0
        for r, post in enumerate(self.posts):
            self.table.insertRow(r)
            files = self.links.get(post.key, [])
            present = [f for f in files if Path(f).is_file()]
            pub = self.pubs.get(post.key)
            status = '—'
            if pub:
                status = 'Опубликовано ' + pub.published_on.strftime('%d.%m')
                status += ' · цифры есть' if pub.metrics else ' · ждёт цифр'
            values = (post.day.strftime('%d.%m.%Y') if post.day else post.slot or '—',
                      pp.short_format(post.format) or '—', post.topic,
                      f'{len(present)} файл(ов)' if present else 'нет медиа',
                      str(len(post.hashtags)) if post.hashtags else '—', status)
            for c, value in enumerate(values):
                cell = QTableWidgetItem(value)
                if c == 3 and not present:
                    cell.setForeground(QBrush(QColor(NO_MEDIA)))
                if c == 5 and pub:
                    cell.setForeground(QBrush(QColor(DONE)))
                self.table.setItem(r, c, cell)
            if post.key == keep_key:
                target = r
        self.table.blockSignals(False)
        without = sum(1 for p in self.posts if not any(Path(f).is_file() for f in self.links.get(p.key, [])))
        self.summary.setText(f'Постов: {len(self.posts)} · без медиа: {without}' if self.posts else
                             ('В проекте нет контент-планов' if self.plan.count() == 0 else
                              'В плане нет таблицы постов'))
        self.build_button.setEnabled(bool(self.posts))
        if self.posts:
            self.table.setCurrentCell(target, 0)
        self.show_post()

    def show_post(self):
        post = self.current_post()
        enabled = post is not None
        for w in (self.pick_button, self.save_tags_button, self.mark_button, self.tags):
            w.setEnabled(enabled)
        if post is None:
            self.post_title.setText('Выберите пост' if self.posts else 'Нет постов')
            self.caption.setPlainText('')
            self.tags.setText('')
            self.linked.clear()
            self.candidates.clear()
            self.pub_status.setText('')
            for w in (self.unmark_button, self.metrics_button, self.shot_button, self.quiet_button):
                w.setEnabled(False)
            return
        when = post.day.strftime('%d.%m.%Y') if post.day else (post.slot or 'без даты')
        self.post_title.setText(f'{when} · {pp.short_format(post.format) or "пост"} · {post.topic}')
        self.caption.setPlainText('\n\n'.join(x for x in (post.caption, post.cta) if x))
        self.tags.blockSignals(True)
        self.tags.setText(ht.format_tags(post.hashtags))
        self.tags.blockSignals(False)
        self.show_tag_count()
        self.show_linked()
        self.show_suggestions()
        self.show_publication()

    def show_tag_count(self):
        tags = ht.parse_tags(self.tags.text())
        issues = ht.check(self.tags.text().split())
        self.tag_info.setText(f'{len(tags)} из {ht.MAX_TAGS}' + (' · ' + '; '.join(issues) if issues else ''))

    def _icon(self, path):
        if pm.file_kind(path) == 'image':
            from media_preview_image import load_preview
            pix = load_preview(path, QSize(64, 64))
            if not pix.isNull():
                return QIcon(pix.scaled(QSize(64, 64), Qt.AspectRatioMode.KeepAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation))
        return self.style().standardIcon(QStyle.StandardPixmap.SP_MediaPlay)

    def show_linked(self):
        post = self.current_post()
        self.linked.clear()
        names = pm.file_names(self.db, self.pid) if self.pid else {}
        for n, path in enumerate(self.links.get(post.key, []) if post else [], 1):
            exists = Path(path).is_file()
            item = QListWidgetItem(f'{n}. {pm.name_of(path, names)}' + ('' if exists else ' — файл не найден'))
            item.setData(Qt.ItemDataRole.UserRole, path)
            if exists:
                item.setIcon(self._icon(path))
            else:
                item.setForeground(QBrush(QColor(NO_MEDIA)))
            self.linked.addItem(item)
        if post and not self.linked.count():
            item = QListWidgetItem('Нет медиа: привяжите файлы ниже')
            item.setForeground(QBrush(QColor(NO_MEDIA)))
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.linked.addItem(item)

    def show_suggestions(self):
        post = self.current_post()
        self.candidates.clear()
        if post is None or not self.pid:
            return
        try:
            files = pm.project_media(self.root())
        except (OSError, ValueError, RuntimeError):
            files = []
        own = set(self.links.get(post.key, []))
        files = [f for f in files if str(f) not in own]
        names = pm.file_names(self.db, self.pid)
        elsewhere = {p for k, paths in self.links.items() if k != post.key for p in paths}
        if self.all_files.isChecked():
            ranked = [pm.Suggestion(str(f), 0, ['уже привязан к другому посту'] if str(f) in elsewhere else [])
                      for f in files]
        else:
            ranked = pm.suggest(post, files, linked_elsewhere=elsewhere, names=names)
        for s in ranked:
            item = QListWidgetItem(pm.name_of(s.path, names) + ('\n' + ', '.join(s.reasons) if s.reasons else ''))
            item.setData(Qt.ItemDataRole.UserRole, s.path)
            item.setIcon(self._icon(s.path))
            self.candidates.addItem(item)
        if not ranked:
            hint = ('Нет подходящих файлов: обработайте фото или видео в «Обработке контента» '
                    'или отметьте «все файлы»')
            item = QListWidgetItem(hint)
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.candidates.addItem(item)

    def show_publication(self):
        post = self.current_post()
        pub = self.pubs.get(post.key) if post else None
        if pub is None:
            self.pub_status.setText('Ещё не опубликован. После выхода поста нажмите «Опубликовано».')
        else:
            how = 'по архиву Instagram' if pub.source == 'instagram_archive' else 'вручную'
            text = f'Опубликовано {pub.published_on.strftime("%d.%m.%Y")} ({how}).'
            if pub.metrics:
                text += ' Цифры: ' + ', '.join(f'{label.lower()} {pub.metrics[k]}'
                                               for k, label in pr.METRICS if k in pub.metrics)
                rate = pr.engagement(pub.metrics)
                if rate is not None:
                    text += f'; вовлечённость {rate}%'
            else:
                days = (date.today() - pub.published_on).days
                text += (' Цифры пока не внесены.' if days >= pr.REMIND_AFTER_DAYS else
                         f' Цифры удобно внести через {pr.REMIND_AFTER_DAYS - days} дн., когда соберётся статистика.')
            self.pub_status.setText(text)
        for w in (self.unmark_button, self.metrics_button, self.shot_button):
            w.setEnabled(pub is not None)
        self.quiet_button.setEnabled(bool(pub and not pub.metrics and not pub.reminder_off))

    def show_reminder(self):
        if not self.pid:
            self.reminder.setVisible(False)
            return
        due = pr.due_reminders(self.db, self.pid)
        by_key = {p.key: p for p in self.posts}
        text = pr.reminder_text(due, by_key)
        self.reminder.setText(text)
        self.reminder.setVisible(bool(text))

    def fill_stats(self):
        data = pr.statistics(self.posts, self.pubs)
        self.stats.setRowCount(0)
        for row in data['rows']:
            r = self.stats.rowCount()
            self.stats.insertRow(r)
            post, metrics = row['post'], row['metrics']
            values = [row['published_on'].strftime('%d.%m.%Y'), pp.short_format(post.format), post.topic,
                      *[str(metrics.get(k, '')) for k in pr.METRIC_KEYS],
                      '' if row['engagement'] is None else str(row['engagement'])]
            for c, v in enumerate(values):
                self.stats.setItem(r, c, QTableWidgetItem(v))
        parts = [f'Опубликовано {data["published"]} из {data["planned"]}, с цифрами {data["with_metrics"]}.']
        for fmt, group in data['by_format'].items():
            avg = ', '.join(f'{label.lower()} {group["average"][k]}' for k, label in pr.METRICS
                            if k in group['average'])
            rate = f'; вовлечённость {group["engagement"]}%' if group['engagement'] is not None else ''
            parts.append(f'{fmt} ({group["posts"]}): в среднем {avg}{rate}.')
        self.stats_summary.setText(' '.join(parts) if self.posts else 'Нет постов')

    # ---------------------------------------------------------- actions
    def change_start(self, qdate):
        doc_id = self.plan.currentData()
        if not (self.pid and doc_id):
            return
        pp.set_plan_start(self.db, self.pid, doc_id, date(qdate.year(), qdate.month(), qdate.day()))
        self.load_plan()

    def edit_brand_tags(self):
        if not self.pid:
            return False
        current = ht.format_tags(ht.brand_tags(self.db, self.pid))
        text, ok = QInputDialog.getMultiLineText(
            self, 'Фирменные хэштеги проекта',
            'Хэштеги, которые идут в каждый пост проекта (через пробел или с новой строки):', current)
        if not ok:
            return False
        saved = ht.set_brand_tags(self.db, self.pid, text)
        self.studio.statusBar().showMessage(f'Фирменный набор: {len(saved)} хэштег(ов)', 6000)
        return True

    def models(self):
        assistant = getattr(self.studio, 'assistant', None)
        if assistant is None:
            from assistant_cloud import assistant_models
            return assistant_models(self.db, self.pid)
        return assistant.models_for_turn(self.pid)

    def pick_tags(self):
        post = self.current_post()
        if post is None or self.job is not None:
            return False
        models = self.models()
        model = (models.get('light') or models['author']) if models.get('cloud') else models.get('author') or 'qwen3:8b'
        brand = ht.brand_tags(self.db, self.pid)
        project = self.db.execute('SELECT name,category,description FROM projects WHERE id=?', (self.pid,)).fetchone()
        info = dict(zip(('name', 'category', 'description'), project or ('', '', '')))
        data = post.as_dict()
        data['format'] = pp.short_format(post.format)
        self.pick_button.setEnabled(False)
        self.pick_button.setText('Подбираю…')
        key = post.key

        def done(picked):
            self.job = None
            self.pick_button.setText('✦ Подобрать ИИ')
            self.pick_button.setEnabled(True)
            current = self.current_post()
            if current is None or current.key != key:
                return
            existing = [t for t in ht.parse_tags(self.tags.text()) if t.casefold() not in
                        {b.casefold() for b in brand}]
            combined = ht.combine(brand, [*existing, *picked])
            self.tags.setText(ht.format_tags(combined))
            where = ('GPT через Kie' if str(model).startswith('kie/') else 'Claude') if models.get('cloud') else 'локальная модель'
            self.studio.statusBar().showMessage(
                f'{where}: подобрано {len(picked)} хэштег(ов). Проверьте и нажмите «Сохранить в план».', 8000)

        def failed(message):
            self.job = None
            self.pick_button.setText('✦ Подобрать ИИ')
            self.pick_button.setEnabled(True)
            QMessageBox.warning(self, 'Хэштеги', 'Не удалось подобрать хэштеги: ' + message)

        self.job = _Job(lambda: ht.suggest(data, model=model, brand=brand, project=info))
        self.job.done.connect(done)
        self.job.failed.connect(failed)
        self.job.start()
        return True

    def save_tags(self):
        post = self.current_post()
        if post is None:
            return False
        tags = ht.parse_tags(self.tags.text())
        if len(tags) > ht.MAX_TAGS:
            QMessageBox.warning(self, 'Хэштеги', f'Хэштегов {len(tags)}: Instagram принимает не больше {ht.MAX_TAGS}.')
            return False
        studio = self.studio
        doc_id = post.document_id
        if studio.active_document_id == doc_id and studio.save_document_if_changed() is False:
            return False
        record = studio.core.data.document(self.pid, doc_id)
        if record is None:
            return False
        kind, title, text = record
        try:
            new_text = pp.set_hashtags(text, post, tags)
        except ValueError as exc:
            QMessageBox.warning(self, 'Хэштеги', str(exc))
            self.load_plan(post.key)
            return False
        if new_text != text:
            if not studio.save_manager_document(doc_id_override=doc_id, title_override=title,
                                                content_override=new_text, kind_override=kind):
                QMessageBox.warning(self, 'Хэштеги', 'Контент-план не сохранён; хэштеги не записаны.')
                return False
            if studio.active_document_id == doc_id:
                studio._loading_document = True
                try:
                    studio.document_editor.setPlainText(new_text)
                finally:
                    studio._loading_document = False
                views = getattr(studio, 'kind_views', None)
                if views is not None:
                    views.set_document(kind)
        self.load_plan(post.key)
        return True

    def link_media(self, paths=None):
        post = self.current_post()
        if post is None:
            return False
        if paths is None:
            paths = [i.data(Qt.ItemDataRole.UserRole) for i in self.candidates.selectedItems()
                     if i.data(Qt.ItemDataRole.UserRole)]
        if not paths:
            QMessageBox.information(self, 'Медиа поста', 'Выберите файлы в списке «Подходящие файлы».')
            return False
        try:
            pm.link(self.db, self.pid, post.key, paths, project_root=self.root())
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, 'Медиа поста', 'Не привязано: ' + str(exc))
            return False
        self.load_plan(post.key)
        return True

    def unlink_media(self):
        post = self.current_post()
        paths = [i.data(Qt.ItemDataRole.UserRole) for i in self.linked.selectedItems()
                 if i.data(Qt.ItemDataRole.UserRole)]
        if post is None or not paths:
            return False
        pm.unlink(self.db, self.pid, post.key, paths)
        self.load_plan(post.key)
        return True

    def move_media(self, step):
        post = self.current_post()
        item = self.linked.currentItem()
        path = item.data(Qt.ItemDataRole.UserRole) if item else None
        if post is None or not path:
            return False
        order = pm.move(self.db, self.pid, post.key, path, step)
        self.load_plan(post.key)
        self.linked.setCurrentRow(order.index(path))
        return True

    def build_package(self):
        if not self.posts or not self.pid:
            return None
        if self.studio.active_document_id == self.plan.currentData():
            self.studio.save_document_if_changed()
            self.posts = pp.plan_posts(self.db, self.pid, self.plan.currentData())
        name = self.db.execute('SELECT name FROM projects WHERE id=?', (self.pid,)).fetchone()
        published = {k: p.published_on.strftime('%d.%m.%Y') for k, p in self.pubs.items()}
        try:
            receipt = pk.build(self.root(), self.posts, self.links, project_name=name[0] if name else '',
                               plan_title=self.plan.currentText(), published=published)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, 'Пакет', 'Пакет не собран: ' + str(exc))
            return None
        self.last_package = receipt['index']
        self.open_package_button.setEnabled(True)
        lines = [f'Пакет собран: {receipt["posts"]} пост(ов), папка {Path(receipt["folder"]).name}.']
        if receipt['without_media']:
            lines.append(f'Без медиа: {len(receipt["without_media"])} — ' + ', '.join(receipt['without_media'][:5])
                         + ('…' if len(receipt['without_media']) > 5 else '') + '.')
        if receipt['missing_files']:
            lines.append(f'Не найдено привязанных файлов: {receipt["missing_files"]}.')
        lines.append('Откройте index.html, чтобы копировать подписи и хэштеги.')
        self.studio.append_chat('Система', '\n'.join(lines))
        self.studio.statusBar().showMessage(lines[0], 8000)
        return receipt

    def _ask_date(self, title, default: date):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        lay = QVBoxLayout(dialog)
        lay.addWidget(QLabel('Дата выхода поста:'))
        edit = QDateEdit(QDate(default.year, default.month, default.day))
        edit.setCalendarPopup(True)
        edit.setDisplayFormat('dd.MM.yyyy')
        edit.setMaximumDate(QDate.currentDate())
        lay.addWidget(edit)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        lay.addWidget(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        q = edit.date()
        return date(q.year(), q.month(), q.day())

    def mark_published(self, on=None):
        post = self.current_post()
        if post is None:
            return False
        if on is None:
            default = post.day if post.day and post.day <= date.today() else date.today()
            on = self._ask_date('Опубликовано', default)
            if on is None:
                return False
        try:
            pr.mark_published(self.db, self.pid, post.key, on)
        except ValueError as exc:
            QMessageBox.warning(self, 'Опубликовано', str(exc))
            return False
        self.load_plan(post.key)
        return True

    def unmark(self):
        post = self.current_post()
        pub = self.pubs.get(post.key) if post else None
        if pub is None:
            return False
        extra = ' Внесённые цифры тоже будут удалены.' if pub.metrics else ''
        if QMessageBox.question(self, 'Снять отметку', 'Снять отметку «Опубликовано»?' + extra,
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return False
        pr.unmark(self.db, self.pid, post.key)
        self.load_plan(post.key)
        return True

    def enter_metrics(self, values=None):
        post = self.current_post()
        pub = self.pubs.get(post.key) if post else None
        if pub is None:
            return False
        if values is None:
            dialog = MetricsDialog(self, post.topic, pub.metrics)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return False
            values = dialog.values()
        try:
            pr.save_metrics(self.db, self.pid, post.key, values)
        except ValueError as exc:
            QMessageBox.warning(self, 'Цифры поста', str(exc))
            return False
        self.load_plan(post.key)
        return True

    def metrics_from_screenshot(self, path=None):
        post = self.current_post()
        if post is None or post.key not in self.pubs or self.job is not None:
            return False
        models = self.models()
        if not models.get('cloud'):
            QMessageBox.information(self, 'Цифры со скриншота',
                                    'Скриншот читает Claude, а облако для этого проекта не включено '
                                    '(нет ключа или нет согласия). Введите цифры вручную.')
            return False
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, 'Скриншот статистики поста', '',
                                                  'Изображения (*.png *.jpg *.jpeg *.webp)')
            if not path:
                return False
            from usage_ledger import estimate_text_cost
            from claude_route import billing_provider
            cost = estimate_text_cost(billing_provider(), pr.VISION_MODEL, 1800, 200)
            price = f' Оценка стоимости около ${cost:.3f}.' if cost is not None else ''
            if QMessageBox.question(self, 'Цифры со скриншота',
                                    'Отправить скриншот в Claude (один платный запрос)?' + price,
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.Yes) != QMessageBox.StandardButton.Yes:
                return False
        key = post.key
        self.shot_button.setEnabled(False)
        self.shot_button.setText('Читаю…')

        def done(metrics):
            self.job = None
            self.shot_button.setText('Цифры со скриншота…')
            current = self.current_post()
            if current is None or current.key != key:
                return
            dialog = MetricsDialog(self, 'Проверьте цифры со скриншота: ' + current.topic, metrics)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                try:
                    pr.save_metrics(self.db, self.pid, key, dialog.values(), source='screenshot')
                except ValueError as exc:
                    QMessageBox.warning(self, 'Цифры поста', str(exc))
            self.load_plan(key)

        def failed(message):
            self.job = None
            self.shot_button.setText('Цифры со скриншота…')
            self.show_publication()
            QMessageBox.warning(self, 'Цифры со скриншота', 'Не удалось прочитать: ' + message)

        self.job = _Job(lambda: pr.metrics_from_screenshot(path))
        self.job.done.connect(done)
        self.job.failed.connect(failed)
        self.job.start()
        return True

    def stop_reminder(self):
        post = self.current_post()
        if post is None or post.key not in self.pubs:
            return False
        pr.stop_reminder(self.db, self.pid, post.key)
        self.load_plan(post.key)
        return True

    def load_archive(self, path=None):
        if not self.pid or not self.posts:
            QMessageBox.information(self, 'Архив Instagram', 'Сначала выберите контент-план с постами.')
            return None
        if path is None:
            path, _ = QFileDialog.getOpenFileName(
                self, 'Архив Instagram («Скачать информацию», формат JSON)', '',
                'Архив Instagram (*.zip *.json)')
            if not path:
                return None
        try:
            items = pr.read_archive(path)
            applied = pr.apply_archive(self.db, self.pid, self.posts, items)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, 'Архив Instagram', str(exc))
            return None
        lines = [f'Архив Instagram: публикаций в архиве {len(items)}, сопоставлено с планом {len(applied)}.']
        for post, item, reason in applied[:8]:
            lines.append(f'• {post.topic} — {item.taken.strftime("%d.%m.%Y")} ({reason})')
        if len(applied) > 8:
            lines.append(f'… и ещё {len(applied) - 8}')
        self.studio.append_chat('Система', '\n'.join(lines))
        self.load_plan()
        return applied
