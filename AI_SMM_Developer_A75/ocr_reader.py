"""Text from scans for «Принять проект» (version 1.3, decision Q36).

Local first: RapidOCR (ONNX) with the PP-OCRv5 East-Slavic model (Russian, Ukrainian, Belarusian and
Latin). RapidOCR downloads its model files once, from its own pinned addresses, and checks their
SHA-256. A page read poorly can be read again by Claude through Kie, priced and only with the owner's
consent. Qt-free; the engine and the cloud client are injected in tests.
"""
from __future__ import annotations

import base64
import io
import json
import re
from dataclasses import dataclass
from pathlib import Path

POOR_SCORE = 0.75        # mean recognition confidence below this is «распознано плохо»
MIN_CHARS = 40           # fewer letters on a page than this is not a readable document
MAX_PAGES = 30
CLOUD_MAX_PAGES = 10
CLOUD_PAGE_USD = 0.02    # one page image + its text on Claude Sonnet through Kie
MODEL_MB = 15
READY_MARK = 'ready.json'

IMAGE_EXT = {'.jpg', '.jpeg', '.png', '.webp', '.bmp', '.tif', '.tiff'}
# Photos of papers are told from product photos by their name or folder.
_DOCUMENT_NAME = re.compile(r'скан|scan|документ|document|договор|contract|бриф|brief|отч[её]т|report|'
                            r'прайс|price|сч[её]т|invoice|анкет|заявк|письм|letter|выписк|\bакт\b|справк|'
                            r'медиаплан|контент-план', re.IGNORECASE)


class OCRError(Exception):
    pass


@dataclass
class Reading:
    text: str
    score: float        # mean confidence, 0..1
    pages: int

    @property
    def poor(self) -> bool:
        letters = len(re.findall(r'\w', self.text))
        return letters < MIN_CHARS * max(1, self.pages) / 2 or self.score < POOR_SCORE


def is_document_image(path) -> bool:
    path = Path(path)
    if path.suffix.lower() not in IMAGE_EXT:
        return False
    return bool(_DOCUMENT_NAME.search(path.stem) or _DOCUMENT_NAME.search(path.parent.name))


