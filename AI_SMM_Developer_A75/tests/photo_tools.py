"""Photo tools of stage 7 (decision Q18): local first, cloud only on request.

Local, free and instant on the owner's PC:
* colour and tone matched to a reference photo (LAB statistics transfer);
* manual adjustments (brightness, contrast, saturation, warmth);
* a colour grade from a ``.cube`` LUT file;
* object removal with LaMa (ONNX, about 200 MB, runs on the CPU in a few
  seconds) or, when the model is not downloaded, OpenCV inpainting.

Generative edits (add or replace objects, change the style of the scene)
run on Kie.ai only with a price the owner confirmed.

Qt-free.  The source photo is never modified: every function returns a new
image, and saving goes through the project result commit of the window.
"""
from __future__ import annotations

import hashlib
import shutil
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image, ImageFilter, ImageOps

LAMA_URL = ('https://huggingface.co/Carve/LaMa-ONNX/resolve/'
            'c3c0c9e468934d62e79c329e35d82dd09ff8c444/lama_fp32.onnx')
LAMA_SHA256 = '1faef5301d78db7dda502fe59966957ec4b79dd64e16f03ed96913c7a4eb68d6'
LAMA_FILE = 'lama_fp32.onnx'
LAMA_SIZE = 512
KIE_EDIT_MODEL = 'google/nano-banana-edit'


class PhotoToolError(RuntimeError):
    pass


def open_photo(path) -> Image.Image:
    with Image.open(path) as raw:
        return ImageOps.exif_transpose(raw).convert('RGB')


# --------------------------------------------------------------------------
# Colour spaces
# --------------------------------------------------------------------------

_M_RGB_XYZ = np.array([[0.4124564, 0.3575761, 0.1804375],
                       [0.2126729, 0.7151522, 0.0721750],
                       [0.0193339, 0.1191920, 0.9503041]])
_M_XYZ_RGB = np.linalg.inv(_M_RGB_XYZ)
_WHITE = np.array([0.95047, 1.0, 1.08883])


def rgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    """``rgb`` uint8 or float 0..255, shape (..., 3) → CIE LAB (D65)."""
    c = np.asarray(rgb, dtype=np.float64) / 255.0
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    xyz = lin @ _M_RGB_XYZ.T / _WHITE
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]),
                     200 * (f[..., 1] - f[..., 2])], axis=-1)


def lab_to_rgb(lab: np.ndarray) -> np.ndarray:
    lab = np.asarray(lab, dtype=np.float64)
    fy = (lab[..., 0] + 16) / 116
    fx = fy + lab[..., 1] / 500
    fz = fy - lab[..., 2] / 200
    f = np.stack([fx, fy, fz], axis=-1)
    xyz = np.where(f ** 3 > 0.008856, f ** 3, (f - 16 / 116) / 7.787) * _WHITE
    lin = np.clip(xyz @ _M_XYZ_RGB.T, 0, 1)
    c = np.where(lin <= 0.0031308, lin * 12.92, 1.055 * lin ** (1 / 2.4) - 0.055)
    return np.clip(c * 255 + 0.5, 0, 255).astype(np.uint8)


# --------------------------------------------------------------------------
# Colour and tone
# --------------------------------------------------------------------------

def _stats(lab: np.ndarray):
    flat = lab.reshape(-1, 3)
    return flat.mean(axis=0), flat.std(axis=0) + 1e-6


def color_transfer(image: Image.Image, reference: Image.Image, strength: float = 0.7,
                   keep_brightness: bool = False) -> Image.Image:
    """Move the colour statistics of ``image`` towards ``reference``.

    ``strength`` 0..1 blends between the original and the full match, so the
    photo keeps its own look.  The contrast change is limited, which avoids
    blown highlights on photos that differ a lot from the reference.
    """
    src = rgb_to_lab(np.asarray(image.convert('RGB')))
    ref_small = reference.convert('RGB').copy()
    ref_small.thumbnail((800, 800))
    src_small = image.convert('RGB').copy()
    src_small.thumbnail((800, 800))
    out = transfer_lab(src, _stats(rgb_to_lab(np.asarray(src_small))),
                       _stats(rgb_to_lab(np.asarray(ref_small))), strength, keep_brightness)
    return Image.fromarray(lab_to_rgb(out))


