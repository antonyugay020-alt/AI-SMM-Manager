"""«Опубликовано» marks and results of posts (stage 9, decision Q24).

Qt-free.  The owner marks a post as published (in the package panel or after
matching an Instagram archive).  From the third day after publishing the
program reminds to enter the figures: by hand or from a screenshot of the
post's statistics, which Claude reads (vision) only when the project allows
the cloud.  Loading the Instagram archive («Скачать информацию», JSON) again
matches archive posts to plan posts by date, kind and caption and marks them
published with the real date.  Nothing is published from here.
"""
from __future__ import annotations

import base64
import io
import json
import re
import zipfile
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path

METRICS = (('reach', 'Охват'), ('views', 'Просмотры'), ('likes', 'Лайки'), ('comments', 'Комментарии'),
           ('saves', 'Сохранения'), ('shares', 'Репосты'), ('follows', 'Подписки'))
METRIC_KEYS = tuple(k for k, _ in METRICS)
REMIND_AFTER_DAYS = 3
REMIND_UNTIL_DAYS = 7


def _now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _ensure(db):
    db.execute('''CREATE TABLE IF NOT EXISTS post_publications(
        project_id TEXT NOT NULL, post_key TEXT NOT NULL, published_on TEXT NOT NULL,
        source TEXT NOT NULL CHECK(source IN ('manual','instagram_archive')),
        metrics_json TEXT, metrics_source TEXT, metrics_at TEXT,
        reminder_off INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL,
        PRIMARY KEY(project_id,post_key),
        FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE)''')


install = _ensure


@dataclass
class Publication:
    post_key: str
    published_on: date
    source: str
    metrics: dict | None
    metrics_source: str
    reminder_off: bool


def _row(r) -> Publication:
    return Publication(r[0], date.fromisoformat(r[1]), r[2], json.loads(r[3]) if r[3] else None,
                       r[4] or '', bool(r[5]))


def publications(db, project_id) -> dict:
    _ensure(db)
    return {r[0]: _row(r) for r in db.execute(
        'SELECT post_key,published_on,source,metrics_json,metrics_source,reminder_off '
        'FROM post_publications WHERE project_id=?', (project_id,))}


def mark_published(db, project_id, post_key, on: date, *, source='manual') -> Publication:
    if not isinstance(on, date):
        raise ValueError('Нужна дата публикации')
    if on > date.today() + timedelta(days=1):
        raise ValueError('Дата публикации в будущем: отметку ставят после выхода поста')
    _ensure(db)
    with db:
        db.execute('''INSERT INTO post_publications(project_id,post_key,published_on,source,updated_at)
            VALUES(?,?,?,?,?) ON CONFLICT(project_id,post_key) DO UPDATE SET
            published_on=excluded.published_on, source=excluded.source, updated_at=excluded.updated_at''',
                   (project_id, post_key, on.isoformat(), source, _now()))
    return publications(db, project_id)[post_key]


def unmark(db, project_id, post_key) -> bool:
    """Remove the mark (and the figures with it, after the owner confirmed)."""
    _ensure(db)
    with db:
        return db.execute('DELETE FROM post_publications WHERE project_id=? AND post_key=?',
                          (project_id, post_key)).rowcount > 0


def clean_metrics(values) -> dict:
    """Whole non-negative numbers for the known metrics; '1,2 тыс.' → 1200."""
    out = {}
    for key in METRIC_KEYS:
        value = (values or {}).get(key)
        if value in (None, ''):
            continue
        number = parse_count(value)
        if number is None or number < 0:
            raise ValueError(f'Некорректное значение «{dict(METRICS)[key]}»: {value}')
        out[key] = number
    return out


