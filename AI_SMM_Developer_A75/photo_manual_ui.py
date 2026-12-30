"""Вкладка «Ручная правка» окна «Фото-инструменты» (версия 1.2).

Холст слева показывает фото с рамкой кадрирования: рамку рисуют и двигают мышью,
за углы меняют размер. Надписи и наклейки перетаскиваются мышью, колесо меняет
их размер, двойной клик по надписи — изменить текст. В режиме «Кисть» мышью
закрашивают место для местной правки (размыть, осветлить, затемнить, сгладить).
Справа — поворот, отражение, выравнивание, свет, надписи, наклейки и кисть.
"""
from __future__ import annotations

import copy
import io

from PIL import Image
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QInputDialog, QLabel, QPushButton, QScrollArea, QSlider,
                               QVBoxLayout, QWidget)

import photo_manual as pm

HANDLE = 9


def _qimage(image: Image.Image) -> QImage:
    buf = io.BytesIO()
    image.convert('RGB').save(buf, 'PNG')
    return QImage.fromData(buf.getvalue(), 'PNG')


def _qimage_rgba(image: Image.Image) -> QImage:
    buf = io.BytesIO()
    image.convert('RGBA').save(buf, 'PNG')
    return QImage.fromData(buf.getvalue(), 'PNG')