def image_stats(images):
    """LAB mean and spread of several pictures together (frames of one video)."""
    labs = []
    for image in images:
        small = image.convert('RGB').copy()
        small.thumbnail((800, 800))
        labs.append(rgb_to_lab(np.asarray(small)).reshape(-1, 3))
    if not labs:
        raise PhotoToolError('Нет кадров для подсчёта цвета')
    return _stats(np.concatenate(labs))


def transfer_lab(lab, source_stats, reference_stats, strength=0.7, keep_brightness=False):
    """The colour move of ``color_transfer`` on LAB values; also builds video LUTs."""
    strength = float(min(1.0, max(0.0, strength)))
    mean_s, std_s = source_stats
    mean_r, std_r = reference_stats
    scale = np.clip(std_r / std_s, 0.5, 2.0)
    if keep_brightness:
        scale[0], mean_r = 1.0, np.array([mean_s[0], mean_r[1], mean_r[2]])
    matched = (lab - mean_s) * scale + mean_r
    return lab + (matched - lab) * strength


@dataclass
class Adjustments:
    """Each value is -100..100; 0 leaves the photo as it is."""
    brightness: int = 0
    contrast: int = 0
    saturation: int = 0
    warmth: int = 0

    def is_neutral(self) -> bool:
        return not any((self.brightness, self.contrast, self.saturation, self.warmth))


def adjust(image: Image.Image, values: Adjustments) -> Image.Image:
    if values.is_neutral():
        return image.convert('RGB').copy()
    arr = np.asarray(image.convert('RGB'), dtype=np.float64)
    if values.warmth:
        w = values.warmth / 100 * 18
        arr[..., 0] += w
        arr[..., 2] -= w
    if values.brightness:
        arr += values.brightness / 100 * 60
    if values.contrast:
        k = 1 + values.contrast / 100 * 0.6
        arr = (arr - 128) * k + 128
    if values.saturation:
        gray = arr @ np.array([0.299, 0.587, 0.114])
        k = 1 + values.saturation / 100
        arr = gray[..., None] + (arr - gray[..., None]) * k
    return Image.fromarray(np.clip(arr + 0.5, 0, 255).astype(np.uint8))


@dataclass
class Lut:
    size: int
    table: np.ndarray  # (size, size, size, 3) float 0..1, indexed [b][g][r]
    title: str = ''


def parse_cube(text: str) -> Lut:
    """Read an Adobe/Resolve ``.cube`` 3D LUT (red changes fastest)."""
    size, title, rows = None, '', []
    lo, hi = np.zeros(3), np.ones(3)
    for raw in str(text).splitlines():
        line = raw.split('#', 1)[0].strip()
        if not line:
            continue
        key = line.split()[0].upper()
        if key == 'TITLE':
            title = line[5:].strip().strip('"')
        elif key == 'LUT_3D_SIZE':
            size = int(line.split()[1])
        elif key == 'LUT_1D_SIZE':
            raise PhotoToolError('Поддерживаются только 3D LUT (.cube с LUT_3D_SIZE)')
        elif key == 'DOMAIN_MIN':
            lo = np.array([float(v) for v in line.split()[1:4]])
        elif key == 'DOMAIN_MAX':
            hi = np.array([float(v) for v in line.split()[1:4]])
        elif key[0].isdigit() or key[0] in '-.':
            parts = line.split()
            if len(parts) != 3:
                raise PhotoToolError('Повреждённая строка в LUT: ' + raw.strip()[:40])
            rows.append([float(v) for v in parts])
    if not size or size < 2 or size > 128:
        raise PhotoToolError('В файле LUT нет размера LUT_3D_SIZE')
    if len(rows) != size ** 3:
        raise PhotoToolError(f'В LUT {len(rows)} строк вместо {size ** 3}')
    table = (np.array(rows, dtype=np.float64) - lo) / np.maximum(hi - lo, 1e-9)
    return Lut(size, np.clip(table, 0, 1).reshape(size, size, size, 3), title)


