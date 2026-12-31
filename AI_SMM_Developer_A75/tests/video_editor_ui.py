"""Видеоредактор на странице «Монтаж» (версия 1.2, расширенный редактор).

Окно в духе мобильных редакторов Reels: предпросмотр, шкала с дорожками
(видео, наложения, текст, музыка, субтитры), панель свойств выбранного элемента
и панель инструментов. Модель — video_project.py, сборка — video_render.py.

Мышь: клик по шкале ставит указатель, перетаскивание клипа переставляет его,
перетаскивание края обрезает, Ctrl+колесо меняет масштаб шкалы. Надписи и
наклейки двигаются мышью прямо в предпросмотре, колесо меняет их размер.
Клавиши: пробел — воспроизвести, S — разрезать, Delete — удалить, Ctrl+Z / Ctrl+Y.
"""
from __future__ import annotations

import copy
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import QMimeData, QObject, QPointF, QRectF, QRunnable, QSize, QThread, QThreadPool, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QInputDialog, QLabel, QListWidget, QMenu, QMessageBox, QPlainTextEdit,
                               QProgressBar, QPushButton, QScrollArea, QSlider, QSplitter, QStackedWidget,
                               QVBoxLayout, QWidget)

import video_project as vp

LABEL_W = 92
RULER_H = 24
ROW_H = 46
ROWS = (('main', 'Видео'), ('overlays', 'Наложения'), ('texts', 'Текст'), ('music', 'Музыка'), ('cues', 'Субтитры'))
ROW_COLORS = {'main': '#3b82c4', 'overlays': '#8e5bd1', 'texts': '#d08a1e', 'music': '#2f9e6b', 'cues': '#6b7280'}
EDGE = 7
_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def popup(menu, position):
    """Показать меню (в тестах подменяется)."""
    return menu.exec(position)


def fmt_time(t: float) -> str:
    t = max(0.0, t)
    return f'{int(t // 60)}:{t % 60:05.2f}'


class MediaBin(QListWidget):
    """Список материалов проекта: файлы перетаскиваются на шкалу редактора."""

    def mimeData(self, items):
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(str(i.data(Qt.UserRole))) for i in items if i.data(Qt.UserRole)])
        return data


# ------------------------------------------------------------------ кадры для предпросмотра

class _FrameJob(QRunnable):
    def __init__(self, key, args, sink):
        super().__init__()
        self.key, self.args, self.sink = key, args, sink

    def run(self):
        try:
            proc = subprocess.run(self.args, capture_output=True, timeout=30, creationflags=_NO_WINDOW)
            data = proc.stdout if proc.returncode == 0 else b''
        except (OSError, subprocess.SubprocessError):
            data = b''
        self.sink.ready.emit(self.key, data)


class FrameGrabber(QObject):
    """Кадр исходного ролика в нужный момент (FFmpeg -ss, в фоне, с кешем)."""
    ready = Signal(object, bytes)
    updated = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cache, self.pending = {}, set()
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.ready.connect(self._store)

    def _store(self, key, data):
        self.pending.discard(key)
        pix = QPixmap()
        if data and pix.loadFromData(data):
            self.cache[key] = pix
            if len(self.cache) > 120:
                self.cache.pop(next(iter(self.cache)))
            self.updated.emit()

    def frame(self, path, t, width=540):
        if vp.kind_of(path) == 'image':
            key = (path, 0.0)
            if key not in self.cache:
                from media_preview_image import load_preview
                pix = load_preview(path, QSize(1920, 1080))
                if not pix.isNull():
                    self.cache[key] = pix
            return self.cache.get(key)
        key = (path, round(max(0.0, t), 1))
        if key in self.cache:
            return self.cache[key]
        if key not in self.pending and shutil.which('ffmpeg'):
            self.pending.add(key)
            args = ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-ss', f'{key[1]:.2f}', '-i', str(path),
                    '-frames:v', '1', '-vf', f'scale={width}:-2', '-f', 'image2pipe', '-vcodec', 'png', 'pipe:1']
            self.pool.start(_FrameJob(key, args, self))
        # A nearby frame while the exact one loads keeps scrubbing smooth.
        near = [k for k in self.cache if k[0] == path]
        return self.cache[min(near, key=lambda k: abs(k[1] - key[1]))] if near else None


# ------------------------------------------------------------------ фоновые задачи

class Job(QThread):
    progress = Signal(float)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self.fn, self.cancelled = fn, False

    def run(self):
        try:
            self.done.emit(self.fn(self))
        except Exception as exc:  # shown to the owner
            self.failed.emit(str(exc) or type(exc).__name__)


# ------------------------------------------------------------------ шкала

