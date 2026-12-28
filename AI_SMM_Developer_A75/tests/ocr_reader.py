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
        lines, conf = _lines(engine(image))   # RapidOCR converts a PIL image itself (RGB → BGR)
        if lines:
            texts.append('\n'.join(lines))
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
