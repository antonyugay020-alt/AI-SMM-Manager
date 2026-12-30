"""«Фото-инструменты» window of stage 7 (decision Q18).

One working copy of the selected photo goes through any number of steps:
colour by a reference, LUT, manual sliders, object removal with a brush
(LaMa locally), a generative edit on Kie.ai with a confirmed price.  «Сохранить
версию» writes one new result of the project; the source is never changed.

The chat sends photo commands here too (``route_instruction``).  Since stage 8
the dialogue model returns a typed step plan (``media_commands``): every part of
a mixed request becomes a step, the window opens on the first step with the
colour sliders and the Kie prompt already filled from the plan, and the plan is
listed at the top so no part of the request is lost.  Without a model plan the
marked keyword fallback of ``media_commands`` is used.  Nothing is paid for
without the owner's click.
"""
from __future__ import annotations

import io
import tempfile
from pathlib import Path
from uuid import uuid4

from PIL import Image
from PySide6.QtCore import QPoint, QThread, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSlider,
                               QTabWidget, QVBoxLayout, QWidget)

import media_commands as mc
import photo_tools as pt

PREVIEW_SIDE = 900
UNDO_LIMIT = 6

TABS = {'photo_color': 'color', 'photo_remove': 'remove', 'photo_generative': 'generative',
        'photo_preset': 'grading', 'photo_hsl': 'grading', 'photo_local': 'local'}


def classify(text: str) -> str:
    """'color', 'remove' or 'generative': the first step of the keyword plan.
    Kept for callers without a model plan; the model plan is preferred."""
    return TABS[mc.fallback_photo_plan(text).steps[0].tool]


def adjustments_from_text(text: str) -> pt.Adjustments:
    return pt.Adjustments(**mc.keyword_adjustments(text))


def _kie_key() -> bool:
    try:
        from cloud_credentials import get_api_key
        return bool(get_api_key('kie'))
    except Exception:
        return False


def pil_pixmap(image: Image.Image) -> QPixmap:
    buf = io.BytesIO()
    image.save(buf, 'PNG')
    pix = QPixmap()
    pix.loadFromData(buf.getvalue(), 'PNG')
    return pix


class _Job(QThread):
    done = Signal(object)
    failed = Signal(str)
    progress = Signal(int, int)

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
            self.done.emit(self._fn(self))
        except Exception as exc:  # shown to the owner, never swallowed
            self.failed.emit(str(exc) or type(exc).__name__)

    def _release(self):
        self.wait()
        _Job._alive.discard(self)


