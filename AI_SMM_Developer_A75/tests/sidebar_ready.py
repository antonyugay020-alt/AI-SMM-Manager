"""«Готовое» in the sidebar (1.2): the project's processing results, ready to drag on.

The list mirrors the «Результат» column of «Обработка контента» (studio.result_versions). Results
can be dragged anywhere that takes files: the publications gallery and blocks, the sources, the
video timeline, Windows Explorer. Double-click opens the result; the context menu sends it on.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from PySide6.QtCore import QMimeData, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDrag, QIcon, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QListWidget, QListWidgetItem, QMenu

IMAGES = {'.png', '.jpg', '.jpeg', '.webp', '.bmp'}


class ReadyList(QListWidget):
    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        self.setObjectName('readyList')
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragOnly)
        self.setIconSize(QSize(36, 28))
        self.setTextElideMode(Qt.ElideRight)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setMinimumHeight(70)
        self.setMaximumHeight(170)
        self.setToolTip('Готовые результаты проекта (они же уже лежат в «Публикациях» → «Готовые материалы»). '
                        'Перетащите в исходники, на шкалу видео, в блок публикаций или в Проводник. '
                        'Двойной щелчок — открыть, правый щелчок — действия.')
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self.menu)
        self.itemDoubleClicked.connect(lambda _item: self.open_selected())

    # ---- contents
    def paths(self):
        return [str(p) for p in getattr(self.studio, 'result_versions', []) if p and Path(p).is_file()]

    def refill(self, *_args):
        from media_names import friendly_name
        self.clear()
        for path in self.paths():
            name = friendly_name(path)
            if Path(path).suffix.lower() in IMAGES:
                name = name.replace('🖼 ', '')   # the thumbnail already says it is a picture
            item = QListWidgetItem(name)
            item.setData(Qt.UserRole, path)
            item.setToolTip(path)
            if Path(path).suffix.lower() in IMAGES:
                from PySide6.QtCore import QSize
                from media_preview_image import load_preview
                pix = load_preview(path, QSize(36, 28))
                if not pix.isNull():
                    item.setIcon(QIcon(pix.scaled(36, 28, Qt.KeepAspectRatio, Qt.SmoothTransformation)))
            self.addItem(item)
        header = getattr(self.studio, 'ready_header', None)
        if header is not None:
            header.setText(f'ГОТОВОЕ · {self.count()}' if self.count() else 'ГОТОВОЕ')

    def selected_paths(self):
        paths = [i.data(Qt.UserRole) for i in self.selectedItems() if i.data(Qt.UserRole)]
        if not paths and self.currentItem() is not None and self.currentItem().data(Qt.UserRole):
            paths = [self.currentItem().data(Qt.UserRole)]
        return paths

    # ---- drag out as files
    def mimeData(self, items):
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(i.data(Qt.UserRole)) for i in items if i.data(Qt.UserRole)])
        return data

    def startDrag(self, _actions):
        paths = self.selected_paths()
        if not paths:
            return
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(p) for p in paths])
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.exec(Qt.CopyAction)

    # ---- actions
    def open_selected(self):
        paths = self.selected_paths()
        if not paths:
            return
        versions = getattr(self.studio, 'result_versions', [])
        if paths[0] in versions:
            self.studio.result_list.setCurrentRow(versions.index(paths[0]))
            self.studio.open_workspace_file('result')

    def go_to_publications(self):
        # Every processing result is already copied to «Готовые материалы» when it is made.
        self.studio.show_section('publishing')

    def to_sources(self):
        paths = self.selected_paths()
        if paths:
            self.studio.add_working_sources(paths)

    def show_in_folder(self):
        paths = self.selected_paths()
        if not paths:
            return
        if os.name == 'nt':
            subprocess.Popen(['explorer', '/select,', str(Path(paths[0]))])
        else:
            subprocess.Popen(['xdg-open', str(Path(paths[0]).parent)])

    def menu(self, point):
        if self.itemAt(point) is None:
            return
        menu = QMenu(self)
        menu.addAction('Открыть крупно', self.open_selected)
        menu.addAction('↗ Перейти в «Публикации»', self.go_to_publications)
        menu.addAction('↺ Взять в обработку как исходник', self.to_sources)
        menu.addSeparator()
        menu.addAction('Открыть расположение', self.show_in_folder)
        menu.exec(self.mapToGlobal(point))


def attach(studio, layout, after):
    """Add «ГОТОВОЕ» right after the widget `after` and keep it in step with the «Результат» column."""
    from sidebar_ui import section_label
    index = layout.indexOf(after) + 1
    studio.ready_header = section_label('ГОТОВОЕ')
    studio.ready_list = ReadyList(studio)
    layout.insertWidget(index, studio.ready_header)
    layout.insertWidget(index + 1, studio.ready_list)
    model = studio.result_list.model()
    # The list and studio.result_versions change in separate statements: redraw once both settled.
    later = lambda *_a: QTimer.singleShot(0, studio.ready_list.refill)
    for signal in (model.rowsInserted, model.rowsRemoved, model.modelReset):
        signal.connect(later)
    studio.ready_list.refill()
    return studio.ready_list
