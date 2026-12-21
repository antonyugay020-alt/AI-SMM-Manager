"""Publication package of a content plan (stage 9, decision Q6).

Qt-free.  One folder per build in ``<project>/packages/``; inside it one folder
per post, ``ГГГГ-ММ-ДД_формат_тема/``, with the linked media (copied, in the
carousel order) and ``caption.txt`` (caption, CTA and hashtags), plus one
``index.html`` with previews and «Копировать» buttons for manual publishing.
Posts without media are listed in the package and in ``index.html`` as such.

Sources are never moved or changed.  The package is assembled in a hidden
temporary folder and renamed into place only when every file is written, so
an interrupted build leaves no half package.
"""
from __future__ import annotations

import html
import json
import os
import re
import shutil
from datetime import datetime
from pathlib import Path

from hashtags import format_tags, unique
from post_media import IMAGE_EXT, VIDEO_EXT
from publication_posts import short_format

PACKAGE_FOLDER = 'packages'
_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f#%&{}$!\'@+`=,;]')
_RESERVED = {'con', 'prn', 'aux', 'nul', *(f'com{i}' for i in range(1, 10)), *(f'lpt{i}' for i in range(1, 10))}


def safe_part(value: str, limit: int) -> str:
    """A Windows-safe piece of a file name."""
    text = _BAD.sub(' ', str(value or ''))
    text = re.sub(r'\s+', '-', text.strip()).strip('.-_')[:limit].strip('.-_')
    return '' if text.casefold() in _RESERVED else text


def post_folder_name(post) -> str:
    day = post.day.isoformat() if post.day else 'без-даты'
    fmt = safe_part(short_format(post.format), 20) or 'пост'
    topic = safe_part(post.topic, 32) or 'без-темы'
    return f'{day}_{fmt}_{topic}'


def caption_text(post) -> str:
    parts = [post.caption.strip(), post.cta.strip(), format_tags(post.hashtags)]
    return '\n\n'.join(p for p in parts if p) + '\n'


def _unique_name(name: str, taken: set) -> str:
    candidate, n = name, 2
    while candidate.casefold() in taken:
        candidate = f'{name}_{n}'
        n += 1
    taken.add(candidate.casefold())
    return candidate


def _long(path) -> Path:
    """On Windows a deep project folder plus post folders can pass the
    260-character path limit (owner run 21.12.2026: WinError 3). The
    extended-length prefix lifts it; elsewhere the path is unchanged."""
    path = Path(path)
    if os.name != 'nt':
        return path
    text = os.path.abspath(str(path))  # lexical: no 8.3 expansion, no MAX_PATH call
    if text.startswith('\\\\?\\'):
        return Path(text)
    if text.startswith('\\\\'):
        return Path('\\\\?\\UNC\\' + text[2:])
    return Path('\\\\?\\' + text)


