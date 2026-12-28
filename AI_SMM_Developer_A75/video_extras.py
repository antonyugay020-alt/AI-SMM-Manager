"""Stage 8, part 2: the video steps that need more than one FFmpeg filter.

* **Joining clips** (``video_join``): the clips are brought to the size of the
  first one (letterboxed, never stretched), 30 fps, stereo 48 kHz, and joined
  in one FFmpeg pass into an intermediate file.  A clip without sound gets
  silence of its own length, so picture and sound stay in step.
* **Subtitles** (``video_subtitles``): speech is recognised on this computer
  with faster-whisper (the model of the hardware profile, decision Q27), split
  into short lines and burned into the picture.  The ``.srt`` text is kept next
  to the result so the owner can correct it or upload it separately.
* **Colour by a reference** (``video_color`` with ``use_reference``): the LAB
  colour statistics of a few frames are matched to the reference photo the
  same way as for photos (``photo_tools.transfer_lab``), and the move is
  written as a 33-point ``.cube`` LUT for FFmpeg's ``lut3d`` filter.

Qt-free.  Every FFmpeg call goes through the ``run`` argument, so tests can
replace it.  numpy and Pillow are imported only for the colour step.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

IMAGE_SUFFIXES = ('.jpg', '.jpeg', '.png', '.webp', '.bmp', '.tif', '.tiff')
JOIN_FPS = 30
LUT_SIZE = 33
REFERENCE_STRENGTH = 0.7
CUE_CHARS = 32
CUE_SECONDS = 3.5
SUBTITLE_STYLE = ('FontName=Arial,FontSize=16,Bold=1,PrimaryColour=&H00FFFFFF,'
                  'OutlineColour=&H00000000,BorderStyle=1,Outline=2,Shadow=0,'
                  'Alignment=2,MarginV=40')


class VideoExtraError(RuntimeError):
    pass


def _flags():
    return getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def _num(value) -> str:
    return ('%.3f' % value).rstrip('0').rstrip('.') or '0'


def _call(run, args, *, timeout=3600, cwd=None):
    try:
        proc = run(args, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout, creationflags=_flags(),
                   **({'cwd': str(cwd)} if cwd else {}))
    except (OSError, subprocess.SubprocessError) as exc:
        raise VideoExtraError('FFmpeg не запустился: ' + str(exc)) from exc
    return proc


# --------------------------------------------------------------------------
# Probing
# --------------------------------------------------------------------------

@dataclass
class ClipInfo:
    width: int
    height: int
    duration: float | None
    has_audio: bool


def probe(path, *, run=subprocess.run, which=shutil.which) -> ClipInfo:
    """Size (as shown, after rotation), length and sound of one clip."""
    if not which('ffprobe'):
        raise VideoExtraError('Не найден ffprobe. Он входит в FFmpeg: установите FFmpeg полностью.')
    proc = _call(run, ['ffprobe', '-v', 'error', '-show_entries',
                       'stream=codec_type,width,height:stream_tags=rotate:'
                       'stream_side_data=rotation:format=duration',
                       '-of', 'json', str(path)], timeout=60)
    if proc.returncode:
        raise VideoExtraError('Не удалось прочитать видео: ' + Path(path).name)
    try:
        data = json.loads(proc.stdout or '{}')
    except ValueError as exc:
        raise VideoExtraError('Не удалось прочитать видео: ' + Path(path).name) from exc
    streams = data.get('streams') or []
    video = next((s for s in streams if s.get('codec_type') == 'video'), None)
    if not video or not video.get('width') or not video.get('height'):
        raise VideoExtraError('В файле нет видеодорожки: ' + Path(path).name)
    width, height = int(video['width']), int(video['height'])
    rotation = 0
    try:
        rotation = int(float((video.get('tags') or {}).get('rotate') or 0))
        for side in video.get('side_data_list') or []:
            if 'rotation' in side:
                rotation = int(float(side['rotation']))
    except (TypeError, ValueError):
        rotation = 0
    if abs(rotation) % 180 == 90:
        width, height = height, width
    try:
        duration = float((data.get('format') or {}).get('duration'))
    except (TypeError, ValueError):
        duration = None
    has_audio = any(s.get('codec_type') == 'audio' for s in streams)
    return ClipInfo(width, height, duration, has_audio)


def audio_duration(path, *, run=subprocess.run, which=shutil.which):
    """Length of a sound file in seconds, or None when ffprobe cannot tell."""
    if not which('ffprobe'):
        return None
    try:
        proc = _call(run, ['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'json', str(path)],
                     timeout=60)
        value = float((json.loads(proc.stdout or '{}').get('format') or {}).get('duration'))
    except (VideoExtraError, TypeError, ValueError):
        return None
    return value if value > 0 else None


# --------------------------------------------------------------------------
# Joining clips
# --------------------------------------------------------------------------

def join_args(clips, infos, output, *, nvenc=False) -> list:
    """One FFmpeg pass that joins ``clips`` in order into ``output``."""
    clips, infos = [str(c) for c in clips], list(infos)
    if len(clips) < 2 or len(clips) != len(infos):
        raise VideoExtraError('Для склейки нужно хотя бы два ролика')
    width = max(2, infos[0].width // 2 * 2)
    height = max(2, infos[0].height // 2 * 2)
    with_audio = any(info.has_audio for info in infos)
    args = ['ffmpeg', '-hide_banner', '-nostdin', '-y']
    for clip in clips:
        args += ['-i', clip]
    silent = {}
    if with_audio:
        for i, info in enumerate(infos):
            if not info.has_audio:
                if not info.duration:
                    raise VideoExtraError('Не удалось узнать длину ролика ' + Path(clips[i]).name)
                silent[i] = len(clips) + len(silent)
                args += ['-f', 'lavfi', '-t', _num(info.duration), '-i', 'anullsrc=r=48000:cl=stereo']
    parts, inputs = [], ''
    for i in range(len(clips)):
        parts.append(f'[{i}:v:0]scale=w={width}:h={height}:force_original_aspect_ratio=decrease,'
                     f'pad=w={width}:h={height}:x=(ow-iw)/2:y=(oh-ih)/2,setsar=1,'
                     f'fps={JOIN_FPS},format=yuv420p[v{i}]')
        inputs += f'[v{i}]'
        if with_audio:
            source = f'[{silent[i]}:a]' if i in silent else f'[{i}:a:0]'
            parts.append(source + f'aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[a{i}]')
            inputs += f'[a{i}]'
    parts.append(inputs + f'concat=n={len(clips)}:v=1:a={1 if with_audio else 0}'
                 + ('[v][a]' if with_audio else '[v]'))
    args += ['-filter_complex', ';'.join(parts), '-map', '[v]']
    if with_audio:
        args += ['-map', '[a]']
    if nvenc:
        args += ['-c:v', 'h264_nvenc', '-preset', 'p4', '-cq', '16', '-b:v', '0']
    else:
        args += ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '16']
    if with_audio:
        args += ['-c:a', 'aac', '-b:a', '192k']
    return args + [str(output)]


def join_clips(clips, output, *, nvenc=False, run=subprocess.run, which=shutil.which) -> Path:
    clips = [Path(c) for c in clips]
    missing = [c.name for c in clips if not c.is_file()]
    if missing:
        raise VideoExtraError('Не найдены ролики для склейки: ' + ', '.join(missing))
    infos = [probe(c, run=run, which=which) for c in clips]
    proc = _call(run, join_args(clips, infos, output, nvenc=nvenc))
    if proc.returncode and nvenc:
        proc = _call(run, join_args(clips, infos, output, nvenc=False))
    if proc.returncode or not Path(output).is_file():
        raise VideoExtraError('FFmpeg не смог склеить ролики: ' + (proc.stderr or '')[-1500:])
    return Path(output)


# --------------------------------------------------------------------------
# Subtitles
# --------------------------------------------------------------------------

@dataclass
class Cue:
    start: float
    end: float
    text: str


def extract_audio(source, wav, *, start=0.0, length=None, run=subprocess.run) -> bool:
    """16 kHz mono WAV of the fragment for recognition. False when there is no sound."""
    args = ['ffmpeg', '-hide_banner', '-nostdin', '-y']
    if start:
        args += ['-ss', _num(start)]
    if length is not None:
        args += ['-t', _num(length)]
    args += ['-i', str(source), '-map', '0:a:0?', '-vn', '-ac', '1', '-ar', '16000',
             '-c:a', 'pcm_s16le', str(wav)]
    proc = _call(run, args)
    if proc.returncode:
        raise VideoExtraError('Не удалось извлечь звук для субтитров: ' + (proc.stderr or '')[-800:])
    wav = Path(wav)
    return wav.is_file() and wav.stat().st_size > 1000


def cues_from_segments(segments, *, max_chars=CUE_CHARS, max_seconds=CUE_SECONDS) -> list:
    """Short subtitle lines from faster-whisper segments (word timings when present)."""
    cues = []
    for seg in segments:
        words = [w for w in (getattr(seg, 'words', None) or []) if str(getattr(w, 'word', '')).strip()]
        if not words:
            text = str(getattr(seg, 'text', '')).strip()
            if text:
                cues.append(Cue(float(seg.start), float(seg.end), text))
            continue
        current, begin, finish = '', None, None
        for word in words:
            token = str(word.word).strip()
            joined = (current + ' ' + token).strip()
            if current and (len(joined) > max_chars or float(word.end) - begin > max_seconds):
                cues.append(Cue(begin, finish, current))
                current, begin = token, float(word.start)
            else:
                current = joined
                begin = float(word.start) if begin is None else begin
            finish = float(word.end)
        if current:
            cues.append(Cue(begin, finish, current))
    for cue, nxt in zip(cues, cues[1:]):
        cue.end = min(cue.end, nxt.start) if nxt.start > cue.start else cue.end
    return [c for c in cues if c.end > c.start]


def _stamp(seconds: float) -> str:
    ms = max(0, int(round(seconds * 1000)))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'


def to_srt(cues, *, speed=1.0) -> str:
    """SRT on the output timeline: a speed change divides every time."""
    speed = float(speed or 1.0)
    blocks = []
    for i, cue in enumerate(cues, 1):
        text = cue.text.replace('\r', ' ').replace('\n', ' ').strip()
        blocks.append(f'{i}\n{_stamp(cue.start / speed)} --> {_stamp(cue.end / speed)}\n{text}\n')
    return '\n'.join(blocks)


def transcribe(transcriber, wav) -> list:
    """Recognise speech in ``wav`` with the faster-whisper model of ``transcriber``."""
    try:
        model = transcriber.load()
    except Exception as exc:
        raise VideoExtraError(str(exc) or 'Распознавание речи недоступно') from exc
    try:
        # Pass samples, not a path: faster-whisper decodes files with PyAV, and
        # its call does not match newer PyAV releases ('metadata_errors').
        audio = read_wav_16k(wav)
    except (OSError, ValueError) as exc:
        raise VideoExtraError('не удалось прочитать звук для субтитров: ' + str(exc)) from exc

    def run(m):
        segments, _info = m.transcribe(audio, vad_filter=True, word_timestamps=True,
                                       beam_size=5, condition_on_previous_text=False)
        return list(segments)  # recognition runs while the generator is read
    try:
        try:
            segments = run(model)
        except Exception:
            # Same rule as voice input: CUDA libraries may fail only at use time.
            if getattr(transcriber, 'device', 'cpu') == 'cpu' or not hasattr(transcriber, '_create'):
                raise
            transcriber.device = 'cpu'
            transcriber._model = transcriber._create('cpu')
            segments = run(transcriber._model)
    except Exception as exc:
        raise VideoExtraError('распознавание речи не удалось: ' + str(exc)) from exc
    return cues_from_segments(segments)


def read_wav_16k(path):
    """float32 samples of a 16 kHz mono 16-bit WAV written by ``extract_audio``."""
    import wave
    import numpy as np
    with wave.open(str(path), 'rb') as w:
        if w.getsampwidth() != 2 or w.getnchannels() != 1:
            raise ValueError('ожидался моно WAV 16 бит')
        data = w.readframes(w.getnframes())
    return np.frombuffer(data, dtype='<i2').astype('float32') / 32768.0


def subtitles_filter(name: str) -> str:
    """``name`` is a bare file name: FFmpeg runs in the folder of the file."""
    if any(ch in name for ch in ":'\\/,;[]="):
        raise VideoExtraError('Недопустимое имя файла субтитров')
    return f"subtitles=filename={name}:charenc=UTF-8:force_style='{SUBTITLE_STYLE}'"


# --------------------------------------------------------------------------
# Colour by a reference
# --------------------------------------------------------------------------

def sample_times(start, end, count=6) -> list:
    start = float(start or 0.0)
    if end is None or end <= start:
        return [start]
    step = (end - start) / count
    return [start + step * (i + 0.5) for i in range(count)]


def grab_frames(source, folder, times, *, run=subprocess.run) -> list:
    folder = Path(folder)
    frames = []
    for i, t in enumerate(times):
        frame = folder / f'frame_{i:02d}.png'
        proc = _call(run, ['ffmpeg', '-hide_banner', '-nostdin', '-y', '-ss', _num(t), '-i', str(source),
                           '-frames:v', '1', '-vf', 'scale=w=320:h=-2', str(frame)], timeout=120)
        if proc.returncode == 0 and frame.is_file():
            frames.append(frame)
    if not frames:
        raise VideoExtraError('Не удалось взять кадры из видео для подбора цвета')
    return frames


def lut_text(source_stats, reference_stats, *, strength=REFERENCE_STRENGTH, size=LUT_SIZE) -> str:
    """A ``.cube`` LUT that applies ``photo_tools.transfer_lab`` to every colour."""
    import numpy as np

    import photo_tools as pt
    axis = np.arange(size) / (size - 1) * 255.0
    b, g, r = np.meshgrid(axis, axis, axis, indexing='ij')  # red changes fastest
    grid = np.stack([r, g, b], axis=-1).reshape(-1, 3)
    moved = pt.lab_to_rgb(pt.transfer_lab(pt.rgb_to_lab(grid), source_stats, reference_stats,
                                          strength)).astype(np.float64) / 255.0
    lines = ['TITLE "AI SMM Manager reference match"', f'LUT_3D_SIZE {size}']
    lines += ['%.5f %.5f %.5f' % tuple(row) for row in moved]
    return '\n'.join(lines) + '\n'


def reference_lut(source, reference, folder, *, start=0.0, end=None, run=subprocess.run,
                  which=shutil.which) -> Path:
    """Write ``grade.cube`` in ``folder`` that moves the video's colour towards ``reference``."""
    from PIL import Image

    import photo_tools as pt
    folder, reference = Path(folder), Path(reference)
    if not reference.is_file():
        raise VideoExtraError('Эталон не найден: ' + reference.name)
    if end is None:
        try:
            info = probe(source, run=run, which=which)
            end = info.duration
        except VideoExtraError:
            end = None
    frames = grab_frames(source, folder, sample_times(start, end), run=run)
    if reference.suffix.lower() in IMAGE_SUFFIXES:
        ref_images = [pt.open_photo(reference)]
    else:
        ref_folder = folder / 'reference'
        ref_folder.mkdir(exist_ok=True)
        ref_info = probe(reference, run=run, which=which)
        ref_images = [Image.open(p) for p in grab_frames(
            reference, ref_folder, sample_times(0.0, ref_info.duration), run=run)]
    stats_s = pt.image_stats([Image.open(p) for p in frames])
    stats_r = pt.image_stats(ref_images)
    cube = folder / 'grade.cube'
    cube.write_text(lut_text(stats_s, stats_r), encoding='ascii')
    return cube
