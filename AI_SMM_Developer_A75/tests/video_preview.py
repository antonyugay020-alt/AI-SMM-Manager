"""First-frame preview of a video source (version 1.1.1).

The source pane showed «Предпросмотр недоступен» for every .mp4 (owner run
26.12.2026), which read as a failure to open the file. One frame is cut once
with FFmpeg into a cache keyed by path, size and modification time.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

VIDEO_EXTENSIONS = {'.mp4', '.mov', '.mkv', '.avi', '.webm', '.m4v'}
_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def is_video(path) -> bool:
    return Path(str(path)).suffix.lower() in VIDEO_EXTENSIONS


def _cache_dir() -> Path:
    folder = Path(tempfile.gettempdir()) / 'aismm_video_preview'
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _key(path: Path) -> str:
    st = path.stat()
    return hashlib.sha256(f'{path.resolve()}|{st.st_size}|{st.st_mtime_ns}'.encode()).hexdigest()[:24]


def info(path) -> dict:
    """{'seconds', 'width', 'height'} or {} without ffprobe."""
    probe = shutil.which('ffprobe')
    if not probe:
        return {}
    try:
        out = subprocess.run([probe, '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                              'stream=width,height:format=duration', '-of', 'json', str(path)],
                             capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=20, creationflags=_NO_WINDOW)
        data = json.loads(out.stdout or '{}')
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}
    stream = (data.get('streams') or [{}])[0]
    try:
        seconds = float((data.get('format') or {}).get('duration'))
    except (TypeError, ValueError):
        seconds = None
    return {'seconds': seconds, 'width': stream.get('width'), 'height': stream.get('height')}


def caption(path) -> str:
    meta = info(path)
    parts = ['▶ Видео']
    if meta.get('seconds'):
        total = int(round(meta['seconds']))
        parts.append(f'{total // 60}:{total % 60:02d}')
    if meta.get('width') and meta.get('height'):
        parts.append(f"{meta['width']}×{meta['height']}")
    return ' · '.join(parts)


def frame(path) -> Path | None:
    """PNG of a frame near the start, or None when FFmpeg cannot read the file."""
    path = Path(str(path))
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg or not path.is_file():
        return None
    try:
        target = _cache_dir() / (_key(path) + '.png')
    except OSError:
        return None
    if target.is_file() and target.stat().st_size > 0:
        return target
    for seek in ('1', '0'):
        try:
            subprocess.run([ffmpeg, '-v', 'error', '-y', '-ss', seek, '-i', str(path), '-frames:v', '1',
                            '-vf', 'scale=960:-2', str(target)],
                           capture_output=True, timeout=30, creationflags=_NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            return None
        if target.is_file() and target.stat().st_size > 0:
            return target
    return None
