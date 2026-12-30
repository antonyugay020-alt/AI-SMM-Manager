"""Эффекты видеоредактора (версия 1.5): фильтры клипов, голос, хромакей, стабилизация, ритм, автокадрирование.

Qt-free. Здесь только описание эффектов и анализ (ритм музыки, где в кадре главный объект);
сборку делает video_render.py одним проходом FFmpeg, как и раньше.
Всё работает локально: FFmpeg и NumPy; лица ищет OpenCV, если он установлен.
"""
from __future__ import annotations

import math
import shutil
import subprocess
from functools import lru_cache

import numpy as np

_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

# ключ → (название, сила по умолчанию 0..100, есть ли у эффекта сила)
EFFECTS = {
    'bw': ('Чёрно-белое', 100, True),
    'sepia': ('Сепия', 100, False),
    'vintage': ('Винтаж', 60, True),
    'cinema': ('Кино (полосы)', 50, True),
    'blur': ('Размытие', 40, True),
    'sharpen': ('Резкость', 50, True),
    'vignette': ('Виньетка', 50, True),
    'grain': ('Зерно плёнки', 40, True),
    'glitch': ('Глитч (сдвиг цветов)', 40, True),
    'mirror': ('Зеркально', 100, False),
    'zoom_in': ('Плавный наезд', 40, True),
    'zoom_out': ('Плавный отъезд', 40, True),
    'shake': ('Тряска камеры', 40, True),
    'flash_in': ('Вспышка в начале', 100, False),
    'fade_in': ('Из чёрного', 100, False),
    'fade_out': ('В чёрное', 100, False),
}
VOICES = {
    'none': 'Без эффекта', 'normalize': 'Выровнять громкость', 'denoise': 'Убрать шум', 'low': 'Низкий голос',
    'high': 'Высокий голос', 'robot': 'Робот', 'echo': 'Эхо', 'radio': 'Телефон / рация',
}
STABILIZE_RANGE = (0, 40)


def _n(value) -> str:
    return ('%.4f' % float(value)).rstrip('0').rstrip('.') or '0'