class TimelineView(QWidget):
    changed = Signal()
    selected = Signal(object)
    playhead_moved = Signal(float)

    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self.pps = 80.0
        self.playhead = 0.0
        self.selection = None
        self.drag = None
        self.drop_index = None
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumHeight(RULER_H + ROW_H * len(ROWS) + 6)

    @property
    def project(self):
        return self.editor.project

    # ---- геометрия
    def x_of(self, t):
        return LABEL_W + t * self.pps

    def t_of(self, x):
        return max(0.0, (x - LABEL_W) / self.pps)

    def row_of(self, y):
        index = int((y - RULER_H) // ROW_H)
        return ROWS[index][0] if 0 <= index < len(ROWS) and y >= RULER_H else None

    def row_top(self, name):
        return RULER_H + [r for r, _ in ROWS].index(name) * ROW_H

    def items(self):
        """(ряд, элемент, начало, длительность) для всех элементов шкалы."""
        p = self.project
        out = [('main', c, s, c.duration) for c, s in zip(p.clips, p.clip_starts())]
        out += [('overlays', o, o.start, o.duration) for o in p.overlays]
        out += [('texts', t, t.start, t.duration) for t in p.texts]
        out += [('music', m, m.start, m.duration) for m in p.music]
        out += [('cues', c, c.start, c.end - c.start) for c in p.cues]
        return out

    def rect_of(self, row, start, length):
        return QRectF(self.x_of(start), self.row_top(row) + 4, max(4.0, length * self.pps), ROW_H - 8)

    def hit(self, pos):
        """1.4.1: where two clips touch, the clip under the cursor wins; the 2 px slack around a
        clip is used only when no clip is directly under it. Before, the next clip's slack covered
        the junction and the right edge of a clip with a neighbour could not be dragged."""
        row = self.row_of(pos.y())
        for slack in (0, 2):
            for r, item, start, length in reversed(self.items()):
                if r == row and self.rect_of(r, start, length).adjusted(-slack, 0, slack, 0).contains(pos):
                    rect = self.rect_of(r, start, length)
                    edge = 'left' if pos.x() - rect.left() <= EDGE else ('right' if rect.right() - pos.x() <= EDGE else 'body')
                    return r, item, start, length, edge
        return None

    def sizeHint(self):
        from PySide6.QtCore import QSize
        return QSize(int(self.x_of(self.project.duration() + 5)), RULER_H + ROW_H * len(ROWS) + 6)

    def refresh(self):
        self.setMinimumWidth(int(self.x_of(max(10.0, self.project.duration() + 5))))
        self.update()

    # ---- рисование
    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor('#1f2329'))
        p.setPen(QColor('#9aa3ad'))
        p.setFont(QFont(self.font().family(), 8))
        step = 1 if self.pps >= 60 else (2 if self.pps >= 30 else 5)
        t = 0
        while self.x_of(t) < self.width():
            x = self.x_of(t)
            p.drawLine(int(x), RULER_H - 8, int(x), RULER_H)
            p.drawText(int(x) + 3, RULER_H - 10, fmt_time(t)[:-3])
            t += step
        if self.project.beats:
            p.setPen(QPen(QColor('#2f9e6b'), 1))
            for b in self.project.beats:
                x = self.x_of(b)
                p.drawLine(int(x), RULER_H - 5, int(x), RULER_H)
        for i, (name, title) in enumerate(ROWS):
            top = RULER_H + i * ROW_H
            p.fillRect(QRectF(0, top, self.width(), ROW_H), QColor('#262b33' if i % 2 else '#22272e'))
            p.setPen(QColor('#c9d1d9'))
            p.drawText(QRectF(6, top, LABEL_W - 8, ROW_H), Qt.AlignVCenter | Qt.AlignLeft, title)
        starts = self.project.clip_starts()
        for row, item, start, length in self.items():
            rect = self.rect_of(row, start, length)
            color = QColor(ROW_COLORS[row])
            if item is self.selection:
                color = color.lighter(140)
            p.setPen(QPen(QColor('#ffffff') if item is self.selection else color.darker(150), 1.5))
            p.setBrush(color)
            p.drawRoundedRect(rect, 5, 5)
            p.setPen(QColor('#ffffff'))
            label = self.label_of(row, item)
            p.drawText(rect.adjusted(6, 0, -4, 0), Qt.AlignVCenter | Qt.AlignLeft,
                       QFontMetricsF(p.font()).elidedText(label, Qt.ElideRight, max(0.0, rect.width() - 10)))
            if row == 'main':
                index = self.project.clips.index(item)
                t = self.project.transition_of(index)
                if t > 0:
                    p.fillRect(QRectF(self.x_of(starts[index]), rect.top(), t * self.pps, rect.height()),
                               QColor(255, 255, 255, 60))
            if row in ('overlays', 'main') and item.keyframes:
                p.setBrush(QColor('#ffd54a'))
                for k in item.keyframes:
                    x = self.x_of(start + k.t)
                    p.drawPolygon([QPointF(x, rect.bottom() - 9), QPointF(x + 4, rect.bottom() - 5),
                                   QPointF(x, rect.bottom() - 1), QPointF(x - 4, rect.bottom() - 5)])
        if self.drop_index is not None:
            x = self.x_of(starts[self.drop_index] if self.drop_index < len(starts) else self.project.main_duration())
            p.setPen(QPen(QColor('#ffd54a'), 3))
            p.drawLine(int(x), self.row_top('main'), int(x), self.row_top('main') + ROW_H)
        x = self.x_of(self.playhead)
        p.setPen(QPen(QColor('#ff4d4f'), 2))
        p.drawLine(int(x), 0, int(x), self.height())
        p.end()

    @staticmethod
    def label_of(row, item):
        if row in ('main', 'overlays', 'music'):
            name = Path(item.path).name
            if row == 'main' and abs(item.speed - 1) > 1e-6:
                name = f'×{item.speed:g} ' + name
            return name
        return item.text.replace('\n', ' ')

    # ---- мышь
    def mousePressEvent(self, event):
        self.setFocus()
        pos = event.position()
        if event.button() == Qt.RightButton:
            self.context_menu(event)
            return
        found = self.hit(pos) if pos.y() >= RULER_H else None
        if not found:
            self.set_playhead(self.t_of(pos.x()))
            self.drag = {'mode': 'scrub'}
            self.select(None)
            return
        row, item, start, length, edge = found
        self.select(item)
        state = {'mode': 'trim_' + edge if edge != 'body' else 'move', 'row': row, 'item': item, 'x0': pos.x(),
                 'start': start, 'length': length, 'moved': False}
        if row == 'main':
            state.update(src_in=item.src_in, src_out=item.src_out)
        self.drag = state

    def mouseMoveEvent(self, event):
        pos = event.position()
        if not self.drag:
            found = self.hit(pos) if pos.y() >= RULER_H else None
            self.setCursor(Qt.SizeHorCursor if found and found[4] != 'body' else Qt.ArrowCursor)
            return
        if self.drag['mode'] == 'scrub':
            self.set_playhead(self.t_of(pos.x()))
            return
        d = self.drag
        delta = (pos.x() - d['x0']) / self.pps
        if not d['moved'] and abs(pos.x() - d['x0']) < 3:
            return
        if not d['moved']:
            self.editor.checkpoint()
            d['moved'] = True
        item, row = d['item'], d['row']
        try:
            if row == 'main':
                if d['mode'] == 'move':
                    self.drop_index = self.index_at(pos.x())
                elif d['mode'] == 'trim_left':
                    self.project.trim_clip(item.id, src_in=d['src_in'] + delta * item.speed)
                else:
                    self.project.trim_clip(item.id, src_out=d['src_out'] + delta * item.speed)
            elif d['mode'] == 'move':
                self.project.move_item(item.id, start=self.snap(d['start'] + delta))
            elif d['mode'] == 'trim_left':
                new_start = min(self.snap(d['start'] + delta), d['start'] + d['length'] - vp.MIN_CLIP)
                self.project.move_item(item.id, start=new_start, duration=d['start'] + d['length'] - new_start)
            else:
                self.project.move_item(item.id, duration=max(vp.MIN_CLIP, self.snap(d['start'] + d['length'] + delta)
                                                             - d['start']))
        except vp.ProjectError:
            pass
        self.refresh()
        self.changed.emit()

    def mouseReleaseEvent(self, event):
        d, self.drag = self.drag, None
        if d and d.get('row') == 'main' and d['mode'] == 'move' and d.get('moved') and self.drop_index is not None:
            index = self.drop_index
            old = self.project.clips.index(d['item'])
            self.project.move_clip(d['item'].id, index - 1 if index > old else index)
            self.changed.emit()
        self.drop_index = None
        self.refresh()

    def mouseDoubleClickEvent(self, event):
        found = self.hit(event.position())
        if found and found[0] in ('texts', 'cues'):
            self.editor.edit_text_of(found[1])

    def wheelEvent(self, event):
        if event.modifiers() & Qt.ControlModifier:
            factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
            self.pps = max(10.0, min(400.0, self.pps * factor))
            self.refresh()
            event.accept()
        else:
            event.ignore()

    def index_at(self, x):
        t = self.t_of(x)
        for i, (start, clip) in enumerate(zip(self.project.clip_starts(), self.project.clips)):
            if t < start + clip.duration / 2:
                return i
        return len(self.project.clips)

    def snap(self, t):
        points = [self.playhead, 0.0, self.project.main_duration()]
        points += [s for s in self.project.clip_starts()]
        points += list(self.project.beats)
        for point in points:
            if abs(point - t) * self.pps <= 6:
                return point
        return t

    def set_playhead(self, t):
        self.playhead = max(0.0, min(t, max(self.project.duration(), 0.0)))
        self.update()
        self.playhead_moved.emit(self.playhead)

    def select(self, item):
        self.selection = item
        self.update()
        self.selected.emit(item)

    def context_menu(self, event):
        found = self.hit(event.position())
        menu = QMenu(self)
        t = self.t_of(event.position().x())
        if found:
            row, item = found[0], found[1]
            self.select(item)
            if row == 'main':
                menu.addAction('Разрезать здесь', lambda: self.editor.split_at(t))
                menu.addAction('Кадр движения здесь', lambda i=item: (self.set_playhead(t),
                                                                       self.editor.add_clip_keyframe(i)))
                effects = menu.addMenu('Эффект')
                import video_effects as fx
                for key, (title, amount, _s) in fx.EFFECTS.items():
                    effects.addAction(title, lambda k=key, a=amount, i=item: self.editor.apply(
                        lambda: None if any(e[0] == k for e in i.effects) else i.effects.append([k, a])))
                speed = menu.addMenu('Скорость')
                for value in (0.5, 0.75, 1.0, 1.5, 2.0, 3.0):
                    speed.addAction(f'×{value:g}', lambda v=value, i=item: self.editor.apply(
                        lambda: self.project.set_speed(i.id, v)))
            if row == 'overlays':
                menu.addAction('Ключевой кадр здесь', lambda: self.editor.add_keyframe(item, t - item.start))
            if row in ('texts', 'cues'):
                menu.addAction('Изменить текст…', lambda: self.editor.edit_text_of(item))
            menu.addAction('Дублировать', lambda: self.editor.duplicate(item))
            menu.addAction('Удалить', lambda: self.editor.remove(item))
        else:
            menu.addAction('Поставить указатель сюда', lambda: self.set_playhead(t))
            menu.addAction('Добавить надпись здесь', lambda: self.editor.add_text(at=t))
        popup(menu, event.globalPosition().toPoint())

    # ---- перетаскивание файлов
    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            row = self.row_of(event.position().y())
            self.drop_index = self.index_at(event.position().x()) if row == 'main' else None
            self.update()
            event.acceptProposedAction()

    def dragLeaveEvent(self, _event):
        self.drop_index = None
        self.update()

    def dropEvent(self, event):
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        row = self.row_of(event.position().y()) or 'main'
        t = self.t_of(event.position().x())
        index = self.index_at(event.position().x())
        self.drop_index = None
        self.editor.add_files(paths, row=row, at=t, index=index)
        event.acceptProposedAction()


