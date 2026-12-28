"""1.3 UI step 1: the document view picker.

The document page keeps its QTabWidget (every view is still a tab, so code and tests that pick a tab
keep working), but the tab strip is hidden. Instead a row of buttons shows every view the open
document has — «Документ», «Текст», «Блок-схема», «Таблицы» and the views its content allows
(ментальная карта, графики, Гант, календарь, доска, раскадровка…). The row wraps onto a second
line when the page is narrow, so no view is hidden behind a scroll arrow.
"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QButtonGroup, QLayout, QSizePolicy, QToolButton, QWidget

# Short names and hints for the buttons; the tab text stays the full name.
LABELS = {
    'Документ': ('📄 Документ', 'Готовый вид документа: заголовки, списки и таблицы'),
    'Текст': ('✎ Текст', 'Править текст документа (Markdown)'),
    'Блок-схема': ('⇣ Блок-схема', 'Разделы документа одной схемой сверху вниз'),
    'Таблицы': ('▦ Таблицы', 'Таблица из документа отдельно'),
    'Ментальная карта': ('✳ Карта', 'Ментальная карта по заголовкам документа'),
    'Цели и KPI': ('🎯 KPI', 'Цели и KPI таблицей: можно править прямо в ячейках'),
    'Графики': ('📈 Графики', 'Графики по числовым столбцам таблиц'),
    'Таблица этапов': ('▦ Этапы', 'Этапы и сроки таблицей'),
    'Диаграмма Ганта': ('▤ Гант', 'Этапы на шкале времени'),
    'Календарь': ('📅 Календарь', 'Публикации по дням недели'),
    'Сетка постов': ('▦ Сетка', 'Посты карточками, как в ленте'),
    'Таблица постов': ('▦ Посты', 'Посты таблицей: можно править прямо в ячейках'),
    'Доска задач': ('☰ Доска', 'Задачи по колонкам: перетаскивайте карточки мышью'),
    'Календарь сроков': ('📅 Сроки', 'Задачи по срокам'),
    'Раскадровка': ('🎬 Раскадровка', 'Кадры съёмки карточками'),
}


class FlowLayout(QLayout):
    """Lays widgets out left to right and wraps onto the next line."""

    def __init__(self, parent=None, spacing=6):
        super().__init__(parent)
        self._items = []
        self._spacing = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._arrange(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._arrange(rect, apply=True)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        widest = 0
        for item in self._items:
            widest = max(widest, item.sizeHint().width())
        parent = self.parentWidget()
        width = parent.width() if parent is not None and parent.width() > widest else max(widest, 600)
        return QSize(widest, self.heightForWidth(width))

    def _arrange(self, rect, apply):
        x, y, line = rect.x(), rect.y(), 0
        for item in self._items:
            hint = item.sizeHint()
            if x + hint.width() > rect.right() + 1 and line > 0:
                x, y, line = rect.x(), y + line + self._spacing, 0
            if apply:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + self._spacing
            line = max(line, hint.height())
        return y + line - rect.y()


class ViewBar(QWidget):
    """Buttons for the views of a QTabWidget whose own tab strip is hidden."""

    def __init__(self, tabs, extra=None, parent=None):
        super().__init__(parent)
        self.tabs = tabs
        self.extra = extra  # e.g. «Экспорт вида…», kept at the end of the row
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.group.idClicked.connect(self._picked)
        self.layout_ = FlowLayout(self)
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        # The window theme styles the buttons (1.2 UI step 3); STYLE stays for a window without one.
        if not (self.window() and self.window().styleSheet()):
            self.setStyleSheet(STYLE)
        tabs.tabBar().hide()
        tabs.currentChanged.connect(self.sync)
        self.refresh()

    def titles(self):
        return [self.tabs.tabText(i) for i in range(self.tabs.count())]

    def buttons(self):
        return list(self.group.buttons())

    def refresh(self):
        """Rebuild the buttons after the set of views changed."""
        for button in self.group.buttons():
            self.group.removeButton(button)
        while self.layout_.count():
            item = self.layout_.takeAt(0)
            widget = item.widget()
            if widget is not None and widget is not self.extra:
                widget.deleteLater()
        for index, title in enumerate(self.titles()):
            label, hint = LABELS.get(title, (title, title))
            button = QToolButton()
            button.setText(label)
            button.setToolTip(hint)
            button.setCheckable(True)
            button.setObjectName('viewButton')
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
            button.setAccessibleName(title)
            self.group.addButton(button, index)
            self.layout_.addWidget(button)
        if self.extra is not None:
            self.layout_.addWidget(self.extra)
            self.extra.show()
        self.sync(self.tabs.currentIndex())
        self.layout_.invalidate()
        self.updateGeometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.layout_.heightForWidth(self.width()) != self.height():
            self.updateGeometry()

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self.layout_.heightForWidth(width)

    def sync(self, index):
        button = self.group.button(index)
        if button is not None and not button.isChecked():
            blocked = self.group.blockSignals(True)
            button.setChecked(True)
            self.group.blockSignals(blocked)

    def _picked(self, index):
        if self.tabs.currentIndex() != index:
            self.tabs.setCurrentIndex(index)

    def pick(self, title):
        """Select a view by its full name; True when the document has it."""
        titles = self.titles()
        if title not in titles:
            return False
        self.tabs.setCurrentIndex(titles.index(title))
        return True


STYLE = """
QToolButton#viewButton { background:#1d2328; color:#c9d1d9; border:1px solid #2f3a42; border-radius:12px;
                         padding:4px 11px; }
QToolButton#viewButton:hover { border-color:#327b77; color:#e8eaed; }
QToolButton#viewButton:checked { background:#327b77; color:#ffffff; border-color:#327b77; }
"""