@lru_cache(maxsize=1)
def available_filters() -> frozenset:
    if not shutil.which('ffmpeg'):
        return frozenset()
    try:
        out = subprocess.run(['ffmpeg', '-hide_banner', '-filters'], capture_output=True, text=True,
                             encoding='utf-8', errors='replace', timeout=20, creationflags=_NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return frozenset()
    names = set()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 3 and '->' in parts[2]:
            names.add(parts[1])
    return frozenset(names)


def has_filter(name: str) -> bool:
    return name in available_filters()


# ------------------------------------------------------------------ эффекты клипа

def zoom_effect(effects, duration: float):
    """(начальный, конечный) масштаб от эффектов наезда и отъезда; None — без них."""
    z0 = z1 = 1.0
    for key, amount in effects or []:
        k = max(0, min(100, int(amount))) / 100 * 0.5
        if key == 'zoom_in':
            z1 *= 1 + k
        elif key == 'zoom_out':
            z0 *= 1 + k
    return None if z0 == z1 == 1.0 else (z0, z1)


def effect_filters(effects, W: int, H: int, duration: float) -> list:
    """Фильтры FFmpeg для эффектов клипа (после вписывания в кадр, до цвета). Наезд/отъезд — отдельно."""
    out = []
    for key, amount in effects or []:
        a = max(0, min(100, int(amount)))
        if key == 'bw':
            out.append(f'hue=s={_n(1 - a / 100)}')
        elif key == 'sepia':
            out.append('colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:.272:.534:.131')
        elif key == 'vintage':
            out += ['curves=preset=vintage', f'noise=alls={_n(a / 8)}:allf=t']
        elif key == 'cinema':
            bar = max(2, int(H * (0.04 + a / 100 * 0.1)) // 2 * 2)
            out += [f'drawbox=x=0:y=0:w=iw:h={bar}:color=black:t=fill',
                    f'drawbox=x=0:y=ih-{bar}:w=iw:h={bar}:color=black:t=fill']
        elif key == 'blur' and a:
            out.append(f'gblur=sigma={_n(a / 6)}')
        elif key == 'sharpen' and a:
            out.append(f'unsharp=5:5:{_n(a / 40)}:5:5:0')
        elif key == 'vignette':
            out.append(f'vignette=angle={_n(math.pi / 8 + a / 100 * math.pi / 4)}')
        elif key == 'grain' and a:
            out.append(f'noise=alls={_n(a / 3)}:allf=t+u')
        elif key == 'glitch' and a:
            shift = max(1, int(a / 6))
            out.append(f'rgbashift=rh={shift}:bh=-{shift}:gv={max(1, shift // 2)}')
        elif key == 'mirror':
            out.append('hflip')
        elif key == 'shake' and a:
            k = a / 100
            out += [f"crop=w=iw*0.9:h=ih*0.9:x='(iw-ow)/2+(iw-ow)/2*{_n(k)}*sin(t*23)'"
                    f":y='(ih-oh)/2+(ih-oh)/2*{_n(k)}*sin(t*31+1)'", f'scale={W}:{H}']
        elif key == 'flash_in':
            out.append(f'fade=t=in:st=0:d={_n(min(0.35, duration / 3))}:color=white')
        elif key == 'fade_in':
            out.append(f'fade=t=in:st=0:d={_n(min(0.6, duration / 3))}')
        elif key == 'fade_out':
            d = min(0.6, duration / 3)
            out.append(f'fade=t=out:st={_n(max(0.0, duration - d))}:d={_n(d)}')
    return out


def voice_filters(name: str) -> list:
    """Звуковые фильтры голоса (после приведения к 48 кГц)."""
    if name == 'normalize':
        return ['loudnorm=I=-16:TP=-1.5:LRA=11']
    if name == 'denoise':
        return ['afftdn=nf=-25', 'highpass=f=80']
    if name == 'low':
        return ['asetrate=48000*0.8', 'aresample=48000', 'atempo=1.25']
    if name == 'high':
        return ['asetrate=48000*1.35', 'aresample=48000', 'atempo=0.7407']
    if name == 'robot':
        # Робот: у каждой частоты остаётся только сила, фаза обнуляется.
        return ["afftfilt=real='sqrt(re*re+im*im)':imag=0:win_size=512:overlap=0.75"]
    if name == 'echo':
        return ['aecho=0.8:0.85:70|140:0.35|0.2']
    if name == 'radio':
        return ['highpass=f=300', 'lowpass=f=3400', 'acompressor=threshold=0.1:ratio=6', 'volume=1.6']
    return []


def chroma_filters(color: str, similarity: float, blend: float) -> list:
    """Убрать фон заданного цвета (зелёный или синий экран); у зелёного и синего — ещё и подавить отсветы."""
    value = str(color or '').lstrip('#').lower()
    if len(value) != 6:
        return []
    out = [f'colorkey=0x{value}:{_n(max(0.01, min(0.6, similarity)))}:{_n(max(0.0, min(0.5, blend)))}']
    r, g, b = int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)
    if g > r + 40 and g > b + 40 and has_filter('despill'):
        out.append('despill=type=green')
    elif b > r + 40 and b > g + 40 and has_filter('despill'):
        out.append('despill=type=blue')
    return out


# ------------------------------------------------------------------ стабилизация

def stabilize_detect_args(path, src_in, src_out, trf_name, shakiness=6) -> list:
    return ['ffmpeg', '-hide_banner', '-nostdin', '-y', '-ss', _n(src_in), '-t', _n(src_out - src_in), '-i', str(path),
            '-vf', f'vidstabdetect=shakiness={shakiness}:accuracy=12:result={trf_name}', '-f', 'null', '-']


def stabilize_filter(strength: int, trf_name: str | None) -> str:
    """Второй проход vidstab по готовому файлу движений или однопроходный deshake, если vidstab нет."""
    smoothing = max(5, min(60, int(strength)))
    if trf_name:
        return f'vidstabtransform=input={trf_name}:smoothing={smoothing}:zoom=0:optzoom=1:interpol=bilinear'
    return 'deshake=rx=32:ry=32'


# ------------------------------------------------------------------ ритм музыки

def read_audio(path, start=0.0, duration=None, rate=11025, run=subprocess.run) -> np.ndarray:
    args = ['ffmpeg', '-hide_banner', '-nostdin', '-v', 'error', '-ss', _n(start)]
    if duration:
        args += ['-t', _n(duration)]
    args += ['-i', str(path), '-ac', '1', '-ar', str(rate), '-f', 'f32le', '-']
    proc = run(args, capture_output=True, timeout=600, creationflags=_NO_WINDOW)
    if proc.returncode:
        raise ValueError('Не удалось прочитать звук: ' + (proc.stderr or b'').decode('utf-8', 'replace')[-300:])
    return np.frombuffer(proc.stdout, dtype=np.float32)


def onset_envelope(samples: np.ndarray, rate: int, hop=256, win=1024) -> np.ndarray:
    if len(samples) < win * 2:
        return np.zeros(0, np.float32)
    frames = 1 + (len(samples) - win) // hop
    idx = np.arange(win)[None, :] + hop * np.arange(frames)[:, None]
    spec = np.abs(np.fft.rfft(samples[idx] * np.hanning(win), axis=1))
    spec = np.log1p(spec * 10)
    flux = np.maximum(0, np.diff(spec, axis=0)).sum(axis=1)
    flux = np.concatenate([[0], flux])
    flux -= np.convolve(flux, np.ones(16) / 16, mode='same')      # убрать медленный фон
    return np.maximum(flux, 0).astype(np.float32)


def detect_beats(samples: np.ndarray, rate: int, *, hop=256, win=1024, bpm_range=(70, 180)) -> tuple:
    """(темп в ударах в минуту, времена ударов в секундах) по огибающей атак.

    Период уточняется до долей кадра: при целом периоде удары за минуту расходятся с музыкой."""
    env = onset_envelope(samples, rate, hop, win)
    if env.size < 64 or env.max() <= 0:
        return 0.0, []
    fps = rate / hop
    env = env / env.max()
    lags = np.arange(int(fps * 60 / bpm_range[1]), int(fps * 60 / bpm_range[0]) + 1)
    ac = np.array([np.dot(env[:-lag], env[lag:]) for lag in lags])
    # Предпочесть темп около 120 (как это делают редакторы), чтобы не путать половинный и двойной.
    weight = np.exp(-0.5 * (np.log2(60 * fps / lags / 120) / 0.9) ** 2)
    i = int(np.argmax(ac * weight))
    shift = 0.0
    if 0 < i < len(ac) - 1:
        a, b, c = ac[i - 1], ac[i], ac[i + 1]
        denom = a - 2 * b + c
        shift = 0.5 * (a - c) / denom if denom else 0.0
    period = float(lags[i]) + max(-0.5, min(0.5, shift))
    # Уточнить период по всему треку: лучший из близких значений по сумме атак на сетке.
    candidates = period * (1 + np.linspace(-0.03, 0.03, 61))

    def grid_score(per, ph):
        idx = np.round(ph + per * np.arange(int((env.size - ph) / per))).astype(int)
        return env[idx[idx < env.size]].sum()
    best = max(((grid_score(per, ph), per, ph) for per in candidates
                for ph in np.arange(0, per, 0.5)), key=lambda v: v[0])
    _score, period, phase = best
    reach = max(1, int(period / 7))
    beats = []
    for k in range(int((env.size - phase) / period) + 1):
        centre = int(round(phase + k * period))
        lo, hi = max(0, centre - reach), min(env.size, centre + reach + 1)
        if lo >= hi:
            break
        peak = lo + int(np.argmax(env[lo:hi])) if env[lo:hi].max() > 0.05 else centre
        # Кадр огибающей описывает окно анализа: удар — в его середине.
        beats.append(round((peak * hop + win / 2) / rate, 3))
    return round(60 * fps / period, 1), beats


def music_beats(path, src_in, duration, run=subprocess.run) -> tuple:
    rate = 11025
    samples = read_audio(path, src_in, duration, rate, run=run)
    return detect_beats(samples, rate)


# ------------------------------------------------------------------ автокадрирование

def read_gray_frames(path, src_in, src_out, *, fps=4, width=320, run=subprocess.run):
    """Кадры в оттенках серого (уменьшенные) и их размер."""
    from video_extras import probe
    info = probe(path)
    w0, h0 = info.width or 16, info.height or 9
    height = max(2, int(round(width * h0 / w0 / 2)) * 2)
    args = ['ffmpeg', '-hide_banner', '-nostdin', '-v', 'error', '-ss', _n(src_in), '-t', _n(src_out - src_in),
            '-i', str(path), '-vf', f'fps={fps},scale={width}:{height},format=gray', '-f', 'rawvideo', '-']
    proc = run(args, capture_output=True, timeout=900, creationflags=_NO_WINDOW)
    if proc.returncode:
        raise ValueError('Не удалось прочитать кадры: ' + (proc.stderr or b'').decode('utf-8', 'replace')[-300:])
    data = np.frombuffer(proc.stdout, dtype=np.uint8)
    count = data.size // (width * height)
    return data[:count * width * height].reshape(count, height, width), (w0, h0)


def subject_centres(frames) -> list:
    """Где по горизонтали главный объект (доля ширины) в каждом кадре: лицо, иначе движение и детали."""
    cascade = None
    try:
        import cv2
        cascade = cv2.CascadeClassifier(cv2.data.haarcascades + 'haarcascade_frontalface_default.xml')
        if cascade.empty():
            cascade = None
    except Exception:
        cascade = None
    centres, prev = [], None
    for f in frames:
        x = None
        if cascade is not None:
            faces = cascade.detectMultiScale(f, scaleFactor=1.1, minNeighbors=5, minSize=(16, 16))
            if len(faces):
                fx, _fy, fw, _fh = max(faces, key=lambda r: r[2] * r[3])
                x = (fx + fw / 2) / f.shape[1]
        if x is None:
            g = f.astype(np.float32)
            energy = np.abs(np.diff(g, axis=1, prepend=g[:, :1])) + np.abs(np.diff(g, axis=0, prepend=g[:1]))
            if prev is not None:
                energy = energy * 0.3 + np.abs(g - prev) * 2.0
            col = energy.sum(axis=0)
            col = np.convolve(col, np.ones(9) / 9, mode='same')
            x = float(np.argmax(col)) / max(1, f.shape[1] - 1) if col.max() > 0 else 0.5
        centres.append(float(x))
        prev = f.astype(np.float32)
    return centres


def smooth_path(values, window=5, max_step=0.06) -> list:
    if not values:
        return []
    arr = np.asarray(values, dtype=np.float64)
    if arr.size >= 3:
        pad = window // 2
        arr = np.convolve(np.pad(arr, pad, mode='edge'), np.ones(window) / window, mode='valid')
    out = [float(arr[0])]
    for v in arr[1:]:
        out.append(out[-1] + max(-max_step, min(max_step, float(v) - out[-1])))
    return out


def pan_for_centre(cx: float, source_aspect: float, target_aspect: float) -> float:
    """Сдвиг кадрирования (0 — левый край, 1 — правый), чтобы точка cx оказалась в центре кадра."""
    visible = min(1.0, target_aspect / source_aspect)
    if visible >= 0.999:
        return 0.5
    left = max(0.0, min(1.0 - visible, cx - visible / 2))
    return left / (1.0 - visible)


def reframe_points(path, src_in, src_out, speed, target_size, *, fps=4, run=subprocess.run) -> list:
    """[(время на шкале от начала клипа, сдвиг X)] — камера следует за главным объектом."""
    frames, (w0, h0) = read_gray_frames(path, src_in, src_out, fps=fps, run=run)
    if not len(frames):
        raise ValueError('В клипе нет кадров')
    centres = smooth_path(subject_centres(frames))
    W, H = target_size
    points = []
    step = max(1, int(fps / 2))          # ключевой кадр каждые полсекунды
    for i in range(0, len(centres), step):
        points.append((round(i / fps / (speed or 1.0), 3), round(pan_for_centre(centres[i], w0 / h0, W / H), 3)))
    return simplify_path(points)


def _pw_num(value) -> str:
    return ('%.4f' % float(value)).rstrip('0').rstrip('.') or '0'


def piecewise(points, var='(t-S)') -> str:
    """Выражение FFmpeg: линейно между точками [(время, значение), …] по переменной var.

    Плоская сумма отрезков, без вложенных if(): FFmpeg не разбирает вложенность глубже ~95
    (автокадр клипа длиннее минуты давал 120+ точек, и сборка падала)."""
    points = sorted((float(t), float(v)) for t, v in points)
    if not points:
        return '0'
    if len(points) == 1:
        return _pw_num(points[0][1])
    v = var
    terms = [f'lt({v},{_pw_num(points[0][0])})*{_pw_num(points[0][1])}']
    for (t0, v0), (t1, v1) in zip(points, points[1:]):
        if t1 <= t0:
            continue
        terms.append(f'gte({v},{_pw_num(t0)})*lt({v},{_pw_num(t1)})*({_pw_num(v0)}+({_pw_num(v1 - v0)})*({v}-{_pw_num(t0)})/{_pw_num(t1 - t0)})')
    terms.append(f'gte({v},{_pw_num(points[-1][0])})*{_pw_num(points[-1][1])}')
    return '(' + '+'.join(terms) + ')'


def simplify_path(points, tolerance=0.004) -> list:
    """Убрать точки, которые лежат на прямой между соседями (с допуском): меньше ключевых кадров."""
    pts = sorted(points)
    if len(pts) <= 2:
        return pts
    keep = [pts[0]]
    for i in range(1, len(pts) - 1):
        (t0, v0), (t1, v1), (t2, v2) = keep[-1], pts[i], pts[i + 1]
        guess = v0 + (v2 - v0) * (t1 - t0) / ((t2 - t0) or 1e-6)
        if abs(guess - v1) > tolerance:
            keep.append(pts[i])
    keep.append(pts[-1])
    return keep
