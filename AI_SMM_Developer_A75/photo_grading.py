"""Цветокоррекция фото (версия 1.5): кривые, отдельные цвета (HSL), баланс, пресеты и локальные правки.

Всё считается локально на NumPy, без нейросетей (кроме маски «Человек», если установлен rembg).
Настройки хранятся в объекте ``photo_manual.Manual``; здесь только расчёт.

Локальная правка — это набор настроек (экспозиция, контраст, насыщенность, теплота, резкость),
который действует только внутри маски: кисть, линейный градиент, круг, «Небо», «Человек».
Координаты масок — доли кадра после поворота, до кадрирования (как на холсте).
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from uuid import uuid4

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

CURVE_CHANNELS = {'rgb': 'Яркость (RGB)', 'r': 'Красный', 'g': 'Зелёный', 'b': 'Синий'}
IDENTITY = [(0, 0), (255, 255)]

# Центры оттенков (градусы) восьми цветовых диапазонов, как в Lightroom.
HSL_RANGES = {'red': ('Красные', 0), 'orange': ('Оранжевые', 30), 'yellow': ('Жёлтые', 60),
              'green': ('Зелёные', 120), 'aqua': ('Бирюзовые', 180), 'blue': ('Синие', 225),
              'purple': ('Фиолетовые', 270), 'magenta': ('Пурпурные', 315)}
HSL_LIMITS = {'hue': 30, 'sat': 100, 'lum': 100}

LOCAL_KINDS = {'brush': 'Кисть', 'linear': 'Градиент', 'radial': 'Круг', 'sky': 'Небо (авто)',
               'person': 'Человек (авто)'}
LOCAL_SETTINGS = {'exposure': ('Экспозиция', -100, 100), 'contrast': ('Контраст', -100, 100),
                  'saturation': ('Насыщенность', -100, 100), 'warmth': ('Теплота', -100, 100),
                  'sharpness': ('Резкость / размытие', -100, 100)}
BALANCE = {'warmth': ('Температура', -100, 100), 'tint': ('Оттенок', -100, 100),
           'contrast': ('Контраст', -100, 100), 'vibrance': ('Сочность', -100, 100)}
# Поля Manual, которые входят в пресет (геометрия, надписи и маски — нет).
PRESET_FIELDS = ('exposure', 'highlights', 'shadows', 'vignette', 'grain', 'sharpness',
                 'warmth', 'tint', 'contrast', 'vibrance', 'curves', 'hsl', 'mono')


class GradingError(ValueError):
    pass


def new_id() -> str:
    return uuid4().hex[:10]


# ------------------------------------------------------------------ кривые

def _clean_points(points) -> list:
    pts = sorted({int(max(0, min(255, round(x)))): int(max(0, min(255, round(y)))) for x, y in points}.items())
    if not pts or pts[0][0] != 0:
        pts.insert(0, (0, pts[0][1] if pts and pts[0][0] < 16 else 0))
    if pts[-1][0] != 255:
        pts.append((255, pts[-1][1] if pts[-1][0] > 239 else 255))
    return pts


def curve_lut(points) -> np.ndarray:
    """Таблица 0..255 по точкам кривой: монотонный кубический сплайн (без «звона», как в редакторах)."""
    pts = _clean_points(points or IDENTITY)
    xs = np.array([p[0] for p in pts], dtype=np.float64)
    ys = np.array([p[1] for p in pts], dtype=np.float64)
    if len(xs) == 2:
        return np.clip(np.interp(np.arange(256), xs, ys), 0, 255).astype(np.float32)
    h = np.diff(xs)
    delta = np.diff(ys) / h
    m = np.zeros_like(ys)
    w1, w2 = 2 * h[1:] + h[:-1], h[1:] + 2 * h[:-1]
    same = delta[:-1] * delta[1:] > 0
    with np.errstate(divide='ignore', invalid='ignore'):
        harmonic = (w1 + w2) / (w1 / np.where(same, delta[:-1], 1) + w2 / np.where(same, delta[1:], 1))
    m[1:-1] = np.where(same, harmonic, 0)
    m[0], m[-1] = delta[0], delta[-1]
    x = np.arange(256, dtype=np.float64)
    idx = np.clip(np.searchsorted(xs, x, side='right') - 1, 0, len(xs) - 2)
    t = (x - xs[idx]) / h[idx]
    h00, h10, h01, h11 = 2 * t**3 - 3 * t**2 + 1, t**3 - 2 * t**2 + t, -2 * t**3 + 3 * t**2, t**3 - t**2
    y = h00 * ys[idx] + h10 * h[idx] * m[idx] + h01 * ys[idx + 1] + h11 * h[idx] * m[idx + 1]
    return np.clip(y, 0, 255).astype(np.float32)


def is_identity(points) -> bool:
    return not points or _clean_points(points) == IDENTITY


def apply_curves(arr: np.ndarray, curves: dict) -> np.ndarray:
    """``arr`` — float32 0..1, RGB. Сначала общая кривая, потом каналы."""
    if not curves:
        return arr
    out = arr
    if not is_identity(curves.get('rgb')):
        lut = curve_lut(curves['rgb']) / 255.0
        out = lut[np.clip(out * 255 + 0.5, 0, 255).astype(np.uint8)]
    for i, ch in enumerate('rgb'):
        if not is_identity(curves.get(ch)):
            lut = curve_lut(curves[ch]) / 255.0
            out = out.copy() if out is arr else out
            out[..., i] = lut[np.clip(out[..., i] * 255 + 0.5, 0, 255).astype(np.uint8)]
    return out


# ------------------------------------------------------------------ HSL

def rgb_to_hsv(arr):
    r, g, b = arr[..., 0], arr[..., 1], arr[..., 2]
    mx, mn = arr.max(-1), arr.min(-1)
    d = mx - mn
    h = np.zeros_like(mx)
    nz = d > 1e-6
    rc = np.where(nz, (mx - r) / np.where(nz, d, 1), 0)
    gc = np.where(nz, (mx - g) / np.where(nz, d, 1), 0)
    bc = np.where(nz, (mx - b) / np.where(nz, d, 1), 0)
    h = np.where(r == mx, bc - gc, np.where(g == mx, 2 + rc - bc, 4 + gc - rc))
    h = np.where(nz, (h / 6.0) % 1.0, 0)
    s = np.where(mx > 1e-6, d / np.where(mx > 1e-6, mx, 1), 0)
    return h, s, mx


def hsv_to_rgb(h, s, v):
    i = np.floor(h * 6).astype(np.int32) % 6
    f = h * 6 - np.floor(h * 6)
    p, q, t = v * (1 - s), v * (1 - s * f), v * (1 - s * (1 - f))
    r = np.choose(i, [v, q, p, p, t, v])
    g = np.choose(i, [t, v, v, q, p, p])
    b = np.choose(i, [p, p, t, v, v, q])
    return np.stack([r, g, b], -1)


def hsl_weights(hue_deg):
    """Вес каждого диапазона для оттенка (градусы): мягкий переход к соседям, сумма весов = 1."""
    centers = [c for _n, c in HSL_RANGES.values()]
    n = len(centers)
    weights = []
    for k, c in enumerate(centers):
        to_prev = (c - centers[k - 1]) % 360
        to_next = (centers[(k + 1) % n] - c) % 360
        d = (hue_deg - c + 180) % 360 - 180
        w = np.where(d >= 0, 1 - d / to_next, 1 + d / to_prev)
        weights.append(np.clip(w, 0, 1).astype(np.float32))
    return np.stack(weights, -1)


def apply_hsl(arr: np.ndarray, hsl: dict) -> np.ndarray:
    active = {k: v for k, v in (hsl or {}).items() if k in HSL_RANGES and any(v)}
    if not active:
        return arr
    h, s, v = rgb_to_hsv(arr)
    weights = hsl_weights(h * 360)
    names = list(HSL_RANGES)
    dh = np.zeros_like(h)
    ds = np.zeros_like(h)
    dl = np.zeros_like(h)
    for name, (hue, sat, lum) in active.items():
        w = weights[..., names.index(name)]
        dh += w * hue / 360.0
        ds += w * sat / 100.0
        dl += w * lum / 100.0
    # Серые пиксели почти не меняются: правка цвета действует пропорционально насыщенности.
    colourful = np.clip(s * 3, 0, 1)
    h = (h + dh) % 1.0
    s = np.clip(s * (1 + ds * colourful), 0, 1)
    v = np.clip(v * (1 + dl * 0.6 * colourful), 0, 1)
    return hsv_to_rgb(h, s, v).astype(np.float32)


# ------------------------------------------------------------------ баланс, контраст, сочность

LUMA = np.array([0.299, 0.587, 0.114], dtype=np.float32)


def apply_balance(arr, *, warmth=0, tint=0, contrast=0, vibrance=0, mono=False):
    out = arr
    if warmth or tint:
        k, t = warmth / 100 * 0.12, tint / 100 * 0.1
        out = out * np.array([1 + k + t * 0.5, 1 - t, 1 - k + t * 0.5], dtype=np.float32)
    if contrast:
        c = 1 + contrast / 100 * (0.8 if contrast > 0 else 0.6)
        out = (out - 0.5) * c + 0.5
    if vibrance:
        lum = (out @ LUMA)[..., None]
        sat = out.max(-1, keepdims=True) - out.min(-1, keepdims=True)
        # «Сочность»: слабо окрашенное усиливается сильнее, кожа и яркие цвета — меньше.
        k = vibrance / 100 * (1.2 - np.clip(sat, 0, 1)) if vibrance > 0 else vibrance / 100
        out = lum + (out - lum) * (1 + k)
    if mono:
        lum = (out @ LUMA)[..., None]
        out = np.repeat(lum, 3, -1)
    return out


def grade_array(arr: np.ndarray, m) -> np.ndarray:
    """Кривые, HSL и баланс из ``Manual`` (без локальных правок)."""
    out = apply_balance(arr, warmth=getattr(m, 'warmth', 0), tint=getattr(m, 'tint', 0),
                        contrast=getattr(m, 'contrast', 0), vibrance=getattr(m, 'vibrance', 0))
    out = apply_hsl(np.clip(out, 0, 1), getattr(m, 'hsl', None) or {})
    out = apply_curves(np.clip(out, 0, 1), getattr(m, 'curves', None) or {})
    if getattr(m, 'mono', False):
        out = apply_balance(out, mono=True)
    return out


def needs_grading(m) -> bool:
    return bool(getattr(m, 'warmth', 0) or getattr(m, 'tint', 0) or getattr(m, 'contrast', 0)
                or getattr(m, 'vibrance', 0) or getattr(m, 'mono', False)
                or any(any(v) for v in (getattr(m, 'hsl', None) or {}).values())
                or any(not is_identity(p) for p in (getattr(m, 'curves', None) or {}).values()))


# ------------------------------------------------------------------ локальные правки

@dataclass
class LocalAdjust:
    kind: str                                   # brush | linear | radial | sky | person
    exposure: int = 0
    contrast: int = 0
    saturation: int = 0
    warmth: int = 0
    sharpness: int = 0                          # < 0 — размытие, > 0 — резкость
    params: dict = field(default_factory=dict)  # linear: x0 y0 x1 y1; radial: cx cy rx ry
    feather: float = 0.3                        # мягкость края, доля
    invert: bool = False
    opacity: float = 1.0
    visible: bool = True
    name: str = ''
    mask: object = None                         # для кисти: картинка 'L' (любого размера)
    id: str = field(default_factory=new_id)

    def title(self) -> str:
        return self.name or LOCAL_KINDS.get(self.kind, self.kind)

    def has_effect(self) -> bool:
        return bool(self.visible and self.opacity > 0 and (self.exposure or self.contrast or self.saturation
                                                           or self.warmth or self.sharpness))


def default_params(kind: str) -> dict:
    if kind == 'linear':
        return {'x0': 0.5, 'y0': 0.0, 'x1': 0.5, 'y1': 0.55}
    if kind == 'radial':
        return {'cx': 0.5, 'cy': 0.5, 'rx': 0.3, 'ry': 0.3}
    return {}


def linear_mask(size, p, feather=0.3) -> np.ndarray:
    """1 у начальной точки, 0 у конечной, плавный переход между ними."""
    w, h = size
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    x0, y0, x1, y1 = p['x0'] * w, p['y0'] * h, p['x1'] * w, p['y1'] * h
    dx, dy = x1 - x0, y1 - y0
    length2 = max(dx * dx + dy * dy, 1.0)
    t = ((xx - x0) * dx + (yy - y0) * dy) / length2
    soft = max(0.02, min(1.0, feather))
    # Переход занимает долю ``soft`` отрезка, у конечной точки.
    return np.clip((1 - t) / soft, 0, 1).astype(np.float32) if soft < 1 else np.clip(1 - t, 0, 1).astype(np.float32)


def radial_mask(size, p, feather=0.3) -> np.ndarray:
    w, h = size
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    rx, ry = max(p['rx'] * w, 1.0), max(p['ry'] * h, 1.0)
    d = np.sqrt(((xx - p['cx'] * w) / rx) ** 2 + ((yy - p['cy'] * h) / ry) ** 2)
    soft = max(0.02, min(1.0, feather))
    return np.clip((1 - d) / soft, 0, 1).astype(np.float32)


def sky_mask(image: Image.Image) -> np.ndarray:
    """Небо без нейросети: яркие голубые и светло-серые области, связанные с верхним краем кадра."""
    small = image.convert('RGB')
    small.thumbnail((256, 256))
    arr = np.asarray(small, dtype=np.float32) / 255.0
    h, s, v = rgb_to_hsv(arr)
    blue = (h > 0.50) & (h < 0.72) & (s > 0.12) & (v > 0.35)
    bright = (v > 0.78) & (s < 0.18)
    sky = blue | bright
    # Только то, что соединено с верхним краем (заливка сверху вниз по столбцам и соседям).
    connected = np.zeros_like(sky)
    connected[0] = sky[0]
    for y in range(1, sky.shape[0]):
        row = sky[y] & (connected[y - 1] | np.roll(connected[y - 1], 1) | np.roll(connected[y - 1], -1))
        # Протянуть по строке: небо — сплошные куски.
        if row.any():
            run = row.copy()
            for _ in range(3):
                run = sky[y] & (run | np.roll(run, 1) | np.roll(run, -1))
            row = run
        connected[y] = row
    if connected.mean() < 0.01:
        raise GradingError('Небо на фото не найдено. Используйте градиент сверху.')
    mask = Image.fromarray((connected * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(2))
    return np.asarray(mask.resize(image.size, Image.Resampling.BILINEAR), dtype=np.float32) / 255.0


def person_mask(image: Image.Image) -> np.ndarray:
    """Человек или главный объект: rembg (u2net), если установлен; иначе GrabCut по центру кадра."""
    small = image.convert('RGB')
    small.thumbnail((768, 768))
    alpha = None
    try:
        from rembg import new_session, remove
        alpha = remove(small, session=new_session('u2net')).getchannel('A')
    except Exception:  # rembg не установлен или его модель не скачалась — GrabCut из OpenCV
        alpha = None
    if alpha is None:
        try:
            import cv2
        except ImportError as exc:
            raise GradingError('Для маски «Человек» нужен rembg или OpenCV. Установите AI-компоненты '
                               'в «Настройки → Диагностика».') from exc
        bgr = np.asarray(small)[..., ::-1].copy()
        mask = np.zeros(bgr.shape[:2], np.uint8)
        hh, ww = mask.shape
        rect = (int(ww * 0.12), int(hh * 0.05), int(ww * 0.76), int(hh * 0.92))
        cv2.grabCut(bgr, mask, rect, np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64), 4,
                    cv2.GC_INIT_WITH_RECT)
        alpha = Image.fromarray(np.where((mask == 1) | (mask == 3), 255, 0).astype(np.uint8))
    arr = np.asarray(alpha.resize(image.size, Image.Resampling.BILINEAR), dtype=np.float32) / 255.0
    if not 0.02 < arr.mean() < 0.98:
        raise GradingError('Человек или объект на фото не найден.')
    return arr


def geo_key(m) -> tuple:
    """Поворот и отражение кадра: маска «Небо» / «Человек» ищется заново, если они изменились."""
    return (getattr(m, 'rotate', 0), bool(getattr(m, 'flip_h', False)), bool(getattr(m, 'flip_v', False)),
            round(float(getattr(m, 'straighten', 0) or 0), 2))


def local_mask(local: LocalAdjust, image: Image.Image, cache=None, geo=()) -> np.ndarray:
    size = image.size
    key = (local.id, local.kind, size, geo, json.dumps(local.params, sort_keys=True), local.feather)
    if cache is not None and key in cache:
        base = cache[key]
    else:
        if local.kind == 'linear':
            base = linear_mask(size, {**default_params('linear'), **local.params}, local.feather)
        elif local.kind == 'radial':
            base = radial_mask(size, {**default_params('radial'), **local.params}, local.feather)
        elif local.kind == 'brush':
            if local.mask is None:
                base = np.zeros((size[1], size[0]), np.float32)
            else:
                soft = local.mask.convert('L').resize(size, Image.Resampling.BILINEAR)
                radius = max(1, int(min(size) * local.feather / 40))
                base = np.asarray(soft.filter(ImageFilter.GaussianBlur(radius)), dtype=np.float32) / 255.0
        elif local.kind in ('sky', 'person'):
            # Нейросеть и поиск неба — по уменьшенной копии один раз; маска растягивается под размер.
            akey = (local.id, local.kind, 'auto', geo)
            if cache is not None and akey in cache:
                auto = cache[akey]
            else:
                small = image.copy()
                small.thumbnail((1024, 1024))
                auto = Image.fromarray(((sky_mask if local.kind == 'sky' else person_mask)(small) * 255)
                                       .astype(np.uint8))
                if cache is not None:
                    cache[akey] = auto
            base = np.asarray(auto.resize(size, Image.Resampling.BILINEAR), dtype=np.float32) / 255.0
        else:
            raise GradingError('Неизвестный вид локальной правки')
        if cache is not None and local.kind != 'brush':
            cache[key] = base
    mask = 1 - base if local.invert else base
    return mask * max(0.0, min(1.0, local.opacity))


def apply_local(image: Image.Image, local: LocalAdjust, cache=None, geo=()) -> Image.Image:
    if not local.has_effect():
        return image
    mask = local_mask(local, image, cache, geo)[..., None]
    arr = np.asarray(image.convert('RGB'), dtype=np.float32) / 255.0
    changed = arr
    if local.exposure:
        changed = changed * (2.0 ** (local.exposure / 100 * 1.5))
    changed = apply_balance(changed, warmth=local.warmth, contrast=local.contrast)
    if local.saturation:
        lum = (changed @ LUMA)[..., None]
        changed = lum + (changed - lum) * (1 + local.saturation / 100)
    changed = np.clip(changed, 0, 1)
    if local.sharpness:
        pic = Image.fromarray((changed * 255 + 0.5).astype(np.uint8))
        radius = max(1.0, min(image.size) / 300)
        if local.sharpness > 0:
            pic = pic.filter(ImageFilter.UnsharpMask(radius=radius * 1.5, percent=int(local.sharpness * 2.5), threshold=2))
        else:
            pic = pic.filter(ImageFilter.GaussianBlur(radius * (-local.sharpness) / 12))
        changed = np.asarray(pic, dtype=np.float32) / 255.0
    out = arr * (1 - mask) + changed * mask
    return Image.fromarray((np.clip(out, 0, 1) * 255 + 0.5).astype(np.uint8))


def apply_locals(image: Image.Image, locals_, cache=None, geo=()) -> Image.Image:
    for local in locals_ or []:
        image = apply_local(image, local, cache, geo)
    return image


def mask_preview(local: LocalAdjust, image: Image.Image, cache=None, geo=()) -> Image.Image:
    """Красная подсветка маски для холста (RGBA)."""
    mask = local_mask(LocalAdjust(**{**{k: getattr(local, k) for k in local.__dataclass_fields__},
                                     'opacity': 1.0}), image, cache, geo)
    rgba = np.zeros((image.height, image.width, 4), np.uint8)
    rgba[..., 0] = 255
    rgba[..., 1] = 60
    rgba[..., 3] = (mask * 120).astype(np.uint8)
    return Image.fromarray(rgba, 'RGBA')


# ------------------------------------------------------------------ пресеты

def _c(*pts):
    return [list(p) for p in pts]


BUILTIN_PRESETS = {
    'Тёплый вечер': {'warmth': 45, 'tint': 8, 'contrast': 10, 'vibrance': 15, 'shadows': 15, 'vignette': 25,
                     'curves': {'rgb': _c((0, 12), (128, 132), (255, 245))}},
    'Холодное утро': {'warmth': -35, 'tint': -5, 'exposure': 8, 'contrast': -5, 'vibrance': 10,
                      'curves': {'b': _c((0, 10), (128, 136), (255, 255))}},
    'Яркая еда': {'exposure': 6, 'contrast': 18, 'vibrance': 35, 'warmth': 12, 'sharpness': 25,
                  'hsl': {'red': [0, 15, 0], 'orange': [-4, 20, 5], 'green': [5, 15, 0]}},
    'Чистый продукт': {'exposure': 14, 'highlights': 20, 'shadows': 25, 'contrast': 8, 'vibrance': 5,
                       'curves': {'rgb': _c((0, 0), (190, 205), (255, 255))}},
    'Плёнка': {'contrast': -10, 'vibrance': -10, 'grain': 30, 'warmth': 10,
               'curves': {'rgb': _c((0, 28), (64, 70), (192, 190), (255, 238)), 'b': _c((0, 22), (255, 236))}},
    'Матовый': {'contrast': -20, 'curves': {'rgb': _c((0, 40), (128, 128), (255, 235))}, 'vibrance': -5},
    'Пастель': {'exposure': 10, 'contrast': -25, 'vibrance': -20, 'tint': 6,
                'curves': {'rgb': _c((0, 30), (255, 250))}},
    'Тил и оранж': {'contrast': 15, 'hsl': {'orange': [0, 25, 5], 'yellow': [-10, 0, 0], 'aqua': [0, 20, 0],
                                            'blue': [-15, 15, -10], 'green': [30, -30, 0]},
                    'curves': {'b': _c((0, 30), (128, 128), (255, 225))}},
    'Драма': {'contrast': 35, 'highlights': -25, 'shadows': -10, 'vibrance': -15, 'vignette': 40, 'sharpness': 30},
    'Винтаж': {'warmth': 25, 'contrast': -12, 'vibrance': -25, 'grain': 25, 'vignette': 35,
               'curves': {'rgb': _c((0, 30), (255, 230)), 'g': _c((0, 10), (255, 245))}},
    'Ч/б контраст': {'mono': True, 'contrast': 35, 'curves': {'rgb': _c((0, 0), (64, 50), (192, 205), (255, 255))}},
    'Ч/б мягкий': {'mono': True, 'contrast': -10, 'curves': {'rgb': _c((0, 20), (255, 245))}, 'grain': 15},
}


def preset_from(m) -> dict:
    out = {}
    for name in PRESET_FIELDS:
        value = getattr(m, name, None)
        if name == 'curves':
            value = {k: [list(p) for p in v] for k, v in (value or {}).items() if not is_identity(v)}
        elif name == 'hsl':
            value = {k: list(v) for k, v in (value or {}).items() if any(v)}
        if value:
            out[name] = value
    return out


def apply_preset(m, preset: dict, strength: float = 1.0):
    """Заменить цветовые настройки ``m`` пресетом (кадр, надписи и маски не трогаются)."""
    k = max(0.0, min(1.0, float(strength)))
    for name in PRESET_FIELDS:
        value = preset.get(name)
        if name == 'curves':
            value = {ch: [[x, round(x + (y - x) * k)] for x, y in pts] for ch, pts in (value or {}).items()}
        elif name == 'hsl':
            value = {r: [round(v * k) for v in vals] for r, vals in (value or {}).items()}
        elif name == 'mono':
            value = bool(value) and k >= 0.5
        else:
            value = int(round((value or 0) * k))
        setattr(m, name, value)
    return m


def _safe_name(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|]+', ' ', str(name or '')).strip()[:60]
    if not name:
        raise GradingError('Введите название пресета')
    return name


def presets_dir(root) -> Path:
    return Path(root) / 'presets' / 'photo'


def load_presets(root) -> dict:
    """Встроенные пресеты и свои (свои — после встроенных, с пометкой ★)."""
    out = dict(BUILTIN_PRESETS)
    folder = presets_dir(root) if root else None
    if folder and folder.is_dir():
        for path in sorted(folder.glob('*.json')):
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict):
                out['★ ' + path.stem] = {k: v for k, v in data.items() if k in PRESET_FIELDS}
    return out


def save_preset(root, name: str, m) -> Path:
    data = preset_from(m)
    if not data:
        raise GradingError('Настройки нейтральные: сохранять нечего')
    folder = presets_dir(root)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (_safe_name(name) + '.json')
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
    return path


def delete_preset(root, name: str) -> bool:
    if not name.startswith('★ '):
        return False
    path = presets_dir(root) / (_safe_name(name[2:]) + '.json')
    if path.exists():
        path.unlink()
        return True
    return False


def local_to_dict(local: LocalAdjust) -> dict:
    data = asdict(local)
    data.pop('mask', None)
    return data
