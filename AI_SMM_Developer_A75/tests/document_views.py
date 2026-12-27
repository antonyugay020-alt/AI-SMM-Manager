"""Qt views of a project document (decision Q25, stage 6).

| Document     | Extra views                                                  |
|--------------|--------------------------------------------------------------|
| Strategy     | Mind map · Goals and KPI (editable table) · Charts           |
| Plan         | Stages (editable table) · Gantt                              |
| Content plan | Calendar · Post grid (as on Instagram) · Posts (editable)    |
| Tasks        | Board «К работе / В работе / Готово» · Deadlines calendar    |
| Analytics    | Charts                                                       |
| any          | Storyboard (cards + operator table) when the text has frames |

Views are built from the Markdown text (``document_model``).  Moving a card on
the board or editing a table cell rewrites the text in the editor, so the
change shows in every view and is saved by the normal document save.
"""
from __future__ import annotations

import re

from datetime import date
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QFrame, QGraphicsScene, QGraphicsView,
                               QGridLayout, QHBoxLayout, QHeaderView, QLabel, QListWidget,
                               QListWidgetItem, QMessageBox, QPushButton, QScrollArea, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

import document_model as dm

WEEKDAYS = ('Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс')
PALETTE = ('#327b77', '#c0703a', '#5b6bbf', '#8c5aa8', '#3d8f4f', '#b84a62')
EMPTY = {
    'mindmap': 'В документе нет заголовков и списков — карте не из чего строиться.',
    'kpi': 'В документе нет таблицы целей или KPI. Добавьте таблицу со столбцом «KPI» или «Цель».',
    'stages': 'В документе нет таблицы этапов. Добавьте таблицу со столбцом «Этап».',
    'gantt': 'Нет этапов с датами. Добавьте таблицу «Этап | Период» или строки «Этап — 01.12–15.12».',
    'calendar': 'В контент-плане нет таблицы с датами. Добавьте таблицу со столбцом «Дата».',
    'board': 'Нет задач. Добавьте таблицу со столбцом «Статус» или список «- [ ] задача (до 20.12)».',
    'charts': 'В таблицах документа нет числовых столбцов для графика.',
    'storyboard': 'Нет кадров. Добавьте таблицу со столбцом «Кадр» или строки «Кадр 1: …».',
}


def _empty(message):
    label = QLabel(message)
    label.setWordWrap(True)
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    label.setStyleSheet('color:#7b8794; padding:30px; font-size:14px;')
    return label


TEXT = '#e8eaed'
MUTED = '#9aa5b1'


def _text(scene, value, size=9, color=TEXT, bold=False):
    item = scene.addText(value, QFont('Segoe UI', size, QFont.Weight.Bold if bold else QFont.Weight.Normal))
    item.setDefaultTextColor(QColor(color))
    return item


class _FitView(QGraphicsView):
    """Graphics view that fits the whole picture when shown or resized."""

    def __init__(self):
        super().__init__()
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)

    def _fit(self):
        scene = self.scene()
        if scene is not None and not scene.itemsBoundingRect().isEmpty():
            rect = scene.itemsBoundingRect().adjusted(-12, -12, 12, 12)
            factor = min(self.viewport().width() / rect.width(), self.viewport().height() / rect.height(), 1.0)
            # Shrink to fit, but keep text readable: below 75 % the view scrolls instead.
            self.resetTransform()
            self.scale(max(factor, 0.75), max(factor, 0.75))

    def showEvent(self, event):
        super().showEvent(event)
        self._fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()


class _GraphicsView(_FitView):
    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))


def _box(scene, x, y, w, h, text, fill='#202c30', border='#327b77', color='#e8eaed', size=10):
    scene.addRect(x, y, w, h, QPen(QColor(border), 1.5), QBrush(QColor(fill)))
    item = scene.addText(text, QFont('Segoe UI', size))
    item.setDefaultTextColor(QColor(color))
    item.setTextWidth(w - 12)
    item.setPos(x + 6, y + 4)
    return item