def parse_count(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(round(value))
    s = str(value).strip().casefold().replace('\u00a0', ' ')
    m = re.fullmatch(r'([\d\s]+(?:[.,]\d+)?)\s*(тыс\.?|k|к|млн\.?|m|м)?', s)
    if not m:
        return None
    number = float(m[1].replace(' ', '').replace(',', '.'))
    unit = (m[2] or '').rstrip('.')
    number *= 1000 if unit in ('тыс', 'k', 'к') else 1_000_000 if unit in ('млн', 'm', 'м') else 1
    return int(round(number))


def save_metrics(db, project_id, post_key, values, *, source='manual') -> dict:
    metrics = clean_metrics(values)
    if not metrics:
        raise ValueError('Не введено ни одной цифры')
    _ensure(db)
    with db:
        changed = db.execute('UPDATE post_publications SET metrics_json=?,metrics_source=?,metrics_at=?,updated_at=? '
                             'WHERE project_id=? AND post_key=?',
                             (json.dumps(metrics), source, _now(), _now(), project_id, post_key)).rowcount
    if not changed:
        raise ValueError('Сначала отметьте пост как опубликованный')
    return metrics


def stop_reminder(db, project_id, post_key):
    _ensure(db)
    with db:
        db.execute('UPDATE post_publications SET reminder_off=1,updated_at=? WHERE project_id=? AND post_key=?',
                   (_now(), project_id, post_key))


def due_reminders(db, project_id, *, today: date | None = None) -> list[Publication]:
    """Published 3+ days ago and still without figures (the reminder starts on
    day 3; after day 7 the figures are still asked for until entered or the
    owner turns the reminder off)."""
    today = today or date.today()
    return sorted((p for p in publications(db, project_id).values()
                   if p.metrics is None and not p.reminder_off
                   and (today - p.published_on).days >= REMIND_AFTER_DAYS),
                  key=lambda p: p.published_on)


def reminder_text(due, posts_by_key) -> str:
    if not due:
        return ''
    names = []
    for p in due[:3]:
        post = posts_by_key.get(p.post_key)
        names.append(f'«{post.topic}»' if post and post.topic else p.post_key.split(':', 1)[-1])
    more = f' и ещё {len(due) - 3}' if len(due) > 3 else ''
    return (f'Пора внести цифры: {", ".join(names)}{more}. '
            f'Посты вышли {REMIND_AFTER_DAYS}+ дней назад, статистика уже собралась.')


# --------------------------------------------------------------------------
# Statistics
# --------------------------------------------------------------------------

def engagement(metrics: dict) -> float | None:
    """(likes + comments + saves + shares) / reach, in percent."""
    reach = metrics.get('reach') or metrics.get('views')
    if not reach:
        return None
    acts = sum(metrics.get(k, 0) for k in ('likes', 'comments', 'saves', 'shares'))
    return round(100.0 * acts / reach, 1)


def statistics(posts, pubs) -> dict:
    """Rows for published posts and averages by format."""
    from publication_posts import short_format
    rows, groups = [], {}
    for post in posts:
        pub = pubs.get(post.key)
        if pub is None:
            continue
        metrics = pub.metrics or {}
        rows.append({'post': post, 'published_on': pub.published_on, 'metrics': metrics,
                     'engagement': engagement(metrics) if metrics else None})
        if metrics:
            groups.setdefault(short_format(post.format) or 'пост', []).append(metrics)
    by_format = {}
    for fmt, items in groups.items():
        avg = {k: round(sum(m.get(k, 0) for m in items) / len(items)) for k in METRIC_KEYS
               if any(k in m for m in items)}
        rates = [r for r in (engagement(m) for m in items) if r is not None]
        by_format[fmt] = {'posts': len(items), 'average': avg,
                          'engagement': round(sum(rates) / len(rates), 1) if rates else None}
    return {'rows': rows, 'by_format': by_format, 'published': len(rows),
            'with_metrics': sum(1 for r in rows if r['metrics']), 'planned': len(posts)}


# --------------------------------------------------------------------------
# Figures from a screenshot (Claude vision, cloud only)
# --------------------------------------------------------------------------

VISION_MODEL = 'claude-sonnet-5-5'
SCREENSHOT_PROMPT = (
    'На скриншоте статистика одной публикации Instagram. Верни JSON-объект только с теми '
    'показателями, которые видны на скриншоте: reach (охват, «Охвачено аккаунтов»), views '
    '(просмотры, «Показы»), likes, comments, saves (сохранения), shares (репосты, отправки), '
    'follows (подписки). Числа целые, «1,2 тыс.» = 1200. Ничего не придумывай: если показателя '
    'нет на скриншоте, не включай его. Ответь только JSON.')
MAX_IMAGE_SIDE = 1600


def _image_payload(path) -> tuple[str, str]:
    from PIL import Image
    with Image.open(path) as image:
        image = image.convert('RGB')
        image.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
        buf = io.BytesIO()
        image.save(buf, 'JPEG', quality=88)
    return 'image/jpeg', base64.b64encode(buf.getvalue()).decode('ascii')


def metrics_from_response(text: str) -> dict:
    raw = str(text or '')
    start, end = raw.find('{'), raw.rfind('}')
    if start < 0 or end < start:
        raise ValueError('Claude не вернул цифры')
    try:
        value = json.loads(raw[start:end + 1])
    except ValueError as exc:
        raise ValueError('Claude вернул нечитаемый ответ') from exc
    if not isinstance(value, dict):
        raise ValueError('Claude вернул нечитаемый ответ')
    metrics = clean_metrics({k: value.get(k) for k in METRIC_KEYS})
    if not metrics:
        raise ValueError('На скриншоте не нашлось цифр статистики')
    return metrics


def metrics_from_screenshot(path, *, environ=None, client_factory=None, timeout=90) -> dict:
    """Read the figures from a statistics screenshot with Claude (one paid call)."""
    from claude_route import claude_credentials, final_message
    route, key = claude_credentials(environ)
    if not key:
        raise RuntimeError('Нет ключа Claude: распознавание скриншота недоступно, введите цифры вручную')
    media_type, data = _image_payload(path)
    if client_factory is None:
        from text_providers import _make_anthropic_client
        client = _make_anthropic_client(key, timeout, route)
    else:
        client = client_factory(key, timeout)
    response = final_message(client.messages, model=VISION_MODEL, max_tokens=400, messages=[{
        'role': 'user', 'content': [
            {'type': 'image', 'source': {'type': 'base64', 'media_type': media_type, 'data': data}},
            {'type': 'text', 'text': SCREENSHOT_PROMPT}]}])
    try:
        from usage_ledger import record_text_usage
        usage = getattr(response, 'usage', None)
        record_text_usage('kie' if route == 'kie' else 'anthropic', VISION_MODEL,
                          {k: getattr(usage, k) for k in ('input_tokens', 'output_tokens')
                           if isinstance(getattr(usage, k, None), int)})
    except Exception:
        pass
    text = '\n'.join(str(getattr(b, 'text', '') or '') for b in (getattr(response, 'content', None) or [])
                     if getattr(b, 'type', '') == 'text')
    return metrics_from_response(text)


# --------------------------------------------------------------------------
# Instagram archive («Скачать информацию», JSON format)
# --------------------------------------------------------------------------

@dataclass
class ArchivePost:
    taken: datetime
    kind: str          # 'post', 'reel', 'story'
    caption: str
    media: list


def _fix_text(value) -> str:
    """Instagram writes UTF-8 bytes as \\u00XX escapes: 'Ð\x9fÑ\x80Ð¸' → 'При'."""
    s = str(value or '')
    try:
        return s.encode('latin-1').decode('utf-8')
    except (UnicodeEncodeError, UnicodeDecodeError):
        return s


def _items(node, kind):
    """Archive entries in the forms Instagram uses for posts, reels and stories."""
    if isinstance(node, dict):
        for key in ('ig_reels_media', 'ig_stories', 'ig_posts', 'posts', 'media_list'):
            if isinstance(node.get(key), list):
                yield from _items(node[key], kind)
                return
        media = node.get('media') if isinstance(node.get('media'), list) else [node] if node.get('uri') else []
        stamps = [m.get('creation_timestamp') for m in media if isinstance(m, dict)]
        stamps.append(node.get('creation_timestamp'))
        stamp = next((s for s in stamps if isinstance(s, (int, float)) and s > 0), None)
        if stamp is None:
            return
        caption = node.get('title') or next((m.get('title') for m in media if isinstance(m, dict) and m.get('title')), '')
        yield ArchivePost(datetime.fromtimestamp(stamp), kind, _fix_text(caption),
                          [str(m.get('uri')) for m in media if isinstance(m, dict) and m.get('uri')])
    elif isinstance(node, list):
        for item in node:
            yield from _items(item, kind)


_ARCHIVE_FILES = ((re.compile(r'posts_\d+\.json'), 'post'), (re.compile(r'reels\.json'), 'reel'),
                  (re.compile(r'stories\.json'), 'story'))


def _kind_for(name: str) -> str | None:
    """posts_1.json, reels.json, stories.json of the archive's «content» part."""
    base = name.replace('\\', '/').rsplit('/', 1)[-1].casefold()
    for pattern, kind in _ARCHIVE_FILES:
        if pattern.fullmatch(base):
            return kind
    return None


def read_archive(path) -> list[ArchivePost]:
    """Posts, reels and stories of an Instagram archive (a .zip or its folder)."""
    path = Path(path)
    found = []

    def load(name, raw):
        kind = _kind_for(name)
        if kind is None:
            return
        try:
            data = json.loads(raw.decode('utf-8'))
        except (UnicodeDecodeError, ValueError):
            return
        found.extend(_items(data, kind))

    if path.is_file() and zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist():
                if info.file_size < 50_000_000 and _kind_for(info.filename):
                    load(info.filename, archive.read(info))
    elif path.is_dir():
        for file in path.rglob('*.json'):
            if _kind_for(str(file.relative_to(path))) and file.stat().st_size < 50_000_000:
                load(str(file.relative_to(path)), file.read_bytes())
    elif path.is_file():
        load('content/' + path.name, path.read_bytes())
    else:
        raise ValueError('Архив не найден: ' + str(path))
    if not found:
        raise ValueError('В архиве нет постов: нужен архив Instagram в формате JSON '
                         '(«Скачать информацию» → «Публикации», формат JSON)')
    return sorted(found, key=lambda a: a.taken)


def _kind_fits(post, item: ArchivePost) -> bool:
    fmt = str(post.format or '').casefold()
    if any(w in fmt for w in ('stories', 'сторис', 'истори')):
        return item.kind == 'story'
    if item.kind == 'story':
        return False
    kind = post.media_kind
    if kind == 'image':
        return item.kind == 'post'
    return True   # video posts may be reels or feed videos


def _similar(a: str, b: str) -> float:
    a = re.sub(r'\s+', ' ', str(a or '').casefold())[:300]
    b = re.sub(r'\s+', ' ', str(b or '').casefold())[:300]
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def match_archive(posts, items) -> list[tuple]:
    """Pairs (post, archive item, reason) one to one.

    A pair needs a compatible kind and a date within one day of the plan
    date; with several candidates the caption decides (similarity ≥ 0.35), a
    single candidate on the same day is accepted by date alone.  Posts without
    a date are matched only by a very similar caption (≥ 0.6).
    """
    scored = []
    for post in posts:
        for n, item in enumerate(items):
            if not _kind_fits(post, item):
                continue
            sim = _similar(post.caption or post.topic, item.caption)
            if post.day:
                gap = abs((item.taken.date() - post.day).days)
                if gap > 1:
                    continue
                scored.append((sim - 0.1 * gap, post, n, item, gap, sim))
            elif sim >= 0.6:
                scored.append((sim - 1, post, n, item, None, sim))
    scored.sort(key=lambda s: -s[0])
    used_posts, used_items, pairs = set(), set(), []
    for _score, post, n, item, gap, sim in scored:
        if post.key in used_posts or n in used_items:
            continue
        rivals = [s for s in scored if s[1].key == post.key and s[2] not in used_items]
        if sim < 0.35 and not (gap == 0 and len(rivals) == 1):
            continue
        used_posts.add(post.key)
        used_items.add(n)
        reason = 'подпись совпадает' if sim >= 0.35 else 'единственная публикация в этот день'
        pairs.append((post, item, reason))
    return pairs


def apply_archive(db, project_id, posts, items) -> list[tuple]:
    """Mark matched plan posts as published on the archive date.

    A post the owner marked by hand keeps its mark; its archive entry is still
    used up by the match, so it cannot be given to another post."""
    manual = {k for k, p in publications(db, project_id).items() if p.source == 'manual'}
    applied = []
    for post, item, reason in match_archive(posts, items):
        if post.key in manual:
            continue
        mark_published(db, project_id, post.key, item.taken.date(), source='instagram_archive')
        applied.append((post, item, reason))
    return applied