def apply_lut(image: Image.Image, lut: Lut, strength: float = 1.0) -> Image.Image:
    """Trilinear interpolation of a 3D LUT; ``strength`` blends with the original."""
    arr = np.asarray(image.convert('RGB'), dtype=np.float64) / 255.0
    n = lut.size - 1
    pos = arr * n
    i0 = np.clip(np.floor(pos).astype(int), 0, n - 1)
    f = pos - i0
    r0, g0, b0 = i0[..., 0], i0[..., 1], i0[..., 2]
    fr, fg, fb = f[..., 0:1], f[..., 1:2], f[..., 2:3]
    t = lut.table
    c = lambda db, dg, dr: t[b0 + db, g0 + dg, r0 + dr]
    out = ((c(0, 0, 0) * (1 - fr) + c(0, 0, 1) * fr) * (1 - fg)
           + (c(0, 1, 0) * (1 - fr) + c(0, 1, 1) * fr) * fg) * (1 - fb) \
        + ((c(1, 0, 0) * (1 - fr) + c(1, 0, 1) * fr) * (1 - fg)
           + (c(1, 1, 0) * (1 - fr) + c(1, 1, 1) * fr) * fg) * fb
    strength = float(min(1.0, max(0.0, strength)))
    out = arr + (out - arr) * strength
    return Image.fromarray(np.clip(out * 255 + 0.5, 0, 255).astype(np.uint8))


# --------------------------------------------------------------------------
# Object removal
# --------------------------------------------------------------------------

def prepare_mask(mask: Image.Image, size, grow: int = 9) -> Image.Image:
    """Binary mask at photo size, grown so soft object edges are covered too
    (LaMa leaves a ghost of anything it can still see)."""
    m = mask.convert('L').resize(size, Image.Resampling.BILINEAR)
    m = m.point(lambda v: 255 if v > 0 else 0)
    if grow > 0:
        m = m.filter(ImageFilter.MaxFilter(grow if grow % 2 else grow + 1))
    return m


def lama_path(models_dir) -> Path:
    return Path(models_dir) / LAMA_FILE


def lama_installed(models_dir) -> bool:
    path = lama_path(models_dir)
    return path.is_file() and path.stat().st_size > 100_000_000


def download_lama(models_dir, *, urlopen: Callable = urllib.request.urlopen,
                  progress: Callable | None = None, timeout: float = 120) -> Path:
    """Download LaMa (about 200 MB) and check its SHA-256 before use."""
    target = lama_path(models_dir)
    if lama_installed(models_dir):
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(dir=target.parent, suffix='.part')
    temp = Path(temp_name)
    digest = hashlib.sha256()
    try:
        with open(handle, 'wb') as out, urlopen(LAMA_URL, timeout=timeout) as response:
            total = int(getattr(response, 'headers', {}).get('Content-Length') or 0)
            done = 0
            while True:
                chunk = response.read(1 << 20)
                if not chunk:
                    break
                out.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
        if digest.hexdigest() != LAMA_SHA256:
            raise PhotoToolError('Файл модели LaMa повреждён (контрольная сумма не совпала)')
        temp.replace(target)
    finally:
        if temp.exists():
            temp.unlink()
    return target


