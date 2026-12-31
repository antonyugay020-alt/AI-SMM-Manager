"""Монтажный проект видеоредактора (версия 1.2, расширенный редактор).

Qt-free. Проект описывает итоговый ролик, исходники не меняются:
- основная дорожка: видео и фото по порядку, у каждого клипа обрезка, скорость,
  громкость, переход к предыдущему клипу, цвет и LUT;
- наложения: картинка в картинке и наклейки, с ключевыми кадрами положения и размера;
- надписи поверх видео с анимацией появления;
- музыка: отдельная дорожка с громкостью и плавным входом и выходом;
- субтитры: фразы со временем, их можно править прямо на шкале.

Время на шкале — секунды итогового ролика. Сборку делает video_render.py.
Проект хранится в JSON рядом с проектом программы; правки обратимы (History).
"""
from __future__ import annotations

import copy
import json
import os
import uuid
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

VERSION = 1
ASPECTS = {'9:16': (1080, 1920), '4:5': (1080, 1350), '1:1': (1080, 1080), '16:9': (1920, 1080)}
FPS = 30
IMAGE_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.webp', '.bmp'}
AUDIO_EXTENSIONS = {'.mp3', '.wav', '.m4a', '.aac', '.ogg', '.flac'}
TRANSITIONS = {
    'none': 'Без перехода', 'fade': 'Растворение', 'fadeblack': 'Через чёрный', 'fadewhite': 'Через белый',
    'dissolve': 'Рассыпание', 'wipeleft': 'Шторка влево', 'wiperight': 'Шторка вправо',
    'slideleft': 'Сдвиг влево', 'slideup': 'Сдвиг вверх', 'circleopen': 'Круг', 'radial': 'Часовая стрелка',
    'smoothleft': 'Плавный сдвиг', 'zoomin': 'Наезд',
}
TEXT_ANIMATIONS = {'none': 'Без анимации', 'fade': 'Плавно', 'slide_up': 'Снизу вверх', 'typewriter': 'Печать'}
SPEED_RANGE = (0.25, 4.0)
MIN_CLIP = 0.2
HISTORY_LIMIT = 100


class ProjectError(ValueError):
    pass


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def kind_of(path) -> str:
    suffix = Path(str(path)).suffix.lower()
    if suffix in IMAGE_EXTENSIONS:
        return 'image'
    if suffix in AUDIO_EXTENSIONS:
        return 'audio'
    return 'video'


def _clamp(value, low, high):
    return max(low, min(high, value))


@dataclass
class Look:
    """Цвет клипа: -100…100, 0 — без изменений; LUT — файл .cube."""
    brightness: int = 0
    contrast: int = 0
    saturation: int = 0
    warmth: int = 0
    lut: str = ''
    lut_strength: int = 100

    def neutral(self) -> bool:
        return not (self.brightness or self.contrast or self.saturation or self.warmth or self.lut)


@dataclass
class Clip:
    path: str
    src_in: float = 0.0
    src_out: float = 3.0
    id: str = field(default_factory=new_id)
    speed: float = 1.0
    volume: float = 1.0
    mute: bool = False
    transition: str = 'none'        # переход от предыдущего клипа к этому
    transition_s: float = 0.5
    fit: str = 'cover'              # cover — заполнить кадр, contain — вписать с полями
    look: Look = field(default_factory=Look)
    source_duration: float | None = None
    has_audio: bool = True
    # 1.5: эффекты [[ключ, сила], …], движение кадра, стабилизация, голос
    effects: list = field(default_factory=list)
    keyframes: list = field(default_factory=list)   # ClipKey, время — от начала клипа на шкале
    stabilize: int = 0                              # 0 — выкл., 5…40 — сила сглаживания
    voice: str = 'none'

    @property
    def kind(self) -> str:
        return kind_of(self.path)

    @property
    def duration(self) -> float:
        return max(MIN_CLIP, (self.src_out - self.src_in) / (self.speed or 1.0))


