"""Вкладки «Кривые и цвета» и «Локально и слои» окна «Фото-инструменты» (версия 1.5).

Обе вкладки меняют тот же объект ``Manual``, что и «Ручная правка», и показывают фото на том же холсте.
Кривые: точки двигаются мышью, щелчок по линии добавляет точку, правый щелчок или двойной — убирает.
Локальные правки: градиент и круг рисуются мышью на фото, кисть закрашивает маску.
"""
from __future__ import annotations

import copy

from PIL import Image
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QInputDialog,
                               QLabel, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QScrollArea, QSlider,
                               QVBoxLayout, QWidget)

import photo_grading as pg
import photo_manual as pm

CURVE_COLORS = {'rgb': '#e8e8e8', 'r': '#ff5a5a', 'g': '#5ad46a', 'b': '#5a9bff'}


def _slider(low, high, value, handler):
    box = QSlider(Qt.Orientation.Horizontal)
    box.setRange(low, high)
    box.setValue(int(value))
    box.valueChanged.connect(handler)
    return box


class CurveEditor(QWidget):
    """Кривая одного канала 0..255; точки — список [x, y]."""
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.points = [[0, 0], [255, 255]]
        self.color = CURVE_COLORS['rgb']
        self.drag = None
        self.setMinimumSize(220, 220)
        self.setMouseTracking(True)

    def set_points(self, points, color):
        self.points = [list(p) for p in (points or pg.IDENTITY)]
        self.color = color
        self.update()

    def _box(self):
        side = min(self.width(), self.height()) - 12
        return QRectF((self.width() - side) / 2, 6, side, side)

    def to_view(self, x, y):
        b = self._box()
        return QPointF(b.left() + x / 255 * b.width(), b.bottom() - y / 255 * b.height())

    def to_value(self, pos):
        b = self._box()
        return (max(0, min(255, round((pos.x() - b.left()) / b.width() * 255))),
                max(0, min(255, round((b.bottom() - pos.y()) / b.height() * 255))))

    def nearest(self, pos):
        for i, (x, y) in enumerate(self.points):
            v = self.to_view(x, y)
            if abs(v.x() - pos.x()) <= 8 and abs(v.y() - pos.y()) <= 8:
                return i
        return None

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        b = self._box()
        p.fillRect(b, QColor('#11171b'))
        p.setPen(QPen(QColor(255, 255, 255, 35), 1))
        for i in (1, 2, 3):
            p.drawLine(QPointF(b.left() + b.width() * i / 4, b.top()), QPointF(b.left() + b.width() * i / 4, b.bottom()))
            p.drawLine(QPointF(b.left(), b.top() + b.height() * i / 4), QPointF(b.right(), b.top() + b.height() * i / 4))
        p.setPen(QPen(QColor(255, 255, 255, 50), 1, Qt.PenStyle.DashLine))
        p.drawLine(b.bottomLeft(), b.topRight())
        lut = pg.curve_lut(self.points)
        path = QPainterPath(self.to_view(0, float(lut[0])))
        for x in range(1, 256, 3):
            path.lineTo(self.to_view(x, float(lut[x])))
        path.lineTo(self.to_view(255, float(lut[255])))
        p.setPen(QPen(QColor(self.color), 2))
        p.drawPath(path)
        p.setBrush(QColor(self.color))
        for x, y in self.points:
            v = self.to_view(x, y)
            p.drawEllipse(v, 4.5, 4.5)

    def mousePressEvent(self, event):
        pos = event.position()
        i = self.nearest(pos)
        if event.button() == Qt.MouseButton.RightButton:
            self._remove(i)
            return
        if i is None:
            x, y = self.to_value(pos)
            if any(abs(px - x) < 6 for px, _ in self.points):
                return
            self.points.append([x, int(pg.curve_lut(self.points)[x])])
            self.points.sort()
            i = [p[0] for p in self.points].index(x)
        self.drag = i

    def mouseMoveEvent(self, event):
        if self.drag is None:
            return
        x, y = self.to_value(event.position())
        i = self.drag
        lo = self.points[i - 1][0] + 2 if i > 0 else 0
        hi = self.points[i + 1][0] - 2 if i < len(self.points) - 1 else 255
        if i == 0:
            x = 0
        elif i == len(self.points) - 1:
            x = 255
        self.points[i] = [max(lo, min(hi, x)), y]
        self.update()
        self.changed.emit()

    def mouseReleaseEvent(self, _event):
        self.drag = None

    def mouseDoubleClickEvent(self, event):
        self._remove(self.nearest(event.position()))

    def _remove(self, i):
        if i is not None and 0 < i < len(self.points) - 1:
            del self.points[i]
            self.update()
            self.changed.emit()