class Inpainter:
    """LaMa when the model is present, otherwise OpenCV; loaded once per app."""

    def __init__(self, models_dir, *, session_factory: Callable | None = None):
        self.models_dir = Path(models_dir)
        self._factory = session_factory
        self._session = None

    def engine(self) -> str:
        if lama_installed(self.models_dir) or self._factory is not None:
            return 'lama'
        try:
            import cv2  # noqa: F401
            return 'opencv'
        except ImportError:
            return 'none'

    def _lama(self):
        if self._session is None:
            if self._factory is not None:
                self._session = self._factory()
            else:
                import onnxruntime as ort
                providers = [p for p in ('CUDAExecutionProvider', 'CPUExecutionProvider')
                             if p in ort.get_available_providers()]
                self._session = ort.InferenceSession(str(lama_path(self.models_dir)), providers=providers)
        return self._session

    def remove(self, image: Image.Image, mask: Image.Image) -> tuple[Image.Image, str]:
        """Fill the white part of ``mask``.  Pixels outside it stay unchanged."""
        image = image.convert('RGB')
        full = prepare_mask(mask, image.size)
        box = full.getbbox()
        if box is None:
            raise PhotoToolError('Маска пуста: закрасьте кистью то, что нужно убрать')
        engine = self.engine()
        if engine == 'none':
            raise PhotoToolError('Нет движка удаления: скачайте модель LaMa в окне фото-инструментов')
        # Work on a square crop around the object: more detail than resizing
        # the whole photo to 512 px, and context enough for the fill.
        x0, y0, x1, y1 = box
        side = max(x1 - x0, y1 - y0)
        side = int(min(max(image.size), max(LAMA_SIZE // 2, side * 2.2)))
        cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
        left = int(min(max(0, cx - side // 2), max(0, image.width - side)))
        top = int(min(max(0, cy - side // 2), max(0, image.height - side)))
        crop_box = (left, top, min(image.width, left + side), min(image.height, top + side))
        crop, crop_mask = image.crop(crop_box), full.crop(crop_box)
        if engine == 'lama':
            filled = self._run_lama(crop, crop_mask)
        else:
            filled = self._run_opencv(crop, crop_mask)
        soft = crop_mask.filter(ImageFilter.GaussianBlur(2))
        patch = Image.composite(filled, crop, soft)
        result = image.copy()
        result.paste(patch, crop_box[:2])
        return result, engine

    def _run_lama(self, crop, crop_mask):
        size = (LAMA_SIZE, LAMA_SIZE)
        img = np.asarray(crop.resize(size, Image.Resampling.LANCZOS), dtype=np.float32) / 255
        m = (np.asarray(crop_mask.resize(size, Image.Resampling.NEAREST)) > 0).astype(np.float32)
        out = self._lama().run(None, {'image': img.transpose(2, 0, 1)[None], 'mask': m[None, None]})[0][0]
        out = np.clip(out.transpose(1, 2, 0), 0, 255).astype(np.uint8)
        return Image.fromarray(out).resize(crop.size, Image.Resampling.LANCZOS)

    @staticmethod
    def _run_opencv(crop, crop_mask):
        import cv2
        arr = cv2.cvtColor(np.asarray(crop), cv2.COLOR_RGB2BGR)
        out = cv2.inpaint(arr, np.asarray(crop_mask), 7, cv2.INPAINT_TELEA)
        return Image.fromarray(cv2.cvtColor(out, cv2.COLOR_BGR2RGB))


# --------------------------------------------------------------------------
# Generative edit on Kie.ai
# --------------------------------------------------------------------------

def kie_edit_price():
    from kie_client import estimate_usd
    return estimate_usd(KIE_EDIT_MODEL)


def kie_edit(source, prompt: str, output, *, approved_usd, reference=None, client=None,
             on_state: Callable | None = None) -> Path:
    """Upload the photo (and an optional reference), run the edit, save the
    first result to ``output``.  Needs a price the owner confirmed."""
    prompt = str(prompt or '').strip()
    if not prompt:
        raise PhotoToolError('Опишите, что изменить на фото')
    if approved_usd is None:
        raise PhotoToolError('Платная правка не запущена: стоимость не подтверждена')
    if client is None:
        from kie_client import KieClient
        client = KieClient()
    urls = [client.upload(source)]
    if reference:
        urls.append(client.upload(reference))
        prompt += '\nВторое изображение — эталон стиля и цвета; сохрани содержание первого.'
    task_id = client.create_task(KIE_EDIT_MODEL, {'prompt': prompt, 'image_urls': urls,
                                                  'output_format': 'png'}, approved_usd=approved_usd)
    status = client.wait(task_id, on_state=on_state)
    from usage_ledger import credits_to_usd, record_usage
    credits = status.get('credits')
    record_usage('kie', KIE_EDIT_MODEL, purpose='photo edit',
                 cost_usd=credits_to_usd(credits) if isinstance(credits, (int, float)) else approved_usd)
    if not status.get('result_urls'):
        raise PhotoToolError('Kie не вернул изображение')
    output = Path(output)
    downloaded = client.download(status['result_urls'][0], output.with_name(output.stem + '_kie.bin'))
    try:
        with Image.open(downloaded) as im:
            im.load()
            picture = im.convert('RGB')
    except Exception as exc:
        raise PhotoToolError('Kie вернул не изображение') from exc
    finally:
        Path(downloaded).unlink(missing_ok=True)
    save_result(picture, output)
    return output


def save_result(image: Image.Image, output) -> Path:
    """Write atomically, never over an existing file."""
    output = Path(output)
    if output.exists():
        raise FileExistsError('Файл результата уже существует: ' + output.name)
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.with_name('.' + output.stem + '.part' + output.suffix)
    fmt = 'PNG' if output.suffix.lower() == '.png' else 'JPEG'
    image.convert('RGB').save(temp, fmt, **({'quality': 95, 'subsampling': 0} if fmt == 'JPEG' else {}))
    temp.replace(output)
    return output


def copy_model_from(path, models_dir) -> Path:
    """Use a LaMa file the owner downloaded by hand (offline install)."""
    source = Path(path)
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    if digest != LAMA_SHA256:
        raise PhotoToolError('Это не та модель LaMa (контрольная сумма не совпала)')
    target = lama_path(models_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    return target
