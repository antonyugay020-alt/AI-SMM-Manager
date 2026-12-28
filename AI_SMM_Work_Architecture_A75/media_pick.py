"""Which project photo or video a media task is about (version 1.4).

«Выполнить задачи» sends a media task through the ordinary chat path, and that path edits the file
chosen in «Обработка контента». The chain picks the file itself, shows it on its card (the owner can
change it there) and selects it before the task is sent.

Signals, strongest first: a file already linked to the content-plan post the task names; the post's
date and topic (post_media.suggest); words of the task in the file name; the only file of that kind.
Without a clear winner nothing is picked and the owner chooses on the card. Qt-free.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from post_media import IMAGE_EXT, VIDEO_EXT, file_kind, file_names, name_of, suggest

CLEAR_LEAD = 2          # the best file must lead the next one by this many points
LINKED_SCORE = 8


@dataclass
class Pick:
    path: str = ''
    reasons: list = field(default_factory=list)
    choices: list = field(default_factory=list)    # files of the right kind, best first

    @property
    def found(self) -> bool:
        return bool(self.path)

    def why(self) -> str:
        return ', '.join(self.reasons)


def _stems(text) -> set:
    return {w[:5] for w in re.findall(r'[a-zа-яё0-9]+', str(text or '').casefold()) if len(w) >= 4}


_STOP = _stems('сделай обработай фото видео ролик снимок картинку стиле поста посту пост reels рилс '
               'сторис фотографию изображение кадр кадры обрежь убери замени добавь')


def files_of(paths, kind) -> list[str]:
    """Existing files of ``kind`` ('photo' or 'video'), each once, in the given order."""
    want = VIDEO_EXT if kind == 'video' else IMAGE_EXT
    out, seen = [], set()
    for p in paths or ():
        key = str(Path(p))
        if key in seen or Path(p).suffix.casefold() not in want or not Path(p).is_file():
            continue
        seen.add(key)
        out.append(key)
    return out


def named_post(text, posts):
    """The content-plan post the task names (its topic words), or None."""
    words = _stems(text) - _STOP
    best, score = None, 0
    for post in posts or ():
        common = len(words & (_stems(post.topic) - _STOP))
        if common > score:
            best, score = post, common
    return best


def pick(text, kind, paths, *, posts=(), links=None, names=None) -> Pick:
    """The file the task ``text`` is about among ``paths`` (``kind``: 'photo' or 'video').
    ``names``: {stored path: the owner's file name} (``post_media.file_names``)."""
    files = files_of(paths, kind)
    if not files:
        return Pick()
    scores = {f: 0 for f in files}
    reasons = {f: [] for f in files}
    post = named_post(text, posts)
    if post is not None:
        for linked in (links or {}).get(post.key, []):
            key = str(Path(linked))
            if key in scores:
                scores[key] += LINKED_SCORE
                reasons[key].append(f'привязан к посту «{post.topic}»')
        for s in suggest(post, [Path(f) for f in files], names=names):
            if s.score > 2 and s.path in scores:
                scores[s.path] += s.score - 2
                reasons[s.path].append('подходит к посту «' + post.topic + '»: ' + ', '.join(s.reasons[1:]))
    words = _stems(text) - _STOP
    for f in files:
        common = words & _stems(Path(name_of(f, names)).stem)
        if common:
            scores[f] += 2 * min(3, len(common))
            reasons[f].append('слова задачи в имени файла')
    ranked = sorted(files, key=lambda f: (-scores[f], files.index(f)))
    best = ranked[0]
    lead = scores[best] - (scores[ranked[1]] if len(ranked) > 1 else 0)
    if len(ranked) == 1:
        return Pick(best, ['единственное ' + ('видео' if kind == 'video' else 'фото') + ' в проекте'], ranked)
    if scores[best] > 0 and lead >= CLEAR_LEAD:
        return Pick(best, reasons[best], ranked)
    return Pick('', [], ranked)


def project_files(studio) -> list[str]:
    """Imported sources of the open project and the files in «Обработка контента»."""
    return [str(p) for p in list(getattr(studio, 'asset_paths', None) or [])
            + list(getattr(studio, 'working_sources', None) or [])]


def plan_context(db, project_id):
    """(posts, links) of the project's content plans; empty when there are none."""
    try:
        from post_media import all_links
        from publication_posts import content_plans, plan_posts
        posts = [p for doc, _t in content_plans(db, project_id) for p in plan_posts(db, project_id, doc)]
        return posts, all_links(db, project_id)
    except Exception:
        return [], {}


def file_kind_name(path) -> str:
    return {'video': 'видео', 'image': 'фото'}.get(file_kind(path), 'файл')
