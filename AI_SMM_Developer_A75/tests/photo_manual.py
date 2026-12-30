"""Ручная правка фото (версия 1.2): операции без нейросетей, только Pillow и NumPy.

Кадрирование с готовыми пропорциями, поворот и отражение, выравнивание горизонта,
свет (экспозиция, светлые и тени, резкость, виньетка, зерно), надписи и наклейки,
кисть для местной правки (размыть, осветлить, затемнить). Всё описывается одним
объектом ``Manual``: окно меняет его, а ``render`` строит картинку. Оригинал не меняется.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

ASPECTS = {'Свободно': None, 'Оригинал': 'original', '1:1': (1, 1), '4:5 (лента)': (4, 5),
           '9:16 (Reels, сторис)': (9, 16), '16:9': (16, 9), '3:2': (3, 2)}
BRUSH_MODES = {'blur': 'Размыть', 'lighten': 'Осветлить', 'darken': 'Затемнить', 'smooth': 'Сгладить кожу'}
STRAIGHTEN_LIMIT = 20.0


class ManualError(ValueError):
    pass


def new_id() -> str:
    return uuid4().hex[:10]


@dataclass
class PhotoText:
    text: str
    x: float = 0.5           # центр, доля ширины кадра
    y: float = 0.15          # центр, доля высоты кадра
    size: float = 7.0        # высота букв, % высоты кадра
    color: str = '#ffffff'
    bold: bool = True
    box: bool = False
    box_color: str = '#000000'
    box_opacity: float = 0.5
    shadow: bool = True
    opacity: float = 1.0     # 1.5: слой
    visible: bool = True
    id: str = field(default_factory=new_id)


@dataclass
class Sticker:
    path: str
    x: float = 0.5
    y: float = 0.5
    scale: float = 0.3       # ширина, доля ширины кадра
    opacity: float = 1.0
    angle: float = 0.0
    visible: bool = True
    id: str = field(default_factory=new_id)


@dataclass
class Manual:
    rotate: int = 0                  # 0, 90, 180, 270 по часовой
    flip_h: bool = False
    flip_v: bool = False
    straighten: float = 0.0          # градусы, ±20
    crop: tuple | None = None        # (x0, y0, x1, y1), доли после поворота
    exposure: int = 0                # -100..100
    highlights: int = 0
    shadows: int = 0
    sharpness: int = 0               # 0..100
    vignette: int = 0                # 0..100
    grain: int = 0                   # 0..100
    texts: list = field(default_factory=list)
    stickers: list = field(default_factory=list)
    # 1.5: баланс, кривые, отдельные цвета, локальные правки и порядок слоёв
    warmth: int = 0
    tint: int = 0
    contrast: int = 0
    vibrance: int = 0
    mono: bool = False
    curves: dict = field(default_factory=dict)     # канал → [(x, y), …], 0..255
    hsl: dict = field(default_factory=dict)        # диапазон → [оттенок, насыщенность, яркость]
    locals: list = field(default_factory=list)     # photo_grading.LocalAdjust, сверху вниз — по порядку
    order: list = field(default_factory=list)      # id надписей и наклеек снизу вверх

    def is_neutral(self) -> bool:
        import photo_grading as pg
        return not (self.rotate or self.flip_h or self.flip_v or self.straighten or self.crop or self.exposure
                    or self.highlights or self.shadows or self.sharpness or self.vignette or self.grain
                    or self.texts or self.stickers or pg.needs_grading(self)
                    or any(local.has_effect() for local in self.locals))

    def overlays(self) -> list:
        """Надписи и наклейки снизу вверх: по ``order``, новые — сверху (сначала наклейки, потом надписи)."""
        items = list(self.stickers) + list(self.texts)
        rank = {item_id: i for i, item_id in enumerate(self.order)}
        return sorted(items, key=lambda it: (rank.get(it.id, len(rank) + items.index(it))))

    def push_layer(self, item) -> None:
        """Новая надпись или наклейка ложится поверх остальных."""
        self.order = [it.id for it in self.overlays() if it.id != item.id] + [item.id]

    def move_layer(self, item_id, step: int) -> bool:
        """Поднять (step > 0) или опустить слой. Для надписей и наклеек — в их стопке, для правок — в списке правок."""
        for local in self.locals:
            if local.id == item_id:
                i = self.locals.index(local)
                j = max(0, min(len(self.locals) - 1, i + step))
                if i == j:
                    return False
                self.locals.insert(j, self.locals.pop(i))
                return True
        ids = [it.id for it in self.overlays()]
        if item_id not in ids:
            raise ManualError('Элемент не найден')
        i = ids.index(item_id)
        j = max(0, min(len(ids) - 1, i + step))
        if i == j:
            return False
        ids.insert(j, ids.pop(i))
        self.order = ids
        return True

    def find(self, item_id):
        for item in list(self.texts) + list(self.stickers) + list(self.locals):
            if item.id == item_id:
                return item
        raise ManualError('Элемент не найден')

    def remove(self, item_id):
        item = self.find(item_id)
        if isinstance(item, PhotoText):
            self.texts.remove(item)
        elif isinstance(item, Sticker):
            self.stickers.remove(item)
        else:
            self.locals.remove(item)
        if item_id in self.order:
            self.order.remove(item_id)


# ------------------------------------------------------------------ геометрия

def geometry(image: Image.Image, m: Manual) -> Image.Image:
    """Поворот, отражение и выравнивание (без кадрирования)."""
    out = image.convert('RGB')
    if m.rotate % 360:
        out = out.rotate(-(m.rotate % 360), expand=True)
    if m.flip_h:
        out = ImageOps.mirror(out)
    if m.flip_v:
        out = ImageOps.flip(out)
    angle = max(-STRAIGHTEN_LIMIT, min(STRAIGHTEN_LIMIT, float(m.straighten)))
    if abs(angle) > 0.01:
        w, h = out.size
        turned = out.rotate(-angle, resample=Image.Resampling.BICUBIC, expand=False)
        # Наибольший прямоугольник с теми же пропорциями без пустых углов.
        a = math.radians(abs(angle))
        k = 1 / (math.cos(a) + math.sin(a) * max(w / h, h / w))
        cw, ch = w * k, h * k
        box = (int((w - cw) / 2), int((h - ch) / 2), int((w + cw) / 2), int((h + ch) / 2))
        out = turned.crop(box).resize((w, h), Image.Resampling.LANCZOS)
    return out


def crop_box(size, crop) -> tuple:
    """Прямоугольник кадрирования в пикселях."""
    w, h = size
    if not crop:
        return 0, 0, w, h
    x0, y0, x1, y1 = crop
    x0, x1 = sorted((max(0.0, min(1.0, x0)), max(0.0, min(1.0, x1))))
    y0, y1 = sorted((max(0.0, min(1.0, y0)), max(0.0, min(1.0, y1))))
    # Size is rounded once (not each edge), so a 1:1 frame stays exactly square.
    cw, ch = int(round((x1 - x0) * w)), int(round((y1 - y0) * h))
    left, top = min(int(round(x0 * w)), w - cw), min(int(round(y0 * h)), h - ch)
    box = (left, top, left + cw, top + ch)
    if box[2] - box[0] < 8 or box[3] - box[1] < 8:
        raise ManualError('Слишком маленькая рамка кадрирования')
    return box


def aspect_crop(size, aspect, *, center=(0.5, 0.5)) -> tuple | None:
    """Наибольшая рамка нужных пропорций с центром в ``center`` (доли)."""
    if aspect is None:
        return None
    w, h = size
    if aspect == 'original':
        return 0.0, 0.0, 1.0, 1.0
    aw, ah = aspect
    if w / h > aw / ah:
        cw, ch = h * aw / ah, h
    else:
        cw, ch = w, w * ah / aw
    cx = min(max(center[0] * w, cw / 2), w - cw / 2)
    cy = min(max(center[1] * h, ch / 2), h - ch / 2)
    return (cx - cw / 2) / w, (cy - ch / 2) / h, (cx + cw / 2) / w, (cy + ch / 2) / h


def fit_crop_to_aspect(crop, size, aspect) -> tuple:
    """Подогнать уже нарисованную рамку под пропорции, не выходя за её центр."""
    if aspect in (None, 'original') or not crop:
        return crop
    x0, y0, x1, y1 = crop
    w, h = size
    cw, ch = (x1 - x0) * w, (y1 - y0) * h
    aw, ah = aspect
    if cw / max(ch, 1) > aw / ah:
        cw = ch * aw / ah
    else:
        ch = cw * ah / aw
    cx, cy = (x0 + x1) / 2 * w, (y0 + y1) / 2 * h
    cx = min(max(cx, cw / 2), w - cw / 2)
    cy = min(max(cy, ch / 2), h - ch / 2)
    return (cx - cw / 2) / w, (cy - ch / 2) / h, (cx + cw / 2) / w, (cy + ch / 2) / h


# ------------------------------------------------------------------ свет

def light(image: Image.Image, m: Manual, *, seed: int = 7) -> Image.Image:
    if not (m.exposure or m.highlights or m.shadows or m.sharpness or m.vignette or m.grain):
        return image
    arr = np.asarray(image.convert('RGB'), dtype=np.float32) / 255.0
    if m.exposure:
        arr = arr * (2.0 ** (m.exposure / 100 * 1.5))
    if m.highlights or m.shadows:
        lum = np.clip(arr @ np.array([0.299, 0.587, 0.114], dtype=np.float32), 0, 1)[..., None]
        if m.shadows:
            weight = (1 - lum) ** 2
            arr = arr + weight * (m.shadows / 100) * 0.45
        if m.highlights:
            weight = lum ** 2
            arr = arr + weight * (m.highlights / 100) * 0.45
    if m.vignette:
        h, w = arr.shape[:2]
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        d = np.sqrt(((xx - w / 2) / (w / 2)) ** 2 + ((yy - h / 2) / (h / 2)) ** 2) / math.sqrt(2)
        arr = arr * (1 - (m.vignette / 100) * 0.75 * np.clip(d, 0, 1) ** 2)[..., None]
    if m.grain:
        rng = np.random.default_rng(seed)
        noise = rng.normal(0, m.grain / 100 * 0.08, arr.shape[:2]).astype(np.float32)[..., None]
        arr = arr + noise
    out = Image.fromarray((np.clip(arr, 0, 1) * 255 + 0.5).astype(np.uint8))
    if m.sharpness:
        out = out.filter(ImageFilter.UnsharpMask(radius=2, percent=int(m.sharpness * 2.2), threshold=2))
    return out


# ------------------------------------------------------------------ надписи и наклейки

_FONT_CACHE: dict = {}


def font(size_px: int, bold: bool):
    key = (int(size_px), bool(bold))
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    try:
        import video_render as vr
        path = vr.find_fonts()[0 if bold else 1]
        value = ImageFont.truetype(path, max(6, int(size_px)))
    except Exception:
        value = ImageFont.load_default(size=max(6, int(size_px)))
    _FONT_CACHE[key] = value
    return value


def wrap(draw, text, fnt, max_width) -> list:
    lines = []
    for paragraph in str(text).split('\n'):
        line = ''
        for word in paragraph.split():
            probe = (line + ' ' + word).strip()
            if line and draw.textlength(probe, font=fnt) > max_width:
                lines.append(line)
                line = word
            else:
                line = probe
        lines.append(line)
    return lines or ['']


def _rgba(color, alpha=1.0):
    color = str(color or '#ffffff').lstrip('#')
    try:
        r, g, b = int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16)
    except (ValueError, IndexError):
        r = g = b = 255
    return r, g, b, int(max(0.0, min(1.0, alpha)) * 255)


def draw_overlays(image: Image.Image, m: Manual, area, *, sticker_cache=None) -> dict:
    """Нарисовать надписи и наклейки внутри ``area`` (x0, y0, x1, y1). Возвращает их рамки (пиксели)."""
    boxes = {}
    x0, y0, x1, y1 = area
    W, H = x1 - x0, y1 - y0
    base = image.convert('RGBA')
    sticker_cache = {} if sticker_cache is None else sticker_cache
    for item in m.overlays():
        if isinstance(item, PhotoText):
            if item.visible:
                boxes[item.id] = _draw_text(base, item, area)
            continue
        st = item
        if not st.visible:
            continue
        try:
            if st.path not in sticker_cache:
                with Image.open(st.path) as src:
                    sticker_cache[st.path] = src.convert('RGBA')
            pic = sticker_cache[st.path]
        except OSError:
            continue
        w = max(2, int(W * st.scale))
        h = max(2, int(pic.height * w / pic.width))
        pic = pic.resize((w, h), Image.Resampling.LANCZOS)
        if st.angle:
            pic = pic.rotate(-st.angle, expand=True, resample=Image.Resampling.BICUBIC)
        if st.opacity < 1:
            alpha = pic.getchannel('A').point(lambda v, k=max(0.0, st.opacity): int(v * k))
            pic.putalpha(alpha)
        cx, cy = x0 + W * st.x, y0 + H * st.y
        left, top = int(cx - pic.width / 2), int(cy - pic.height / 2)
        holder = Image.new('RGBA', base.size, (0, 0, 0, 0))
        holder.paste(pic, (left, top))        # paste accepts a position partly outside the frame
        base.alpha_composite(holder)
        boxes[st.id] = (left, top, left + pic.width, top + pic.height)
    image.paste(base.convert('RGB'))
    return boxes


def _draw_text(base: Image.Image, t: PhotoText, area) -> tuple:
    x0, y0, x1, y1 = area
    W, H = x1 - x0, y1 - y0
    layer = Image.new('RGBA', base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    size = max(6, int(H * t.size / 100))
    fnt = font(size, t.bold)
    lines = wrap(draw, t.text, fnt, W * 0.9)
    line_h = int(size * 1.3)
    widths = [draw.textlength(line, font=fnt) for line in lines]
    bw, bh = max(widths) + size * 0.6, line_h * len(lines) + size * 0.3
    cx, cy = x0 + W * t.x, y0 + H * t.y
    # The caption stays inside the frame however far it is dragged.
    cx = min(max(cx, x0 + bw / 2), x1 - bw / 2) if bw < W else x0 + W / 2
    cy = min(max(cy, y0 + bh / 2), y1 - bh / 2) if bh < H else y0 + H / 2
    left, top = cx - bw / 2, cy - bh / 2
    if t.box:
        draw.rounded_rectangle((left, top, left + bw, top + bh), radius=size * 0.25,
                               fill=_rgba(t.box_color, t.box_opacity))
    for i, (line, lw) in enumerate(zip(lines, widths)):
        x = cx - lw / 2
        y = top + size * 0.15 + i * line_h
        if t.shadow and not t.box:
            off = max(1, size // 18)
            draw.text((x + off, y + off), line, font=fnt, fill=(0, 0, 0, 150))
        draw.text((x, y), line, font=fnt, fill=_rgba(t.color))
    if t.opacity < 1:
        layer.putalpha(layer.getchannel('A').point(lambda v, k=max(0.0, t.opacity): int(v * k)))
    base.alpha_composite(layer)
    return (int(left), int(top), int(left + bw), int(top + bh))


# ------------------------------------------------------------------ сборка

def grade(image: Image.Image, m: Manual, *, mask_cache=None) -> Image.Image:
    """1.5: баланс, отдельные цвета, кривые, затем локальные правки по маскам."""
    import photo_grading as pg
    out = image
    if pg.needs_grading(m):
        arr = np.asarray(out.convert('RGB'), dtype=np.float32) / 255.0
        out = Image.fromarray((np.clip(pg.grade_array(arr, m), 0, 1) * 255 + 0.5).astype(np.uint8))
    if m.locals:
        out = pg.apply_locals(out, m.locals, mask_cache, pg.geo_key(m))
    return out


def render(image: Image.Image, m: Manual, *, apply_crop=True, sticker_cache=None, mask_cache=None):
    """Картинка по настройкам ``m``. Возвращает (картинка, рамка кадра, рамки элементов).

    ``apply_crop=False`` оставляет кадр целиком (для окна: рамка рисуется поверх).
    Надписи и наклейки всегда стоят относительно кадра.
    """
    out = grade(light(geometry(image, m), m), m, mask_cache=mask_cache)
    area = crop_box(out.size, m.crop)
    out = out.copy()
    boxes = draw_overlays(out, m, area, sticker_cache=sticker_cache)
    if apply_crop and m.crop:
        out = out.crop(area)
        boxes = {k: (b[0] - area[0], b[1] - area[1], b[2] - area[0], b[3] - area[1]) for k, b in boxes.items()}
        area = (0, 0, out.width, out.height)
    return out, area, boxes


def apply(image: Image.Image, m: Manual) -> Image.Image:
    return render(image, m)[0]


# ------------------------------------------------------------------ кисть

def brush(image: Image.Image, mask: Image.Image, mode: str, strength: int = 60) -> Image.Image:
    """Местная правка по маске (белое — где кисть). Края маски мягкие."""
    if mode not in BRUSH_MODES:
        raise ManualError('Неизвестный режим кисти')
    src = image.convert('RGB')
    mask = mask.convert('L').resize(src.size, Image.Resampling.BILINEAR)
    if mask.getbbox() is None:
        raise ManualError('Сначала проведите кистью по фото')
    radius = max(2, int(min(src.size) / 250))
    soft = mask.filter(ImageFilter.GaussianBlur(radius * 2))
    k = max(0, min(100, strength)) / 100
    if mode == 'blur':
        changed = src.filter(ImageFilter.GaussianBlur(radius * (2 + 8 * k)))
    elif mode == 'smooth':
        # Мягкое сглаживание: размытие подмешивается не полностью, мелкие детали остаются.
        blurred = np.asarray(src.filter(ImageFilter.GaussianBlur(radius * 4)), dtype=np.float32)
        arr = np.asarray(src, dtype=np.float32)
        changed = Image.fromarray(np.clip(arr * (1 - 0.7 * k) + blurred * 0.7 * k, 0, 255).astype(np.uint8))
    else:
        arr = np.asarray(src, dtype=np.float32)
        factor = 1 + (0.6 if mode == 'lighten' else -0.5) * k
        changed = Image.fromarray(np.clip(arr * factor, 0, 255).astype(np.uint8))
    return Image.composite(changed, src, soft)


def save(image: Image.Image, path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    image.convert('RGB').save(path, quality=95)
    return path
