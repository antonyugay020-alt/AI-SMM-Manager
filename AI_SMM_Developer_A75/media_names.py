"""1.3 UI step 1: readable names for media files in lists.

Processed files are saved under random names (b91f59da…jpg) so that versions never overwrite
each other. Lists show «Фото · 27.12 10:45:03» instead; the real name stays in the tooltip.
A file the owner named himself keeps its name.
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

KINDS = (({'.jpg', '.jpeg', '.png', '.webp', '.bmp', '.tif', '.tiff', '.heic'}, '🖼 Фото'),
         ({'.mp4', '.mov', '.m4v', '.avi', '.mkv', '.webm'}, '🎬 Видео'),
         ({'.mp3', '.wav', '.m4a', '.aac', '.ogg', '.flac'}, '🎵 Звук'),
         ({'.srt', '.vtt'}, '💬 Субтитры'))
_GENERATED = re.compile(r'^(?:[0-9a-f]{32}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?:_\w+)?$', re.I)


def kind_label(path) -> str:
    suffix = Path(path).suffix.lower()
    for suffixes, label in KINDS:
        if suffix in suffixes:
            return label
    return '📎 Файл'


def friendly_name(path) -> str:
    p = Path(path)
    if not _GENERATED.match(p.stem):
        return p.name
    try:
        stamp = datetime.fromtimestamp(p.stat().st_mtime).strftime('%d.%m %H:%M:%S')
    except OSError:
        return kind_label(p)
    return f'{kind_label(p)} · {stamp}'


def files_count(n: int) -> str:
    """«1 файл», «2 файла», «5 файлов» (1.4.1: the sources header said «1 файлов»)."""
    if n % 10 == 1 and n % 100 != 11:
        word = 'файл'
    elif 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        word = 'файла'
    else:
        word = 'файлов'
    return f'{n} {word}'