def mind_map_scene(root: dm.Node) -> QGraphicsScene:
    """Left-to-right tree: each leaf gets a row, parents sit in the middle."""
    scene = QGraphicsScene()
    width, height, gap_x, gap_y = 210, 44, 60, 14
    rows = [0]

    def place(node, depth):
        if not node.children:
            y = rows[0] * (height + gap_y)
            rows[0] += 1
        else:
            ys = [place(child, depth + 1) for child in node.children]
            y = (ys[0] + ys[-1]) / 2
        x = depth * (width + gap_x)
        color = PALETTE[(depth - 1) % len(PALETTE)] if depth else '#17222d'
        _box(scene, x, y, width, height, node.text[:70], fill=color if depth else '#0f5b57',
             border='#9fd3cf' if not depth else color, size=10 if depth else 11)
        for child in node.children:
            child_y = child._y
            scene.addLine(x + width, y + height / 2, x + width + gap_x, child_y + height / 2,
                          QPen(QColor('#66a6a1'), 1.6))
        node._y = y
        return y

    place(root, 0)
    return scene


def gantt_scene(bars: list[dm.Bar]) -> QGraphicsScene:
    scene = QGraphicsScene()
    start = min(b.start for b in bars)
    end = max(b.end for b in bars)
    days = (end - start).days + 1
    label_w, day_w, row_h = 220, max(14, min(40, 900 // max(days, 1))), 30
    for i in range(days):
        day = start.fromordinal(start.toordinal() + i)
        x = label_w + i * day_w
        if day.weekday() >= 5:
            scene.addRect(x, 0, day_w, row_h * (len(bars) + 1), QPen(Qt.PenStyle.NoPen), QBrush(QColor('#1d262b')))
        if i % max(1, 44 // day_w) == 0 or day.day == 1:
            text = _text(scene, day.strftime('%d.%m'), 8, MUTED)
            text.setPos(x - 4, 2)
    for row, bar in enumerate(bars, 1):
        y = row * row_h
        label = _text(scene, bar.name[:40], 9)
        label.setPos(0, y + 4)
        x = label_w + (bar.start - start).days * day_w
        w = ((bar.end - bar.start).days + 1) * day_w
        scene.addRect(x, y + 6, w, row_h - 12, QPen(QColor('#1f5552')),
                      QBrush(QColor(PALETTE[(row - 1) % len(PALETTE)])))
        period = _text(scene, f'{bar.start:%d.%m}–{bar.end:%d.%m}', 8, '#ffffff')
        period.setPos(x + 2, y + 6)
    today = date.today()
    if start <= today <= end:
        x = label_w + (today - start).days * day_w
        scene.addLine(x, 0, x, row_h * (len(bars) + 1), QPen(QColor('#d9534f'), 2))
    return scene


def chart_scene(series: dm.Series) -> QGraphicsScene:
    scene = QGraphicsScene()
    title = _text(scene, series.title, 11, bold=True)
    title.setPos(0, 0)
    top = max(max(series.values), 0) or 1
    bottom = min(min(series.values), 0)
    span = (top - bottom) or 1
    height, bar_w, gap = 220, 46, 22
    base_y = 40 + height * top / span
    for i, (label, value) in enumerate(zip(series.labels, series.values)):
        x = 10 + i * (bar_w + gap)
        h = height * abs(value) / span
        y = base_y - h if value >= 0 else base_y
        scene.addRect(x, y, bar_w, h, QPen(Qt.PenStyle.NoPen), QBrush(QColor(PALETTE[i % len(PALETTE)])))
        shown = f'{value:g}'
        val = _text(scene, shown, 8)
        val.setPos(x, y - 18 if value >= 0 else y + h)
        name = _text(scene, str(label)[:16], 8, MUTED)
        name.setTextWidth(bar_w + gap)
        name.setPos(x - 4, 40 + height + 6)
    scene.addLine(0, base_y, 10 + len(series.values) * (bar_w + gap), base_y, QPen(QColor('#6b7785')))
    return scene


class EditableTable(QTableWidget):
    """A Markdown table of the document; edits are written back to the text."""

    def __init__(self, table: dm.Table, on_change):
        super().__init__(len(table.rows), len(table.header))
        self.table, self.on_change = table, on_change
        self.setHorizontalHeaderLabels(table.header)
        for r, row in enumerate(table.rows):
            for c, value in enumerate(row):
                self.setItem(r, c, QTableWidgetItem(value))
        # 1.3: text columns get the room and wrap; short number columns stay narrow.
        self.setWordWrap(True)
        header = self.horizontalHeader()
        for c in range(len(table.header)):
            texts = [row[c] for row in table.rows if c < len(row)]
            numeric = texts and all(len(t) <= 12 for t in texts)
            header.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents if numeric
                                        else QHeaderView.ResizeMode.Stretch)
        self.resizeRowsToContents()
        self.itemChanged.connect(self._changed)

    def values(self):
        return [[(self.item(r, c).text() if self.item(r, c) else '') for c in range(self.columnCount())]
                for r in range(self.rowCount())]

    def _changed(self, _item):
        self.on_change(self.table, self.table.header, self.values())


class TaskBoard(QWidget):
    """Three columns; dragging a card between them changes its status."""

    moved = Signal(object, str)
    removed = Signal(object)

    def __init__(self, items: list[dm.TaskItem]):
        super().__init__()
        layout = QHBoxLayout(self)
        self.columns = {}
        for status in dm.STATUSES:
            box = QVBoxLayout()
            title = QLabel(f'<b>{status}</b>')
            box.addWidget(title)
            listing = _BoardColumn(self, status)
            box.addWidget(listing, 1)
            layout.addLayout(box, 1)
            self.columns[status] = listing
        for item in items:
            due = f'\nсрок: {item.due_text}' if item.due_text else ''
            overdue = item.due and item.status != 'Готово' and item.due < date.today()
            card = QListWidgetItem(item.title + due + ('  ⚠ просрочено' if overdue else ''))
            card.setData(Qt.ItemDataRole.UserRole, item)
            self.columns[item.status].addItem(card)

    def move(self, item: dm.TaskItem, status: str):
        if item.status != status:
            self.moved.emit(item, status)

    def card_menu(self, column, point):
        """Right click on a card: move, copy its text, delete (1.2)."""
        card = column.itemAt(point)
        if card is None:
            return
        column.setCurrentItem(card)
        item = card.data(Qt.ItemDataRole.UserRole)
        from PySide6.QtWidgets import QApplication, QMenu
        menu = QMenu(column)
        move_to = menu.addMenu('Перенести в')
        for status in dm.STATUSES:
            action = move_to.addAction(status, lambda s=status: self.move(item, s))
            action.setEnabled(status != item.status)
        menu.addAction('Скопировать текст', lambda: QApplication.clipboard().setText(item.title))
        menu.addSeparator()
        menu.addAction('Удалить задачу\tDel', lambda: self.removed.emit(item))
        popup(menu, column.mapToGlobal(point))


def popup(menu, position):
    """Show a context menu (tests replace this function)."""
    return menu.exec(position)


class _BoardColumn(QListWidget):
    def __init__(self, board, status):
        super().__init__()
        self.board, self.status = board, status
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setWordWrap(True)
        self.setSpacing(4)
        self.setStyleSheet('QListWidget::item { background:#202c30; color:#e8eaed; border-radius:6px; padding:8px; }')
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(lambda point: board.card_menu(self, point))

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Delete and self.currentItem() is not None:
            self.board.removed.emit(self.currentItem().data(Qt.ItemDataRole.UserRole))
            return
        super().keyPressEvent(event)

    def dropEvent(self, event):
        source = event.source()
        if isinstance(source, _BoardColumn) and source.currentItem() is not None:
            item = source.currentItem().data(Qt.ItemDataRole.UserRole)
            event.ignore()
            self.board.move(item, self.status)
            return
        super().dropEvent(event)


def calendar_widget(posts: list[dm.Post], weeks) -> QTableWidget:
    table = QTableWidget(len(weeks), 7)
    table.setHorizontalHeaderLabels(list(WEEKDAYS))
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setWordWrap(True)
    by_day = {}
    for post in posts:
        if post.day:
            by_day.setdefault(post.day, []).append(post)
    for r, week in enumerate(weeks):
        for c, day in enumerate(week):
            lines = [f'{day:%d.%m}']
            for post in by_day.get(day, []):
                lines.append(f'• {post.format or "пост"}: {post.topic or post.caption[:40]}')
            cell = QTableWidgetItem('\n'.join(lines))
            cell.setToolTip('\n'.join(lines))
            if day in by_day:
                cell.setBackground(QColor('#173f3c'))
                cell.setForeground(QColor(TEXT))
            table.setItem(r, c, cell)
        table.setRowHeight(r, 92)
    table.setVerticalHeaderLabels([f'{w[0]:%d.%m}' for w in weeks])
    return table


def post_grid(posts: list[dm.Post]) -> QWidget:
    """Square cards that wrap like the Instagram profile grid."""
    from PySide6.QtCore import QSize
    grid = QListWidget()
    grid.setViewMode(QListWidget.ViewMode.IconMode)
    grid.setResizeMode(QListWidget.ResizeMode.Adjust)
    grid.setMovement(QListWidget.Movement.Static)
    grid.setWrapping(True)
    grid.setWordWrap(True)
    grid.setSpacing(6)
    grid.setGridSize(QSize(214, 214))
    grid.setStyleSheet('QListWidget { background:#0f1417; } QListWidget::item { background:#202c30; '
                       'color:#e8eaed; border-radius:4px; padding:8px; width:196px; height:196px; }')
    for post in posts:
        caption = post.caption[:150] + ('…' if len(post.caption) > 150 else '')
        text = f'{post.format or "Пост"} · {post.when}\n{post.topic}\n\n{caption}'.strip()
        item = QListWidgetItem(text)
        item.setSizeHint(QSize(204, 204))
        item.setTextAlignment(int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop))
        item.setToolTip(post.caption)
        grid.addItem(item)
    return grid


def storyboard_widget(frames: list[dm.Frame]) -> QWidget:
    holder = QWidget()
    layout = QVBoxLayout(holder)
    cards = QWidget()
    grid = QGridLayout(cards)
    for i, frame in enumerate(frames):
        card = QFrame()
        card.setMinimumSize(240, 150)
        card.setObjectName('storyCard')
        card.setStyleSheet('QFrame#storyCard { background:#202c30; border:1px solid #33464b; border-radius:6px; color:#e8eaed; }'
                           ' QLabel { border:none; background:transparent; color:#e8eaed; }')
        box = QVBoxLayout(card)
        head = QLabel(f'<b>Кадр {frame.number}</b>' + (f' · {frame.shot}' if frame.shot else '')
                      + (f' · {frame.duration}' if frame.duration else ''))
        box.addWidget(head)
        for text, style in ((frame.action, ''), (frame.text and '«' + frame.text + '»', 'color:#b9c4c7;'),
                            (frame.reference and 'Референс: ' + frame.reference, 'color:#e0b872;')):
            if text:
                label = QLabel(text)
                label.setWordWrap(True)
                label.setStyleSheet('border:none; background:transparent;' + style)
                box.addWidget(label)
        box.addStretch(1)
        grid.addWidget(card, i // 3, i % 3)
    layout.addWidget(cards)
    table = QTableWidget(len(frames), 6)
    table.verticalHeader().setVisible(False)
    table.setHorizontalHeaderLabels(['Кадр', 'План', 'Что в кадре', 'Текст / звук', 'Длит.', 'Референс'])
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    for r, f in enumerate(frames):
        for c, value in enumerate((f.number, f.shot, f.action, f.text, f.duration, f.reference)):
            table.setItem(r, c, QTableWidgetItem(value))
    layout.addWidget(QLabel('<b>Таблица для оператора</b>'))
    layout.addWidget(table)
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setWidget(holder)
    return scroll


def views_for(kind: str, text: str) -> list[str]:
    """Which extra tabs a document of this kind with this text gets."""
    plan = {'strategy': ['mindmap', 'kpi', 'charts'], 'plans': ['stages', 'gantt'],
            'calendar': ['calendar', 'grid', 'posts'], 'tasks': ['board', 'deadlines'],
            'analytics': ['charts']}.get(kind, [])
    if dm.storyboard(text):
        plan = plan + ['storyboard']
    return plan


def extra_views(kind: str, text: str, primary) -> list[str]:
    """1.3: views any document gets when its text allows them, after the views of its kind:
    a mind map from its headings, charts from numeric tables, a timeline from dated stages."""
    out = []
    if not text.strip():
        return out
    if 'mindmap' not in primary and len(dm.outline(text).children) >= 2:
        out.append('mindmap')
    if 'charts' not in primary and dm.chart_series(text):
        out.append('charts')
    if 'gantt' not in primary and len(dm.gantt(text)) >= 2:
        out.append('gantt')
    return out


def all_views(kind: str, text: str) -> list[str]:
    primary = views_for(kind, text)
    return primary + extra_views(kind, text, primary)


TITLES = {'mindmap': 'Ментальная карта', 'kpi': 'Цели и KPI', 'charts': 'Графики', 'stages': 'Таблица этапов',
          'gantt': 'Диаграмма Ганта', 'calendar': 'Календарь', 'grid': 'Сетка постов', 'posts': 'Таблица постов',
          'board': 'Доска задач', 'deadlines': 'Календарь сроков', 'storyboard': 'Раскадровка'}


class DocumentViews:
    """Adds the kind-specific tabs to the document view and keeps them current."""

    def __init__(self, studio, tabs, fixed_tabs: int):
        self.studio, self.tabs, self.fixed = studio, tabs, fixed_tabs
        self.kind = None
        self.keys: list[str] = []
        self._dirty = set()
        self._writing = False
        self._timer = QTimer(tabs)
        self._timer.setSingleShot(True)
        self._timer.setInterval(600)
        self._timer.timeout.connect(self._text_settled)
        tabs.currentChanged.connect(self._tab_changed)
        studio.document_editor.textChanged.connect(self._timer.start)
        export = QPushButton('⬇ Экспорт вида')
        export.setToolTip('Сохранить открытый вид: таблицу — в Excel, остальное — в PDF или PNG')
        export.clicked.connect(self.export_current)
        self.export_button = export  # 1.3: shown at the end of the view buttons (document_viewbar)
        self.on_change = []          # called after the set of views changed

    # ------------------------------------------------------------- tabs
    def text(self):
        return self.studio.document_editor.toPlainText()

    def _dated(self, posts):
        """«День 1…7» plans (owner rc13 run): take the dates the publication
        list uses, so the calendar shows the same days."""
        if any(p.day for p in posts):
            return posts
        studio = self.studio
        try:
            import publication_posts as pp
            planned = pp.plan_posts(studio.db, studio.current_project, studio.active_document_id)
        except Exception:
            return posts
        days = [p.day for p in planned]
        if len(days) != len(posts) or not any(days):
            return posts
        return [dm.Post(day, p.when, p.format, p.topic, p.caption, p.extra) for p, day in zip(posts, days)]

    def set_document(self, kind):
        """Called when a document is opened (kind may change)."""
        keys = all_views(kind, self.text()) if kind else []
        if keys != self.keys or kind != self.kind:
            current = self.tabs.currentIndex()
            while self.tabs.count() > self.fixed:
                widget = self.tabs.widget(self.fixed)
                self.tabs.removeTab(self.fixed)
                widget.deleteLater()
            self.kind, self.keys = kind, keys
            for key in keys:
                self.tabs.addTab(QWidget(), TITLES[key])
            if current >= self.tabs.count():
                self.tabs.setCurrentIndex(0)
            for callback in self.on_change:
                callback()
        self._dirty = set(self.keys)
        self._tab_changed(self.tabs.currentIndex())

    def _text_settled(self):
        if self._writing:
            return
        keys = all_views(self.kind, self.text()) if self.kind else []
        if keys != self.keys:
            self.set_document(self.kind)
            return
        self._dirty = set(self.keys)
        self._tab_changed(self.tabs.currentIndex())

    def _tab_changed(self, index):
        key = self.key_at(index)
        if key and key in self._dirty:
            self._dirty.discard(key)
            self._render(index, key)

    def key_at(self, index):
        pos = index - self.fixed
        return self.keys[pos] if 0 <= pos < len(self.keys) else None

    def _replace(self, index, widget):
        old = self.tabs.widget(index)
        title = self.tabs.tabText(index)
        blocked = self.tabs.blockSignals(True)
        try:
            self.tabs.removeTab(index)
            self.tabs.insertTab(index, widget, title)
            self.tabs.setCurrentIndex(index)
        finally:
            self.tabs.blockSignals(blocked)
        old.deleteLater()

    def build(self, key):
        """Return the widget for view ``key`` of the current text."""
        text = self.text()
        if key == 'mindmap':
            root = dm.outline(text, self.studio.document_title.text())
            if not root.children:
                return _empty(EMPTY['mindmap'])
            view = _GraphicsView()
            view.setScene(mind_map_scene(root))
            return view
        if key in ('kpi', 'stages', 'posts'):
            table = {'kpi': dm.kpi_table, 'stages': dm.stages_table,
                     'posts': lambda t: dm.find_table(t, 'дата', 'день', 'date')}[key](text)
            if table is None:
                return _empty(EMPTY['calendar' if key == 'posts' else key])
            return EditableTable(table, self._write_table)
        if key == 'gantt':
            bars = dm.gantt(text)
            if not bars:
                return _empty(EMPTY['gantt'])
            view = _GraphicsView()
            view.setScene(gantt_scene(bars))
            return view
        if key in ('calendar', 'grid'):
            posts = dm.content_posts(text)
            if not posts:
                return _empty(EMPTY['calendar'])
            if key == 'grid':
                return post_grid(posts)
            weeks = dm.calendar_weeks(self._dated(posts))
            return calendar_widget(self._dated(posts), weeks) if weeks else _empty(EMPTY['calendar'])
        if key == 'board':
            items = dm.tasks(text)
            if not items:
                return _empty(EMPTY['board'])
            board = TaskBoard(items)
            board.moved.connect(self._move_task)
            board.removed.connect(self._remove_task)
            return board
        if key == 'deadlines':
            items = [t for t in dm.tasks(text) if t.due]
            if not items:
                return _empty('У задач нет сроков. Укажите срок в столбце «Срок» или «(до 20.12)».')
            posts = [dm.Post(t.due, t.due_text, t.status, t.title, '', {}) for t in items]
            return calendar_widget(posts, dm.calendar_weeks(posts))
        if key == 'charts':
            series = dm.chart_series(text)
            if not series:
                return _empty(EMPTY['charts'])
            holder = QWidget()
            layout = QVBoxLayout(holder)
            for s in series[:6]:
                view = _GraphicsView()
                view.setScene(chart_scene(s))
                view.setMinimumHeight(330)
                layout.addWidget(view)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setWidget(holder)
            return scroll
        if key == 'storyboard':
            frames = dm.storyboard(text)
            return storyboard_widget(frames) if frames else _empty(EMPTY['storyboard'])
        return _empty('')

    def _render(self, index, key):
        try:
            widget = self.build(key)
        except Exception as exc:  # a view must never break the editor
            widget = _empty('Вид не построен: ' + str(exc))
        self._replace(index, widget)

    # ----------------------------------------------------------- write back
    def _set_text(self, text):
        if text == self.text():
            return
        self._writing = True
        try:
            self.studio.document_editor.setPlainText(text)
        finally:
            self._writing = False
        self._dirty = set(self.keys)
        self._dirty.discard(self.key_at(self.tabs.currentIndex()))

    def _write_table(self, table, header, rows):
        current = [t for t in dm.tables(self.text()) if t.start == table.start]
        if not current:
            return
        self._set_text(dm.replace_table(self.text(), current[0], header, rows))

    def _move_task(self, item, status):
        try:
            self._set_text(dm.set_task_status(self.text(), item, status))
        except ValueError as exc:
            QMessageBox.warning(self.studio, 'Доска задач', str(exc))
        else:
            self._board_changed(item, status)
        index = self.tabs.currentIndex()
        self._render(index, self.key_at(index))

    def _remove_task(self, item):
        answer = QMessageBox.question(self.studio, 'Удалить задачу',
                                      f'Удалить задачу «{item.title}» из документа?',
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self._set_text(dm.remove_task(self.text(), item))
        except ValueError as exc:
            QMessageBox.warning(self.studio, 'Доска задач', str(exc))
        else:
            self._board_changed(item, None)
        index = self.tabs.currentIndex()
        self._render(index, self.key_at(index))

    def _board_changed(self, item, status):
        hook = getattr(self.studio, 'board_task_changed', None)
        if callable(hook):
            hook(item, status)

    # --------------------------------------------------------------- export
    def export_current(self):
        widget = self.tabs.currentWidget()
        name = (self.studio.document_title.text().strip() or 'документ') + ' — ' + self.tabs.tabText(
            self.tabs.currentIndex())
        if isinstance(widget, QTableWidget):
            path, _ = QFileDialog.getSaveFileName(self.studio, 'Экспорт таблицы', name + '.xlsx',
                                                  'Excel (*.xlsx)')
            if path:
                export_table_xlsx(widget, Path(path), self.tabs.tabText(self.tabs.currentIndex()))
                self.studio.statusBar().showMessage('Таблица сохранена: ' + path, 8000)
            return
        path, _ = QFileDialog.getSaveFileName(self.studio, 'Экспорт вида', name + '.pdf',
                                              'PDF (*.pdf);;PNG (*.png)')
        if path:
            export_widget(widget, Path(path))
            self.studio.statusBar().showMessage('Вид сохранён: ' + path, 8000)


def _excel_value(text: str):
    """Plain numbers become Excel numbers; everything else (12%, phones, dates) stays text."""
    s = text.strip().replace('\u00a0', ' ')
    if re.fullmatch(r'-?\d{1,3}(?: \d{3})+|-?\d+', s):
        return int(s.replace(' ', ''))
    if re.fullmatch(r'-?\d+[.,]\d+', s):
        return float(s.replace(',', '.'))
    return text


def export_table_xlsx(table: QTableWidget, path: Path, title: str = 'Таблица'):
    from openpyxl import Workbook
    from openpyxl.styles import Font
    book = Workbook()
    sheet = book.active
    sheet.title = (title or 'Таблица')[:31]
    headers = [table.horizontalHeaderItem(c).text() if table.horizontalHeaderItem(c) else ''
               for c in range(table.columnCount())]
    sheet.append(headers)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for r in range(table.rowCount()):
        values = []
        for c in range(table.columnCount()):
            text = table.item(r, c).text() if table.item(r, c) else ''
            values.append(_excel_value(text))
        sheet.append(values)
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str) and cell.value[:1] in '=+-@':
                cell.data_type = 's'  # document text is never run as an Excel formula
    for c, head in enumerate(headers, 1):
        width = max([len(head)] + [len(str(sheet.cell(r, c).value or '')) for r in range(2, sheet.max_row + 1)])
        sheet.column_dimensions[sheet.cell(1, c).column_letter].width = min(60, max(10, width + 2))
    book.save(str(path))


def export_widget(widget, path: Path):
    """PNG of the view, or a one-page PDF with the view scaled to fit."""
    scene = widget.scene() if isinstance(widget, QGraphicsView) else None
    if scene is not None:
        rect = scene.itemsBoundingRect().adjusted(-10, -10, 10, 10)
        from PySide6.QtGui import QImage
        image = QImage(int(rect.width() * 2), int(rect.height() * 2), QImage.Format.Format_ARGB32)
        image.fill(QColor('#ffffff'))
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        scene.render(painter, QRectF(image.rect()), rect)
        painter.end()
    else:
        target = widget.widget() if isinstance(widget, QScrollArea) and widget.widget() else widget
        image = target.grab().toImage()
    if path.suffix.lower() == '.png':
        image.save(str(path), 'PNG')
        return
    from PySide6.QtGui import QPageLayout, QPageSize, QPdfWriter
    writer = QPdfWriter(str(path))
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    if image.width() > image.height():
        writer.setPageOrientation(QPageLayout.Orientation.Landscape)
    painter = QPainter(writer)
    page = painter.viewport()
    scale = min(page.width() / max(1, image.width()), page.height() / max(1, image.height()))
    w, h = image.width() * scale, image.height() * scale
    painter.drawImage(QRectF(0, 0, w, h), image)
    painter.end()