@dataclass
class ClipKey:
    """Положение кадра клипа: сдвиг кадрирования (0…1), масштаб (1 — как есть) и поворот (градусы)."""
    t: float
    x: float = 0.5
    y: float = 0.5
    zoom: float = 1.0
    rotate: float = 0.0


@dataclass
class Keyframe:
    t: float                        # секунды от начала наложения
    x: float = 0.5                  # центр, доля ширины кадра
    y: float = 0.5                  # центр, доля высоты кадра
    scale: float = 0.4              # ширина, доля ширины кадра


@dataclass
class Overlay:
    """Картинка в картинке (видео) или наклейка (фото, PNG с прозрачностью)."""
    path: str
    start: float = 0.0
    duration: float = 3.0
    src_in: float = 0.0
    id: str = field(default_factory=new_id)
    x: float = 0.5
    y: float = 0.5
    scale: float = 0.4
    opacity: float = 1.0
    fade: float = 0.0               # плавное появление и исчезание, секунд
    volume: float = 0.0             # звук наложенного видео (обычно без звука)
    keyframes: list = field(default_factory=list)
    look: Look = field(default_factory=Look)
    has_audio: bool | None = None   # есть ли звуковая дорожка (None — не проверено, проверит сборка)
    chroma: str = ''                # 1.5: цвет фона, который убрать (#00ff00); пусто — выкл.
    chroma_similarity: float = 0.18
    chroma_blend: float = 0.08

    @property
    def kind(self) -> str:
        return kind_of(self.path)

    @property
    def end(self) -> float:
        return self.start + self.duration


@dataclass
class Text:
    text: str
    start: float = 0.0
    duration: float = 3.0
    id: str = field(default_factory=new_id)
    x: float = 0.5
    y: float = 0.2
    size: float = 6.0               # высота букв, % высоты кадра
    color: str = '#ffffff'
    box: bool = True
    box_color: str = '#000000'
    box_opacity: float = 0.45
    animation: str = 'fade'
    bold: bool = True

    @property
    def end(self) -> float:
        return self.start + self.duration


@dataclass
class Music:
    path: str
    start: float = 0.0
    duration: float = 10.0
    src_in: float = 0.0
    id: str = field(default_factory=new_id)
    volume: float = 0.6
    fade_in: float = 1.0
    fade_out: float = 1.5
    duck: bool = True               # приглушать музыку, когда в клипах звучит речь
    credit: str = ''                # подпись автора для текста поста (лицензия CC BY)

    @property
    def end(self) -> float:
        return self.start + self.duration


@dataclass
class Cue:
    start: float
    end: float
    text: str
    id: str = field(default_factory=new_id)


@dataclass
class SubtitleStyle:
    size: float = 5.0               # % высоты кадра
    y: float = 0.82                 # центр строки, доля высоты
    color: str = '#ffffff'
    outline: bool = True
    box: bool = False


def _build(cls, data):
    names = {f.name for f in fields(cls)}
    kwargs = {k: v for k, v in (data or {}).items() if k in names}
    if 'look' in names:
        kwargs['look'] = _build(Look, kwargs.get('look'))
    if cls is Overlay:
        kwargs['keyframes'] = [_build(Keyframe, k) for k in kwargs.get('keyframes') or []]
    if cls is Clip:
        kwargs['keyframes'] = [_build(ClipKey, k) for k in kwargs.get('keyframes') or []]
        kwargs['effects'] = [[str(k), int(a)] for k, a in kwargs.get('effects') or []]
    return cls(**kwargs)