# ------------------------------------------------------------------ предпросмотр

class PreviewCanvas(QWidget):
    """Кадр в момент указателя: клип основной дорожки + наложения, надписи и субтитры поверх.

    Это быстрый набросок для монтажа; точная картинка — в «▶ Воспроизвести» и в экспорте.
    """

    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self.drag = None
        self.setMinimumSize(220, 300)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.ClickFocus)

    def frame_rect(self):
        W, H = self.editor.project.size
        scale = min((self.width() - 12) / W, (self.height() - 12) / H)
        w, h = W * scale, H * scale
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def elements(self, rect):
        """Прямоугольники наложений и надписей в момент указателя (для рисования и мыши)."""
        t = self.editor.timeline.playhead
        out = []
        p = self.editor.project
        for ov in p.overlays:
            if ov.start <= t <= ov.end:
                x, y, scale = vp.position_at(ov, t - ov.start)
                pix = self.editor.grabber.frame(ov.path, ov.src_in + (t - ov.start))
                w = rect.width() * scale
                h = w * (pix.height() / pix.width() if pix and pix.width() else 0.6)
                out.append(('overlay', ov, QRectF(rect.left() + rect.width() * x - w / 2,
                                                  rect.top() + rect.height() * y - h / 2, w, h), pix))
        for item in p.texts:
            if item.start <= t <= item.end:
                font = self.text_font(item, rect)
                fm = QFontMetricsF(font)
                lines = self.text_lines(item, rect, fm)
                w = max(fm.horizontalAdvance(l) for l in lines) + 12
                h = fm.height() * 1.35 * len(lines)
                out.append(('text', item, QRectF(rect.left() + rect.width() * item.x - w / 2,
                                                 rect.top() + rect.height() * item.y - h / 2, w, h), lines))
        return out

    @staticmethod
    def text_font(item, rect):
        font = QFont()
        font.setBold(item.bold)
        font.setPixelSize(max(6, int(item.size / 100 * rect.height())))
        return font

    @staticmethod
    def text_lines(item, rect, fm):
        words, lines, line = item.text.split(), [], ''
        for word in words:
            probe = (line + ' ' + word).strip()
            if line and fm.horizontalAdvance(probe) > rect.width() * 0.9:
                lines.append(line)
                line = word
            else:
                line = probe
        return lines + [line] if line else (lines or [''])

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.fillRect(self.rect(), QColor('#111418'))
        rect = self.frame_rect()
        p.fillRect(rect, QColor('#000000'))
        project = self.editor.project
        t = self.editor.timeline.playhead
        try:
            _, clip, offset = project.clip_at(t)
        except vp.ProjectError:
            clip = None
        if clip is not None:
            pix = self.editor.grabber.frame(clip.path, clip.src_in + offset * clip.speed)
            if pix:
                src = QRectF(pix.rect())
                if clip.fit == 'contain':
                    s = min(rect.width() / src.width(), rect.height() / src.height())
                    w, h = src.width() * s, src.height() * s
                    p.drawPixmap(QRectF(rect.center().x() - w / 2, rect.center().y() - h / 2, w, h), pix, src)
                else:
                    s = max(rect.width() / src.width(), rect.height() / src.height())
                    w, h = rect.width() / s, rect.height() / s
                    kx, ky, zoom, rotate = vp.clip_transform(clip, offset)
                    left = (src.width() - w) * kx
                    top = (src.height() - h) * ky
                    cw, ch = w / zoom, h / zoom
                    view = QRectF(left + (w - cw) / 2, top + (h - ch) / 2, cw, ch)
                    if rotate:
                        p.save()
                        p.setClipRect(rect)
                        p.translate(rect.center())
                        p.rotate(rotate)
                        p.translate(-rect.center())
                        p.drawPixmap(rect, pix, view)
                        p.restore()
                    else:
                        p.drawPixmap(rect, pix, view)
        else:
            p.setPen(QColor('#7d8590'))
            p.drawText(rect, Qt.AlignCenter | Qt.TextWordWrap,
                       'Перетащите сюда видео или фото\nиз материалов проекта' if not project.clips else '')
        p.setClipRect(rect)
        for kind, item, box, extra in self.elements(rect):
            if kind == 'overlay':
                p.setOpacity(max(0.05, item.opacity))
                if extra:
                    p.drawPixmap(box, extra, QRectF(extra.rect()))
                else:
                    p.fillRect(box, QColor(142, 91, 209, 120))
                p.setOpacity(1.0)
            else:
                font = self.text_font(item, rect)
                p.setFont(font)
                fm = QFontMetricsF(font)
                if item.box:
                    bg = QColor(item.box_color)
                    bg.setAlphaF(max(0.0, min(1.0, item.box_opacity)))
                    p.fillRect(box, bg)
                p.setPen(QColor(item.color))
                for i, line in enumerate(extra):
                    y = box.top() + fm.height() * 1.35 * i + fm.height() * 0.175
                    p.drawText(QRectF(box.left(), y, box.width(), fm.height()), Qt.AlignHCenter, line)
            if item is self.editor.timeline.selection:
                p.setPen(QPen(QColor('#ffd54a'), 1.5, Qt.DashLine))
                p.setBrush(Qt.NoBrush)
                p.drawRect(box)
        cue = next((c for c in project.cues if c.start <= t <= c.end), None)
        if cue:
            style = project.subtitle_style
            font = QFont()
            font.setBold(True)
            font.setPixelSize(max(6, int(style.size / 100 * rect.height())))
            p.setFont(font)
            line = QRectF(rect.left(), rect.top() + rect.height() * style.y - font.pixelSize(), rect.width(),
                          font.pixelSize() * 2)
            if style.box:
                fm = QFontMetricsF(font)
                w = fm.horizontalAdvance(cue.text) + 16
                p.fillRect(QRectF(line.center().x() - w / 2, line.top() + font.pixelSize() * 0.4, w,
                                  font.pixelSize() * 1.3), QColor(0, 0, 0, 140))
            p.setPen(QColor(style.color))
            p.drawText(line, Qt.AlignCenter, cue.text)
        p.end()

    def mousePressEvent(self, event):
        rect = self.frame_rect()
        for kind, item, box, _ in reversed(self.elements(rect)):
            if box.contains(event.position()):
                self.editor.timeline.select(item)
                self.drag = {'item': item, 'pos': event.position(), 'moved': False}
                return
        selection = self.editor.timeline.selection
        from video_effects_ui import playhead_in
        if isinstance(selection, vp.Clip) and selection.fit == 'cover' and rect.contains(event.position()) \
                and playhead_in(self.editor, selection):
            self.drag = {'item': selection, 'pos': event.position(), 'moved': False}
            return
        self.editor.timeline.select(None)

    def mouseMoveEvent(self, event):
        if not self.drag:
            return
        rect = self.frame_rect()
        d = self.drag
        if not d['moved']:
            self.editor.checkpoint()
            d['moved'] = True
        dx = (event.position().x() - d['pos'].x()) / rect.width()
        dy = (event.position().y() - d['pos'].y()) / rect.height()
        d['pos'] = event.position()
        item = d['item']
        if isinstance(item, vp.Clip):
            from video_effects_ui import _local_t
            local = _local_t(self.editor, item)
            x, y, _z, _r = vp.clip_transform(item, local)
            # Тянем картинку: кадр сдвигается в обратную сторону.
            self.editor.project.set_clip_keyframe(item.id, local, x=x - dx, y=y - dy)
        elif isinstance(item, vp.Overlay):
            local = self.editor.timeline.playhead - item.start
            x, y, _ = vp.position_at(item, local)
            if item.keyframes:
                self.editor.project.set_keyframe(item.id, local, x=x + dx, y=y + dy)
            else:
                item.x, item.y = max(-0.5, min(1.5, x + dx)), max(-0.5, min(1.5, y + dy))
        else:
            item.x = max(0.0, min(1.0, item.x + dx))
            item.y = max(0.0, min(1.0, item.y + dy))
        self.editor.after_change(rebuild_inspector=False)

    def mouseReleaseEvent(self, _event):
        if self.drag and self.drag['moved']:
            self.editor.after_change()
        self.drag = None

    def wheelEvent(self, event):
        item = self.editor.timeline.selection
        factor = 1.06 if event.angleDelta().y() > 0 else 1 / 1.06
        if isinstance(item, vp.Overlay):
            self.editor.checkpoint_once('wheel')
            local = self.editor.timeline.playhead - item.start
            if item.keyframes:
                self.editor.project.set_keyframe(item.id, local, scale=vp.position_at(item, local)[2] * factor)
            else:
                item.scale = max(0.02, min(2.0, item.scale * factor))
        elif isinstance(item, vp.Text):
            self.editor.checkpoint_once('wheel')
            item.size = max(1.0, min(30.0, item.size * factor))
        elif isinstance(item, vp.Clip) and item.fit == 'cover' and __import__('video_effects_ui').playhead_in(
                self.editor, item):
            from video_effects_ui import _local_t
            self.editor.checkpoint_once('wheel')
            local = _local_t(self.editor, item)
            self.editor.project.set_clip_keyframe(item.id, local, zoom=vp.clip_transform(item, local)[2] * factor)
        else:
            return
        self.editor.after_change()


