"""Stage 8: local video engine for a typed edit plan (decision Q18).

One FFmpeg pass applies the executable steps of a ``media_commands`` plan:
trim, crop to an Instagram aspect, colour sliders and speed.  NVENC is used
when FFmpeg offers it, with the CPU encoder as the fallback.  The source is
never changed; the output is a new file.

Steps that the engine does not perform yet (subtitles, joining clips, colour by
a reference photo) are returned as ``skipped`` so the owner is told about them;
they are never silently dropped.
"""
from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import media_commands as mc

VIDEO_EXTENSIONS = ('.mp4', '.mov', '.mkv', '.avi', '.webm')


class VideoToolError(RuntimeError):
    pass


@dataclass
class VideoJob:
    args: list
    filters: list
    audio_filters: list
    done: list = field(default_factory=list)
    skipped: list = field(default_factory=list)


def executable(step) -> bool:
    if step.tool not in mc.VIDEO_EXECUTABLE:
        return False
    # Colour by a reference photo needs a per-video LUT; until it exists the
    # sliders of the same step are applied and the reference part is reported.
    return not (step.tool == 'video_color' and step.use_reference and not any(step.adjustments().values()))


def _num(value) -> str:
    return ('%.3f' % value).rstrip('0').rstrip('.') or '0'


def crop_filter(aspect: str) -> str:
    w, h = (int(x) for x in aspect.split(':'))
    # Centre crop to the aspect, then even dimensions for H.264.
    return (f'crop=w=min(iw\\,ih*{w}/{h}):h=min(ih\\,iw*{h}/{w}),'
            'scale=w=trunc(iw/2)*2:h=trunc(ih/2)*2,setsar=1')


def color_filters(step) -> list:
    out = []
    b, c, s, warm = step.brightness, step.contrast, step.saturation, step.warmth
    if b or c or s:
        out.append('eq=brightness=' + _num(b / 100 * 0.3) + ':contrast=' + _num(1 + c / 100)
                   + ':saturation=' + _num(1 + s / 100))
    if warm:
        k = warm / 250
        out.append('colorbalance=rs=' + _num(k) + ':rm=' + _num(k) + ':bs=' + _num(-k) + ':bm=' + _num(-k))
    return out


def atempo_chain(speed: float) -> list:
    # atempo accepts 0.5..2 per filter; chain for 0.25..4.
    parts = []
    while speed > 2:
        parts.append(2.0)
        speed /= 2
    while speed < 0.5:
        parts.append(0.5)
        speed /= 0.5
    parts.append(speed)
    return ['atempo=' + _num(p) for p in parts]


def build_job(source, output, steps, *, nvenc=False, has_audio=True) -> VideoJob:
    steps = list(steps)
    if not steps:
        raise VideoToolError('В плане нет шагов обработки видео')
    wrong = [s.tool for s in steps if s.tool not in mc.VIDEO_TOOLS]
    if wrong:
        raise VideoToolError('Шаги не для видео: ' + ', '.join(wrong))
    done = [s for s in steps if executable(s)]
    skipped = [s for s in steps if not executable(s)]
    skipped += [s for s in done if s.tool == 'video_color' and s.use_reference]  # reference part only
    if not done:
        raise VideoToolError('Эти шаги программа пока не выполняет: '
                             + '; '.join(mc.describe_step(s) for s in skipped))
    head = ['ffmpeg', '-hide_banner', '-nostdin', '-y']
    trim = next((s for s in done if s.tool == 'video_trim'), None)
    if trim is not None and trim.start:
        head += ['-ss', _num(trim.start)]
    if trim is not None and trim.end is not None:
        # Input option: the fragment length is measured before speed changes.
        head += ['-t', _num(trim.end - (trim.start or 0))]
    head += ['-i', str(source)]
    filters, audio = [], []
    for step in done:
        if step.tool == 'video_crop':
            filters.append(crop_filter(step.aspect))
        elif step.tool == 'video_color':
            filters += color_filters(step)
        elif step.tool == 'video_speed':
            filters.append('setpts=PTS/' + _num(step.speed))
            audio += atempo_chain(step.speed)
    args = head + ['-map', '0:v:0']
    if has_audio:
        args += ['-map', '0:a:0?']
    if filters:
        args += ['-vf', ','.join(filters)]
    if has_audio and audio:
        args += ['-af', ','.join(audio)]
    if nvenc:
        args += ['-c:v', 'h264_nvenc', '-preset', 'p4', '-cq', '20', '-b:v', '0']
    else:
        args += ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20']
    args += ['-pix_fmt', 'yuv420p']
    if has_audio:
        args += ['-c:a', 'aac']
    args += ['-movflags', '+faststart', str(output)]
    return VideoJob(args=args, filters=filters, audio_filters=audio, done=done, skipped=skipped)


def _flags():
    return getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def has_nvenc(run=subprocess.run) -> bool:
    try:
        proc = run(['ffmpeg', '-hide_banner', '-encoders'], capture_output=True, text=True,
                   timeout=15, creationflags=_flags())
    except (OSError, subprocess.SubprocessError):
        return False
    return 'h264_nvenc' in (proc.stdout or '')


def has_audio_stream(source, run=subprocess.run, which=shutil.which) -> bool:
    """True unless ffprobe positively reports no audio stream."""
    if not which('ffprobe'):
        return True
    try:
        proc = run(['ffprobe', '-v', 'error', '-select_streams', 'a', '-show_entries', 'stream=index',
                    '-of', 'csv=p=0', str(source)], capture_output=True, text=True, timeout=30,
                   creationflags=_flags())
    except (OSError, subprocess.SubprocessError):
        return True
    return proc.returncode != 0 or bool((proc.stdout or '').strip())


def run_plan(source, output, steps, *, run=subprocess.run, which=shutil.which):
    """Execute the plan into ``output``. Returns (path, done, skipped)."""
    if not which('ffmpeg'):
        raise VideoToolError('FFmpeg не найден. Установите FFmpeg и добавьте его в PATH.')
    source, output = Path(source), Path(output)
    if not source.is_file():
        raise VideoToolError('Исходное видео не найдено')
    if source.suffix.lower() not in VIDEO_EXTENSIONS:
        raise VideoToolError('Это не видеофайл: ' + source.name)
    if output.exists():
        raise FileExistsError(str(output))
    if output.resolve() == source.resolve():
        raise VideoToolError('Результат не может заменить исходник')
    output.parent.mkdir(parents=True, exist_ok=True)
    nvenc = has_nvenc(run)
    audio = has_audio_stream(source, run, which)
    job = build_job(source, output, steps, nvenc=nvenc, has_audio=audio)
    proc = run(job.args, capture_output=True, text=True, timeout=3600, creationflags=_flags())
    if proc.returncode and nvenc:
        job = build_job(source, output, steps, nvenc=False, has_audio=audio)
        proc = run(job.args, capture_output=True, text=True, timeout=3600, creationflags=_flags())
    if proc.returncode or not output.is_file() or output.stat().st_size == 0:
        try:
            output.unlink()
        except OSError:
            pass
        raise VideoToolError('FFmpeg не смог обработать видео: ' + (proc.stderr or '')[-1500:])
    return output, job.done, job.skipped