@dataclass
class VideoProject:
    aspect: str = '9:16'
    fps: int = FPS
    clips: list = field(default_factory=list)
    overlays: list = field(default_factory=list)
    texts: list = field(default_factory=list)
    music: list = field(default_factory=list)
    cues: list = field(default_factory=list)
    subtitle_style: SubtitleStyle = field(default_factory=SubtitleStyle)
    title: str = 'Новый ролик'
    beats: list = field(default_factory=list)       # 1.5: удары музыки на шкале, секунды
    tempo: float = 0.0

    # ---------------------------------------------------------- размеры и время
    @property
    def size(self):
        if self.aspect not in ASPECTS:
            raise ProjectError('Неизвестный формат кадра: ' + str(self.aspect))
        return ASPECTS[self.aspect]

    def transition_of(self, index: int) -> float:
        """Длина перехода в клип ``index`` (0 для первого и для «без перехода»)."""
        if index <= 0 or index >= len(self.clips):
            return 0.0
        clip, prev = self.clips[index], self.clips[index - 1]
        if clip.transition == 'none':
            return 0.0
        return round(_clamp(clip.transition_s, 0.1, min(clip.duration, prev.duration) / 2), 3)

    def clip_starts(self) -> list:
        starts, t = [], 0.0
        for i, clip in enumerate(self.clips):
            t -= self.transition_of(i)
            starts.append(round(t, 3))
            t += clip.duration
        return starts

    def main_duration(self) -> float:
        if not self.clips:
            return 0.0
        return round(self.clip_starts()[-1] + self.clips[-1].duration, 3)

    def duration(self) -> float:
        ends = [self.main_duration()]
        ends += [o.end for o in self.overlays] + [t.end for t in self.texts]
        return round(max(ends), 3) if self.clips else 0.0

    def clip_at(self, t: float):
        """(индекс, клип, время внутри клипа на шкале) для момента ``t``."""
        for i, (start, clip) in enumerate(zip(self.clip_starts(), self.clips)):
            if start <= t < start + clip.duration or (i == len(self.clips) - 1 and abs(t - start - clip.duration) < 1e-6):
                return i, clip, t - start
        raise ProjectError('В этот момент на основной дорожке нет клипа')

    def find(self, item_id):
        for group in (self.clips, self.overlays, self.texts, self.music, self.cues):
            for item in group:
                if item.id == item_id:
                    return group, item
        raise ProjectError('Элемент не найден')

    # ---------------------------------------------------------- основная дорожка
    def add_clip(self, path, *, duration=None, has_audio=True, index=None, image_seconds=3.0) -> Clip:
        kind = kind_of(path)
        if kind == 'audio':
            raise ProjectError('Музыку добавляйте на дорожку «Музыка»')
        if kind == 'image':
            clip = Clip(path=str(path), src_in=0.0, src_out=float(image_seconds), source_duration=None, has_audio=False)
        else:
            if not duration or duration <= 0:
                raise ProjectError('Не удалось узнать длину ролика ' + Path(str(path)).name)
            clip = Clip(path=str(path), src_in=0.0, src_out=float(duration), source_duration=float(duration),
                        has_audio=bool(has_audio))
        if index is None:
            self.clips.append(clip)
        else:
            self.clips.insert(_clamp(int(index), 0, len(self.clips)), clip)
        return clip

    def move_clip(self, clip_id, new_index: int):
        group, clip = self.find(clip_id)
        if group is not self.clips:
            raise ProjectError('Перемещать по порядку можно только клипы основной дорожки')
        self.clips.remove(clip)
        self.clips.insert(_clamp(int(new_index), 0, len(self.clips)), clip)

    def trim_clip(self, clip_id, src_in=None, src_out=None):
        _, clip = self.find(clip_id)
        lo = 0.0
        hi = clip.source_duration if clip.kind == 'video' and clip.source_duration else 3600.0
        new_in = clip.src_in if src_in is None else _clamp(float(src_in), lo, hi)
        new_out = clip.src_out if src_out is None else _clamp(float(src_out), lo, hi)
        if new_out - new_in < MIN_CLIP * (clip.speed or 1):
            raise ProjectError('Клип слишком короткий')
        clip.src_in, clip.src_out = round(new_in, 3), round(new_out, 3)

    def split(self, t: float):
        """Разрезать клип основной дорожки в момент ``t``; вернуть новый (правый) клип."""
        index, clip, offset = self.clip_at(t)
        cut = clip.src_in + offset * clip.speed
        if cut - clip.src_in < MIN_CLIP or clip.src_out - cut < MIN_CLIP:
            raise ProjectError('Слишком близко к краю клипа')
        right = copy.deepcopy(clip)
        right.id = new_id()
        right.src_in = round(cut, 3)
        right.transition = 'none'
        if clip.keyframes:
            # Движение кадра не прыгает на разрезе: обе части продолжают его с того же положения.
            x, y, z, r = clip_transform(clip, offset)
            right.keyframes = [ClipKey(0.0, x, y, z, r)] + [ClipKey(round(k.t - offset, 3), k.x, k.y, k.zoom, k.rotate)
                                                            for k in clip.keyframes if k.t > offset]
            clip.keyframes = [k for k in clip.keyframes if k.t < offset] + [ClipKey(round(offset, 3), x, y, z, r)]
        # Наезд, отъезд и «в чёрное» относятся к краям: у левой части нет конца, у правой — начала.
        clip.effects = [e for e in clip.effects if e[0] not in ('fade_out',)]
        right.effects = [e for e in right.effects if e[0] not in ('fade_in', 'flash_in')]
        clip.src_out = round(cut, 3)
        self.clips.insert(index + 1, right)
        return right

    def set_clip_keyframe(self, clip_id, t: float, *, x=None, y=None, zoom=None, rotate=None) -> ClipKey:
        """Ключевой кадр движения клипа в момент ``t`` (от начала клипа); существующий рядом — обновить."""
        _, clip = self.find(clip_id)
        t = round(_clamp(float(t), 0.0, clip.duration), 3)
        now = clip_transform(clip, t)
        key = next((k for k in clip.keyframes if abs(k.t - t) < 0.05), None)
        if key is None:
            key = ClipKey(t=t, x=now[0], y=now[1], zoom=now[2], rotate=now[3])
            clip.keyframes.append(key)
            clip.keyframes.sort(key=lambda k: k.t)
        if x is not None:
            key.x = round(_clamp(float(x), 0.0, 1.0), 4)
        if y is not None:
            key.y = round(_clamp(float(y), 0.0, 1.0), 4)
        if zoom is not None:
            key.zoom = round(_clamp(float(zoom), 1.0, 4.0), 3)
        if rotate is not None:
            key.rotate = round(_clamp(float(rotate), -180.0, 180.0), 2)
        return key

    def fit_to_beats(self, beats, every: int = 1) -> int:
        """Подогнать концы клипов к ударам музыки (каждый ``every``-й удар). Возвращает, сколько клипов изменено."""
        grid = sorted(float(b) for b in beats)[::max(1, int(every))]
        changed = 0
        for i, clip in enumerate(self.clips):
            start = self.clip_starts()[i]
            end = start + clip.duration
            limit = (clip.source_duration - clip.src_in) / (clip.speed or 1) if clip.kind == 'video' and \
                clip.source_duration else 3600.0
            options = [b for b in grid if b - start >= max(MIN_CLIP, 0.4) and b - start <= limit + 1e-6]
            if not options:
                continue
            best = min(options, key=lambda b: abs(b - end))
            new_out = round(clip.src_in + (best - start) * (clip.speed or 1), 3)
            if abs(new_out - clip.src_out) > 1e-3:
                clip.src_out = new_out
                changed += 1
        return changed

    def set_speed(self, clip_id, speed: float):
        _, clip = self.find(clip_id)
        clip.speed = round(_clamp(float(speed), *SPEED_RANGE), 3)

    def remove(self, item_id):
        group, item = self.find(item_id)
        group.remove(item)
        if group is self.clips and self.clips:
            self.clips[0].transition = 'none'

    # ---------------------------------------------------------- другие дорожки
    def add_overlay(self, path, start=0.0, duration=3.0, **kw) -> Overlay:
        if kind_of(path) == 'audio':
            raise ProjectError('Музыку добавляйте на дорожку «Музыка»')
        item = Overlay(path=str(path), start=max(0.0, float(start)), duration=max(MIN_CLIP, float(duration)), **kw)
        self.overlays.append(item)
        return item

    def add_text(self, text, start=0.0, duration=3.0, **kw) -> Text:
        if not str(text).strip():
            raise ProjectError('Пустая надпись')
        item = Text(text=str(text), start=max(0.0, float(start)), duration=max(MIN_CLIP, float(duration)), **kw)
        self.texts.append(item)
        return item

    def add_music(self, path, start=0.0, duration=None, source_duration=None, **kw) -> Music:
        if kind_of(path) != 'audio':
            raise ProjectError('На дорожку «Музыка» можно положить только звук (mp3, wav, m4a…)')
        if duration:
            length = float(duration)
        else:
            # Up to the end of the video; on an empty timeline (or past its end) the whole track, or 10 s
            # when its length is unknown. It used to get 0.2 s there (review 28.12.2026).
            rest = self.main_duration() - float(start)
            track = float(source_duration) if source_duration and source_duration > 0 else None
            if rest > MIN_CLIP:
                length = min(rest, track) if track else rest
            else:
                length = track or 10.0
        item = Music(path=str(path), start=max(0.0, float(start)), duration=float(length), **kw)
        self.music.append(item)
        return item

    def move_item(self, item_id, start=None, duration=None):
        """Сдвинуть или растянуть наложение, надпись, музыку или фразу субтитров."""
        group, item = self.find(item_id)
        if group is self.clips:
            raise ProjectError('Клипы основной дорожки переставляются по порядку')
        if isinstance(item, Cue):
            length = item.end - item.start if duration is None else max(MIN_CLIP, float(duration))
            item.start = round(max(0.0, item.start if start is None else float(start)), 3)
            item.end = round(item.start + length, 3)
            return item
        if start is not None:
            item.start = round(max(0.0, float(start)), 3)
        if duration is not None:
            item.duration = round(max(MIN_CLIP, float(duration)), 3)
        return item

    def set_keyframe(self, overlay_id, t: float, *, x=None, y=None, scale=None) -> Keyframe:
        """Ключевой кадр наложения в момент ``t`` (секунды от начала наложения)."""
        _, item = self.find(overlay_id)
        if not isinstance(item, Overlay):
            raise ProjectError('Ключевые кадры есть только у наложений')
        t = round(_clamp(float(t), 0.0, item.duration), 3)
        current = position_at(item, t)
        frame = next((k for k in item.keyframes if abs(k.t - t) < 1e-3), None)
        if frame is None:
            frame = Keyframe(t=t, x=current[0], y=current[1], scale=current[2])
            item.keyframes.append(frame)
            item.keyframes.sort(key=lambda k: k.t)
        if x is not None:
            frame.x = _clamp(float(x), -0.5, 1.5)
        if y is not None:
            frame.y = _clamp(float(y), -0.5, 1.5)
        if scale is not None:
            frame.scale = _clamp(float(scale), 0.02, 2.0)
        return frame

    # ---------------------------------------------------------- субтитры
    def set_cues(self, cues):
        self.cues = [c if isinstance(c, Cue) else Cue(float(c.start), float(c.end), str(c.text)) for c in cues]
        self.cues.sort(key=lambda c: c.start)

    def edit_cue(self, cue_id, text=None, start=None, end=None):
        _, cue = self.find(cue_id)
        if text is not None:
            cue.text = str(text)
        if start is not None:
            cue.start = round(max(0.0, float(start)), 3)
        if end is not None:
            cue.end = round(max(cue.start + MIN_CLIP, float(end)), 3)
        self.cues.sort(key=lambda c: c.start)
        return cue

    # ---------------------------------------------------------- сохранение
    def to_dict(self) -> dict:
        return {'version': VERSION, **asdict(self)}

    @classmethod
    def from_dict(cls, data: dict) -> 'VideoProject':
        if not isinstance(data, dict):
            raise ProjectError('Повреждённый файл монтажа')
        project = cls(aspect=data.get('aspect', '9:16'), fps=int(data.get('fps') or FPS),
                      title=str(data.get('title') or 'Новый ролик'))
        project.clips = [_build(Clip, c) for c in data.get('clips') or []]
        project.overlays = [_build(Overlay, c) for c in data.get('overlays') or []]
        project.texts = [_build(Text, c) for c in data.get('texts') or []]
        project.music = [_build(Music, c) for c in data.get('music') or []]
        project.cues = [_build(Cue, c) for c in data.get('cues') or []]
        project.subtitle_style = _build(SubtitleStyle, data.get('subtitle_style'))
        try:
            project.beats = sorted(round(float(b), 3) for b in data.get('beats') or [])
            project.tempo = float(data.get('tempo') or 0.0)
        except (TypeError, ValueError):
            project.beats, project.tempo = [], 0.0
        project.size  # validates the aspect
        return project

    def save(self, path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=1), encoding='utf-8')
        os.replace(tmp, path)
        return path

    @classmethod
    def load(cls, path) -> 'VideoProject':
        try:
            return cls.from_dict(json.loads(Path(path).read_text(encoding='utf-8')))
        except (OSError, ValueError) as exc:
            raise ProjectError('Не удалось открыть монтаж: ' + str(exc)) from exc

    def missing_files(self) -> list:
        paths = [c.path for c in self.clips] + [o.path for o in self.overlays] + [m.path for m in self.music]
        paths += [c.look.lut for c in self.clips if c.look.lut] + [o.look.lut for o in self.overlays if o.look.lut]
        return sorted({p for p in paths if not Path(p).is_file()})