# ------------------------------------------------------------------ панель свойств

class Inspector(QScrollArea):
    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self.setWidgetResizable(True)
        self.setMinimumWidth(270)
        self.item = None
        self.build(None)

    @property
    def project(self):
        return self.editor.project

    def build(self, item):
        self.item = item
        body = QWidget()
        form = QFormLayout(body)
        self.form = form
        if item is None:
            form.addRow(QLabel('<b>Ролик</b>'))
            self.combo('Формат', list(vp.ASPECTS), self.project.aspect, lambda v: setattr(self.project, 'aspect', v))
            s = self.project.subtitle_style
            form.addRow(QLabel('<b>Субтитры</b>'))
            self.number('Размер, %', s.size, 2, 15, 0.5, lambda v: setattr(s, 'size', v))
            self.number('Высота (0 — верх)', s.y, 0.05, 0.98, 0.01, lambda v: setattr(s, 'y', v))
            self.check('Обводка', s.outline, lambda v: setattr(s, 'outline', v))
            self.check('Подложка', s.box, lambda v: setattr(s, 'box', v))
            self.color('Цвет', s.color, lambda v: setattr(s, 'color', v))
            hint = QLabel('Выберите элемент на шкале, чтобы настроить его. Перетащите файлы из списка материалов '
                          'на нужную дорожку.')
            hint.setWordWrap(True)
            form.addRow(hint)
        elif isinstance(item, vp.Clip):
            form.addRow(QLabel(f'<b>Клип:</b> {Path(item.path).name}'))
            if item.kind == 'video':
                self.number('Скорость', item.speed, *vp.SPEED_RANGE, 0.05,
                            lambda v: self.project.set_speed(item.id, v))
                self.number('Громкость', item.volume, 0, 2, 0.05, lambda v: setattr(item, 'volume', v))
                self.check('Без звука', item.mute, lambda v: setattr(item, 'mute', v))
                self.number('Начало в исходнике, с', item.src_in, 0, item.source_duration or 3600, 0.1,
                            lambda v: self.project.trim_clip(item.id, src_in=v))
                self.number('Конец в исходнике, с', item.src_out, 0, item.source_duration or 3600, 0.1,
                            lambda v: self.project.trim_clip(item.id, src_out=v))
            else:
                self.number('Длительность, с', item.src_out - item.src_in, 0.3, 60, 0.1,
                            lambda v: setattr(item, 'src_out', item.src_in + v))
            self.combo('Кадр', ['Заполнить кадр', 'Вписать с полями'], 'Заполнить кадр' if item.fit == 'cover'
                       else 'Вписать с полями', lambda v: setattr(item, 'fit', 'cover' if v.startswith('Зап') else 'contain'))
            if self.project.clips.index(item) > 0:
                names = list(vp.TRANSITIONS.values())
                self.combo('Переход', names, vp.TRANSITIONS.get(item.transition, names[0]),
                           lambda v: setattr(item, 'transition', next(k for k, t in vp.TRANSITIONS.items() if t == v)))
                self.number('Длина перехода, с', item.transition_s, 0.1, 2, 0.05,
                            lambda v: setattr(item, 'transition_s', v))
            self.look(item.look)
            import video_effects_ui
            video_effects_ui.clip_section(self, item)
        elif isinstance(item, vp.Overlay):
            form.addRow(QLabel(f'<b>Наложение:</b> {Path(item.path).name}'))
            self.timing(item)
            self.number('X (центр)', item.x, -0.5, 1.5, 0.01, lambda v: setattr(item, 'x', v))
            self.number('Y (центр)', item.y, -0.5, 1.5, 0.01, lambda v: setattr(item, 'y', v))
            self.number('Размер (доля ширины)', item.scale, 0.02, 2, 0.01, lambda v: setattr(item, 'scale', v))
            self.number('Прозрачность', item.opacity, 0, 1, 0.05, lambda v: setattr(item, 'opacity', v))
            self.number('Появление, с', item.fade, 0, 3, 0.1, lambda v: setattr(item, 'fade', v))
            if item.kind == 'video' and item.has_audio is not False:
                self.number('Громкость', item.volume, 0, 2, 0.05, lambda v: setattr(item, 'volume', v))
            row = QHBoxLayout()
            add = QPushButton('◆ Ключевой кадр здесь')
            add.clicked.connect(lambda: self.editor.add_keyframe(item, self.editor.timeline.playhead - item.start))
            clear = QPushButton('Убрать кадры')
            clear.clicked.connect(lambda: self.editor.apply(lambda: item.keyframes.clear()))
            row.addWidget(add)
            row.addWidget(clear)
            form.addRow(row)
            hint = QLabel(f'Ключевых кадров: {len(item.keyframes)}. Между ними наложение плавно движется и меняет '
                          'размер. Двигайте его мышью в предпросмотре, колесо — размер.')
            hint.setWordWrap(True)
            form.addRow(hint)
            self.look(item.look)
            import video_effects_ui
            video_effects_ui.overlay_section(self, item)
        elif isinstance(item, vp.Text):
            form.addRow(QLabel('<b>Надпись</b>'))
            edit = QPlainTextEdit(item.text)
            edit.setMaximumHeight(80)
            edit.textChanged.connect(lambda: self.set_value('text', lambda: setattr(item, 'text', edit.toPlainText()
                                                                                    or ' ')))
            form.addRow(edit)
            self.timing(item)
            self.number('Размер, %', item.size, 1, 30, 0.5, lambda v: setattr(item, 'size', v))
            self.color('Цвет', item.color, lambda v: setattr(item, 'color', v))
            self.check('Жирный', item.bold, lambda v: setattr(item, 'bold', v))
            self.check('Подложка', item.box, lambda v: setattr(item, 'box', v))
            self.color('Цвет подложки', item.box_color, lambda v: setattr(item, 'box_color', v))
            self.number('Плотность подложки', item.box_opacity, 0, 1, 0.05, lambda v: setattr(item, 'box_opacity', v))
            names = list(vp.TEXT_ANIMATIONS.values())
            self.combo('Анимация', names, vp.TEXT_ANIMATIONS.get(item.animation, names[0]),
                       lambda v: setattr(item, 'animation', next(k for k, t in vp.TEXT_ANIMATIONS.items() if t == v)))
            self.number('X (центр)', item.x, 0, 1, 0.01, lambda v: setattr(item, 'x', v))
            self.number('Y (центр)', item.y, 0, 1, 0.01, lambda v: setattr(item, 'y', v))
        elif isinstance(item, vp.Music):
            form.addRow(QLabel(f'<b>Музыка:</b> {Path(item.path).name}'))
            if item.credit:
                credit = QLabel('Подпись для поста: ' + item.credit)
                credit.setWordWrap(True)
                credit.setTextInteractionFlags(Qt.TextSelectableByMouse)
                form.addRow(credit)
            self.timing(item)
            self.number('С какого места трека, с', item.src_in, 0, 3600, 0.5, lambda v: setattr(item, 'src_in', v))
            self.number('Громкость', item.volume, 0, 2, 0.05, lambda v: setattr(item, 'volume', v))
            self.number('Плавный вход, с', item.fade_in, 0, 10, 0.1, lambda v: setattr(item, 'fade_in', v))
            self.number('Плавный выход, с', item.fade_out, 0, 10, 0.1, lambda v: setattr(item, 'fade_out', v))
            self.check('Тише, когда говорят', item.duck, lambda v: setattr(item, 'duck', v))
            import video_effects_ui
            video_effects_ui.music_section(self, item)
        elif isinstance(item, vp.Cue):
            form.addRow(QLabel('<b>Фраза субтитров</b>'))
            edit = QPlainTextEdit(item.text)
            edit.setMaximumHeight(70)
            edit.textChanged.connect(lambda: self.set_value('cue', lambda: setattr(item, 'text', edit.toPlainText())))
            form.addRow(edit)
            self.number('Начало, с', item.start, 0, 36000, 0.05, lambda v: self.project.edit_cue(item.id, start=v))
            self.number('Конец, с', item.end, 0, 36000, 0.05, lambda v: self.project.edit_cue(item.id, end=v))
        self.setWidget(body)

    # ---- поля
    def set_value(self, key, fn):
        self.editor.checkpoint_once(key)
        try:
            fn()
        except vp.ProjectError as exc:
            self.editor.status(str(exc))
        self.editor.after_change(rebuild_inspector=False)

    def number(self, title, value, low, high, step, setter):
        box = QDoubleSpinBox()
        box.setRange(low, high)
        box.setSingleStep(step)
        box.setDecimals(2 if step < 0.1 else (1 if step < 1 else 0))
        box.setValue(float(value))
        box.valueChanged.connect(lambda v, k=title: self.set_value(k, lambda: setter(v)))
        self.form.addRow(title, box)
        return box

    def check(self, title, value, setter, *, rebuild=False):
        box = QCheckBox()
        box.setChecked(bool(value))
        box.toggled.connect(lambda v, k=title: self.set_value(k, lambda: setter(v)))
        if rebuild:
            item = self.item
            box.toggled.connect(lambda _v: QTimer.singleShot(0, lambda: self.build(item)))
        self.form.addRow(title, box)
        return box

    def combo(self, title, options, value, setter):
        box = QComboBox()
        box.addItems(options)
        if value in options:
            box.setCurrentText(value)
        box.currentTextChanged.connect(lambda v, k=title: self.set_value(k, lambda: setter(v)))
        self.form.addRow(title, box)
        return box

    def color(self, title, value, setter):
        button = QPushButton(value)
        button.setStyleSheet(f'background:{value}; color:{"#000" if QColor(value).lightness() > 128 else "#fff"}')

        def pick():
            chosen = QColorDialog.getColor(QColor(button.text()), self, title)
            if chosen.isValid():
                button.setText(chosen.name())
                button.setStyleSheet(f'background:{chosen.name()}')
                self.set_value(title, lambda: setter(chosen.name()))
        button.clicked.connect(pick)
        self.form.addRow(title, button)
        return button

    def slider(self, title, value, setter):
        box = QSlider(Qt.Horizontal)
        box.setRange(-100, 100)
        box.setValue(int(value))
        box.valueChanged.connect(lambda v, k=title: self.set_value(k, lambda: setter(v)))
        self.form.addRow(title, box)
        return box

    def timing(self, item):
        self.number('Начало, с', item.start, 0, 36000, 0.1, lambda v: self.project.move_item(item.id, start=v))
        self.number('Длительность, с', item.duration, vp.MIN_CLIP, 36000, 0.1,
                    lambda v: self.project.move_item(item.id, duration=v))

    def look(self, look):
        self.form.addRow(QLabel('<b>Цвет</b>'))
        self.slider('Яркость', look.brightness, lambda v: setattr(look, 'brightness', v))
        self.slider('Контраст', look.contrast, lambda v: setattr(look, 'contrast', v))
        self.slider('Насыщенность', look.saturation, lambda v: setattr(look, 'saturation', v))
        self.slider('Теплота', look.warmth, lambda v: setattr(look, 'warmth', v))
        row = QHBoxLayout()
        lut = QPushButton(('LUT: ' + Path(look.lut).name) if look.lut else 'Загрузить LUT (.cube)…')

        def pick():
            path, _ = QFileDialog.getOpenFileName(self, 'LUT', '', 'LUT (*.cube)')
            if path:
                self.set_value('lut', lambda: setattr(look, 'lut', path))
                self.build(self.item)
        lut.clicked.connect(pick)
        clear = QPushButton('×')
        clear.setFixedWidth(28)
        clear.clicked.connect(lambda: (self.set_value('lut', lambda: setattr(look, 'lut', '')), self.build(self.item)))
        row.addWidget(lut)
        row.addWidget(clear)
        self.form.addRow(row)
        box = QSlider(Qt.Horizontal)
        box.setRange(0, 100)
        box.setValue(int(look.lut_strength))
        box.valueChanged.connect(lambda v: self.set_value('lut_strength', lambda: setattr(look, 'lut_strength', v)))
        self.form.addRow('Сила LUT', box)