def build(project_root, posts, link_map, *, project_name='', plan_title='', published=None,
          now: datetime | None = None) -> dict:
    """Write the package and return its receipt.

    ``posts`` are PlanPost objects in plan order, ``link_map`` post key →
    media paths, ``published`` post key → date string of the «Опубликовано»
    mark at build time.
    """
    if not posts:
        raise ValueError('В контент-плане нет постов для пакета')
    now = now or datetime.now()
    root = Path(os.path.abspath(str(project_root))) / PACKAGE_FOLDER
    _long(root).mkdir(parents=True, exist_ok=True)
    stamp = now.strftime('%Y-%m-%d_%H-%M-%S')
    label = safe_part(plan_title, 20)
    final = root / _unique_name(stamp + ('_' + label if label else ''),
                                {p.name.casefold() for p in _long(root).iterdir()})
    temp = root / ('.' + final.name + '.partial')
    if _long(temp).exists():
        shutil.rmtree(_long(temp))
    _long(temp).mkdir()
    published = published or {}
    entries, taken = [], set()
    try:
        for post in posts:
            folder_name = _unique_name(post_folder_name(post), taken)
            folder = temp / folder_name
            _long(folder).mkdir()
            media, missing = [], []
            for n, source in enumerate(link_map.get(post.key, []), 1):
                src = Path(source)
                if not _long(src).is_file():
                    missing.append(src.name)
                    continue
                name = f'{n:02d}_{safe_part(src.stem, 32) or "media"}{src.suffix.casefold()}'
                shutil.copy2(_long(src), _long(folder / name))
                media.append(name)
            _long(folder / 'caption.txt').write_text(caption_text(post), encoding='utf-8')
            entries.append({'key': post.key, 'folder': folder_name, 'day': post.day.isoformat() if post.day else '',
                            'slot': post.slot, 'format': short_format(post.format), 'topic': post.topic,
                            'caption': post.caption, 'cta': post.cta, 'hashtags': unique(post.hashtags),
                            'media': media, 'missing_media': missing,
                            'published': published.get(post.key, '')})
        manifest = {'project': project_name, 'plan': plan_title, 'built_at': now.isoformat(timespec='seconds'),
                    'posts': entries}
        _long(temp / 'package.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
        _long(temp / 'index.html').write_text(render_index(manifest), encoding='utf-8')
        os.replace(_long(temp), _long(final))
    except BaseException:
        shutil.rmtree(_long(temp), ignore_errors=True)
        raise
    without = [e for e in entries if not e['media']]
    return {'folder': str(final), 'index': str(final / 'index.html'), 'posts': len(entries),
            'without_media': [e['topic'] or e['slot'] for e in without],
            'missing_files': sum(len(e['missing_media']) for e in entries), 'entries': entries}


_CSS = '''
body{font-family:Segoe UI,Arial,sans-serif;background:#111619;color:#e8eaed;margin:0;padding:24px}
h1{font-size:22px;margin:0 0 4px}.sub{color:#9aa5a8;margin-bottom:20px}
.post{background:#1a2226;border:1px solid #2c3a3f;border-radius:10px;padding:16px;margin-bottom:18px}
.post.nomedia{border-color:#b5543c}.head{display:flex;gap:12px;align-items:baseline;flex-wrap:wrap}
.date{font-weight:700}.fmt{background:#27484a;border-radius:6px;padding:2px 8px}
.warn{color:#f08a6c;font-weight:600}.ok{color:#7fd19b;font-weight:600}
.media{display:flex;gap:10px;flex-wrap:wrap;margin:12px 0}
.media img,.media video{max-height:220px;max-width:220px;border-radius:6px;background:#000}
pre{white-space:pre-wrap;background:#0f1417;border-radius:6px;padding:10px;margin:6px 0}
button{background:#2f7c77;color:#fff;border:0;border-radius:6px;padding:6px 12px;cursor:pointer;margin-right:6px}
button.done{background:#3d6b45}.folder{color:#9aa5a8;font-size:12px}
'''

_JS = '''
function copyText(id, button){
  var text = document.getElementById(id).textContent;
  function done(){ var old = button.textContent; button.textContent = 'Скопировано'; button.className = 'done';
    setTimeout(function(){ button.textContent = old; button.className = ''; }, 1500); }
  if (navigator.clipboard && window.isSecureContext) {
    navigator.clipboard.writeText(text).then(done, function(){ fallback(text); done(); });
  } else { fallback(text); done(); }
}
function fallback(text){
  var area = document.createElement('textarea'); area.value = text; document.body.appendChild(area);
  area.select(); try { document.execCommand('copy'); } catch (e) {} document.body.removeChild(area);
}
'''


def render_index(manifest: dict) -> str:
    esc = lambda v: html.escape(str(v or ''), quote=True)
    posts = manifest['posts']
    without = sum(1 for p in posts if not p['media'])
    blocks = []
    for i, post in enumerate(posts):
        folder = post['folder']
        media = []
        for name in post['media']:
            src = esc(folder + '/' + name)
            ext = Path(name).suffix.casefold()
            if ext in VIDEO_EXT:
                media.append(f'<video src="{src}" controls preload="metadata"></video>')
            elif ext in IMAGE_EXT:
                media.append(f'<a href="{src}"><img src="{src}" alt="{esc(name)}" loading="lazy"></a>')
        status = ''
        if not post['media']:
            status = '<span class="warn">Нет медиа — привяжите файлы в программе</span>'
        if post['missing_media']:
            status += f' <span class="warn">Файл(ы) не найдены: {esc(", ".join(post["missing_media"]))}</span>'
        if post.get('published'):
            status += f' <span class="ok">Опубликовано {esc(post["published"])}</span>'
        full = '\n\n'.join(x for x in (post['caption'].strip(), post['cta'].strip(),
                                       ' '.join(post['hashtags'])) if x)
        blocks.append(f'''
<section class="post{' nomedia' if not post['media'] else ''}">
  <div class="head"><span class="date">{esc(post['day'] or post['slot'] or 'без даты')}</span>
    <span class="fmt">{esc(post['format'] or 'пост')}</span><span>{esc(post['topic'])}</span> {status}</div>
  <div class="media">{''.join(media)}</div>
  <pre id="full{i}">{esc(full)}</pre>
  <pre id="tags{i}" hidden>{esc(' '.join(post['hashtags']))}</pre>
  <button onclick="copyText('full{i}', this)">Копировать подпись целиком</button>
  <button onclick="copyText('tags{i}', this)">Копировать хэштеги ({len(post['hashtags'])})</button>
  <div class="folder">Папка: {esc(folder)} · caption.txt</div>
</section>''')
    summary = f'Постов: {len(posts)}' + (f' · без медиа: {without}' if without else ' · у всех есть медиа')
    title = ' · '.join(x for x in (manifest.get('project'), manifest.get('plan')) if x) or 'Пакет публикаций'
    return f'''<!DOCTYPE html>
<html lang="ru"><head><meta charset="utf-8"><title>{esc(title)}</title>
<meta name="viewport" content="width=device-width, initial-scale=1"><style>{_CSS}</style></head>
<body><h1>{esc(title)}</h1>
<div class="sub">Пакет собран {esc(manifest['built_at'].replace('T', ' '))}. {esc(summary)}.
Публикация вручную; отметку «Опубликовано» ставьте в программе, раздел «Публикации» → «Посты и пакет».</div>
{''.join(blocks)}
<script>{_JS}</script></body></html>
'''
