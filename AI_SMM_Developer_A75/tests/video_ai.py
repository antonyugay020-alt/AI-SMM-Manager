"""Version 1.1 (decision Q32): AI edits and upscaling of a video on Kie.ai.

* ``video_generative`` sends one fragment of at most 15 seconds to Kling 3.0
  Omni Transformation (Wan 2.7 Video Edit when Kling fails and the fragment is
  at most 10 s; Wan is cheaper per second).  The edited fragment is put back
  into the video in its place; the original sound is kept, because the model
  returns a silent clip.
* ``video_upscale`` raises the finished video to 1080p, 2K or 4K with Kie
  Video Upscale (frame rate, frame count and sound are kept).

A paid task runs only with a price the owner confirmed (``approved_usd``), as
for the photo edit.  The fragment rule is the owner's choice: a video longer
than 15 s needs the owner to name the part to change.

Qt-free; FFmpeg and the Kie client are passed in, so the tests run offline.
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

EDIT_MODEL = 'kling-3.0-omni/transformation'
EDIT_BACKUP_MODEL = 'wan/2-7-videoedit'
UPSCALE_MODEL = 'video/upscale'
# Kie credits per second of video (kie.ai price list, 25.12.2026).
EDIT_CREDITS_PER_S = {'720p': 22.7, '1080p': 30.2}
BACKUP_CREDITS_PER_S = {'720p': 16.0, '1080p': 24.0}
UPSCALE_CREDITS_PER_S = {'1080p': 1.5, '2k': 3.0, '4k': 6.0}
UPSCALE_RESOLUTION = {'1080p': '1080P', '2k': '2K', '4k': '4K'}
MIN_FRAGMENT_S = 3.0
MAX_FRAGMENT_S = 15.0
BACKUP_MAX_S = 10.0
UPSCALE_MAX_S = 60.0
UPSCALE_MAX_BYTES = 50 * 1024 * 1024
EDIT_TIMEOUT_S = 1500     # Kie P90 for Kling transformation is about 10 minutes
UPSCALE_TIMEOUT_S = 900
FFMPEG_LIMIT_S = 900

LONG_VIDEO = ('Видео длиннее 15 секунд, а нейросеть меняет не больше 15 секунд за раз. '
              'Укажите отрезок, например: «убери коробку с 5-й по 12-ю секунду».')


class VideoAIError(RuntimeError):
    pass


@dataclass
class VideoInfo:
    duration: float
    width: int
    height: int
    fps: float
    audio: bool
    size: int = 0


def _flags():
    return getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def _num(value) -> str:
    return ('%.3f' % value).rstrip('0').rstrip('.') or '0'


def probe(source, run=subprocess.run) -> VideoInfo:
    proc = run(['ffprobe', '-v', 'error', '-show_entries',
                'stream=codec_type,width,height,avg_frame_rate:format=duration,size', '-of', 'json', str(source)],
               capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60, creationflags=_flags())
    if proc.returncode:
        raise VideoAIError('Не удалось прочитать видео: ' + (proc.stderr or '')[-300:])
    data = json.loads(proc.stdout or '{}')
    streams = data.get('streams') or []
    video = next((s for s in streams if s.get('codec_type') == 'video'), None)
    if video is None:
        raise VideoAIError('В файле нет видеодорожки')
    num, _, den = str(video.get('avg_frame_rate') or '30/1').partition('/')
    try:
        fps = float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        fps = 30.0
    fmt = data.get('format') or {}
    return VideoInfo(duration=float(fmt.get('duration') or 0), width=int(video.get('width') or 0),
                     height=int(video.get('height') or 0), fps=fps if 1 <= fps <= 120 else 30.0,
                     audio=any(s.get('codec_type') == 'audio' for s in streams), size=int(fmt.get('size') or 0))


def fragment(duration, start=None, end=None) -> tuple:
    """The part of the video to edit: at most 15 s, at least 3 s (Kling limits)."""
    duration = float(duration or 0)
    if duration < MIN_FRAGMENT_S:
        raise VideoAIError('Видео короче 3 секунд: нейросеть такое не принимает')
    begin = max(0.0, float(start or 0))
    if begin >= duration:
        raise VideoAIError('Начало отрезка позже конца видео')
    if end is None:
        if duration - begin > MAX_FRAGMENT_S:
            raise VideoAIError(LONG_VIDEO)
        finish = duration
    else:
        finish = min(float(end), duration)
    if finish - begin > MAX_FRAGMENT_S:
        raise VideoAIError('Отрезок для нейросети не длиннее 15 секунд. Укажите отрезок короче.')
    if finish - begin < MIN_FRAGMENT_S:
        # Widen a short part to 3 s; the rest of the video stays as it is.
        finish = min(duration, begin + MIN_FRAGMENT_S)
        begin = max(0.0, finish - MIN_FRAGMENT_S)
    return round(begin, 3), round(finish, 3)


def edit_resolution(info: VideoInfo) -> str:
    """1080p for Full HD sources, so the edited part is not softer than the rest."""
    return '1080p' if min(info.width, info.height) >= 1000 else '720p'


def _usd(credits) -> float:
    from usage_ledger import credits_to_usd
    return credits_to_usd(math.ceil(credits))


def edit_price(seconds, resolution='720p') -> float:
    return _usd(EDIT_CREDITS_PER_S[resolution] * max(MIN_FRAGMENT_S, seconds))


def upscale_price(seconds, resolution='1080p') -> float:
    return _usd(UPSCALE_CREDITS_PER_S[resolution] * max(1.0, seconds))


def final_duration(steps, duration) -> float:
    """Length after the local trim and speed steps (for the upscale price)."""
    trim = next((s for s in steps if s.tool == 'video_trim'), None)
    if trim is not None:
        begin = trim.start or 0.0
        finish = duration if trim.end is None else min(trim.end, duration)
        duration = max(0.0, finish - begin)
    speed = next((s for s in steps if s.tool == 'video_speed' and s.speed), None)
    return duration / speed.speed if speed is not None else duration


@dataclass
class CloudQuote:
    step: object
    model: str
    seconds: float
    usd: float
    start: float = 0.0
    end: float = 0.0
    resolution: str = ''


def quote(steps, info: VideoInfo) -> list:
    """The price of every cloud step, in plan order. Raises VideoAIError for a step that cannot run."""
    quotes = []
    for step in steps:
        if step.tool == 'video_generative':
            begin, finish = fragment(info.duration, step.start, step.end)
            res = edit_resolution(info)
            quotes.append(CloudQuote(step, EDIT_MODEL, finish - begin, edit_price(finish - begin, res),
                                     begin, finish, res))
        elif step.tool == 'video_upscale':
            res = step.resolution or '1080p'
            seconds = final_duration(steps, info.duration)
            if seconds > UPSCALE_MAX_S:
                raise VideoAIError('Повысить разрешение можно у видео до 60 секунд. Сначала обрежьте видео.')
            quotes.append(CloudQuote(step, UPSCALE_MODEL, seconds, upscale_price(seconds, res), resolution=res))
    return quotes


def confirmation_text(quotes) -> str:
    lines = ['Отправить видео в Kie.ai?', '']
    for q in quotes:
        if q.step.tool == 'video_generative':
            lines.append(f'• ИИ-правка ({q.resolution}, {_num(q.seconds)} с, отрезок {_num(q.start)}–{_num(q.end)} с): '
                         f'около ${q.usd:.2f}')
        else:
            lines.append(f'• Повышение разрешения до {q.resolution.upper().replace("P", "p")} '
                         f'({_num(q.seconds)} с): около ${q.usd:.2f}')
    lines += ['', f'Итого около ${sum(q.usd for q in quotes):.2f}. Нейросеть работает 5–20 минут.',
              'Если Kling не справится с отрезком до 10 с, программа попробует Wan 2.7 (дешевле за секунду). '
              'Неудачные задачи Kie не оплачиваются. Исходник не изменяется.']
    return '\n'.join(lines)


# ------------------------------------------------------------------ FFmpeg

def _encode(nvenc=False):
    if nvenc:
        return ['-c:v', 'h264_nvenc', '-preset', 'p4', '-cq', '19', '-b:v', '0']
    return ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18']


def _ffmpeg(args, run, what):
    proc = run(args, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=FFMPEG_LIMIT_S, creationflags=_flags())
    if proc.returncode:
        raise VideoAIError(what + ': ' + (proc.stderr or '')[-800:])


def cut(source, begin, finish, output, run=subprocess.run) -> Path:
    """The fragment for the model, without sound (the model returns a silent clip)."""
    _ffmpeg(['ffmpeg', '-hide_banner', '-nostdin', '-y', '-ss', _num(begin), '-t', _num(finish - begin),
             '-i', str(source), '-an', *_encode(), '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(output)],
            run, 'FFmpeg не смог вырезать фрагмент')
    return Path(output)


def splice_args(source, edited, begin, finish, info: VideoInfo, output, nvenc=False) -> list:
    """Put the edited fragment back in place, scaled to the frame of the video."""
    w, h = info.width - info.width % 2, info.height - info.height % 2
    norm = (f'scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,'
            f'setsar=1,fps={_num(info.fps)},format=yuv420p')
    length = finish - begin
    parts, labels = [], []
    if begin > 0.05:
        parts.append(f'[0:v]trim=0:{_num(begin)},setpts=PTS-STARTPTS,{norm}[a]')
        labels.append('[a]')
    # A clip a little shorter or longer than asked keeps the timing of the sound.
    parts.append(f'[1:v]{norm},tpad=stop_mode=clone:stop_duration={_num(length)},'
                 f'trim=duration={_num(length)},setpts=PTS-STARTPTS[b]')
    labels.append('[b]')
    if info.duration - finish > 0.05:
        parts.append(f'[0:v]trim=start={_num(finish)},setpts=PTS-STARTPTS,{norm}[c]')
        labels.append('[c]')
    graph = ';'.join(parts) + ';' + ''.join(labels) + f'concat=n={len(labels)}:v=1:a=0[v]'
    args = ['ffmpeg', '-hide_banner', '-nostdin', '-y', '-i', str(source), '-i', str(edited),
            '-filter_complex', graph, '-map', '[v]']
    if info.audio:
        args += ['-map', '0:a:0', '-c:a', 'aac']
    return args + _encode(nvenc) + ['-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(output)]


def splice(source, edited, begin, finish, info, output, run=subprocess.run, nvenc=False) -> Path:
    try:
        _ffmpeg(splice_args(source, edited, begin, finish, info, output, nvenc), run,
                'FFmpeg не смог вставить фрагмент')
    except VideoAIError:
        if not nvenc:
            raise
        _ffmpeg(splice_args(source, edited, begin, finish, info, output, False), run,
                'FFmpeg не смог вставить фрагмент')
    return Path(output)


# ------------------------------------------------------------------ Kie

def _record(client_status, model, approved, purpose):
    from usage_ledger import credits_to_usd, record_usage
    credits = client_status.get('credits')
    record_usage('kie', model, purpose=purpose,
                 cost_usd=credits_to_usd(credits) if isinstance(credits, (int, float)) else approved)


def _edit_input(model, prompt, url, resolution):
    if model == EDIT_BACKUP_MODEL:
        return {'prompt': prompt, 'video_url': url, 'resolution': resolution, 'duration': 0}
    return {'prompt': prompt, 'video_urls': [url], 'resolution': resolution, 'aspect_ratio': 'auto',
            'audio': False}


def _run_task(client, model, task_input, approved, timeout, purpose, notify):
    task_id = client.create_task(model, task_input, approved_usd=approved)
    status = client.wait(task_id, timeout=timeout, poll=10.0)
    _record(status, model, approved, purpose)
    if not status.get('result_urls'):
        raise VideoAIError('Kie не вернул видео')
    return status['result_urls'][0]


def generative_edit(source, step, work, *, approved_usd, client, info=None, run=subprocess.run,
                    notify=None, nvenc=False) -> Path:
    """Edit one fragment of ``source`` on Kie and return the whole video with it."""
    from kie_client import KieError
    from provider_errors import ProviderHTTPError
    notify = notify or (lambda _text: None)
    if approved_usd is None:
        raise VideoAIError('Платная правка видео не запущена: стоимость не подтверждена')
    work = Path(work)
    info = info or probe(source, run)
    begin, finish = fragment(info.duration, step.start, step.end)
    resolution = edit_resolution(info)
    notify(f'Вырезаю отрезок {_num(begin)}–{_num(finish)} с для нейросети…')
    piece = cut(source, begin, finish, work / 'ai_fragment.mp4', run)
    notify('Загружаю отрезок в Kie…')
    url = client.upload(piece)
    notify('Нейросеть Kling меняет видео. Обычно это 5–20 минут…')
    try:
        result = _run_task(client, EDIT_MODEL, _edit_input(EDIT_MODEL, step.prompt, url, resolution),
                           approved_usd, EDIT_TIMEOUT_S, 'video edit', notify)
    except (KieError, ProviderHTTPError, TimeoutError) as exc:
        if finish - begin > BACKUP_MAX_S:
            raise VideoAIError('Kling не справился с правкой: ' + str(exc)) from exc
        notify('Kling не справился, пробую Wan 2.7…')
        try:
            result = _run_task(client, EDIT_BACKUP_MODEL,
                               _edit_input(EDIT_BACKUP_MODEL, step.prompt, url, resolution),
                               approved_usd, EDIT_TIMEOUT_S, 'video edit backup', notify)
        except (KieError, ProviderHTTPError, TimeoutError) as second:
            raise VideoAIError('Нейросеть не справилась с правкой видео: ' + str(second)) from second
    notify('Скачиваю результат нейросети…')
    edited = client.download(result, work / 'ai_edited.mp4')
    notify('Вставляю изменённый отрезок в видео…')
    return splice(source, edited, begin, finish, info, work / 'ai_spliced.mp4', run, nvenc)


def upscale(source, step, output, *, approved_usd, client, run=subprocess.run, notify=None) -> Path:
    """Raise the resolution of the finished video; the sound is kept by Kie."""
    notify = notify or (lambda _text: None)
    if approved_usd is None:
        raise VideoAIError('Повышение разрешения не запущено: стоимость не подтверждена')
    source, output = Path(source), Path(output)
    if source.stat().st_size > UPSCALE_MAX_BYTES:
        raise VideoAIError('Для повышения разрешения видео должно быть меньше 50 МБ')
    notify('Загружаю видео в Kie для повышения разрешения…')
    url = client.upload(source)
    notify('Повышаю разрешение…')
    res = UPSCALE_RESOLUTION.get(step.resolution or '1080p', '1080P')
    try:
        result = _run_task(client, UPSCALE_MODEL, {'video_url': url, 'resolution': res}, approved_usd,
                           UPSCALE_TIMEOUT_S, 'video upscale', notify)
    except VideoAIError:
        raise
    except Exception as exc:
        raise VideoAIError('Не удалось повысить разрешение: ' + str(exc)) from exc
    notify('Скачиваю видео в высоком разрешении…')
    return client.download(result, output)


def copy_result(source, output) -> Path:
    output = Path(output)
    if output.exists():
        raise FileExistsError(str(output))
    shutil.copyfile(source, output)
    return output