# ------------------------------------------------------------------ редактор

class VideoEditorWidget(QWidget):
    """Видеоредактор: встраивается в страницу «Монтаж»."""

    def __init__(self, studio=None):
        super().__init__()
        self.studio = studio
        self.project = vp.VideoProject()
        self.history = vp.History(self.project)
        self.project_id = None
        self.path = None
        self.grabber = FrameGrabber(self)
        self.job = None
        self.preview_file = None
        self.preview_stamp = None
        self._edit_key, self._edit_time = None, 0.0
        self._save_timer = QTimer(self, singleShot=True, interval=800, timeout=self.save)
        self._frame_timer = QTimer(self, singleShot=True, interval=60, timeout=lambda: self.canvas.update())
        self.grabber.updated.connect(self._frame_timer.start)
        self.build()
        self.after_change()

    # ---- сборка окна
    def build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        bar2 = QHBoxLayout()
        self.aspect = QComboBox()
        self.aspect.addItems(list(vp.ASPECTS))
        self.aspect.currentTextChanged.connect(lambda v: self.apply(lambda: setattr(self.project, 'aspect', v)))
        bar.addWidget(self.aspect)
        self.buttons = {}
        for key, title, handler, tip in (
                ('undo', '↶', self.undo, 'Отменить (Ctrl+Z)'), ('redo', '↷', self.redo, 'Повторить (Ctrl+Y)'),
                ('split', '✂', lambda: self.split_at(self.timeline.playhead), 'Разрезать клип (S)'),
                ('media', '+ Видео', self.pick_media, 'Видео или фото на основную дорожку'),
                ('overlay', '+ Слой', self.pick_overlay, 'Наложение: картинка в картинке или наклейка'),
                ('text', '+ Текст', lambda: self.add_text(), 'Надпись в месте указателя'),
                ('music', '+ Музыка', self.pick_music, 'Трек на дорожку «Музыка»'),
                ('music_find', 'Найти музыку', lambda: self.open_music_search(),
                 'Поиск треков для коммерческого использования (CC0, CC BY) или генерация в Kie'),
                ('subs', 'Субтитры', self.recognise_subtitles, 'Субтитры по речи клипов'),
                ('templates', 'Шаблоны', self.templates_menu, 'Готовое оформление'),
                ('play', '▶', self.play, 'Воспроизвести: быстрый предпросмотр (пробел)'),
                ('export', '⬇ Экспорт', self.export, 'Собрать итоговый ролик в проект')):
            button = QPushButton(title)
            button.setToolTip(tip)
            button.clicked.connect(handler)
            button.setMinimumWidth(button.fontMetrics().horizontalAdvance(title) + 22)
            self.buttons[key] = button
            # Two rows: editing and playback on top, adding material below.
            (bar2 if key in ('media', 'overlay', 'text', 'music', 'music_find', 'subs', 'templates')
             else bar).addWidget(button)
        bar.addStretch(1)
        bar2.addStretch(1)
        outer.addLayout(bar)
        outer.addLayout(bar2)

        split = QSplitter(Qt.Vertical)
        top = QSplitter(Qt.Horizontal)
        view = QWidget()
        view_layout = QVBoxLayout(view)
        view_layout.setContentsMargins(0, 0, 0, 0)
        self.stage = QStackedWidget()
        self.canvas = PreviewCanvas(self)
        self.stage.addWidget(self.canvas)
        self.player = self.video_widget = None
        try:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
            from PySide6.QtMultimediaWidgets import QVideoWidget
            self.video_widget = QVideoWidget()
            self.player = QMediaPlayer(self)
            self.audio = QAudioOutput(self)
            self.player.setAudioOutput(self.audio)
            self.player.setVideoOutput(self.video_widget)
            self.player.positionChanged.connect(self._player_position)
            self.player.playbackStateChanged.connect(self._player_state)
            self.stage.addWidget(self.video_widget)
        except Exception:  # no multimedia backend: preview opens in the system player
            self.player = None
        view_layout.addWidget(self.stage, 1)
        controls = QHBoxLayout()
        self.time_label = QLabel('0:00.00 / 0:00.00')
        controls.addWidget(self.time_label)
        controls.addStretch(1)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setMaximumWidth(220)
        self.progress.hide()
        controls.addWidget(self.progress)
        self.cancel_button = QPushButton('Остановить')
        self.cancel_button.hide()
        self.cancel_button.clicked.connect(self.cancel_job)
        controls.addWidget(self.cancel_button)
        view_layout.addLayout(controls)
        self.message = QLabel('')
        self.message.setWordWrap(True)
        view_layout.addWidget(self.message)
        top.addWidget(view)
        self.inspector = Inspector(self)
        top.addWidget(self.inspector)
        top.setSizes([620, 300])
        split.addWidget(top)
        self.timeline = TimelineView(self)
        self.timeline.changed.connect(lambda: self.after_change(rebuild_inspector=False))
        self.timeline.selected.connect(self.inspector.build)
        self.timeline.selected.connect(lambda _i: self.canvas.update())
        self.timeline.playhead_moved.connect(self._playhead_moved)
        scroll = QScrollArea()
        scroll.setWidget(self.timeline)
        scroll.setWidgetResizable(True)
        scroll.setMinimumHeight(RULER_H + ROW_H * len(ROWS) + 24)
        self.timeline_scroll = scroll
        split.addWidget(scroll)
        split.setSizes([460, 270])
        outer.addWidget(split, 1)
        for keys, handler in (('Space', self.play), ('S', lambda: self.split_at(self.timeline.playhead)),
                              ('Delete', lambda: self.remove(self.timeline.selection)),
                              ('Ctrl+Z', self.undo), ('Ctrl+Y', self.redo), ('Ctrl+Shift+Z', self.redo),
                              ('Ctrl+D', lambda: self.duplicate(self.timeline.selection)),
                              ('Left', lambda: self.step(-1 / self.project.fps)),
                              ('Right', lambda: self.step(1 / self.project.fps)),
                              ('Shift+Left', lambda: self.step(-1)), ('Shift+Right', lambda: self.step(1))):
            # Only on the timeline and the preview: Space in a caption field must type a space.
            for widget in (self.timeline, self.canvas):
                shortcut = QShortcut(QKeySequence(keys), widget)
                shortcut.setContext(Qt.WidgetShortcut)
                shortcut.activated.connect(handler)

    # ---- состояние
    def status(self, text):
        self.message.setText(text)

    def checkpoint(self):
        self.history.checkpoint()
        self._edit_key = None

    def checkpoint_once(self, key):
        """Одна точка отмены на серию правок одного поля."""
        now = time.monotonic()
        if key != self._edit_key or now - self._edit_time > 1.5:
            self.history.checkpoint()
        self._edit_key, self._edit_time = key, now

    def apply(self, fn):
        self.checkpoint()
        try:
            fn()
        except vp.ProjectError as exc:
            self.history.undo()
            self.history._redo.clear()
            self.status(str(exc))
            return False
        self.after_change()
        return True

    def after_change(self, *, rebuild_inspector=True):
        if self.aspect.currentText() != self.project.aspect:
            self.aspect.blockSignals(True)
            self.aspect.setCurrentText(self.project.aspect)
            self.aspect.blockSignals(False)
        selection = self.timeline.selection
        alive = [i for _r, i, *_ in self.timeline.items()]
        if selection is not None and not any(i is selection for i in alive):
            self.timeline.selection = None
        if rebuild_inspector:
            self.inspector.build(self.timeline.selection)
        self.timeline.refresh()
        self.canvas.update()
        self.buttons['undo'].setEnabled(self.history.can_undo)
        self.buttons['redo'].setEnabled(self.history.can_redo)
        has = bool(self.project.clips)
        for key in ('play', 'export', 'subs', 'split'):
            self.buttons[key].setEnabled(has and self.job is None)
        self._update_time()
        if self.path is not None:
            self._save_timer.start()

    def _update_time(self):
        self.time_label.setText(f'{fmt_time(self.timeline.playhead)} / {fmt_time(self.project.duration())}')

    def _playhead_moved(self, _t):
        self._update_time()
        self.canvas.update()
        # Поля «Сдвиг / Увеличение / Поворот» показывают кадр в месте указателя: обновить их, когда он стоит.
        selection = self.timeline.selection
        if isinstance(selection, vp.Clip) and selection.keyframes:
            if not hasattr(self, '_motion_timer'):
                self._motion_timer = QTimer(self)
                self._motion_timer.setSingleShot(True)
                self._motion_timer.setInterval(200)
                self._motion_timer.timeout.connect(lambda: self.inspector.build(self.timeline.selection))
            self._motion_timer.start()

    def step(self, seconds):
        self.timeline.set_playhead(self.timeline.playhead + seconds)

    # ---- проект и файлы
    def set_project(self, project_id, folder):
        """Открыть монтаж проекта программы (по одному на проект, сохраняется сам)."""
        if project_id == self.project_id:
            return
        self.save()
        self.project_id = project_id
        self.path = Path(folder) / 'edits' / 'montage.json' if folder else None
        loaded = None
        if self.path is not None and self.path.is_file():
            try:
                loaded = vp.VideoProject.load(self.path)
            except vp.ProjectError as exc:
                self.status(str(exc))
        self.project.__dict__.update((loaded or vp.VideoProject()).__dict__)
        self.history = vp.History(self.project)
        self.timeline.selection = None
        self.timeline.playhead = 0.0
        self.preview_stamp = None
        self.after_change()

    def save(self):
        if self.path is None:
            return None
        try:
            return self.project.save(self.path)
        except OSError as exc:
            self.status('Монтаж не сохранён: ' + str(exc))
            return None

    def timeline_videos(self):
        """Видео основной дорожки по порядку (для команды «склей ролики» в чате)."""
        return [c.path for c in self.project.clips if c.kind == 'video']

    def add_files(self, paths, *, row='main', at=None, index=None):
        from video_extras import VideoExtraError, audio_duration, probe
        added, problems = [], []
        self.checkpoint()
        for path in paths:
            kind = vp.kind_of(path)
            try:
                if kind == 'audio' or row == 'music':
                    if kind != 'audio':
                        raise vp.ProjectError(Path(path).name + ': на дорожку «Музыка» — только звук')
                    added.append(self.project.add_music(path, start=at or 0.0,
                                                        source_duration=audio_duration(path)))
                elif row == 'overlays':
                    duration, extra = 3.0, {}
                    if kind == 'video':
                        info = probe(path)
                        duration = min(info.duration or 3.0, 10.0)
                        extra['has_audio'] = bool(info.has_audio)
                    added.append(self.project.add_overlay(path, at if at is not None else self.timeline.playhead,
                                                          duration, **extra))
                else:
                    if kind == 'video':
                        info = probe(path)
                        clip = self.project.add_clip(path, duration=info.duration, has_audio=info.has_audio,
                                                     index=index)
                    else:
                        clip = self.project.add_clip(path, index=index)
                    added.append(clip)
                    if index is not None:
                        index += 1
            except (vp.ProjectError, VideoExtraError, OSError) as exc:
                problems.append(str(exc))
        if not added:
            self.history.undo()
            self.history._redo.clear()
        self.status('; '.join(problems))
        if added:
            self.timeline.select(added[-1])
        self.after_change()
        return added

    def _pick(self, title, mask):
        start = str(getattr(self.studio, 'last_folder', '') or '')
        paths, _ = QFileDialog.getOpenFileNames(self, title, start, mask)
        return paths

    def pick_media(self):
        paths = self._pick('Видео и фото', 'Видео и фото (*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.png *.jpg *.jpeg *.webp)')
        if paths:
            self.add_files(paths, row='main')

    def pick_overlay(self):
        paths = self._pick('Наложение', 'Видео, картинки и наклейки (*.mp4 *.mov *.webm *.png *.jpg *.jpeg *.webp *.gif)')
        if paths:
            self.add_files(paths, row='overlays', at=self.timeline.playhead)

    def pick_music(self):
        paths = self._pick('Музыка', 'Звук (*.mp3 *.wav *.m4a *.aac *.ogg *.flac)')
        if paths:
            self.add_files(paths, row='music', at=self.timeline.playhead)

    def open_music_search(self, query='', *, seconds=None, generate=False):
        """Окно «Найти музыку»; из чата приходит готовый запрос."""
        from music_search_ui import MusicSearchDialog
        dialog = getattr(self, 'music_dialog', None)
        if dialog is None:
            dialog = self.music_dialog = MusicSearchDialog(self, query, seconds)
        else:
            if query:
                dialog.query.setText(query)
            dialog.seconds = float(seconds) if seconds else None
        dialog.show()
        dialog.raise_()
        if generate and query:
            dialog.generate()
        elif query:
            dialog.search()
        return dialog

    # ---- правки
    def split_at(self, t):
        self.apply(lambda: self.project.split(t))

    def remove(self, item):
        if item is not None:
            self.apply(lambda: self.project.remove(item.id))

    def duplicate(self, item):
        if item is None:
            return
        def work():
            group, _ = self.project.find(item.id)
            twin = copy.deepcopy(item)
            twin.id = vp.new_id()
            if isinstance(item, vp.Clip):
                group.insert(group.index(item) + 1, twin)
            elif isinstance(item, vp.Cue):
                length = item.end - item.start
                twin.start, twin.end = item.end, item.end + length
                group.append(twin)
            else:
                twin.start = item.end
                group.append(twin)
            self.timeline.selection = twin
        self.apply(work)

    def add_text(self, at=None, text=None):
        if text is None:
            text, ok = QInputDialog.getMultiLineText(self, 'Надпись', 'Текст надписи:')
            if not ok or not text.strip():
                return None
        start = self.timeline.playhead if at is None else at
        holder = {}
        if self.apply(lambda: holder.setdefault('item', self.project.add_text(text, start))):
            self.timeline.select(holder['item'])
            return holder['item']
        return None

    def edit_text_of(self, item):
        text, ok = QInputDialog.getMultiLineText(self, 'Текст', 'Текст:', item.text)
        if ok:
            self.apply(lambda: setattr(item, 'text', text if text.strip() or isinstance(item, vp.Cue) else item.text))

    def add_keyframe(self, item, local_t):
        self.apply(lambda: self.project.set_keyframe(item.id, local_t))

    def add_clip_keyframe(self, clip):
        import video_effects_ui
        video_effects_ui.add_clip_keyframe(self, clip)

    def undo(self):
        if self.history.undo():
            self.after_change()

    def redo(self):
        if self.history.redo():
            self.after_change()

    # ---- шаблоны
    def templates_root(self):
        try:
            from local_chat import data_root
            return data_root()
        except Exception:
            return Path(tempfile.gettempdir())

    def templates_menu(self):
        menu = QMenu(self)
        templates = vp.load_templates(self.templates_root())
        for name, template in templates.items():
            menu.addAction(name, lambda t=template, n=name: self.apply_template(t, n))
        menu.addSeparator()
        menu.addAction('Сохранить оформление как шаблон…', self.save_template)
        popup(menu, self.buttons['templates'].mapToGlobal(self.buttons['templates'].rect().bottomLeft()))

    def apply_template(self, template, name=''):
        title = None
        if template.get('title'):
            title, ok = QInputDialog.getText(self, 'Шаблон «' + name + '»', 'Заголовок в начале ролика (можно пусто):')
            title = title.strip() if ok else None
        self.apply(lambda: vp.apply_template(self.project, template, title_text=title or None))

    def save_template(self):
        name, ok = QInputDialog.getText(self, 'Шаблон', 'Название шаблона:')
        if ok and name.strip():
            try:
                vp.save_template(self.templates_root(), name, vp.template_from(self.project))
                self.status('Шаблон «' + name.strip() + '» сохранён.')
            except vp.ProjectError as exc:
                self.status(str(exc))

    # ---- фоновые сборки
    def run_job(self, fn, done, title):
        if self.job is not None:
            return None
        self.job = Job(fn, self)
        self.job.progress.connect(lambda v: self.progress.setValue(int(v * 1000)))
        self.job.done.connect(done)
        self.job.failed.connect(lambda e: QMessageBox.warning(self, title, e) if self.isVisible() else self.status(e))
        self.job.failed.connect(lambda e: self.status(title + ': ' + e))
        self.job.finished.connect(self._job_finished)
        self.progress.setValue(0)
        self.progress.show()
        self.cancel_button.show()
        self.status(title + '…')
        self.after_change(rebuild_inspector=False)
        self.job.start()
        return self.job

    def _job_finished(self):
        self.job = None
        self.progress.hide()
        self.cancel_button.hide()
        self.after_change(rebuild_inspector=False)

    def cancel_job(self):
        if self.job is not None:
            self.job.cancelled = True

    def wait_job(self, timeout_ms=120000):
        """Для тестов: дождаться фоновой сборки."""
        from PySide6.QtWidgets import QApplication
        end = time.monotonic() + timeout_ms / 1000
        while self.job is not None and time.monotonic() < end:
            QApplication.processEvents()
            time.sleep(0.02)
        QApplication.processEvents()
        return self.job is None

    def _stamp(self):
        import json
        return json.dumps(self.project.to_dict(), sort_keys=True)

    def play(self):
        if self.player is not None and self.player.playbackState() == self.player.PlaybackState.PlayingState:
            self.player.pause()
            return
        if not self.project.clips:
            return
        stamp = self._stamp()
        if self.preview_file and self.preview_stamp == stamp and Path(self.preview_file).is_file():
            self._start_playback()
            return
        import video_render as vr
        from uuid import uuid4
        snapshot = vp.VideoProject.from_dict(self.project.to_dict())
        # A new file for every render: on Windows the player keeps the previous preview open after a
        # pause, and writing over it failed with WinError 32 (review 28.12.2026).
        old_file = self.preview_file
        self._release_player()
        target = Path(tempfile.gettempdir()) / f'aismm_preview_{id(self)}_{uuid4().hex[:8]}.mp4'

        def work(job):
            return vr.render(snapshot, target, preview=True, progress=job.progress.emit, cancel=lambda: job.cancelled)

        def done(path):
            self.preview_file, self.preview_stamp = str(path), stamp
            self.status('')
            if old_file and old_file != str(path):
                try:
                    Path(old_file).unlink()
                except OSError:
                    pass
            self._start_playback()
        self.run_job(work, done, 'Предпросмотр')

    def _release_player(self):
        """Let go of the preview file the player holds."""
        if self.player is not None:
            self.player.stop()
            self.player.setSource(QUrl())

    def _start_playback(self):
        if self.player is None:
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.preview_file))
            return
        self.player.setSource(QUrl.fromLocalFile(self.preview_file))
        self.player.setPosition(int(self.timeline.playhead * 1000))
        self.stage.setCurrentWidget(self.video_widget)
        self.player.play()

    def _player_position(self, ms):
        if self.stage.currentWidget() is self.video_widget:
            self.timeline.playhead = ms / 1000
            self.timeline.update()
            self._update_time()

    def _player_state(self, state):
        if self.player is not None and state != self.player.PlaybackState.PlayingState:
            self.stage.setCurrentWidget(self.canvas)
            self.canvas.update()

    def export(self):
        if not self.project.clips or self.studio is None:
            return None
        pid = self.project_id or getattr(self.studio, 'current_project', None)
        if not pid:
            QMessageBox.information(self, 'Экспорт', 'Сначала выберите проект.')
            return None
        import video_render as vr
        from uuid import uuid4
        snapshot = vp.VideoProject.from_dict(self.project.to_dict())
        target = Path(self.studio.core.workspace(pid)) / 'processed' / (uuid4().hex + '.mp4')
        srt = None
        if snapshot.cues:
            srt = target.with_suffix('.srt')

        def work(job):
            out = vr.render(snapshot, target, progress=job.progress.emit, cancel=lambda: job.cancelled)
            if srt is not None:
                vr.write_srt(snapshot.cues, srt)
            return out

        def done(path):
            self.status('Ролик собран: ' + Path(path).name + (' (+ субтитры .srt рядом)' if srt else ''))
            self.studio.video_done(path, project_id=pid, from_editor=True)
            self.last_export = Path(path)
            self._show_in_project(pid, str(Path(path).resolve()))
            credits = list(dict.fromkeys(m.credit for m in snapshot.music if m.credit))
            if credits and hasattr(self.studio, 'append_chat'):
                self.studio.append_chat('Система', 'В ролике музыка по лицензии CC BY. Укажите в тексте поста: '
                                        + '; '.join(credits))
        return self.run_job(work, done, 'Экспорт')

    def _show_in_project(self, pid, path):
        """The exported clip appears at once in the results and in the montage materials."""
        studio = self.studio
        if getattr(studio, 'current_project', None) != pid or not hasattr(studio, 'result_versions'):
            return
        if path not in studio.result_versions:
            studio.result_versions.insert(0, path)
            if hasattr(studio, 'result_list') and hasattr(studio, 'workspace_item'):
                studio.result_list.insertItem(0, studio.workspace_item(path))
        if hasattr(studio, 'refresh_video_library'):
            studio.refresh_video_library()

    def recognise_subtitles(self):
        if not self.project.clips or self.studio is None:
            return None
        import video_extras as vx
        import video_render as vr
        import video_tools as vt
        from video_edit_worker import speech_transcriber
        transcriber = speech_transcriber(self.studio)
        if transcriber is None:
            QMessageBox.information(self, 'Субтитры', 'Распознавание речи недоступно: не установлен faster-whisper.')
            return None
        speech = vp.VideoProject.from_dict(self.project.to_dict())
        speech.overlays, speech.texts, speech.music, speech.cues = [], [], [], []
        owner = self.project_id   # the montage the phrases belong to

        def work(job):
            folder = Path(tempfile.mkdtemp(prefix='aismm_subs_'))
            try:
                mix = vr.render(speech, folder / 'speech.mp4', preview=True,
                                progress=lambda v: job.progress.emit(v * 0.4), cancel=lambda: job.cancelled)
                wav = folder / 'speech.wav'
                if not vx.extract_audio(mix, wav):
                    raise RuntimeError('в клипах нет звука')
                job.progress.emit(0.5)
                return vt._transcribe_with_limit(transcriber, wav)
            finally:
                shutil.rmtree(folder, ignore_errors=True)

        def done(cues):
            if self.project_id != owner:
                # Another project was opened while speech was recognised (review 28.12.2026).
                self.status('Субтитры не добавлены: за это время открыт другой проект. Запустите распознавание снова.')
                return
            if not cues:
                self.status('Речь в клипах не найдена.')
                return
            self.apply(lambda: self.project.set_cues([vp.Cue(c.start, c.end, c.text) for c in cues]))
            self.status(f'Субтитры: {len(cues)} фраз. Править можно двойным кликом на дорожке «Субтитры».')
        return self.run_job(work, done, 'Субтитры')
