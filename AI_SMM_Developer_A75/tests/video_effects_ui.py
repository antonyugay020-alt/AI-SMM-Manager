"""Панели эффектов видеоредактора (версия 1.5): эффекты клипа, движение кадра, голос, стабилизация,
автокадрирование, хромакей наложения, ритм музыки.

Раздел добавляется в панель свойств (Inspector) видеоредактора; долгие действия
(ритм, автокадрирование) идут фоном через editor.run_job.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QSlider

import video_effects as fx
import video_project as vp


# ------------------------------------------------------------------ клип основной дорожки

def clip_section(inspector, clip):
    editor, form = inspector.editor, inspector.form
    form.addRow(QLabel('<b>Эффекты</b>'))
    row = QHBoxLayout()
    pick = QComboBox()
    pick.addItem('Добавить эффект…', '')
    for key, (title, _a, _s) in fx.EFFECTS.items():
        pick.addItem(title, key)
    pick.setObjectName('effectPicker')

    def add_effect(index):
        key = pick.itemData(index)
        if not key:
            return
        if any(e[0] == key for e in clip.effects):
            editor.status('Этот эффект уже есть у клипа.')
        else:
            editor.apply(lambda: clip.effects.append([key, fx.EFFECTS[key][1]]))
    pick.activated.connect(add_effect)
    row.addWidget(pick, 1)
    form.addRow(row)
    for i, (key, amount) in enumerate(list(clip.effects)):
        title, _default, has_amount = fx.EFFECTS.get(key, (key, 0, False))
        line = QHBoxLayout()
        line.addWidget(QLabel(title))
        if has_amount:
            slider = QSlider(Qt.Horizontal)
            slider.setRange(0, 100)
            slider.setValue(int(amount))
            slider.setObjectName('effect_' + key)
            slider.valueChanged.connect(lambda v, n=i, k=key: inspector.set_value(
                'fx' + k, lambda: clip.effects[n].__setitem__(1, int(v))))
            line.addWidget(slider, 1)
        drop = QPushButton('×')
        drop.setFixedWidth(28)
        drop.setToolTip('Убрать эффект')
        drop.clicked.connect(lambda _c=False, k=key: editor.apply(
            lambda: clip.effects.__setitem__(slice(None), [e for e in clip.effects if e[0] != k])))
        line.addWidget(drop)
        form.addRow(line)

    form.addRow(QLabel('<b>Движение кадра</b>'))
    keys = QHBoxLayout()
    add = QPushButton('◆ Кадр здесь')
    add.setToolTip('Запомнить положение и масштаб кадра в месте указателя; между кадрами — плавно')
    add.clicked.connect(lambda: add_clip_keyframe(editor, clip))
    clear = QPushButton('Убрать движение')
    clear.clicked.connect(lambda: editor.apply(lambda: clip.keyframes.clear()))
    keys.addWidget(add)
    keys.addWidget(clear)
    form.addRow(keys)
    local = _local_t(editor, clip)
    x, y, zoom, rotate = vp.clip_transform(clip, local)
    inspector.number('Сдвиг по X (0…1)', x, 0, 1, 0.01,
                     lambda v: editor.project.set_clip_keyframe(clip.id, _local_t(editor, clip), x=v))
    inspector.number('Сдвиг по Y (0…1)', y, 0, 1, 0.01,
                     lambda v: editor.project.set_clip_keyframe(clip.id, _local_t(editor, clip), y=v))
    inspector.number('Увеличение', zoom, 1, 4, 0.05,
                     lambda v: editor.project.set_clip_keyframe(clip.id, _local_t(editor, clip), zoom=v))
    inspector.number('Поворот, °', rotate, -180, 180, 1,
                     lambda v: editor.project.set_clip_keyframe(clip.id, _local_t(editor, clip), rotate=v))
    hint = QLabel(f'Ключевых кадров: {len(clip.keyframes)}. Значения выше — в месте указателя; меняя их, '
                  'вы ставите кадр. В предпросмотре кадр двигается мышью, колесо — увеличение.')
    hint.setWordWrap(True)
    form.addRow(hint)
    if clip.kind == 'video':
        reframe = QPushButton('Следить за объектом (автокадрирование)')
        reframe.setToolTip('Найти главный объект (лицо, движение) и вести за ним кадр — '
                           'для горизонтального видео в вертикальном ролике')
        reframe.clicked.connect(lambda: auto_reframe(editor, clip))
        form.addRow(reframe)
        form.addRow(QLabel('<b>Звук и стабилизация</b>'))
        names = list(fx.VOICES.values())
        inspector.combo('Голос', names, fx.VOICES.get(clip.voice, names[0]),
                        lambda v: setattr(clip, 'voice', next(k for k, t in fx.VOICES.items() if t == v)))
        inspector.number('Стабилизация (0 — выкл.)', clip.stabilize, *fx.STABILIZE_RANGE, 1,
                         lambda v: setattr(clip, 'stabilize', int(v)))


def playhead_in(editor, clip) -> bool:
    """Указатель стоит на этом клипе (в предпросмотре виден именно он)."""
    try:
        return editor.project.clip_at(editor.timeline.playhead)[1] is clip
    except vp.ProjectError:
        return False


def _local_t(editor, clip) -> float:
    project = editor.project
    try:
        index = project.clips.index(clip)
    except ValueError:
        return 0.0
    start = project.clip_starts()[index]
    return max(0.0, min(clip.duration, editor.timeline.playhead - start))


def add_clip_keyframe(editor, clip):
    editor.apply(lambda: editor.project.set_clip_keyframe(clip.id, _local_t(editor, clip)))


def auto_reframe(editor, clip):
    size = editor.project.size

    def work(_job):
        return fx.reframe_points(clip.path, clip.src_in, clip.src_out, clip.speed, size)

    clip_id = clip.id

    def done(points):
        # Пока шёл поиск, отмена или правка могли заменить объект клипа: ищем его заново по id.
        try:
            _, live = editor.project.find(clip_id)
        except vp.ProjectError:
            editor.status('Клип удалён, пока шло автокадрирование: ничего не изменено.')
            return

        def put():
            live.fit = 'cover'          # следить можно только в кадре «Заполнить»
            live.keyframes = [vp.ClipKey(t=t, x=x) for t, x in points]
        editor.apply(put)
        editor.status(f'Кадр следит за объектом: {len(points)} точек. Поправить можно ключевыми кадрами.')
    if editor.run_job(work, done, 'Автокадрирование') is None:
        editor.status('Сначала дождитесь окончания текущей операции.')


# ------------------------------------------------------------------ наложение

def overlay_section(inspector, overlay):
    editor, form = inspector.editor, inspector.form
    form.addRow(QLabel('<b>Убрать фон (хромакей)</b>'))
    inspector.check('Включить', bool(overlay.chroma),
                    lambda v: setattr(overlay, 'chroma', (overlay.chroma or guess_key_color(editor, overlay))
                                      if v else ''), rebuild=True)
    if overlay.chroma:
        inspector.color('Цвет фона', overlay.chroma, lambda v: setattr(overlay, 'chroma', v))
        inspector.number('Захват цвета', overlay.chroma_similarity, 0.01, 0.6, 0.01,
                         lambda v: setattr(overlay, 'chroma_similarity', v))
        inspector.number('Мягкость края', overlay.chroma_blend, 0, 0.5, 0.01,
                         lambda v: setattr(overlay, 'chroma_blend', v))


def guess_key_color(editor, overlay) -> str:
    """Цвет фона по углам первого кадра; если углы разные — зелёный экран."""
    try:
        pix = editor.grabber.frame(overlay.path, overlay.src_in)
        if pix is None:
            return '#00ff00'
        image = pix.toImage()
        w, h = image.width(), image.height()
        colors = [image.pixelColor(x, y) for x, y in ((2, 2), (w - 3, 2), (2, h - 3), (w - 3, h - 3))]
        r = sum(c.red() for c in colors) / 4
        g = sum(c.green() for c in colors) / 4
        b = sum(c.blue() for c in colors) / 4
        spread = max(abs(c.red() - r) + abs(c.green() - g) + abs(c.blue() - b) for c in colors)
        if spread > 90:
            return '#00ff00'
        return '#%02x%02x%02x' % (int(r), int(g), int(b))
    except Exception:
        return '#00ff00'


# ------------------------------------------------------------------ музыка и ритм

def music_section(inspector, music):
    editor, form = inspector.editor, inspector.form
    form.addRow(QLabel('<b>Ритм</b>'))
    project = editor.project
    info = QLabel(f'Темп: {project.tempo:g} уд/мин, ударов на шкале: {len(project.beats)}.' if project.beats
                  else 'Найдите удары — они появятся на линейке шкалы, к ним прилипают клипы.')
    info.setWordWrap(True)
    form.addRow(info)
    find = QPushButton('Найти ритм')
    find.clicked.connect(lambda: find_beats(editor, music))
    form.addRow(find)
    if project.beats:
        form.addRow(QLabel('Склейки клипов под ритм:'))
        row = QHBoxLayout()
        for every, title in ((1, 'Каждый удар'), (2, 'Каждый 2-й'), (4, 'Каждый 4-й')):
            button = QPushButton(title)
            button.setToolTip(f'Подогнать концы клипов к ударам музыки ({title.lower()})')
            button.clicked.connect(lambda _c=False, e=every: fit_to_beats(editor, e))
            row.addWidget(button)
        form.addRow(row)


def find_beats(editor, music):
    path, src_in, start, duration = music.path, music.src_in, music.start, music.duration

    def work(_job):
        return fx.music_beats(path, src_in, duration)

    def done(result):
        tempo, beats = result

        def put():
            editor.project.tempo = tempo
            editor.project.beats = [round(start + b, 3) for b in beats if b <= duration]
        editor.apply(put)
        editor.status(f'Темп {tempo:g} уд/мин, ударов: {len(editor.project.beats)}.' if beats else
                      'Чёткий ритм в треке не найден.')
    if editor.run_job(work, done, 'Поиск ритма') is None:
        editor.status('Сначала дождитесь окончания текущей операции.')


def fit_to_beats(editor, every):
    holder = {}
    editor.apply(lambda: holder.setdefault('n', editor.project.fit_to_beats(editor.project.beats, every)))
    editor.status(f'Под ритм подогнано клипов: {holder.get("n", 0)}.')
