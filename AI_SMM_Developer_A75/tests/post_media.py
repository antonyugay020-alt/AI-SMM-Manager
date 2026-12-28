"""Post ↔ media links (stage 9, decision Q7).

Qt-free.  The owner links media to a post; the program only suggests files by
the post's format (video for Reels, pictures for carousels and feed posts,
either for stories), its date (the file's date in its name or on disk) and
the topic words in the file name.  Posts without media are shown as such.

Links point to files of the project's own media folders (``ready``,
``processed``, ``video``).  A linked file that was later removed stays listed
as missing, so a package never silently loses a picture.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

MEDIA_FOLDERS = ('ready', 'processed', 'video')
IMAGE_EXT = frozenset({'.png', '.jpg', '.jpeg', '.webp'})
VIDEO_EXT = frozenset({'.mp4', '.mov', '.m4v'})
MEDIA_EXT = IMAGE_EXT | VIDEO_EXT


def file_kind(path) -> str:
    ext = Path(path).suffix.casefold()
    return 'video' if ext in VIDEO_EXT else 'image' if ext in IMAGE_EXT else ''


def _ensure(db):
    db.execute('''CREATE TABLE IF NOT EXISTS post_media_links(
        project_id TEXT NOT NULL, post_key TEXT NOT NULL, media_path TEXT NOT NULL,
        position INTEGER NOT NULL, linked_at TEXT NOT NULL,
        PRIMARY KEY(project_id,post_key,media_path),
        FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE)''')


install = _ensure


def links(db, project_id, post_key) -> list[str]:
    _ensure(db)
    return [r[0] for r in db.execute('SELECT media_path FROM post_media_links WHERE project_id=? AND post_key=? '
                                     'ORDER BY position,linked_at', (project_id, post_key))]


def all_links(db, project_id) -> dict:
    """post_key → [media paths] for the whole project."""
    _ensure(db)
    out = {}
    for key, path in db.execute('SELECT post_key,media_path FROM post_media_links WHERE project_id=? '
                                'ORDER BY post_key,position,linked_at', (project_id,)):
        out.setdefault(key, []).append(path)
    return out


def link(db, project_id, post_key, paths, *, project_root) -> list[str]:
    """Add ``paths`` to the post in order; only project media files are accepted."""
    from project_file_boundary import require_managed_file
    accepted = []
    for path in paths:
        source = require_managed_file(Path(project_root), Path(path), MEDIA_FOLDERS)
        if source.suffix.casefold() not in MEDIA_EXT:
            raise ValueError('Не медиафайл: ' + source.name)
        if not source.is_file():
            raise ValueError('Файл не найден: ' + source.name)
        accepted.append(str(source))
    _ensure(db)
    with db:
        position = db.execute('SELECT COALESCE(MAX(position),0) FROM post_media_links WHERE project_id=? '
                              'AND post_key=?', (project_id, post_key)).fetchone()[0]
        for path in accepted:
            position += 1
            db.execute('INSERT OR IGNORE INTO post_media_links VALUES(?,?,?,?,?)',
                       (project_id, post_key, path, position, time.strftime('%Y-%m-%dT%H:%M:%S')))
    return links(db, project_id, post_key)


def unlink(db, project_id, post_key, paths) -> list[str]:
    _ensure(db)
    with db:
        for path in paths:
            db.execute('DELETE FROM post_media_links WHERE project_id=? AND post_key=? AND media_path=?',
                       (project_id, post_key, str(path)))
    return links(db, project_id, post_key)


def move(db, project_id, post_key, path, step: int) -> list[str]:
    """Move one linked file up (-1) or down (+1): the order is the carousel order."""
    current = links(db, project_id, post_key)
    if str(path) not in current:
        return current
    i = current.index(str(path))
    j = max(0, min(len(current) - 1, i + step))
    current.insert(j, current.pop(i))
    with db:
        for pos, item in enumerate(current, 1):
            db.execute('UPDATE post_media_links SET position=? WHERE project_id=? AND post_key=? AND media_path=?',
                       (pos, project_id, post_key, item))
    return current


# --------------------------------------------------------------------------
# Candidates and suggestions
# --------------------------------------------------------------------------

def project_media(project_root) -> list[Path]:
    """Media files of the project's own folders (no linked folders, no links)."""
    from project_file_boundary import require_managed_file, require_managed_folder
    base, found, seen = Path(project_root), [], set()
    for folder in MEDIA_FOLDERS:
        try:
            directory = require_managed_folder(base, folder)
        except ValueError:
            continue
        if not directory.is_dir():
            continue
        for file in sorted(directory.iterdir()):
            try:
                require_managed_file(base, file, (folder,))
            except (ValueError, OSError):
                continue
            if file.is_file() and file.suffix.casefold() in MEDIA_EXT and str(file) not in seen:
                seen.add(str(file))
                found.append(file)
    return found