class GradingPanel:
    """Пресеты, баланс, кривые и отдельные цвета."""

    def __init__(self, tab, presets_root=None):
        self.tab = tab
        self.presets_root = presets_root
        self.widget = self._build()
        self.sync()

    @property
    def m(self):
        return self.tab.m

    def _build(self):
        outer = QScrollArea()
        outer.setWidgetResizable(True)
        body = QWidget()
        form = QFormLayout(body)
        form.addRow(QLabel('<b>Пресеты</b>'))
        self.preset_list = QListWidget()
        self.preset_list.setMaximumHeight(150)
        self.preset_list.itemDoubleClicked.connect(lambda *_: self.apply_selected())
        form.addRow(self.preset_list)
        self.preset_strength = _slider(10, 100, 100, lambda *_: None)
        form.addRow('Сила пресета', self.preset_strength)
        row = QHBoxLayout()
        for title, fn in (('Применить', self.apply_selected), ('Сохранить свой…', self.save_preset),
                          ('Удалить свой', self.delete_preset)):
            b = QPushButton(title)
            b.clicked.connect(lambda *_, f=fn: f())
            row.addWidget(b)
        form.addRow(row)
        form.addRow(QLabel('<b>Баланс</b>'))
        self.balance = {}
        for attr, (title, low, high) in pg.BALANCE.items():
            self.balance[attr] = _slider(low, high, 0, lambda v, a=attr: self._set(a, v))
            form.addRow(title, self.balance[attr])
        self.mono = QCheckBox('Чёрно-белое')
        self.mono.toggled.connect(lambda v: self._set('mono', v))
        form.addRow(self.mono)
        form.addRow(QLabel('<b>Кривые</b> — тяните точки; щелчок по линии добавляет точку, правый щелчок убирает'))
        self.channel = QComboBox()
        for key, title in pg.CURVE_CHANNELS.items():
            self.channel.addItem(title, key)
        self.channel.currentIndexChanged.connect(lambda *_: self._show_curve())
        form.addRow('Канал', self.channel)
        self.curve = CurveEditor()
        self.curve.changed.connect(self._curve_changed)
        form.addRow(self.curve)
        reset_curve = QPushButton('Сбросить кривую')
        reset_curve.clicked.connect(lambda *_: self.reset_curve())
        form.addRow(reset_curve)
        form.addRow(QLabel('<b>Отдельные цвета (HSL)</b>'))
        self.hsl_range = QComboBox()
        for key, (title, _hue) in pg.HSL_RANGES.items():
            self.hsl_range.addItem(title, key)
        self.hsl_range.currentIndexChanged.connect(lambda *_: self._show_hsl())
        form.addRow('Цвет', self.hsl_range)
        self.hsl = {}
        for i, (attr, title) in enumerate((('hue', 'Оттенок'), ('sat', 'Насыщенность'), ('lum', 'Яркость'))):
            limit = pg.HSL_LIMITS[attr]
            self.hsl[attr] = _slider(-limit, limit, 0, lambda v, k=i: self._set_hsl(k, v))
            form.addRow(title, self.hsl[attr])
        reset = QPushButton('Сбросить цвет, свет и кривые')
        reset.clicked.connect(lambda *_: self.reset_all())
        form.addRow(reset)
        outer.setWidget(body)
        self.fill_presets()
        return outer

    # ---- синхронизация с моделью
    def sync(self):
        for attr, box in self.balance.items():
            box.blockSignals(True)
            box.setValue(int(getattr(self.m, attr)))
            box.blockSignals(False)
        self.mono.blockSignals(True)
        self.mono.setChecked(bool(self.m.mono))
        self.mono.blockSignals(False)
        self._show_curve()
        self._show_hsl()
        # Пресет меняет и свет (экспозиция, тени, виньетка…): ползунки «Ручной правки» показывают то же.
        for attr, box in (getattr(self.tab, 'sliders', None) or {}).items():
            if attr in pg.PRESET_FIELDS and hasattr(self.m, attr):
                box.blockSignals(True)
                box.setValue(int(getattr(self.m, attr)))
                box.blockSignals(False)

    def _set(self, attr, value):
        setattr(self.m, attr, value)
        self.tab._schedule()

    def _channel(self):
        return self.channel.currentData() or 'rgb'

    def _show_curve(self):
        key = self._channel()
        self.curve.set_points(self.m.curves.get(key), CURVE_COLORS[key])

    def _curve_changed(self):
        key = self._channel()
        points = [list(p) for p in self.curve.points]
        if pg.is_identity(points):
            self.m.curves.pop(key, None)
        else:
            self.m.curves[key] = points
        self.tab._schedule()

    def reset_curve(self):
        self.m.curves.pop(self._channel(), None)
        self._show_curve()
        self.tab._schedule()

    def _show_hsl(self):
        values = self.m.hsl.get(self.hsl_range.currentData(), [0, 0, 0])
        for i, attr in enumerate(('hue', 'sat', 'lum')):
            self.hsl[attr].blockSignals(True)
            self.hsl[attr].setValue(int(values[i]))
            self.hsl[attr].blockSignals(False)

    def _set_hsl(self, index, value):
        key = self.hsl_range.currentData()
        values = list(self.m.hsl.get(key, [0, 0, 0]))
        values[index] = int(value)
        if any(values):
            self.m.hsl[key] = values
        else:
            self.m.hsl.pop(key, None)
        self.tab._schedule()

    def reset_all(self):
        """Всё, что меняет пресет: баланс, свет, кривые, цвета (кадр, надписи и маски остаются)."""
        for attr in pg.PRESET_FIELDS:
            if attr not in ('curves', 'hsl', 'mono'):
                setattr(self.m, attr, 0)
        self.m.mono = False
        self.m.curves = {}
        self.m.hsl = {}
        self.sync()
        self.tab._schedule()

    # ---- пресеты
    def fill_presets(self):
        self.presets = pg.load_presets(self.presets_root)
        current = self.preset_list.currentItem().text() if self.preset_list.currentItem() else None
        self.preset_list.clear()
        for name in self.presets:
            self.preset_list.addItem(name)
        if current:
            found = self.preset_list.findItems(current, Qt.MatchFlag.MatchExactly)
            if found:
                self.preset_list.setCurrentItem(found[0])

    def apply_preset(self, name, strength=None):
        preset = self.presets.get(name)
        if preset is None:
            return False
        k = (self.preset_strength.value() / 100) if strength is None else strength
        pg.apply_preset(self.m, preset, k)
        self.sync()
        self.tab.after_change()
        self.tab.dialog.status.setText(f'Пресет «{name}» применён. Его можно подправить ползунками.')
        return True

    def apply_selected(self):
        item = self.preset_list.currentItem()
        if item is None:
            self.tab.dialog.status.setText('Выберите пресет в списке.')
            return False
        return self.apply_preset(item.text())

    def save_preset(self, name=None):
        if name is None:
            name, ok = QInputDialog.getText(self.widget, 'Свой пресет', 'Название пресета:')
            if not ok:
                return None
        if not self.presets_root:
            QMessageBox.warning(self.widget, 'Пресет', 'Папка программы недоступна: пресет не сохранён.')
            return None
        try:
            path = pg.save_preset(self.presets_root, name, self.m)
        except (pg.GradingError, OSError) as exc:
            QMessageBox.warning(self.widget, 'Пресет', str(exc))
            return None
        self.fill_presets()
        found = self.preset_list.findItems('★ ' + path.stem, Qt.MatchFlag.MatchExactly)
        if found:
            self.preset_list.setCurrentItem(found[0])
        self.tab.dialog.status.setText(f'Пресет «{path.stem}» сохранён. Он доступен во всех проектах.')
        return path

    def delete_preset(self):
        item = self.preset_list.currentItem()
        if item is None or not item.text().startswith('★ '):
            QMessageBox.information(self.widget, 'Пресет', 'Удалить можно только свой пресет (со звёздочкой).')
            return False
        if QMessageBox.question(self.widget, 'Пресет', f'Удалить пресет «{item.text()[2:]}»?') \
                != QMessageBox.StandardButton.Yes:
            return False
        ok = pg.delete_preset(self.presets_root, item.text())
        self.fill_presets()
        return ok


