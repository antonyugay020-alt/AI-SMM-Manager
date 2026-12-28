"""Taking over a project that is already running (stage 10, decision Q23).

Qt-free.  The owner points the wizard at folders and files, an Instagram
archive, links and a short story; this module sorts what was found into the
project's sections, detects duplicates and gaps and writes the intake report.
Nothing here deletes or changes the owner's files: documents are read, media
are later copied into the project by the usual import.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

# A photo turns into a document only with this many letters read well (1.4: photos are also picked
# by their look, so a shop sign or a price tag must not make a product photo a document).
MIN_OCR_LETTERS = 40

DOCUMENT_EXT = {'.txt', '.md', '.csv', '.json', '.docx', '.xlsx', '.pdf', '.pptx', '.rtf', '.srt', '.vtt',
                '.doc', '.xls'}
MEDIA_EXT = {'.jpg', '.jpeg', '.png', '.webp', '.heic', '.gif', '.bmp', '.tif', '.tiff',
             '.mp4', '.mov', '.m4v', '.avi', '.mkv', '.webm', '.mp3', '.wav', '.m4a'}
MAX_FILES = 3000
TEXT_LIMIT = 200_000
STALE_POST_DAYS = 14

KINDS = {
    'strategy': 'Стратегии',
    'plans': 'Планы и схемы',
    'calendar': 'Контент-планы',
    'tasks': 'Задачи',
    'analytics': 'Аналитика',
    'library': 'Справочные материалы',
}

# Words that point at a section, in the file name (weight 3) or text (weight 1).  A word counts
# only at the start of a word («рубрик» is not inside «подрубрика»); ``=`` at the end means the
# whole word (1.4: «пост» was counted inside «поставщик», and a contract became a content plan).
KEYWORDS = {
    'strategy': ('стратег', 'позиционир', 'целевая аудитор', 'tone of voice', 'бренд-бук', 'брендбук',
                 'бриф', 'brief', 'strategy', 'миссия', 'ценност', 'конкурент', 'аудитори'),
    'plans': ('план', 'дорожн', 'roadmap', 'этап', 'воронк', 'схем', 'запуск', 'медиаплан', 'бюджет'),
    'calendar': ('контент-план', 'контент план', 'content plan', 'рубрик', 'публикац', 'reels', 'stories',
                 'сторис', 'пост=', 'посты=', 'поста=', 'постов=', 'посту=', 'постом=', 'постах=', 'постами=', 'хэштег', 'хештег', 'caption', 'подпись'),
    'tasks': ('задач', 'todo', 'to do', 'чек-лист', 'чеклист', 'дедлайн', 'срок', 'ответственн'),
    'analytics': ('отчёт', 'отчет', 'аналитик', 'статистик', 'охват', 'er ', 'engagement', 'kpi',
                  'показател', 'insights', 'результат'),
    # 1.4: contracts, price lists and company papers are not SMM documents.
    # Only whole-word-safe stems: «цена» is inside «сцена», «инн» inside «инновации».
    'library': ('договор', 'соглашени', 'оферт', 'прайс', 'прейскурант', 'price list', 'pricelist',
                'стоимост', 'реквизит', 'огрн', 'расчётный сч', 'расчетный сч', 'счёт-фактур',
                'счет-фактур', 'лицензи', 'сертификат', 'поставщик', 'поставк', 'contract', 'invoice'),
}


@dataclass
class IntakeItem:
    path: Path
    kind: str                       # 'document', 'media', 'archive', 'other'
    size: int = 0
    digest: str = ''
    text: str = ''
    target: str | None = None       # document section for documents
    title: str = ''
    include: bool = True
    note: str = ''
    duplicate_of: Path | None = None
    needs_ocr: bool = False         # a scan: its text is in pictures (1.3)
    ocr_poor: bool = False          # recognised locally, but poorly: the cloud may read it again

    @property
    def name(self) -> str:
        return self.path.name


# --------------------------------------------------------------------------
# Reading files
# --------------------------------------------------------------------------

def _xml_text(raw: bytes, paragraph_tag: str) -> str:
    text = raw.decode('utf-8', 'ignore')
    text = re.sub(rf'</{paragraph_tag}>', '\n', text)
    text = re.sub(r'<w:tab/>|<a:tab/>', '\t', text)
    text = re.sub(r'<[^>]+>', '', text)
    for a, b in (('&lt;', '<'), ('&gt;', '>'), ('&quot;', '"'), ('&apos;', "'"), ('&amp;', '&')):
        text = text.replace(a, b)
    return re.sub(r'\n{3,}', '\n\n', text).strip()


def _table_markdown(rows) -> str:
    rows = [[str(c if c is not None else '').replace('|', '\\|').replace('\n', ' ').strip() for c in r]
            for r in rows]
    rows = [r for r in rows if any(r)]
    if not rows:
        return ''
    width = max(len(r) for r in rows)
    rows = [r + [''] * (width - len(r)) for r in rows]
    lines = ['| ' + ' | '.join(rows[0]) + ' |', '|' + '---|' * width]
    lines += ['| ' + ' | '.join(r) + ' |' for r in rows[1:]]
    return '\n'.join(lines)


def extract_text(path, limit: int = TEXT_LIMIT) -> str:
    """Plain text of a document; tables become Markdown tables.  '' when the
    format cannot be read (a damaged file never stops the intake)."""
    path = Path(path)
    ext = path.suffix.lower()
    try:
        if ext in {'.txt', '.md', '.srt', '.vtt', '.json'}:
            raw = path.read_bytes()[:limit * 4]
            for enc in ('utf-8-sig', 'cp1251'):
                try:
                    return raw.decode(enc)[:limit]
                except UnicodeDecodeError:
                    continue
            return raw.decode('utf-8', 'ignore')[:limit]
        if ext == '.csv':
            raw = path.read_bytes()[:limit * 4]
            try:
                data = raw.decode('utf-8-sig')
            except UnicodeDecodeError:
                data = raw.decode('cp1251', 'ignore')
            try:
                dialect = csv.Sniffer().sniff(data[:4000], delimiters=',;\t')
            except csv.Error:
                dialect = csv.excel
            return _table_markdown(csv.reader(io.StringIO(data), dialect))[:limit]
        if ext == '.docx':
            with zipfile.ZipFile(path) as z:
                return _xml_text(z.read('word/document.xml'), 'w:p')[:limit]
        if ext == '.pptx':
            with zipfile.ZipFile(path) as z:
                slides = sorted((n for n in z.namelist() if re.fullmatch(r'ppt/slides/slide\d+\.xml', n)),
                                key=lambda n: int(re.findall(r'\d+', n)[0]))
                parts = [f'Слайд {i}:\n' + _xml_text(z.read(n), 'a:p') for i, n in enumerate(slides, 1)]
            return '\n\n'.join(parts)[:limit]
        if ext == '.xlsx':
            from openpyxl import load_workbook
            book = load_workbook(path, read_only=True, data_only=True)
            parts = []
            for sheet in book.worksheets:
                rows = [list(r) for _, r in zip(range(500), sheet.iter_rows(values_only=True))]
                table = _table_markdown(rows)
                if table:
                    parts.append(f'## {sheet.title}\n\n{table}')
            book.close()
            return '\n\n'.join(parts)[:limit]
        if ext == '.pdf':
            try:
                from pypdf import PdfReader
            except ImportError:
                return ''
            reader = PdfReader(str(path))
            out, total = [], 0
            for page in reader.pages[:200]:
                chunk = page.extract_text() or ''
                out.append(chunk)
                total += len(chunk)
                if total >= limit:
                    break
            return '\n\n'.join(out)[:limit]
        if ext in ('.doc', '.xls'):
            from legacy_formats import read as read_legacy
            return read_legacy(path, limit)
        if ext == '.rtf':
            raw = path.read_bytes()[:limit * 4].decode('latin-1', 'ignore')
            raw = re.sub(r"\\'([0-9a-f]{2})", lambda m: bytes([int(m.group(1), 16)]).decode('cp1251', 'ignore'), raw)
            raw = re.sub(r'\\par[d]?\b', '\n', raw)
            raw = re.sub(r'\\[a-z]+-?\d* ?|[{}]', '', raw)
            return raw.strip()[:limit]
    except Exception:
        return ''
    return ''


# --------------------------------------------------------------------------
# Scanning and sorting
# --------------------------------------------------------------------------

def is_instagram_archive(path) -> bool:
    """A Meta «Скачать информацию» export, as a .zip or an unpacked folder."""
    path = Path(path)
    pattern = re.compile(r'(posts_\d+|reels|stories|content/posts)\.json$|your_instagram_activity/content/')
    try:
        if path.is_file() and path.suffix.lower() == '.zip' and zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as z:
                return any(pattern.search(n.replace('\\', '/')) for n in z.namelist())
        if path.is_dir():
            return any(pattern.search(p.as_posix()) for p in path.rglob('*.json'))
    except (OSError, zipfile.BadZipFile):
        return False
    return False


def _digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _files(paths):
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            if is_instagram_archive(p):
                yield p
                continue
            for child in sorted(p.rglob('*')):
                rel = child.relative_to(p).parts
                if child.is_file() and not any(part.startswith(('.', '~$')) for part in rel):
                    yield child
        elif p.is_file():
            yield p


def _hits(word: str, text: str) -> int:
    whole = word.endswith('=')
    core = re.escape(word.rstrip('='))
    return len(re.findall(r'(?<![0-9a-zа-яё])' + core + (r'(?![0-9a-zа-яё])' if whole else ''), text))


def classify_document(name: str, text: str) -> str:
    """Heuristic section for a document: file name counts three times more
    than the text.  Falls back to 'strategy' for briefs and free notes."""
    low_name, low_text = name.lower(), text[:20000].lower()
    scores = {}
    for kind, words in KEYWORDS.items():
        scores[kind] = sum(3 * _hits(w, low_name) + min(_hits(w, low_text), 5) for w in words)
    # A table with dates and formats is almost always a content plan.
    if re.search(r'\|\s*(дата|день|date)\s*\|', low_text) and re.search(r'reels|пост|лента|stor', low_text):
        scores['calendar'] += 6
    best = max(scores, key=scores.get)
    return best if scores[best] > 0 else 'strategy'


def scan(paths, *, limit: int = MAX_FILES) -> list[IntakeItem]:
    """Every file under ``paths`` as an :class:`IntakeItem`; duplicates (same
    bytes) are kept in the list but not included."""
    items, seen = [], {}
    for path in _files(paths):
        if len(items) >= limit:
            break
        if is_instagram_archive(path):
            items.append(IntakeItem(path, 'archive', title='Архив Instagram',
                                    note='Прошлые публикации и даты'))
            continue
        ext = path.suffix.lower()
        kind = 'document' if ext in DOCUMENT_EXT else 'media' if ext in MEDIA_EXT else 'other'
        from ocr_reader import is_document_image, looks_like_document
        # A photo whose name says «скан», «договор», «прайс»… or that looks like a page (1.4) may be a
        # paper: it stays a photo until its text is read well, so a product photo is never lost.
        scan_photo = kind == 'media' and (is_document_image(path) or looks_like_document(path))
        try:
            size = path.stat().st_size
            digest = _digest(path) if kind != 'other' else ''
        except OSError:
            continue
        item = IntakeItem(path, kind, size=size, digest=digest, title=path.stem.replace('_', ' ').strip())
        if digest and digest in seen:
            item.duplicate_of = seen[digest]
            item.include = False
            item.note = f'Дубль файла {seen[digest].name}'
        elif digest:
            seen[digest] = path
        if scan_photo:
            item.needs_ocr = True
            item.note = 'Возможно, фото документа: текст можно распознать'
        if kind == 'document':
            item.text = extract_text(path)
            item.target = classify_document(path.name, item.text)
            if not item.text.strip() and ext == '.pdf':
                item.needs_ocr = True
                item.include = False
                item.note = item.note or 'Скан: текст на картинках, нужно распознать'
            elif not item.text.strip():
                item.include = False
                item.note = item.note or 'Не удалось прочитать текст'
        elif kind == 'other':
            item.include = False
            item.note = 'Формат не поддерживается'
        items.append(item)
    return items


def ocr_items(items, read) -> int:
    """Read the scans among ``items`` with ``read(path) -> Reading``; returns how many got text.

    A scan read poorly keeps its text and is marked, so the owner can have it read again in the cloud.
    """
    got = 0
    for item in items:
        if not item.needs_ocr or item.duplicate_of is not None:
            continue
        photo = item.kind == 'media'
        try:
            reading = read(item.path)
        except Exception as exc:
            item.note = '' if photo else 'Скан не распознан: ' + str(exc)[:150]
            item.needs_ocr = item.needs_ocr and not photo
            continue
        letters = len(re.findall(r'\w', reading.text))
        if not reading.text.strip() or (photo and (reading.poor or letters < MIN_OCR_LETTERS)):
            # A photo without readable text is an ordinary photo: it goes to the media as before.
            item.note = '' if photo else 'На скане не найден текст'
            item.needs_ocr = item.needs_ocr and not photo
            continue
        item.kind = 'document'
        item.text = reading.text
        item.target = classify_document(item.path.name, item.text)
        item.include = True
        item.needs_ocr = False
        item.ocr_poor = reading.poor
        item.note = ('Скан распознан плохо: проверьте текст или прочитайте через облако' if reading.poor
                     else f'Скан распознан ({reading.pages} стр.)')
        got += 1
    return got


MODEL_SYSTEM = ('Ты помогаешь SMM-менеджеру принять проект, который уже ведётся. Тебе дают список документов '
                '(имя и начало текста). Для каждого выбери раздел: strategy (стратегия, бриф, бренд), plans '
                '(планы, этапы, бюджеты), calendar (контент-план, рубрики, посты), tasks (задачи, чек-листы), '
                'analytics (отчёты, статистика), library (договоры, прайсы, цены, реквизиты, сертификаты и '
                'прочие справочные бумаги, которые не являются SMM-документом). '
                'Ответь JSON: {"sections": {"<номер>": "<раздел>"}}.')


def classify_with_model(items, *, model, timeout=120, report=None) -> int:
    """Refine document sections with ``model``; returns how many changed.
    Any failure leaves the heuristic sections in place."""
    docs = [(i, it) for i, it in enumerate(items) if it.kind == 'document' and it.include]
    if not docs or not model:
        return 0
    payload = [{'n': i, 'name': it.name, 'start': it.text[:1200]} for i, it in docs[:60]]
    messages = [{'role': 'system', 'content': MODEL_SYSTEM},
                {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)}]
    try:
        from text_providers import call_text, parse_cloud_model
        if parse_cloud_model(model) is not None:
            response = call_text(model, messages, timeout=timeout, response_format='json_object')
        else:
            from ollama_resilience import request_chat
            response = request_chat({'model': model, 'stream': False, 'think': False, 'format': 'json',
                                     'messages': messages, 'options': {'temperature': 0.1}},
                                    stage='AI: разбор документов проекта', timeout=timeout, attempts=1,
                                    report=report)
        raw = (response.get('message') or {}).get('content', '')
        sections = json.loads(raw[raw.find('{'):raw.rfind('}') + 1]).get('sections') or {}
    except Exception:
        return 0
    changed = 0
    for key, kind in sections.items():
        try:
            item = items[int(key)]
        except (ValueError, IndexError):
            continue
        if item.target == 'library' and kind != 'library':
            continue    # contract and price words are certain; a model must not turn them into SMM plans
        if item.kind == 'document' and kind in KINDS and item.target != kind:
            item.target = kind
            changed += 1
    return changed


# --------------------------------------------------------------------------
# Gaps and the report
# --------------------------------------------------------------------------

@dataclass
class IntakeState:
    """What the project will have after the intake, for the gap check."""
    sections: set = field(default_factory=set)       # document kinds present
    media_count: int = 0
    last_post: date | None = None
    archive_posts: int = 0
    brand_tags: bool = False
    description: bool = False
    rules: bool = False


def project_state(db, project_id, items=(), archive_posts=()) -> IntakeState:
    state = IntakeState()
    for (kind,) in db.execute('SELECT DISTINCT kind FROM manager_documents WHERE project_id=?', (project_id,)):
        state.sections.add(kind)
    state.sections |= {it.target for it in items if it.kind == 'document' and it.include and it.target}
    try:
        state.media_count = db.execute("SELECT COUNT(*) FROM assets WHERE project_id=?", (project_id,)).fetchone()[0]
    except Exception:
        state.media_count = 0
    state.media_count += sum(1 for it in items if it.kind == 'media' and it.include)
    if archive_posts:
        state.archive_posts = len(archive_posts)
        state.last_post = max(p.taken for p in archive_posts).date()
    try:
        import hashtags
        state.brand_tags = bool(hashtags.brand_tags(db, project_id))
    except Exception:
        pass
    row = db.execute('SELECT description FROM projects WHERE id=?', (project_id,)).fetchone()
    state.description = bool(row and (row[0] or '').strip())
    try:
        import project_rules
        state.rules = bool(project_rules.list_rules(db, project_id))
    except Exception:
        pass
    return state


def find_gaps(state: IntakeState, *, today: date | None = None) -> list[str]:
    today = today or date.today()
    gaps = []
    if 'strategy' not in state.sections:
        gaps.append('Нет стратегии: цели, аудитория и рубрики не описаны.')
    if 'plans' not in state.sections:
        gaps.append('Нет плана работ с этапами и сроками.')
    if 'calendar' not in state.sections:
        gaps.append('Нет контент-плана.')
    if state.last_post is not None:
        days = (today - state.last_post).days
        if days > STALE_POST_DAYS:
            gaps.append(f'Последний пост {days} дн. назад ({state.last_post:%d.%m.%Y}): аккаунт простаивает.')
    if not state.media_count:
        gaps.append('Нет фото и видео для публикаций.')
    if not state.brand_tags:
        gaps.append('Не задан фирменный набор хэштегов.')
    if not state.description:
        gaps.append('Нет описания бизнеса в настройках проекта.')
    if not state.rules:
        gaps.append('Нет правил проекта (ограничения, тон, запреты).')
    return gaps


def next_steps(gaps) -> list[str]:
    plan = []
    text = ' '.join(gaps)
    if 'стратег' in text:
        plan.append('Собрать стратегию на основе принятых материалов и рассказа владельца.')
    if 'плана работ' in text:
        plan.append('Построить план работ с этапами и блок-схемой.')
    if 'контент-план' in text:
        plan.append('Сделать контент-план на ближайшие 2 недели.')
    if 'простаивает' in text:
        plan.append('Вернуть регулярность: 2–3 публикации в ближайшую неделю, начиная с готовых материалов.')
    if 'фото и видео' in text:
        plan.append('Запросить у клиента фото и видео или спланировать съёмку с раскадровкой.')
    if 'хэштег' in text:
        plan.append('Задать фирменные хэштеги в настройках публикаций.')
    if 'правил' in text:
        plan.append('Записать ограничения и тон общения как правила проекта.')
    plan.append('Через неделю сверить результаты публикаций и скорректировать план.')
    return plan


def build_report(project_name, items, *, archive_posts=(), links=(), story='', gaps=(),
                 research_text='', today: date | None = None) -> str:
    today = today or date.today()
    docs = [it for it in items if it.kind == 'document']
    media = [it for it in items if it.kind == 'media']
    dups = [it for it in items if it.duplicate_of is not None]
    skipped = [it for it in items if not it.include and it.duplicate_of is None]
    lines = [f'# Отчёт о приёме проекта «{project_name}»', '', f'Дата: {today:%d.%m.%Y}', '',
             '## Что найдено', '',
             f'- Документов: {len(docs)} (принято {sum(1 for d in docs if d.include)})',
             f'- Фото и видео: {len(media)} (принято {sum(1 for m in media if m.include)})',
             f'- Дублей: {len(dups)}']
    if archive_posts:
        kinds = {}
        for p in archive_posts:
            kinds[p.kind] = kinds.get(p.kind, 0) + 1
        last = max(p.taken for p in archive_posts)
        lines.append('- Архив Instagram: ' + ', '.join(f'{k} — {v}' for k, v in sorted(kinds.items()))
                     + f'; последняя публикация {last:%d.%m.%Y}')
    if links:
        lines.append(f'- Ссылок: {len(links)}')
    if story.strip():
        lines.append('- Рассказ владельца: есть')
    lines += ['', '## Как разложено', '', '| Файл | Раздел | Статус |', '|---|---|---|']
    for it in docs:
        status = 'принят' if it.include else (it.note or 'пропущен')
        lines.append(f'| {it.name.replace("|", "/")} | {KINDS.get(it.target, "—")} | {status} |')
    if media:
        lines.append(f'| {len(media)} медиафайлов | Обработка контента | '
                     f'принято {sum(1 for m in media if m.include)} |')
    if dups or skipped:
        lines += ['', '## Пропущено', '']
        lines += [f'- {it.name}: {it.note}' for it in dups + skipped]
    lines += ['', '## Пробелы и противоречия', '']
    lines += [f'- {g}' for g in gaps] or ['- Явных пробелов не найдено.']
    if links:
        lines += ['', '## Ссылки', ''] + [f'- {u}' for u in links]
    if research_text.strip():
        lines += ['', '## Что показал поиск в сети', '', research_text.strip()]
    lines += ['', '## План дальнейшего ведения', '']
    lines += [f'{i}. {s}' for i, s in enumerate(next_steps(gaps), 1)]
    lines += ['', 'Оригиналы файлов не изменялись и не удалялись.']
    return '\n'.join(lines)


def document_content(item: IntakeItem) -> str:
    """Body of the project document made from an accepted file."""
    return f'Источник: {item.name}\n\n{item.text.strip()}'


def parse_links(text) -> list[str]:
    found = re.findall(r'(?:https?://|www\.|@)[^\s,;]+', text or '')
    out = []
    for f in found:
        f = f.rstrip('.)')
        if f not in out:
            out.append(f)
    return out