class ManualCanvas(QWidget):
    """Фото с рамкой кадра, надписями и наклейками, которые двигаются мышью."""
    changed = Signal()          # настройки изменены мышью
    selected = Signal(object)
    edit_text = Signal(object)

    def __init__(self, tab):
        super().__init__()
        self.tab = tab
        self.image = None       # QImage предпросмотра (без кадрирования)
        self.size_px = (1, 1)
        self.area = (0, 0, 1, 1)
        self.boxes = {}
        self.mode = 'crop'      # crop | brush | local (1.5: маска локальной правки)
        self.drag = None
        self.mask = None        # QImage кисти, в пикселях предпросмотра
        self.brush_size = 40
        self.setMinimumSize(420, 380)
        self.setMouseTracking(True)

    @property
    def m(self):
        return self.tab.m

    def show_render(self, image: Image.Image, area, boxes):
        self.image = _qimage(image)
        self.size_px = image.size
        self.area, self.boxes = area, boxes
        if self.mask is None or self.mask.size() != self.image.size():
            self.mask = QImage(self.image.size(), QImage.Format.Format_ARGB32)
            self.mask.fill(Qt.GlobalColor.transparent)
        self.update()

    # ---- координаты
    def frame(self):
        w, h = self.size_px
        scale = min((self.width() - 16) / w, (self.height() - 16) / h)
        return scale, QRectF((self.width() - w * scale) / 2, (self.height() - h * scale) / 2, w * scale, h * scale)

    def to_px(self, pos):
        scale, rect = self.frame()
        return (pos.x() - rect.left()) / scale, (pos.y() - rect.top()) / scale

    def to_view(self, box):
        scale, rect = self.frame()
        return QRectF(rect.left() + box[0] * scale, rect.top() + box[1] * scale,
                      (box[2] - box[0]) * scale, (box[3] - box[1]) * scale)

    def crop_view(self):
        w, h = self.size_px
        c = self.m.crop or (0.0, 0.0, 1.0, 1.0)
        return self.to_view((c[0] * w, c[1] * h, c[2] * w, c[3] * h))

    # ---- рисование
    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor('#0f1417'))
        if self.image is None:
            p.setPen(QColor('#9aa5a8'))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, 'Нет фото')
            return
        _, rect = self.frame()
        p.drawImage(rect, self.image)
        if self.mode == 'local':
            panel = getattr(self.tab, 'local_panel', None)
            if panel is not None:
                panel.paint_overlay(p, self)
            return
        if self.mode == 'brush':
            p.setOpacity(0.5)
            p.drawImage(rect, self.mask)
            p.setOpacity(1.0)
            return
        crop = self.crop_view()
        if self.m.crop:
            shade = QColor(0, 0, 0, 140)
            p.fillRect(QRectF(rect.left(), rect.top(), rect.width(), crop.top() - rect.top()), shade)
            p.fillRect(QRectF(rect.left(), crop.bottom(), rect.width(), rect.bottom() - crop.bottom()), shade)
            p.fillRect(QRectF(rect.left(), crop.top(), crop.left() - rect.left(), crop.height()), shade)
            p.fillRect(QRectF(crop.right(), crop.top(), rect.right() - crop.right(), crop.height()), shade)
            p.setPen(QPen(QColor(255, 255, 255, 90), 1))
            for i in (1, 2):   # правило третей
                x = crop.left() + crop.width() * i / 3
                y = crop.top() + crop.height() * i / 3
                p.drawLine(QPointF(x, crop.top()), QPointF(x, crop.bottom()))
                p.drawLine(QPointF(crop.left(), y), QPointF(crop.right(), y))
            p.setPen(QPen(QColor('#ffffff'), 2))
            p.drawRect(crop)
            p.setBrush(QColor('#ffffff'))
            for corner in (crop.topLeft(), crop.topRight(), crop.bottomLeft(), crop.bottomRight()):
                p.drawRect(QRectF(corner.x() - HANDLE / 2, corner.y() - HANDLE / 2, HANDLE, HANDLE))
        selected = self.tab.selection
        for item_id, box in self.boxes.items():
            if selected is not None and selected.id == item_id:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor('#ffd54a'), 1.5, Qt.PenStyle.DashLine))
                p.drawRect(self.to_view(box))

    # ---- мышь
    def hit_item(self, pos):
        for item_id, box in reversed(list(self.boxes.items())):
            if self.to_view(box).contains(pos):
                try:
                    return self.m.find(item_id)
                except pm.ManualError:
                    return None
        return None

    def hit_corner(self, pos):
        if not self.m.crop:
            return None
        crop = self.crop_view()
        for name, corner in (('tl', crop.topLeft()), ('tr', crop.topRight()),
                             ('bl', crop.bottomLeft()), ('br', crop.bottomRight())):
            if abs(pos.x() - corner.x()) <= HANDLE and abs(pos.y() - corner.y()) <= HANDLE:
                return name
        return None

    def mousePressEvent(self, event):
        if self.image is None:
            return
        pos = event.position()
        if self.mode == 'brush':
            self.drag = {'mode': 'paint', 'last': self.to_px(pos)}
            self._paint(self.drag['last'])
            return
        if self.mode == 'local':
            panel = getattr(self.tab, 'local_panel', None)
            w, h = self.size_px
            px = self.to_px(pos)
            nx, ny = max(0.0, min(1.0, px[0] / w)), max(0.0, min(1.0, px[1] / h))
            if panel is not None and panel.press(nx, ny):
                self.drag = {'mode': 'local', 'start': (nx, ny), 'last': (nx, ny)}
                self.tab._schedule()
            return
        item = self.hit_item(pos)
        if item is not None:
            self.tab.select(item)
            self.drag = {'mode': 'item', 'item': item, 'pos': pos, 'moved': False}
            return
        self.tab.select(None)
        corner = self.hit_corner(pos)
        w, h = self.size_px
        px = self.to_px(pos)
        nx, ny = px[0] / w, px[1] / h
        if corner:
            self.drag = {'mode': 'corner', 'corner': corner}
        elif self.m.crop and self.crop_view().contains(pos):
            self.drag = {'mode': 'move_crop', 'start': (nx, ny), 'crop': self.m.crop}
        else:
            self.drag = {'mode': 'new_crop', 'start': (nx, ny)}

    def mouseMoveEvent(self, event):
        pos = event.position()
        if not self.drag:
            if self.mode == 'crop':
                corner = self.hit_corner(pos)
                self.setCursor(Qt.CursorShape.SizeFDiagCursor if corner in ('tl', 'br') else
                               Qt.CursorShape.SizeBDiagCursor if corner else
                               Qt.CursorShape.SizeAllCursor if self.hit_item(pos) else Qt.CursorShape.CrossCursor)
            return
        d = self.drag
        w, h = self.size_px
        px = self.to_px(pos)
        nx, ny = max(0.0, min(1.0, px[0] / w)), max(0.0, min(1.0, px[1] / h))
        if d['mode'] == 'paint':
            self._paint(px)
            return
        if d['mode'] == 'local':
            self.tab.local_panel.move_to(d['start'], nx, ny, d['last'])
            d['last'] = (nx, ny)
            self.update()
            return
        if d['mode'] == 'item':
            scale, _ = self.frame()
            ax = self.area[2] - self.area[0]
            ay = self.area[3] - self.area[1]
            dx = (pos.x() - d['pos'].x()) / scale / max(ax, 1)
            dy = (pos.y() - d['pos'].y()) / scale / max(ay, 1)
            d['pos'] = pos
            item = d['item']
            item.x = max(-0.2, min(1.2, item.x + dx))
            item.y = max(-0.2, min(1.2, item.y + dy))
            d['moved'] = True
            self.changed.emit()
            return
        aspect = self.tab.aspect_value()
        if d['mode'] == 'new_crop':
            sx, sy = d['start']
            crop = (min(sx, nx), min(sy, ny), max(sx, nx), max(sy, ny))
            if (crop[2] - crop[0]) * w < 6 or (crop[3] - crop[1]) * h < 6:
                return
            self.m.crop = pm.fit_crop_to_aspect(crop, (w, h), aspect)
        elif d['mode'] == 'move_crop':
            x0, y0, x1, y1 = d['crop']
            dx = max(-x0, min(1 - x1, nx - d['start'][0]))
            dy = max(-y0, min(1 - y1, ny - d['start'][1]))
            self.m.crop = (x0 + dx, y0 + dy, x1 + dx, y1 + dy)
        elif d['mode'] == 'corner':
            x0, y0, x1, y1 = self.m.crop
            c = d['corner']
            if 'l' in c:
                x0 = min(nx, x1 - 0.02)
            else:
                x1 = max(nx, x0 + 0.02)
            if 't' in c:
                y0 = min(ny, y1 - 0.02)
            else:
                y1 = max(ny, y0 + 0.02)
            crop = (x0, y0, x1, y1)
            if aspect not in (None, 'original'):
                # Угол, противоположный тянущемуся, стоит на месте.
                aw, ah = aspect
                cw, ch = (x1 - x0) * w, (y1 - y0) * h
                if cw / max(ch, 1) > aw / ah:
                    cw = ch * aw / ah
                else:
                    ch = cw * ah / aw
                fx, fy = (x1 if 'l' in c else x0), (y1 if 't' in c else y0)
                nx0 = fx - cw / w if 'l' in c else fx
                ny0 = fy - ch / h if 't' in c else fy
                crop = (nx0, ny0, nx0 + cw / w, ny0 + ch / h)
            self.m.crop = tuple(max(0.0, min(1.0, v)) for v in crop)
        self.update()
        self.changed.emit()

    def mouseReleaseEvent(self, _event):
        d, self.drag = self.drag, None
        if d and d['mode'] in ('new_crop', 'move_crop', 'corner', 'item'):
            self.tab.after_change()

    def mouseDoubleClickEvent(self, event):
        item = self.hit_item(event.position())
        if isinstance(item, pm.PhotoText):
            self.edit_text.emit(item)

    def wheelEvent(self, event):
        item = self.tab.selection
        if item is None:
            return
        factor = 1.07 if event.angleDelta().y() > 0 else 1 / 1.07
        if isinstance(item, pm.PhotoText):
            item.size = max(1.0, min(40.0, item.size * factor))
        else:
            item.scale = max(0.02, min(2.0, item.scale * factor))
        self.tab.after_change()

    def _paint(self, px):
        if self.mask is None:
            return
        painter = QPainter(self.mask)
        scale, _ = self.frame()
        width = max(3, int(self.brush_size / scale))
        painter.setPen(QPen(QColor(255, 200, 40, 255), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        last = self.drag.get('last', px) if self.drag else px
        painter.drawLine(QPointF(*last), QPointF(*px))
        painter.end()
        if self.drag:
            self.drag['last'] = px
        self.update()

    def clear_mask(self):
        if self.mask is not None:
            self.mask.fill(Qt.GlobalColor.transparent)
            self.update()

    def mask_image(self) -> Image.Image:
        from PySide6.QtCore import QBuffer, QIODevice
        if self.mask is None:
            return Image.new('L', (1, 1))
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        self.mask.save(buffer, 'PNG')
        with Image.open(io.BytesIO(bytes(buffer.data()))) as im:
            return im.getchannel('A').point(lambda v: 255 if v else 0)


class ManualTab:
    """Настройки ручной правки: холст (для левой части окна) и панель (вкладка)."""

    def __init__(self, dialog):
        self.dialog = dialog
        self.m = pm.Manual()
        self.selection = None
        self.base = None            # уменьшенная копия с цветом для предпросмотра
        self._stickers = {}
        self._masks = {}            # 1.5: маски локальных правок (по размеру картинки)
        self.local_panel = None     # 1.5: ставит окно, когда создаёт вкладку «Локально и слои»
        self.grading_panel = None
        self.canvas = ManualCanvas(self)
        self.canvas.changed.connect(self._schedule)
        self.canvas.edit_text.connect(self.edit_text)
        self._timer = QTimer(singleShot=True, interval=40, timeout=self.refresh)
        self.controls = self._build()

    # ---- панель
    def _slider(self, title, low, high, attr, form):
        box = QSlider(Qt.Orientation.Horizontal)
        box.setRange(low, high)
        box.setValue(getattr(self.m, attr))
        box.valueChanged.connect(lambda v: (setattr(self.m, attr, v), self._schedule()))
        form.addRow(title, box)
        self.sliders[attr] = box
        return box

    def _build(self):
        self.sliders = {}
        outer = QScrollArea()
        outer.setWidgetResizable(True)
        body = QWidget()
        form = QFormLayout(body)
        tip = QLabel('Рамку кадра рисуйте мышью на фото, углы тяните. Надписи и наклейки двигайте мышью, '
                     'колесо — размер, двойной клик — изменить текст.')
        tip.setWordWrap(True)
        form.addRow(tip)
        form.addRow(QLabel('<b>Кадр</b>'))
        self.aspect = QComboBox()
        self.aspect.addItems(list(pm.ASPECTS))
        self.aspect.currentTextChanged.connect(self.set_aspect)
        form.addRow('Пропорции', self.aspect)
        row = QHBoxLayout()
        for title, handler, tip_text in (('Влево', lambda: self.turn(-90), 'Повернуть влево'),
                                         ('Вправо', lambda: self.turn(90), 'Повернуть вправо'),
                                         ('Зеркально', lambda: self.flip('flip_h'), 'Отразить по горизонтали'),
                                         ('Вверх дном', lambda: self.flip('flip_v'), 'Отразить по вертикали'),
                                         ('Без рамки', self.clear_crop, 'Убрать кадрирование')):
            button = QPushButton(title)
            button.setToolTip(tip_text)
            button.clicked.connect(handler)
            row.addWidget(button)
        form.addRow(row)
        self.straighten = QSlider(Qt.Orientation.Horizontal)
        self.straighten.setRange(int(-pm.STRAIGHTEN_LIMIT * 10), int(pm.STRAIGHTEN_LIMIT * 10))
        self.straighten.valueChanged.connect(lambda v: (setattr(self.m, 'straighten', v / 10), self._schedule()))
        form.addRow('Горизонт', self.straighten)
        form.addRow(QLabel('<b>Свет</b>'))
        self._slider('Экспозиция', -100, 100, 'exposure', form)
        self._slider('Светлые', -100, 100, 'highlights', form)
        self._slider('Тени', -100, 100, 'shadows', form)
        self._slider('Резкость', 0, 100, 'sharpness', form)
        self._slider('Виньетка', 0, 100, 'vignette', form)
        self._slider('Зерно', 0, 100, 'grain', form)
        form.addRow(QLabel('<b>Надписи и наклейки</b>'))
        row = QHBoxLayout()
        add_text = QPushButton('+ Надпись')
        add_text.clicked.connect(lambda: self.add_text())
        add_sticker = QPushButton('+ Наклейка / логотип')
        add_sticker.clicked.connect(lambda: self.add_sticker())
        row.addWidget(add_text)
        row.addWidget(add_sticker)
        form.addRow(row)
        self.item_panel = QWidget()
        self.item_form = QFormLayout(self.item_panel)
        self.item_form.setContentsMargins(0, 0, 0, 0)
        form.addRow(self.item_panel)
        form.addRow(QLabel('<b>Кисть</b>'))
        self.brush_mode = QComboBox()
        self.brush_mode.addItems(list(pm.BRUSH_MODES.values()))
        form.addRow('Действие', self.brush_mode)
        self.brush_size = QSlider(Qt.Orientation.Horizontal)
        self.brush_size.setRange(6, 160)
        self.brush_size.setValue(40)
        self.brush_size.valueChanged.connect(lambda v: setattr(self.canvas, 'brush_size', v))
        form.addRow('Размер кисти', self.brush_size)
        self.brush_strength = QSlider(Qt.Orientation.Horizontal)
        self.brush_strength.setRange(10, 100)
        self.brush_strength.setValue(60)
        form.addRow('Сила', self.brush_strength)
        row = QHBoxLayout()
        self.brush_button = QPushButton('Рисовать кистью')
        self.brush_button.setCheckable(True)
        self.brush_button.toggled.connect(self.set_brush)
        self.brush_apply = QPushButton('Применить кисть')
        self.brush_apply.clicked.connect(self.apply_brush)
        clear = QPushButton('Стереть')
        clear.clicked.connect(self.canvas.clear_mask)
        row.addWidget(self.brush_button)
        row.addWidget(self.brush_apply)
        row.addWidget(clear)
        form.addRow(row)
        row = QHBoxLayout()
        apply = QPushButton('Применить ручную правку')
        apply.setObjectName('accentButton')
        apply.clicked.connect(self.bake)
        reset = QPushButton('Сбросить')
        reset.clicked.connect(lambda: self.reset())   # 1.4.1: Qt's checked=False skipped the redraw
        row.addWidget(apply)
        row.addWidget(reset)
        form.addRow(row)
        self._item_controls()
        outer.setWidget(body)
        return outer

    def _item_controls(self):
        while self.item_form.rowCount():
            self.item_form.removeRow(0)
        item = self.selection
        if item is None:
            return
        if isinstance(item, pm.PhotoText):
            edit = QPushButton('Изменить текст…')
            edit.clicked.connect(lambda: self.edit_text(item))
            self.item_form.addRow(edit)
            self._number('Размер, %', item, 'size', 1, 40, 0.5)
            self._color('Цвет', item, 'color')
            for title, attr in (('Жирный', 'bold'), ('Тень', 'shadow'), ('Подложка', 'box')):
                box = QCheckBox()
                box.setChecked(getattr(item, attr))
                box.toggled.connect(lambda v, a=attr: (setattr(item, a, v), self._schedule()))
                self.item_form.addRow(title, box)
            self._color('Цвет подложки', item, 'box_color')
            self._number('Плотность подложки', item, 'box_opacity', 0, 1, 0.05)
        else:
            self._number('Размер (доля ширины)', item, 'scale', 0.02, 2, 0.01)
            self._number('Прозрачность', item, 'opacity', 0, 1, 0.05)
            self._number('Поворот, °', item, 'angle', -180, 180, 1)
        remove = QPushButton('Удалить элемент')
        remove.clicked.connect(lambda: self.remove(item))
        self.item_form.addRow(remove)

    def _number(self, title, item, attr, low, high, step):
        box = QDoubleSpinBox()
        box.setRange(low, high)
        box.setSingleStep(step)
        box.setDecimals(2 if step < 0.1 else (1 if step < 1 else 0))
        box.setValue(float(getattr(item, attr)))
        box.valueChanged.connect(lambda v: (setattr(item, attr, v), self._schedule()))
        self.item_form.addRow(title, box)

    def _color(self, title, item, attr):
        button = QPushButton(getattr(item, attr))

        def pick():
            chosen = QColorDialog.getColor(QColor(getattr(item, attr)), self.controls, title)
            if chosen.isValid():
                setattr(item, attr, chosen.name())
                button.setText(chosen.name())
                self._schedule()
        button.clicked.connect(pick)
        self.item_form.addRow(title, button)

    # ---- действия
    def aspect_value(self):
        return pm.ASPECTS.get(self.aspect.currentText())

    def set_aspect(self, _name):
        aspect = self.aspect_value()
        if aspect is None:
            return
        size = self.canvas.size_px
        self.m.crop = pm.fit_crop_to_aspect(self.m.crop, size, aspect) if self.m.crop else pm.aspect_crop(size, aspect)
        self.after_change()

    def clear_crop(self):
        self.m.crop = None
        self.aspect.blockSignals(True)
        self.aspect.setCurrentIndex(0)
        self.aspect.blockSignals(False)
        self.after_change()

    def turn(self, degrees):
        self.m.rotate = (self.m.rotate + degrees) % 360
        self.m.crop = None          # рамка относилась к старой ориентации
        self.after_change()

    def flip(self, attr):
        setattr(self.m, attr, not getattr(self.m, attr))
        if self.m.crop:
            x0, y0, x1, y1 = self.m.crop
            self.m.crop = (1 - x1, y0, 1 - x0, y1) if attr == 'flip_h' else (x0, 1 - y1, x1, 1 - y0)
        self.after_change()

    def add_text(self, text=None):
        if text is None:
            text, ok = QInputDialog.getMultiLineText(self.controls, 'Надпись', 'Текст надписи:')
            if not ok or not text.strip():
                return None
        item = pm.PhotoText(text.strip(), y=0.15 if not self.m.texts else min(0.85, 0.15 + 0.2 * len(self.m.texts)))
        self.m.texts.append(item)
        self.m.push_layer(item)
        self.select(item)
        self.after_change()
        return item

    def add_sticker(self, path=None):
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self.controls, 'Наклейка или логотип', '',
                                                  'Картинки (*.png *.webp *.jpg *.jpeg)')
            if not path:
                return None
        item = pm.Sticker(str(path), x=0.8, y=0.8, scale=0.25)
        self.m.stickers.append(item)
        self.m.push_layer(item)
        self.select(item)
        self.after_change()
        return item

    def edit_text(self, item):
        text, ok = QInputDialog.getMultiLineText(self.controls, 'Надпись', 'Текст надписи:', item.text)
        if ok and text.strip():
            item.text = text.strip()
            self.after_change()

    def remove(self, item):
        if item is not None:
            self.m.remove(item.id)
            self.select(None)
            self.after_change()

    def select(self, item):
        self.selection = item
        self._item_controls()
        self.canvas.update()

    def set_brush(self, on):
        if on:
            # Кисть работает по рабочей копии: несохранённые настройки сначала применяются.
            self.dialog.bake_color()
        self.canvas.mode = 'brush' if on else 'crop'
        self.canvas.clear_mask()
        self.refresh()

    def apply_brush(self):
        mask = self.canvas.mask_image()
        if mask.getbbox() is None:
            self.dialog.status.setText('Сначала проведите кистью по фото.')
            return
        mode = list(pm.BRUSH_MODES)[self.brush_mode.currentIndex()]
        working = self.dialog.working
        mask = mask.resize(working.size, Image.Resampling.NEAREST)
        self.dialog._push(pm.brush(working, mask, mode, self.brush_strength.value()))
        self.canvas.clear_mask()
        self.dialog.status.setText('Кисть применена: ' + pm.BRUSH_MODES[mode].lower() + '.')

    def pending(self) -> bool:
        return not self.m.is_neutral()

    def apply_to(self, image: Image.Image) -> Image.Image:
        return pm.render(image, self.m, sticker_cache=self._stickers, mask_cache=self._masks)[0]

    def bake(self):
        """Применить настройки к рабочей копии (шаг можно отменить)."""
        self.dialog.bake_color()

    def reset(self, update=True):
        self.m = pm.Manual()
        self.selection = None
        self._item_controls()
        for box in list(self.sliders.values()) + [self.straighten]:
            box.blockSignals(True)
            box.setValue(0)
            box.blockSignals(False)
        self.aspect.blockSignals(True)
        self.aspect.setCurrentIndex(0)
        self.aspect.blockSignals(False)
        self._masks.clear()
        for panel in (self.grading_panel, self.local_panel):
            if panel is not None:
                panel.sync() if hasattr(panel, 'sync') else panel.fill_layers()
        if update:
            self.refresh()

    # ---- предпросмотр
    def after_change(self):
        self._item_controls()
        if self.local_panel is not None and self.dialog.tabs.currentWidget() is not self.local_panel.widget:
            self.local_panel.fill_layers()
        self.refresh()

    def _schedule(self):
        self._timer.start()

    def set_base(self, image: Image.Image):
        self.base = image
        self.refresh()

    def refresh(self):
        if self.base is None:
            return
        if self.canvas.mode == 'brush':
            self.canvas.show_render(self.base, (0, 0) + self.base.size, {})
            return
        if len(self._masks) > 40:
            self._masks.clear()
        try:
            image, area, boxes = pm.render(self.base, self.m, apply_crop=False, sticker_cache=self._stickers,
                                           mask_cache=self._masks)
        except Exception as exc:  # ManualError, GradingError (маска не найдена) и подобное
            if not isinstance(exc, (pm.ManualError, ValueError)):
                raise
            self.dialog.status.setText(str(exc))
            return
        self.canvas.show_render(image, area, boxes)