def clip_transform(clip: Clip, t: float):
    """(x, y, zoom, rotate) кадра клипа в момент ``t`` от начала клипа: линейно между ключевыми кадрами."""
    keys = sorted(clip.keyframes, key=lambda k: k.t)
    if not keys:
        return 0.5, 0.5, 1.0, 0.0
    if t <= keys[0].t:
        k = keys[0]
        return k.x, k.y, k.zoom, k.rotate
    for a, b in zip(keys, keys[1:]):
        if a.t <= t <= b.t:
            f = (t - a.t) / ((b.t - a.t) or 1e-6)
            return (a.x + (b.x - a.x) * f, a.y + (b.y - a.y) * f, a.zoom + (b.zoom - a.zoom) * f,
                    a.rotate + (b.rotate - a.rotate) * f)
    k = keys[-1]
    return k.x, k.y, k.zoom, k.rotate


def position_at(overlay: Overlay, t: float):
    """(x, y, scale) наложения в момент ``t`` от его начала: линейно между ключевыми кадрами."""
    frames = sorted(overlay.keyframes, key=lambda k: k.t)
    if not frames:
        return overlay.x, overlay.y, overlay.scale
    if t <= frames[0].t:
        k = frames[0]
        return k.x, k.y, k.scale
    for a, b in zip(frames, frames[1:]):
        if t <= b.t:
            share = (t - a.t) / ((b.t - a.t) or 1)
            return (a.x + (b.x - a.x) * share, a.y + (b.y - a.y) * share, a.scale + (b.scale - a.scale) * share)
    k = frames[-1]
    return k.x, k.y, k.scale