class BrushCanvas(QWidget):
    """The working photo with a red brush layer that marks what to remove."""
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.setMinimumSize(420, 320)
        self.photo = None
        self.mask = None
        self.brush = 34
        self._last = None
        self.setCursor(Qt.CursorShape.CrossCursor)

    def set_photo(self, image: Image.Image):
        self.photo = QImage.fromData(_png(image), 'PNG')
        self.mask = QImage(self.photo.size(), QImage.Format.Format_ARGB32)
        self.mask.fill(Qt.GlobalColor.transparent)
        self.update()

    def clear(self):
        if self.mask is not None:
            self.mask.fill(Qt.GlobalColor.transparent)
            self.update()
            self.changed.emit()

    def has_mask(self) -> bool:
        return self.mask is not None and self.mask_image().getbbox() is not None

    def mask_image(self) -> Image.Image:
        if self.mask is None:
            return Image.new('L', (1, 1))
        from PySide6.QtCore import QBuffer, QIODevice
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        self.mask.save(buffer, 'PNG')
        with Image.open(io.BytesIO(bytes(buffer.data()))) as im:
            return im.getchannel('A').point(lambda v: 255 if v else 0)

    def _geometry(self):
        if self.photo is None:
            return None
        scale = min(self.width() / self.photo.width(), self.height() / self.photo.height())
        w, h = self.photo.width() * scale, self.photo.height() * scale
        return scale, (self.width() - w) / 2, (self.height() - h) / 2

    def _to_photo(self, pos):
        g = self._geometry()
        if g is None:
            return None
        scale, ox, oy = g
        return QPoint(int((pos.x() - ox) / scale), int((pos.y() - oy) / scale))

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor('#0f1417'))
        g = self._geometry()
        if g is None:
            painter.setPen(QColor('#9aa5a8'))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, 'Нет фото')
            return
        scale, ox, oy = g
        target = self.rect().adjusted(int(ox), int(oy), -int(ox), -int(oy))
        painter.drawImage(target, self.photo)
        painter.setOpacity(0.55)
        painter.drawImage(target, self.mask)

    def _paint(self, pos):
        point = self._to_photo(pos)
        if point is None:
            return
        painter = QPainter(self.mask)
        g = self._geometry()
        width = max(4, int(self.brush / g[0]))
        painter.setPen(QPen(QColor(235, 40, 40, 255), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(self._last or point, point)
        painter.end()
        self._last = point
        self.update()

    def mousePressEvent(self, event):
        self._last = None
        self._paint(event.position().toPoint())

    def mouseMoveEvent(self, event):
        if event.buttons():
            self._paint(event.position().toPoint())

    def mouseReleaseEvent(self, _event):
        self._last = None
        self.changed.emit()


def _png(image: Image.Image) -> bytes:
    buf = io.BytesIO()
    image.save(buf, 'PNG')
    return buf.getvalue()


def _slider(low, high, value):
    s = QSlider(Qt.Orientation.Horizontal)
    s.setRange(low, high)
    s.setValue(value)
    return s


class PhotoToolsDialog(QDialog):
    saved = Signal(str)

    def __init__(self, studio, *, models_dir, tab='color', prompt='', use_reference=None, plan=None):
        super().__init__(studio)
        self.studio = studio
        self.setWindowTitle('Фото-инструменты')
        self.resize(1240, 780)
        self.project_id = studio.current_project
        self.source_path = str(studio.source.path)
        ref = getattr(getattr(studio, 'reference', None), 'path', None)
        self.reference_path = str(ref) if ref and Path(ref).resolve() != Path(self.source_path).resolve() else None
        self.inpainter = pt.Inpainter(models_dir)
        self.models_dir = Path(models_dir)
        self.original = pt.open_photo(self.source_path)
        self.working = self.original.copy()
        self.undo: list[Image.Image] = []
        self.lut = None
        self.job = None
        self._reference_image = None
        if plan is None and prompt:
            plan = mc.fallback_photo_plan(prompt)
        self.plan = plan
        generative = [st.prompt for st in (plan.steps if plan else []) if st.tool == 'photo_generative']
        self._build('\n'.join(generative) if plan is not None else prompt)
        self._refresh_working()
        if use_reference is False:
            self.use_reference.setChecked(False)
        index = {'color': 0, 'remove': 1, 'generative': 2, 'manual': 3, 'grading': 4, 'local': 5}.get(tab, 0)
        self.tabs.setCurrentIndex(index)
        color = next((st for st in (plan.steps if plan else []) if st.tool == 'photo_color'), None)
        if color is not None:
            # Every colour step of the plan is preset, whichever tab opens first.
            for slider, value in ((self.bright, color.brightness), (self.contrast, color.contrast),
                                  (self.saturation, color.saturation), (self.warmth, color.warmth)):
                slider.setValue(value)
            if self.reference_path and use_reference is not False and (use_reference or color.use_reference):
                self.use_reference.setChecked(True)
        self.plan_notes = self._apply_plan_15()

    def _apply_plan_15(self) -> list:
        """1.5: пресет, отдельные цвета и правки только неба или человека из плана чата. Возвращает замечания."""
        steps = [st for st in (self.plan.steps if self.plan else [])
                 if st.tool in ('photo_preset', 'photo_hsl', 'photo_local')]
        notes = []
        if not steps:
            return notes
        if self.manual.base is None:
            self.manual.base = self.thumb.copy()
        for st in steps:
            if st.tool == 'photo_preset':
                name = next((n for n in self.grading.presets
                             if n.casefold().lstrip('★ ') == st.preset.casefold().lstrip('★ ')), None)
                if name is None or not self.grading.apply_preset(name, (st.amount or 100) / 100):
                    notes.append('пресет «' + st.preset + '» не найден')
            elif st.tool == 'photo_hsl':
                self.manual.m.hsl[st.color_range] = [int(st.hue), int(st.saturation), int(st.brightness)]
                self.grading.sync()
            else:
                local = self.local.add(st.area, quiet=True)
                if local is None:
                    notes.append('небо на фото не найдено' if st.area == 'sky' else 'человек на фото не найден')
                    continue
                local.exposure, local.contrast = int(st.brightness), int(st.contrast)
                local.saturation, local.warmth = int(st.saturation), int(st.warmth)
        self.manual.after_change()
        self._update_preview()
        if notes:
            self.status.setText('Не получилось: ' + '; '.join(notes) + '.')
        return notes

    # ------------------------------------------------------------------ UI
    def _build(self, prompt):
        root = QHBoxLayout(self)
        left = QVBoxLayout()
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumSize(560, 520)
        self.preview.setStyleSheet('background:#0f1417; border-radius:6px;')
        from PySide6.QtWidgets import QStackedWidget
        from photo_manual_ui import ManualTab
        self.manual = ManualTab(self)
        self.stage = QStackedWidget()
        self.stage.addWidget(self.preview)
        self.stage.addWidget(self.manual.canvas)
        left.addWidget(self.stage, 1)
        row = QHBoxLayout()
        self.compare = QPushButton('Удерживайте — оригинал')
        self.compare.pressed.connect(lambda: self._show(self.original_thumb))
        self.compare.released.connect(self._update_preview)
        self.undo_button = QPushButton('↶ Отменить шаг')
        self.undo_button.clicked.connect(self.undo_step)
        self.status = QLabel('')
        self.status.setWordWrap(True)
        row.addWidget(self.compare)
        row.addWidget(self.undo_button)
        row.addWidget(self.status, 1)
        left.addLayout(row)
        root.addLayout(left, 3)

        right = QVBoxLayout()
        self.plan_label = QLabel()
        self.plan_label.setWordWrap(True)
        self.plan_label.setStyleSheet('background:#1c262b; border-radius:6px; padding:6px;')
        if self.plan is not None and self.plan.steps:
            text = 'План по вашей просьбе:\n' + mc.describe_plan(self.plan.steps)
            if self.plan.unparsed:
                text += '\nНе понял часть просьбы: «' + '», «'.join(self.plan.unparsed) + '»'
            self.plan_label.setText(text)
        self.plan_label.setVisible(bool(self.plan_label.text()))
        right.addWidget(self.plan_label)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._color_tab(), 'Цвет и стиль')
        self.tabs.addTab(self._remove_tab(), 'Удалить объект')
        self.tabs.addTab(self._kie_tab(prompt), 'ИИ-правка (Kie)')
        self.tabs.addTab(self.manual.controls, 'Ручная правка')
        # 1.5: кривые, отдельные цвета, пресеты; локальные правки по маске и слои
        from photo_grading_ui import GradingPanel, LocalPanel
        try:
            from local_chat import data_root
            presets_root = data_root()
        except Exception:
            presets_root = None
        self.grading = GradingPanel(self.manual, presets_root)
        self.local = LocalPanel(self.manual)
        self.manual.grading_panel = self.grading
        self.manual.local_panel = self.local
        self.tabs.addTab(self.grading.widget, 'Кривые и цвета')
        self.tabs.addTab(self.local.widget, 'Локально и слои')
        self.tabs.currentChanged.connect(self._tab_changed)
        right.addWidget(self.tabs, 1)
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        right.addWidget(self.progress)
        buttons = QHBoxLayout()
        self.save_button = QPushButton('Сохранить версию')
        self.save_button.setObjectName('accentButton')
        self.save_button.clicked.connect(lambda *_: self.save_version())
        close = QPushButton('Закрыть')
        close.clicked.connect(self.reject)
        buttons.addWidget(self.save_button)
        buttons.addWidget(close)
        right.addLayout(buttons)
        root.addLayout(right, 2)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self._update_preview)

    def _color_tab(self):
        page = QWidget()
        form = QFormLayout(page)
        name = Path(self.reference_path).name if self.reference_path else 'не выбран'
        self.reference_label = QLabel(name)
        pick = QPushButton('Выбрать эталон…')
        pick.clicked.connect(self.pick_reference)
        ref_row = QHBoxLayout()
        ref_row.addWidget(self.reference_label, 1)
        ref_row.addWidget(pick)
        form.addRow('Эталон:', ref_row)
        self.use_reference = QCheckBox('Подогнать цвет под эталон')
        self.use_reference.setEnabled(bool(self.reference_path))
        form.addRow(self.use_reference)
        self.strength = _slider(0, 100, 70)
        form.addRow('Сила подгонки:', self.strength)
        self.keep_brightness = QCheckBox('Сохранить яркость оригинала')
        form.addRow(self.keep_brightness)
        lut_row = QHBoxLayout()
        self.lut_label = QLabel('LUT не загружен')
        load = QPushButton('Загрузить .cube…')
        load.clicked.connect(self.pick_lut)
        lut_row.addWidget(self.lut_label, 1)
        lut_row.addWidget(load)
        form.addRow('Цветовой стиль:', lut_row)
        self.lut_strength = _slider(0, 100, 100)
        form.addRow('Сила LUT:', self.lut_strength)
        self.bright = _slider(-100, 100, 0)
        self.contrast = _slider(-100, 100, 0)
        self.saturation = _slider(-100, 100, 0)
        self.warmth = _slider(-100, 100, 0)
        form.addRow('Яркость:', self.bright)
        form.addRow('Контраст:', self.contrast)
        form.addRow('Насыщенность:', self.saturation)
        form.addRow('Тепло / холод:', self.warmth)
        reset = QPushButton('Сбросить настройки цвета')
        reset.clicked.connect(lambda: self.reset_color())   # 1.4.1: checked=False skipped the redraw
        form.addRow(reset)
        hint = QLabel('Изменения цвета видны сразу. Они применяются к рабочей копии при сохранении '
                      'и перед удалением объекта или ИИ-правкой.')
        hint.setWordWrap(True)
        form.addRow(hint)
        for widget in (self.strength, self.lut_strength, self.bright, self.contrast, self.saturation, self.warmth):
            widget.valueChanged.connect(lambda _v: self._timer.start())
        for box in (self.use_reference, self.keep_brightness):
            box.toggled.connect(lambda _v: self._timer.start())
        return page

    def _remove_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        tip = QLabel('Закрасьте кистью то, что нужно убрать, с небольшим запасом по краям. '
                     'Остальная часть фото не изменится.')
        tip.setWordWrap(True)
        layout.addWidget(tip)
        self.canvas = BrushCanvas()
        layout.addWidget(self.canvas, 1)
        row = QHBoxLayout()
        row.addWidget(QLabel('Кисть:'))
        self.brush = _slider(6, 120, 34)
        self.brush.valueChanged.connect(lambda v: setattr(self.canvas, 'brush', v))
        row.addWidget(self.brush, 1)
        clear = QPushButton('Очистить')
        clear.clicked.connect(self.canvas.clear)
        row.addWidget(clear)
        layout.addLayout(row)
        self.engine_label = QLabel()
        self.engine_label.setWordWrap(True)
        layout.addWidget(self.engine_label)
        row = QHBoxLayout()
        self.download_button = QPushButton('Скачать модель LaMa (≈200 МБ)')
        self.download_button.clicked.connect(self.download_model)
        self.remove_button = QPushButton('Убрать закрашенное')
        self.remove_button.setObjectName('accentButton')
        self.remove_button.clicked.connect(self.remove_object)
        row.addWidget(self.download_button)
        row.addWidget(self.remove_button)
        layout.addLayout(row)
        self._show_engine()
        return page

    def _kie_tab(self, prompt):
        page = QWidget()
        layout = QVBoxLayout(page)
        tip = QLabel('Для того, чего нет на фото: добавить или заменить предмет, сменить фон или стиль сцены. '
                     'Фото отправляется в Kie.ai (хранится там около 3 дней). Перед отправкой будет показана цена.')
        tip.setWordWrap(True)
        layout.addWidget(tip)
        self.kie_prompt = QPlainTextEdit(prompt)
        self.kie_prompt.setPlaceholderText('Например: поставь на стол рядом с упаковкой чашку чая, '
                                           'свет как на фото, без текста')
        layout.addWidget(self.kie_prompt, 1)
        self.kie_reference = QCheckBox('Отправить эталон как образец стиля')
        self.kie_reference.setEnabled(bool(self.reference_path))
        layout.addWidget(self.kie_reference)
        self.kie_price = QLabel()
        self.kie_price.setWordWrap(True)
        layout.addWidget(self.kie_price)
        self.kie_button = QPushButton('Отправить в Kie…')
        self.kie_button.setObjectName('accentButton')
        self.kie_button.clicked.connect(lambda _checked=False: self.run_kie())
        layout.addWidget(self.kie_button)
        self._show_price()
        return page

    # ------------------------------------------------------------ helpers
    def _show_engine(self):
        engine = self.inpainter.engine()
        text = {'lama': 'Движок: LaMa (локально, бесплатно).',
                'opencv': 'Движок: OpenCV — подходит для мелких предметов. Для крупных скачайте LaMa.',
                'none': 'Движок удаления не установлен. Скачайте модель LaMa один раз.'}[engine]
        self.engine_label.setText(text)
        self.download_button.setVisible(engine != 'lama')

    def _show_price(self):
        try:
            from cloud_credentials import get_api_key
            has_key = bool(get_api_key('kie'))
        except Exception:
            has_key = False
        price = pt.kie_edit_price()
        if not has_key:
            self.kie_price.setText('Ключ Kie.ai не задан: «AI-движки» → «Ключи API и расходы».')
        else:
            self.kie_price.setText('Примерная цена одной правки: '
                                   + (f'${price:.2f}' if price is not None else 'неизвестна'))
        self.kie_button.setEnabled(has_key)

    def _reference(self):
        if self._reference_image is None and self.reference_path:
            self._reference_image = pt.open_photo(self.reference_path)
        return self._reference_image

    def color_params(self):
        return {'reference': self._reference() if self.use_reference.isChecked() else None,
                'strength': self.strength.value() / 100, 'keep': self.keep_brightness.isChecked(),
                'lut': self.lut, 'lut_strength': self.lut_strength.value() / 100,
                'adjust': pt.Adjustments(self.bright.value(), self.contrast.value(),
                                         self.saturation.value(), self.warmth.value())}

    @staticmethod
    def apply_color(image, params):
        out = image
        if params['reference'] is not None:
            out = pt.color_transfer(out, params['reference'], params['strength'], params['keep'])
        if params['lut'] is not None and params['lut_strength'] > 0:
            out = pt.apply_lut(out, params['lut'], params['lut_strength'])
        return pt.adjust(out, params['adjust'])

    def color_pending(self):
        p = self.color_params()
        return p['reference'] is not None or (p['lut'] is not None and p['lut_strength'] > 0) \
            or not p['adjust'].is_neutral()

    def _refresh_working(self):
        self.thumb = self.working.copy()
        self.thumb.thumbnail((PREVIEW_SIDE, PREVIEW_SIDE))
        self.original_thumb = self.original.copy()
        self.original_thumb.thumbnail((PREVIEW_SIDE, PREVIEW_SIDE))
        self.canvas.set_photo(self.thumb)
        self.undo_button.setEnabled(bool(self.undo))
        self._update_preview()

    def _show(self, image):
        pix = pil_pixmap(image)
        self.preview.setPixmap(pix.scaled(self.preview.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                          Qt.TransformationMode.SmoothTransformation))

    def manual_view(self) -> bool:
        """Вкладки, которые меняют ручные настройки и показывают фото на холсте."""
        return self.tabs.currentWidget() in (self.manual.controls, self.grading.widget, self.local.widget)

    def _tab_changed(self, _index):
        current = self.tabs.currentWidget()
        if current is not self.manual.controls and self.manual.canvas.mode == 'brush':
            self.manual.brush_button.setChecked(False)
        self.manual.canvas.mode = 'local' if current is self.local.widget else \
            ('brush' if self.manual.canvas.mode == 'brush' else 'crop')
        if current is self.local.widget:
            self.local.fill_layers(self.local.current.id if self.local.current else None)
        self.stage.setCurrentIndex(1 if self.manual_view() else 0)
        self._update_preview()

    def _update_preview(self):
        try:
            coloured = self.apply_color(self.thumb, self.color_params())
            if self.manual_view():
                self.manual.set_base(coloured)
                return
            if self.manual.pending():
                coloured = self.manual.apply_to(coloured)
            self._show(coloured)
        except Exception as exc:
            self.status.setText('Предпросмотр не построен: ' + str(exc))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'thumb'):
            self._timer.start()

    def _push(self, image):
        self.undo.append(self.working)
        del self.undo[:-UNDO_LIMIT]
        self.working = image
        self._refresh_working()

    def undo_step(self):
        if self.undo:
            self.working = self.undo.pop()
            self._refresh_working()
            self.status.setText('Шаг отменён.')

    def bake_color(self):
        """Apply pending colour and manual settings to the working copy (before another step)."""
        manual = self.manual.pending()
        if not self.color_pending() and not manual:
            return
        image = self.apply_color(self.working, self.color_params()) if self.color_pending() else self.working
        if manual:
            image = self.manual.apply_to(image)
        self.reset_color(update=False)
        self.manual.reset(update=False)
        self._push(image)

    def reset_color(self, update=True):
        for slider in (self.bright, self.contrast, self.saturation, self.warmth):
            slider.blockSignals(True)
            slider.setValue(0)
            slider.blockSignals(False)
        self.use_reference.setChecked(False)
        self.lut = None
        self.lut_label.setText('LUT не загружен')
        if update:
            self._update_preview()

    def _busy(self, text):
        self.status.setText(text)
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)
        for w in (self.save_button, self.remove_button, self.kie_button, self.download_button, self.undo_button):
            w.setEnabled(False)

    def _idle(self):
        self.progress.setVisible(False)
        self.job = None
        self.save_button.setEnabled(True)
        self.remove_button.setEnabled(True)
        self.download_button.setEnabled(True)
        self.undo_button.setEnabled(bool(self.undo))
        self._show_price()
        self._show_engine()

    def _start(self, fn, on_done, text):
        self._busy(text)
        job = _Job(fn)
        job.done.connect(on_done)
        job.failed.connect(self._failed)
        job.progress.connect(self._progress)
        job.finished.connect(self._idle)
        self.job = job
        job.start()

    def _failed(self, message):
        self.status.setText('Не выполнено: ' + message)
        finish = getattr(self, '_unattended', None)
        if finish is not None:              # a chain task: report to the chain, no window to click
            self._unattended = None
            finish(False, message)
            self._close_now()
            return
        QMessageBox.warning(self, 'Фото-инструменты', message)

    def _progress(self, done, total):
        if total:
            self.progress.setRange(0, total)
            self.progress.setValue(done)

    # ------------------------------------------------------------ actions
    def pick_reference(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Эталон', str(Path(self.source_path).parent),
                                              'Изображения (*.jpg *.jpeg *.png *.webp *.bmp)')
        if not path:
            return
        if Path(path).resolve() == Path(self.source_path).resolve():
            QMessageBox.information(self, 'Эталон', 'Эталон должен отличаться от исходного фото.')
            return
        self.reference_path, self._reference_image = path, None
        self.reference_label.setText(Path(path).name)
        self.use_reference.setEnabled(True)
        self.kie_reference.setEnabled(True)
        self.use_reference.setChecked(True)

    def pick_lut(self):
        path, _ = QFileDialog.getOpenFileName(self, 'LUT', '', 'LUT (*.cube)')
        if not path:
            return
        try:
            self.lut = pt.parse_cube(Path(path).read_text(encoding='utf-8', errors='replace'))
        except (OSError, pt.PhotoToolError) as exc:
            QMessageBox.warning(self, 'LUT', str(exc))
            return
        self.lut_label.setText(self.lut.title or Path(path).name)
        self._update_preview()

    def download_model(self):
        if QMessageBox.question(self, 'Модель LaMa',
                                'Скачать модель удаления объектов LaMa (≈200 МБ, Hugging Face, '
                                'лицензия Apache-2.0)? Скачивается один раз.') != QMessageBox.StandardButton.Yes:
            return

        def work(job):
            return pt.download_lama(self.models_dir, progress=lambda d, t: job.progress.emit(d, t))
        self._start(work, lambda _p: self.status.setText('Модель LaMa установлена.'), 'Скачиваю LaMa…')

    def remove_object(self):
        if not self.canvas.has_mask():
            QMessageBox.information(self, 'Удалить объект', 'Сначала закрасьте кистью то, что нужно убрать.')
            return
        mask = self.canvas.mask_image()  # read before baking colour: that redraws the canvas
        self.bake_color()
        mask = mask.resize(self.working.size, Image.Resampling.NEAREST)
        image = self.working

        def work(_job):
            return self.inpainter.remove(image, mask)

        def done(result):
            picture, engine = result
            self._push(picture)
            self.status.setText('Объект убран (' + ('LaMa' if engine == 'lama' else 'OpenCV') + '). '
                                'Если остались следы — закрасьте их и повторите.')
        self._start(work, done, 'Убираю объект…')

    def run_kie(self, *, approved=None, after=None):
        """``approved``: a price already approved (a task chain); ``after`` runs once the edit is in."""
        prompt = self.kie_prompt.toPlainText().strip()
        if not prompt:
            QMessageBox.information(self, 'ИИ-правка', 'Опишите, что изменить на фото.')
            return
        price = pt.kie_edit_price()
        shown = f'${price:.2f}' if price is not None else 'неизвестна (спишется по тарифу Kie)'
        answer = QMessageBox.StandardButton.Yes if approved is not None else QMessageBox.question(
            self, 'Платная правка в Kie.ai',
            f'Отправить фото в Kie.ai ({pt.KIE_EDIT_MODEL})?\n\nПримерная цена: {shown}\n'
            'Фото хранится у Kie около 3 дней. Результат сохранится как новая версия, оригинал не меняется.')
        if answer != QMessageBox.StandardButton.Yes:
            self.status.setText('ИИ-правка отменена, деньги не списаны.')
            return
        self.bake_color()
        approved = price if price is not None else 0.0
        reference = self.reference_path if self.kie_reference.isChecked() else None
        image = self.working
        folder = Path(tempfile.mkdtemp(prefix='aismm_kie_'))

        def work(_job):
            source = pt.save_result(image, folder / 'source.jpg')
            out = pt.kie_edit(source, prompt, folder / 'result.png', approved_usd=approved, reference=reference)
            return pt.open_photo(out)

        def done(picture):
            self._push(picture)
            self.status.setText('ИИ-правка готова. Проверьте результат и сохраните версию.')
            if after is not None:
                after()
        self._start(work, done, 'Kie обрабатывает фото… обычно до минуты')

    def save_version(self, quiet=False):
        """One new project result; the source photo stays as it was.

        ``quiet`` (a task chain, no owner at the screen): no message windows, the reason goes to
        ``self.save_error``."""
        self.save_error = ''

        def fail(title, text, warn=True):
            self.save_error = text
            self.status.setText(text)
            if not quiet:
                (QMessageBox.warning if warn else QMessageBox.information)(self, title, text)
            return None
        if not self.undo and not self.color_pending() and not self.manual.pending():
            return fail('Сохранить версию', 'Изменений нет: настройте цвет, кадр или уберите объект.', warn=False)
        try:
            final = self.apply_color(self.working, self.color_params()) if self.color_pending() else self.working
            if self.manual.pending():
                final = self.manual.apply_to(final)
        except (ValueError, OSError) as exc:   # 1.5: маска «Человек» / «Небо» не нашлась на полном снимке
            return fail('Сохранить версию', 'Версия не сохранена: ' + str(exc))
        try:
            path = save_project_result(self.studio, self.project_id, final)
        except Exception as exc:
            return fail('Сохранить версию', 'Версия не сохранена: ' + str(exc))
        self.saved.emit(path)
        self.status.setText('Сохранено: ' + Path(path).name)
        return path

    # ------------------------------------------------------------ a task chain (1.4)
    def run_unattended(self, chain, finish):
        """Apply the plan and save the version without the owner: colour at once; the Kie edit only
        within the chain's approved price. Removing an object needs the brush, so it is left to the owner.
        ``finish(ok, reason)`` is called once."""
        tools = [st.tool for st in (self.plan.steps if self.plan else [])]
        if 'photo_remove' in tools:
            finish(False, 'убрать объект можно только выделив его кистью в «Фото-инструментах»')
            self._close_now()
            return
        self._unattended = finish

        def save():
            if self._unattended is None:
                return
            self._unattended = None
            if not self.color_pending() and not self.undo and not self.manual.pending():
                finish(False, 'по описанию задачи нечего изменить в фото')
                self._close_now()
                return
            path = self.save_version(quiet=True)
            finish(bool(path), '' if path else (getattr(self, 'save_error', '') or 'версия не сохранилась'))
            self._close_now()
        if 'photo_generative' in tools:
            price = pt.kie_edit_price()
            if price is None or not chain.covers(price):
                self._unattended = None
                finish(False, 'цена ИИ-правки неизвестна или выше одобренной оценки задачи')
                self._close_now()
                return
            self.run_kie(approved=price, after=save)
            return
        save()

    def _close_now(self):
        """Close after an unattended run: its job has already delivered its result."""
        QDialog.reject(self)

    def reject(self):
        if self.job is not None and self.job.isRunning():
            QMessageBox.information(self, 'Фото-инструменты', 'Дождитесь окончания операции.')
            return
        super().reject()