_NAME_DATE = (re.compile(r'(20\d\d)[-_.]?(\d\d)[-_.]?(\d\d)'), re.compile(r'(\d\d)[-_.](\d\d)[-_.](20\d\d)'))


def file_names(db, project_id) -> dict:
    """{stored path: the name the owner knows}. Imported files are stored under a
    service name (``originals/<id>.jpg``); the original name stays in the database."""
    names = {}
    try:
        for name, path in db.execute('SELECT display_name, path FROM project_files WHERE project_id=?',
                                     (project_id,)):
            if name and path:
                names[str(Path(path))] = name
        for name, path in db.execute('SELECT original_name, stored_path FROM assets WHERE project_id=?',
                                     (project_id,)):
            if name and path:
                names[str(Path(path))] = name
    except Exception:
        return {}
    return names


def name_of(path, names=None) -> str:
    """The owner's name of ``path`` (see ``file_names``), else its own name."""
    return (names or {}).get(str(Path(path))) or Path(path).name


def file_date(path, names=None) -> date | None:
    """A date in the name (2026-12-17, 20261217, 17.12.2026), else the file's own date."""
    name = name_of(path, names)
    for i, pattern in enumerate(_NAME_DATE):
        m = pattern.search(name)
        if m:
            y, mo, d = (m[1], m[2], m[3]) if i == 0 else (m[3], m[2], m[1])
            try:
                return date(int(y), int(mo), int(d))
            except ValueError:
                pass
    try:
        return datetime.fromtimestamp(Path(path).stat().st_mtime).date()
    except OSError:
        return None


def _stems(text: str) -> set:
    return {w[:5] for w in re.findall(r'[a-zа-яё0-9]+', str(text or '').casefold()) if len(w) >= 4}


@dataclass
class Suggestion:
    path: str
    score: int
    reasons: list


def suggest(post, files, *, linked_elsewhere=(), limit=8, names=None) -> list[Suggestion]:
    """Rank ``files`` for ``post`` (a PlanPost).  Files of the wrong kind are
    left out; files already linked to another post are ranked lower."""
    kind = post.media_kind
    topic = _stems(post.topic)
    elsewhere = {str(p) for p in linked_elsewhere}
    ranked = []
    for file in files:
        fk = file_kind(file)
        if not fk or (kind != 'any' and fk != kind):
            continue
        score, reasons = 2, ['видео для ' + post.format if fk == 'video' else 'изображение']
        if kind == 'any':
            score, reasons = 1, ['подходит для сторис']
        day = file_date(file, names)
        if post.day and day:
            gap = abs((day - post.day).days)
            if gap == 0:
                score += 3; reasons.append('та же дата')
            elif gap <= 2:
                score += 2; reasons.append(f'дата рядом ({gap} дн.)')
            elif gap <= 7:
                score += 1; reasons.append('та же неделя')
        words = topic & _stems(Path(name_of(file, names)).stem)
        if words:
            score += min(3, len(words)); reasons.append('слова темы в имени файла')
        if str(file) in elsewhere:
            score -= 3; reasons.append('уже привязан к другому посту')
        ranked.append(Suggestion(str(file), score, reasons))
    ranked.sort(key=lambda s: (-s.score, name_of(s.path, names)))
    return ranked[:limit]


def coverage(posts, link_map) -> dict:
    """Which posts have media and which do not (shown explicitly, Q7)."""
    with_media = [p for p in posts if any(Path(x).is_file() for x in link_map.get(p.key, []))]
    without = [p for p in posts if p not in with_media]
    missing = {p.key: [x for x in link_map.get(p.key, []) if not Path(x).is_file()] for p in posts}
    return {'with_media': with_media, 'without_media': without,
            'missing_files': {k: v for k, v in missing.items() if v}}