class History:
    """Отмена и повтор правок: снимки проекта целиком (ролики SMM короткие)."""

    def __init__(self, project: VideoProject):
        self.project = project
        self._undo, self._redo = [], []

    def checkpoint(self):
        self._undo.append(json.dumps(self.project.to_dict()))
        del self._undo[:-HISTORY_LIMIT]
        self._redo.clear()

    def _restore(self, state):
        restored = VideoProject.from_dict(json.loads(state))
        self.project.__dict__.update(restored.__dict__)

    def undo(self) -> bool:
        if not self._undo:
            return False
        self._redo.append(json.dumps(self.project.to_dict()))
        self._restore(self._undo.pop())
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        self._undo.append(json.dumps(self.project.to_dict()))
        self._restore(self._redo.pop())
        return True

    @property
    def can_undo(self):
        return bool(self._undo)

    @property
    def can_redo(self):
        return bool(self._redo)


# ------------------------------------------------------------------ шаблоны

BUILTIN_TEMPLATES = {
    'Чистый Reels': {'aspect': '9:16', 'transition': 'fade', 'transition_s': 0.3, 'look': {},
                     'subtitle_style': {'size': 5.0, 'y': 0.8, 'outline': True, 'box': False},
                     'title': None},
    'Яркое промо': {'aspect': '9:16', 'transition': 'slideleft', 'transition_s': 0.35,
                    'look': {'contrast': 12, 'saturation': 22},
                    'subtitle_style': {'size': 6.0, 'y': 0.78, 'outline': True, 'box': True},
                    'title': {'size': 8.0, 'y': 0.18, 'animation': 'slide_up', 'color': '#ffffff',
                              'box': True, 'box_color': '#e4004f', 'box_opacity': 0.85, 'duration': 2.5}},
    'Спокойный и тёплый': {'aspect': '4:5', 'transition': 'fadeblack', 'transition_s': 0.6,
                           'look': {'warmth': 18, 'contrast': -5},
                           'subtitle_style': {'size': 4.5, 'y': 0.85, 'outline': False, 'box': True},
                           'title': {'size': 6.0, 'y': 0.5, 'animation': 'fade', 'color': '#fff7e8',
                                     'box': False, 'duration': 3.0}},
    'Квадрат для ленты': {'aspect': '1:1', 'transition': 'dissolve', 'transition_s': 0.4, 'look': {},
                          'subtitle_style': {'size': 5.0, 'y': 0.86, 'outline': True, 'box': False},
                          'title': None},
}