def save_project_result(studio, project_id, image) -> str:
    """Write ``image`` as a new result of ``project_id`` through the same
    verified commit as every other media result."""
    from media_result_ownership import commit_owned_image
    workspace = studio.core.workspace(project_id)
    output = workspace / 'processed' / (uuid4().hex + '.jpg')
    pt.save_result(image, output)
    saved = commit_owned_image(studio.db, project_id, output, output, workspace)
    if studio.current_project == project_id:
        studio.add_result_version(saved)
    try:
        studio.register_ready_result(saved, project_id=project_id)
    except Exception as exc:  # the version is saved; publication staging is retried later
        studio.append_chat('Система', 'Версия сохранена, но не добавлена в публикации: ' + str(exc))
    try:
        from post_media import file_names, name_of
        source = getattr(getattr(studio, 'source', None), 'path', None)
        shown = name_of(source, file_names(studio.db, project_id)) if source else ''
    except Exception:
        shown = ''
    studio.append_chat('Система', ('Сохранена новая версия фото «' + shown + '»' if shown else 'Сохранена новая версия фото')
                       + ' — в «Готовое». Оригинал не изменён.')
    return saved


def open_tools(studio, *, models_dir, tab='color', prompt='', use_reference=None, plan=None):
    source = getattr(getattr(studio, 'source', None), 'path', None)
    if not studio.current_project or not source:
        studio.append_chat('Система', 'Выберите проект и исходную фотографию в разделе «Обработка контента».')
        return None
    existing = getattr(studio, 'photo_tools_dialog', None)
    if existing is not None and existing.isVisible():
        existing.raise_()
        return existing
    dialog = PhotoToolsDialog(studio, models_dir=models_dir, tab=tab, prompt=prompt, use_reference=use_reference,
                              plan=plan)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.destroyed.connect(lambda *_: setattr(studio, 'photo_tools_dialog', None))
    studio.photo_tools_dialog = dialog
    dialog.show()
    return dialog