def looks_like_document(path) -> bool:
    """A photo of a paper by its look (1.4): a mostly light, colourless page with small dark marks.
    Only a candidate: it becomes a document when its text is read well (project_intake.ocr_items)."""
    path = Path(path)
    if path.suffix.lower() not in IMAGE_EXT:
        return False
    try:
        from PIL import Image
        with Image.open(path) as im:
            im.draft('RGB', (512, 512))
            small = im.convert('RGB')
            small.thumbnail((384, 384))
    except Exception:
        return False
    raw = small.convert('HSV').tobytes()
    hsv = [tuple(raw[i:i + 3]) for i in range(0, len(raw), 3)]
    count = len(hsv)
    values = sorted(v for _h, _s, v in hsv)
    paper = values[count // 2]                      # the page's own brightness
    pale = sum(1 for _h, sat, _v in hsv if sat <= 45) / count
    # Ink: clearly darker than the paper and itself colourless (black, grey or dark blue pen).
    ink = sum(1 for _h, sat, v in hsv if v <= paper - 50 and sat <= 90) / count
    return paper >= 150 and pale >= 0.85 and 0.003 <= ink <= 0.25


def model_dir(root) -> Path:
    return Path(root) / 'models' / 'ocr'


def models_ready(root) -> bool:
    return (model_dir(root) / READY_MARK).is_file()


def engine_params(root) -> dict:
    from rapidocr import LangDet, LangRec, ModelType, OCRVersion
    return {'Global.model_root_dir': str(model_dir(root)), 'Global.log_level': 'error',
            'Det.ocr_version': OCRVersion.PPOCRV5, 'Det.lang_type': LangDet.CH,
            'Det.model_type': ModelType.MOBILE,
            'Rec.ocr_version': OCRVersion.PPOCRV5, 'Rec.lang_type': LangRec.ESLAV,
            'Rec.model_type': ModelType.MOBILE}


def load_engine(root):
    """The local engine; downloads the models the first time (call only after the owner agreed)."""
    try:
        from rapidocr import RapidOCR
    except ImportError as exc:
        raise OCRError('Компонент распознавания текста не установлен (rapidocr)') from exc
    folder = model_dir(root)
    folder.mkdir(parents=True, exist_ok=True)
    try:
        engine = RapidOCR(params=engine_params(root))
    except Exception as exc:
        raise OCRError('Не удалось скачать модель распознавания текста: ' + str(exc)[:200]) from exc
    (folder / READY_MARK).write_text(json.dumps({'det': 'ch_PP-OCRv5_det_mobile',
                                                 'rec': 'eslav_PP-OCRv5_rec_mobile'}), encoding='utf-8')
    return engine


def _lines(result):
    texts = list(getattr(result, 'txts', None) or ())
    scores = [float(s) for s in (getattr(result, 'scores', None) or ())]
    return texts, scores


def _box(box):
    """(left, top, right, bottom) of a 4-point box."""
    xs = [float(p[0]) for p in box]
    ys = [float(p[1]) for p in box]
    return min(xs), min(ys), max(xs), max(ys)


def layout(texts, boxes) -> str:
    """Put recognised fragments back in their places (1.4): fragments on one line are joined, and a
    run of lines with the same columns becomes a Markdown table. Without boxes: one fragment a line."""
    if boxes is None or len(boxes) != len(texts) or not texts:
        return '\n'.join(t for t in texts if t)
    items = sorted((_box(b) + (str(t),) for b, t in zip(boxes, texts) if str(t).strip()),
                   key=lambda i: ((i[1] + i[3]) / 2, i[0]))
    if not items:
        return ''
    heights = sorted(i[3] - i[1] for i in items)
    tall = max(1.0, heights[len(heights) // 2])
    rows = []
    for item in items:
        middle = (item[1] + item[3]) / 2
        if rows and abs(middle - rows[-1]['middle']) <= tall * 0.5:
            rows[-1]['cells'].append(item)
        else:
            rows.append({'middle': middle, 'cells': [item]})
    for row in rows:
        row['cells'].sort(key=lambda i: i[0])
        # Fragments close together are one phrase; a wide gap separates columns.
        merged = []
        for cell in row['cells']:
            if merged and cell[0] - merged[-1][2] < tall * 1.2:
                last = merged[-1]
                merged[-1] = (last[0], min(last[1], cell[1]), cell[2], max(last[3], cell[3]),
                              last[4] + ' ' + cell[4])
            else:
                merged.append(cell)
        row['cells'] = merged
    out, i = [], 0
    while i < len(rows):
        j = i
        while j < len(rows) and len(rows[j]['cells']) >= 2:
            j += 1
        if j - i >= 2:
            out.append(_table(rows[i:j], tall))
            i = j
        else:
            out.append(' '.join(c[4] for c in rows[i]['cells']))
            i += 1
    return '\n'.join(out)


def _table(rows, tall) -> str:
    """Markdown table from rows of cells, columns found from the cells' left edges."""
    starts = sorted(c[0] for row in rows for c in row['cells'])
    columns = []
    for x in starts:
        if columns and x - columns[-1][-1] <= tall * 2:
            columns[-1].append(x)
        else:
            columns.append([x])
    lefts = [sum(c) / len(c) for c in columns]
    lines = []
    for row in rows:
        cells = [''] * len(lefts)
        for cell in row['cells']:
            k = min(range(len(lefts)), key=lambda n: abs(lefts[n] - cell[0]))
            cells[k] = (cells[k] + ' ' + cell[4]).strip()
        lines.append('| ' + ' | '.join(c.replace('|', '/') for c in cells) + ' |')
    lines.insert(1, '|' + '---|' * len(lefts))
    return '\n'.join(lines)


def page_images(path, limit=MAX_PAGES):
    """Pictures of a document: the image itself, or the scanned page images inside a PDF."""
    from PIL import Image
    path = Path(path)
    if path.suffix.lower() in IMAGE_EXT:
        with Image.open(path) as im:
            return [im.convert('RGB')]
    if path.suffix.lower() != '.pdf':
        return []
    from pypdf import PdfReader
    pages = []
    for page in PdfReader(str(path)).pages[:limit]:
        best = None
        for image in page.images:            # a scan is one big picture per page
            try:
                picture = image.image
            except Exception:
                continue
            if best is None or picture.width * picture.height > best.width * best.height:
                best = picture
        if best is not None:
            pages.append(best.convert('RGB'))
    return pages


def read_local(path, engine) -> Reading:
    texts, scores, count = [], [], 0
    for image in page_images(path):
        count += 1
        result = engine(image)                # RapidOCR converts a PIL image itself (RGB → BGR)
        lines, conf = _lines(result)
        if lines:
            texts.append(layout(lines, getattr(result, 'boxes', None)))
            scores.extend(conf)
    if not count:
        raise OCRError('В файле нет страниц-изображений')
    return Reading('\n\n'.join(texts).strip(), sum(scores) / len(scores) if scores else 0.0, count)


# --- запасной путь: Claude через Kie ---------------------------------------------------

CLOUD_PROMPT = ('Это страница отсканированного документа. Перепиши весь текст со страницы как есть, '
                'по-русски, сохраняя абзацы. Таблицы оформи Markdown-таблицами. Ничего не добавляй и '
                'не пересказывай. Если текста нет, ответь пустой строкой.')


def cloud_pages(path) -> int:
    return min(len(page_images(path)), CLOUD_MAX_PAGES)


def cloud_estimate(pages) -> float:
    return round(CLOUD_PAGE_USD * max(1, int(pages)), 2)


def read_cloud(path, *, environ=None, client_factory=None, timeout=120) -> str:
    """Pages read by Claude (paid; the caller has the owner's consent and price)."""
    from claude_route import claude_credentials, final_message
    from publication_results import VISION_MODEL
    route, key = claude_credentials(environ)
    if not key:
        raise OCRError('Нет ключа Kie: прочитать скан через облако нельзя')
    if client_factory is None:
        from text_providers import _make_anthropic_client
        client = _make_anthropic_client(key, timeout, route)
    else:
        client = client_factory(key, timeout)
    out = []
    for image in page_images(path)[:CLOUD_MAX_PAGES]:
        image.thumbnail((2000, 2000))
        buf = io.BytesIO()
        image.save(buf, 'JPEG', quality=88)
        data = base64.b64encode(buf.getvalue()).decode('ascii')
        response = final_message(client.messages, model=VISION_MODEL, max_tokens=4000, messages=[{
            'role': 'user', 'content': [
                {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/jpeg', 'data': data}},
                {'type': 'text', 'text': CLOUD_PROMPT}]}])
        try:
            from usage_ledger import record_text_usage
            usage = getattr(response, 'usage', None)
            record_text_usage('kie' if route == 'kie' else 'anthropic', VISION_MODEL,
                              {k: getattr(usage, k) for k in ('input_tokens', 'output_tokens')
                               if isinstance(getattr(usage, k, None), int)})
        except Exception:
            pass
        out.append('\n'.join(str(getattr(b, 'text', '') or '') for b in (getattr(response, 'content', None) or [])
                             if getattr(b, 'type', '') == 'text').strip())
    return '\n\n'.join(t for t in out if t)