def template_from(project: VideoProject) -> dict:
    """Сохранить оформление проекта как шаблон: формат, переходы, цвет, стиль надписей и субтитров."""
    first = project.clips[1] if len(project.clips) > 1 else (project.clips[0] if project.clips else None)
    title = project.texts[0] if project.texts else None
    return {
        'aspect': project.aspect,
        'transition': first.transition if first else 'none',
        'transition_s': first.transition_s if first else 0.5,
        'look': asdict(project.clips[0].look) if project.clips else {},
        'subtitle_style': asdict(project.subtitle_style),
        'title': ({k: v for k, v in asdict(title).items() if k not in ('id', 'text', 'start')} if title else None),
    }


def apply_template(project: VideoProject, template: dict, *, title_text=None):
    """Применить шаблон: формат, переходы между всеми клипами, цвет, стиль субтитров, заголовок."""
    if template.get('aspect') in ASPECTS:
        project.aspect = template['aspect']
    for i, clip in enumerate(project.clips):
        if i:
            clip.transition = template.get('transition', clip.transition)
            clip.transition_s = float(template.get('transition_s', clip.transition_s))
        if template.get('look') is not None:
            clip.look = _build(Look, {**asdict(Look()), **template['look'], 'lut': template['look'].get('lut', clip.look.lut)})
    if template.get('subtitle_style'):
        project.subtitle_style = _build(SubtitleStyle, {**asdict(project.subtitle_style), **template['subtitle_style']})
    style = template.get('title')
    if style and title_text:
        names = {f.name for f in fields(Text)} - {'id', 'text', 'start'}
        project.add_text(title_text, 0.0, **{k: v for k, v in style.items() if k in names})


def templates_file(root) -> Path:
    return Path(root) / 'video_templates.json'


def load_templates(root) -> dict:
    out = dict(BUILTIN_TEMPLATES)
    try:
        saved = json.loads(templates_file(root).read_text(encoding='utf-8'))
        if isinstance(saved, dict):
            out.update({str(k): v for k, v in saved.items() if isinstance(v, dict)})
    except (OSError, ValueError):
        pass
    return out


def save_template(root, name: str, template: dict) -> Path:
    name = str(name or '').strip()
    if not name:
        raise ProjectError('Укажите название шаблона')
    if name in BUILTIN_TEMPLATES:
        raise ProjectError('Встроенный шаблон нельзя перезаписать: выберите другое название')
    path = templates_file(root)
    try:
        saved = json.loads(path.read_text(encoding='utf-8'))
        saved = saved if isinstance(saved, dict) else {}
    except (OSError, ValueError):
        saved = {}
    saved[name] = template
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(saved, ensure_ascii=False, indent=1), encoding='utf-8')
    os.replace(tmp, path)
    return path