class LocalPanel:
    """Локальные правки по маске и список слоёв."""

    def __init__(self, tab):
        self.tab = tab
        self.current = None           # выбранная локальная правка
        self.show_mask = True
        self.widget = self._build()

    @property
    def m(self):
        return self.tab.m

    def _build(self):
        outer = QScrollArea()
        outer.setWidgetResizable(True)
        body = QWidget()
        form = QFormLayout(body)
        tip = QLabel('Добавьте правку, затем покажите на фото, где она действует: градиент — проведите линию '
                     'от начала к концу, круг — от центра к краю, кисть — закрасьте.')
        tip.setWordWrap(True)
        form.addRow(tip)
        row = QHBoxLayout()
        for kind, title in pg.LOCAL_KINDS.items():
            b = QPushButton('+ ' + title.split(' (')[0])
            b.setToolTip(title)
            b.clicked.connect(lambda *_, k=kind: self.add(k))
            row.addWidget(b)
        form.addRow(row)
        form.addRow(QLabel('<b>Слои</b> — галочка показывает или скрывает слой'))
        self.layers = QListWidget()
        self.layers.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.layers.setMinimumHeight(150)
        self.layers.currentItemChanged.connect(lambda *_: self._layer_selected())
        self.layers.itemChanged.connect(self._layer_toggled)
        form.addRow(self.layers)
        row = QHBoxLayout()
        for title, fn in (('▲ Выше', lambda: self.move(1)), ('▼ Ниже', lambda: self.move(-1)),
                          ('Дублировать', self.duplicate), ('Удалить', self.remove)):
            b = QPushButton(title)
            b.clicked.connect(lambda *_, f=fn: f())
            row.addWidget(b)
        form.addRow(row)
        self.detail = QWidget()
        self.detail_form = QFormLayout(self.detail)
        self.detail_form.setContentsMargins(0, 0, 0, 0)
        form.addRow(self.detail)
        outer.setWidget(body)
        self.fill_layers()
        return outer

    # ---- слои
    def entries(self):
        """Сверху вниз: надписи и наклейки (верхние первыми), затем правки (последняя применяется последней)."""
        out = [('item', it) for it in reversed(self.m.overlays())]
        out += [('local', lc) for lc in reversed(self.m.locals)]
        return out

    def fill_layers(self, select=None):
        self.layers.blockSignals(True)
        self.layers.clear()
        chosen = None
        for kind, obj in self.entries():
            if kind == 'local':
                label = '◐ ' + obj.title()
            elif isinstance(obj, pm.PhotoText):
                label = 'T  «' + obj.text.replace('\n', ' ')[:30] + '»'
            else:
                label = '🖼 Наклейка'
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, obj.id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if obj.visible else Qt.CheckState.Unchecked)
            self.layers.addItem(item)
            if select is not None and obj.id == select:
                chosen = item
        if chosen is not None:
            self.layers.setCurrentItem(chosen)
        self.layers.blockSignals(False)
        self._layer_selected()

    def selected_obj(self):
        item = self.layers.currentItem()
        if item is None:
            return None
        try:
            return self.m.find(item.data(Qt.ItemDataRole.UserRole))
        except pm.ManualError:
            return None

    def _layer_toggled(self, item):
        try:
            obj = self.m.find(item.data(Qt.ItemDataRole.UserRole))
        except pm.ManualError:
            return
        obj.visible = item.checkState() == Qt.CheckState.Checked
        self.tab.after_change()

    def _layer_selected(self):
        obj = self.selected_obj()
        self.current = obj if isinstance(obj, pg.LocalAdjust) else None
        if obj is not None and not isinstance(obj, pg.LocalAdjust):
            self.tab.selection = obj
        self._details()
        self.tab.canvas.update()

    def move(self, step):
        obj = self.selected_obj()
        if obj is None:
            return False
        moved = self.m.move_layer(obj.id, step)
        if moved:
            self.fill_layers(obj.id)
            self.tab.after_change()
        return moved

    def duplicate(self):
        obj = self.selected_obj()
        if obj is None:
            return None
        copy_ = copy.deepcopy(obj)
        copy_.id = pm.new_id()
        if isinstance(obj, pg.LocalAdjust):
            self.m.locals.insert(self.m.locals.index(obj) + 1, copy_)
        elif isinstance(obj, pm.PhotoText):
            copy_.y = min(0.95, obj.y + 0.08)
            self.m.texts.append(copy_)
            self.m.push_layer(copy_)
        else:
            copy_.x = min(0.95, obj.x + 0.05)
            self.m.stickers.append(copy_)
            self.m.push_layer(copy_)
        self.fill_layers(copy_.id)
        self.tab.after_change()
        return copy_

    def remove(self):
        obj = self.selected_obj()
        if obj is None:
            return False
        self.m.remove(obj.id)
        if self.tab.selection is obj:
            self.tab.selection = None
        self.current = None
        self.fill_layers()
        self.tab.after_change()
        return True

    # ---- локальные правки
    def add(self, kind, quiet=False):
        local = pg.LocalAdjust(kind, params=pg.default_params(kind), exposure=30 if kind != 'sky' else -30)
        if kind == 'sky':
            local.saturation = 20
        if kind in ('sky', 'person') and self.tab.base is not None:
            try:
                pg.local_mask(local, self.framed(), self.tab._masks, pg.geo_key(self.m))
            except pg.GradingError as exc:
                if not quiet:   # из чата: без окна, причину скажет чат
                    QMessageBox.information(self.widget, 'Локальная правка', str(exc))
                return None
        if kind == 'brush' and self.tab.base is not None:
            local.mask = Image.new('L', self.framed().size, 0)
        self.m.locals.append(local)
        self.current = local
        self.fill_layers(local.id)
        self.tab.after_change()
        hint = {'linear': 'Проведите на фото линию: от места, где правка полная, к месту, где её нет.',
                'radial': 'Нажмите в центре круга и тяните к краю.',
                'brush': 'Закрасьте на фото, где действует правка. Правый край — сила, ползунки справа.'}.get(kind)
        self.tab.dialog.status.setText(hint or 'Маска найдена. Настройте правку ползунками.')
        return local

    def framed(self):
        """Предпросмотр после поворота и отражения — в этих координатах лежат маски и щелчки мыши."""
        return pm.geometry(self.tab.base, self.m)

    def _details(self):
        while self.detail_form.rowCount():
            self.detail_form.removeRow(0)
        obj = self.selected_obj()
        if obj is None:
            return
        if not isinstance(obj, pg.LocalAdjust):
            box = _slider(0, 100, int(round(obj.opacity * 100)),
                          lambda v, o=obj: (setattr(o, 'opacity', v / 100), self.tab._schedule()))
            self.detail_form.addRow('Непрозрачность', box)
            return
        self.detail_form.addRow(QLabel('<b>' + obj.title() + '</b>'))
        for attr, (title, low, high) in pg.LOCAL_SETTINGS.items():
            self.detail_form.addRow(title, _slider(low, high, getattr(obj, attr),
                                                   lambda v, a=attr, o=obj: self._set(o, a, v)))
        self.detail_form.addRow('Мягкость края', _slider(2, 100, int(obj.feather * 100),
                                                         lambda v, o=obj: self._set(o, 'feather', v / 100)))
        self.detail_form.addRow('Сила', _slider(0, 100, int(obj.opacity * 100),
                                                lambda v, o=obj: self._set(o, 'opacity', v / 100)))
        invert = QCheckBox('Наоборот (всё, кроме маски)')
        invert.setChecked(obj.invert)
        invert.toggled.connect(lambda v, o=obj: self._set(o, 'invert', v))
        self.detail_form.addRow(invert)
        show = QCheckBox('Показывать маску красным')
        show.setChecked(self.show_mask)
        show.toggled.connect(self._toggle_mask)
        self.detail_form.addRow(show)
        if obj.kind == 'brush':
            self.brush_size = _slider(4, 160, 40, lambda v: setattr(self.tab.canvas, 'brush_size', v))
            self.detail_form.addRow('Размер кисти', self.brush_size)
            self.erase = QCheckBox('Ластик')
            self.detail_form.addRow(self.erase)
            clear = QPushButton('Очистить маску')
            clear.clicked.connect(lambda *_, o=obj: self.clear_brush(o))
            self.detail_form.addRow(clear)

    def _set(self, obj, attr, value):
        setattr(obj, attr, value)
        self.tab._schedule()

    def _toggle_mask(self, on):
        self.show_mask = on
        self.tab.canvas.update()

    def clear_brush(self, obj):
        if obj.mask is not None:
            obj.mask = Image.new('L', obj.mask.size, 0)
            self.tab._schedule()

    # ---- мышь на холсте (вызывается из ManualCanvas)
    def press(self, nx, ny):
        local = self.current
        if local is None:
            return False
        if local.kind == 'linear':
            local.params = {'x0': nx, 'y0': ny, 'x1': nx, 'y1': ny}
        elif local.kind == 'radial':
            local.params = {'cx': nx, 'cy': ny, 'rx': 0.01, 'ry': 0.01}
        elif local.kind == 'brush':
            self._stroke(nx, ny, nx, ny)
        else:
            return False
        return True

    def move_to(self, start, nx, ny, last):
        local = self.current
        if local is None:
            return
        if local.kind == 'linear':
            local.params = {'x0': start[0], 'y0': start[1], 'x1': nx, 'y1': ny}
        elif local.kind == 'radial':
            w, h = self.tab.canvas.size_px
            r = max(abs(nx - start[0]) * w, abs(ny - start[1]) * h, 4)
            local.params = {'cx': start[0], 'cy': start[1], 'rx': r / w, 'ry': r / h}
        elif local.kind == 'brush':
            self._stroke(last[0], last[1], nx, ny)
        self.tab._schedule()

    def _stroke(self, x0, y0, x1, y1):
        local = self.current
        if local.mask is None and self.tab.base is not None:
            local.mask = Image.new('L', self.framed().size, 0)
        if local.mask is None:
            return
        from PIL import ImageDraw
        w, h = local.mask.size
        scale, _ = self.tab.canvas.frame()
        width = max(3, int(self.tab.canvas.brush_size / max(scale, 1e-6) * w / max(self.tab.canvas.size_px[0], 1)))
        erase = getattr(self, 'erase', None)
        value = 0 if erase is not None and erase.isChecked() else 255
        draw = ImageDraw.Draw(local.mask)
        draw.line((x0 * w, y0 * h, x1 * w, y1 * h), fill=value, width=width)
        r = width / 2
        draw.ellipse((x1 * w - r, y1 * h - r, x1 * w + r, y1 * h + r), fill=value)

    def paint_overlay(self, painter, canvas):
        """Маска красным и ручки градиента / круга поверх фото."""
        local = self.current
        if local is None or self.tab.base is None:
            return
        _, rect = canvas.frame()
        if self.show_mask:
            try:
                preview = pg.mask_preview(local, self.framed(), self.tab._masks, pg.geo_key(self.m))
            except pg.GradingError:
                preview = None
            if preview is not None:
                from photo_manual_ui import _qimage_rgba
                painter.drawImage(rect, _qimage_rgba(preview))
        w, h = canvas.size_px
        p = local.params
        painter.setPen(QPen(QColor('#ffd54a'), 2))
        if local.kind == 'linear' and p:
            a = canvas.to_view((p['x0'] * w, p['y0'] * h, p['x0'] * w, p['y0'] * h)).topLeft()
            b = canvas.to_view((p['x1'] * w, p['y1'] * h, p['x1'] * w, p['y1'] * h)).topLeft()
            painter.drawLine(a, b)
            painter.drawEllipse(a, 5, 5)
            painter.drawEllipse(b, 5, 5)
        elif local.kind == 'radial' and p:
            box = canvas.to_view(((p['cx'] - p['rx']) * w, (p['cy'] - p['ry']) * h,
                                  (p['cx'] + p['rx']) * w, (p['cy'] + p['ry']) * h))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(box)
            painter.drawEllipse(box.center(), 4, 4)