TAB_HINTS = {'color': 'Проверьте предпросмотр цвета и нажмите «Сохранить версию».',
             'remove': 'Закрасьте кистью то, что нужно убрать, и нажмите «Убрать закрашенное».',
             'generative': 'Цена ИИ-правки будет показана перед отправкой в Kie.'}


def route_instruction(studio, text, *, models_dir, use_reference=None, steps=None) -> bool:
    """Chat photo command → photo tools with the whole step plan.

    ``steps`` are the validated ``media_steps`` of the dialogue plan; without
    them the marked keyword fallback is used.  False leaves the request to the
    older engines (only generative steps and no Kie key)."""
    plan = mc.plan_for(text, 'photo', steps)
    has_key = _kie_key()
    runnable = [st for st in plan.steps if st.tool != 'photo_generative' or has_key]
    if not runnable:
        return False
    tab = TABS[runnable[0].tool]
    dialog = open_tools(studio, models_dir=models_dir, tab=tab, prompt=text, use_reference=use_reference, plan=plan)
    if dialog is None:
        return False
    chain = getattr(studio, 'task_chain', None)
    if chain is not None and chain.owns(getattr(studio, 'task_dialogue_turn_id', None)):
        # 1.4: a task of «Выполнить задачи» is applied and saved here, the chain waits for it.
        studio.append_chat('AI-менеджер', 'Выполняю по плану: ' + mc.describe_plan(plan.steps))
        if getattr(dialog, 'plan_notes', None):
            studio.append_chat('Система', 'Не получилось: ' + '; '.join(dialog.plan_notes) + '.')
        dialog.run_unattended(chain, chain.media_started())
        return True
    lines = ['Открыл «Фото-инструменты». План по вашей просьбе:', mc.describe_plan(plan.steps)]
    if len(runnable) < len(plan.steps):
        lines.append('Для ИИ-правки нужен ключ Kie.ai: «AI-движки» → «Ключи API и расходы».')
    if plan.unparsed:
        lines.append('Не понял часть просьбы: «' + '», «'.join(plan.unparsed) + '». Уточните её отдельно.')
    if getattr(dialog, 'plan_notes', None):
        lines.append('Не получилось: ' + '; '.join(dialog.plan_notes) + '.')
    lines.append(TAB_HINTS.get(tab, 'Проверьте предпросмотр и нажмите «Сохранить версию».'))
    studio.append_chat('AI-менеджер', '\n'.join(lines))
    return True
