"""Сборка монтажного проекта (video_project.py) в один ролик через FFmpeg.

Qt-free. Один проход FFmpeg с filter_complex:
- клипы основной дорожки: обрезка, скорость (видео и звук), вписывание в кадр, цвет, LUT;
- переходы между клипами — xfade для картинки и acrossfade для звука;
- наложения (картинка в картинке, наклейки) с ключевыми кадрами положения и размера;
- надписи (drawtext) с анимацией; субтитры из фраз проекта (libass);
- музыка с плавным входом и выходом и приглушением под речь.

FFmpeg запускается в рабочей папке, куда копируются шрифт, LUT, тексты и субтитры:
так в аргументах только простые имена файлов, без путей с двоеточиями и кавычками.
"""
from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from video_project import ProjectError, VideoProject, position_at

_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
FONT_CANDIDATES = (
    ('C:/Windows/Fonts/arialbd.ttf', 'C:/Windows/Fonts/arial.ttf'),
    ('C:/Windows/Fonts/segoeuib.ttf', 'C:/Windows/Fonts/segoeui.ttf'),
    ('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'),
    ('/System/Library/Fonts/Supplemental/Arial Bold.ttf', '/System/Library/Fonts/Supplemental/Arial.ttf'),
)


class RenderError(RuntimeError):
    pass


def _n(value) -> str:
    return ('%.4f' % float(value)).rstrip('0').rstrip('.') or '0'


def find_fonts():
    """(жирный, обычный) шрифт с кириллицей."""
    for bold, regular in FONT_CANDIDATES:
        if Path(regular).is_file():
            return (bold if Path(bold).is_file() else regular), regular
    try:
        out = subprocess.run(['fc-match', '-f', '%{file}', 'sans:lang=ru'], capture_output=True, text=True,
                             encoding='utf-8', errors='replace', timeout=10, creationflags=_NO_WINDOW).stdout.strip()
        if out and Path(out).is_file():
            return out, out
    except (OSError, subprocess.SubprocessError):
        pass
    raise RenderError('Не найден шрифт для надписей (Arial, Segoe UI или DejaVu Sans)')


def _hex(color: str) -> str:
    value = str(color or '#ffffff').lstrip('#')
    if not re.fullmatch(r'[0-9a-fA-F]{6}', value):
        value = 'ffffff'
    return value.lower()


def look_filters(look, lut_name=None) -> list:
    """Фильтры цвета клипа; LUT подмешивается с силой lut_strength."""
    out = []
    if look.brightness or look.contrast or look.saturation:
        out.append(f'eq=brightness={_n(look.brightness / 100 * 0.3)}:contrast={_n(1 + look.contrast / 100)}'
                   f':saturation={_n(1 + look.saturation / 100)}')
    if look.warmth:
        k = look.warmth / 250
        out.append(f'colorbalance=rs={_n(k)}:rm={_n(k)}:bs={_n(-k)}:bm={_n(-k)}')
    return out


def _with_lut(label_in, label_out, look, lut_name, graph):
    """Добавить в граф LUT с силой; вернуть итоговую метку."""
    if not lut_name:
        graph.append(f'[{label_in}]null[{label_out}]')
        return
    strength = max(0, min(100, int(look.lut_strength))) / 100
    if strength >= 0.999:
        graph.append(f'[{label_in}]lut3d=file={lut_name}[{label_out}]')
    else:
        graph.append(f'[{label_in}]split[{label_out}a][{label_out}b];[{label_out}b]lut3d=file={lut_name}[{label_out}l];'
                     f'[{label_out}a][{label_out}l]blend=all_mode=normal:all_opacity={_n(strength)}[{label_out}]')


def atempo_chain(speed: float) -> list:
    parts = []
    while speed > 2:
        parts.append(2.0)
        speed /= 2
    while speed < 0.5:
        parts.append(0.5)
        speed /= 0.5
    parts.append(speed)
    return ['atempo=' + _n(p) for p in parts if abs(p - 1.0) > 1e-6] or []


def piecewise(points, var='(t-S)') -> str:
    """Выражение FFmpeg: линейно между точками [(время, значение), …] по переменной var."""
    points = sorted(points)
    if len(points) == 1:
        return _n(points[0][1])
    expr = _n(points[-1][1])
    for (t0, v0), (t1, v1) in reversed(list(zip(points, points[1:]))):
        span = (t1 - t0) or 1e-3
        expr = f'if(lt({var},{_n(t1)}),{_n(v0)}+({_n(v1 - v0)})*({var}-{_n(t0)})/{_n(span)},{expr})'
    t0, v0 = points[0]
    return f'if(lt({var},{_n(t0)}),{_n(v0)},{expr})'


def _ass_colour(color: str) -> str:
    h = _hex(color)
    return '&H00' + h[4:6] + h[2:4] + h[0:2]


def subtitle_style(style) -> str:
    size = max(8, round(style.size / 100 * 288))
    margin = max(4, round((1 - style.y) * 288 - size / 2))
    parts = [f'FontName=Arial', f'FontSize={size}', f'PrimaryColour={_ass_colour(style.color)}',
             'Alignment=2', f'MarginV={margin}', 'Bold=1']
    if style.box:
        parts += ['BorderStyle=3', 'OutlineColour=&H80000000', 'Outline=6', 'Shadow=0']
    else:
        parts += ['BorderStyle=1', f'Outline={2 if style.outline else 0}', 'Shadow=0']
    return ','.join(parts)


def _srt_time(seconds: float) -> str:
    ms = max(0, int(round(seconds * 1000)))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'


def write_srt(cues, path) -> Path:
    lines = []
    for i, cue in enumerate(sorted(cues, key=lambda c: c.start), 1):
        text = str(cue.text).strip()
        if text:
            lines += [str(i), f'{_srt_time(cue.start)} --> {_srt_time(cue.end)}', text, '']
    Path(path).write_text('\n'.join(lines), encoding='utf-8')
    return Path(path)


def _text_steps(item):
    """(начало, конец, текст) кусков надписи: для «печати» текст растёт по буквам."""
    if item.animation != 'typewriter' or len(item.text) < 2:
        return [(item.start, item.end, item.text)]
    typing = min(1.5, item.duration / 2)
    steps = min(len(item.text), 30)
    out = []
    for j in range(1, steps + 1):
        chars = math.ceil(len(item.text) * j / steps)
        a = item.start + typing * (j - 1) / steps
        b = item.start + typing * j / steps if j < steps else item.end
        out.append((a, b, item.text[:chars]))
    return out


CHAR_WIDTH = 0.6     # средняя ширина буквы жирного шрифта в долях высоты


def wrap_lines(text: str, size: int, width: int, max_share: float = 0.9):
    """Разбить надпись на строки, чтобы она помещалась в кадр; при длинных словах уменьшить шрифт."""
    limit = width * max_share
    words = str(text).replace('\r', '').split()
    longest = max((len(w) for w in words), default=1)
    while size > 12 and longest * size * CHAR_WIDTH > limit:
        size = int(size * 0.9)
    per_line = max(1, int(limit / (size * CHAR_WIDTH)))
    lines = []
    for paragraph in str(text).replace('\r', '').split('\n'):
        line = ''
        for word in paragraph.split():
            if line and len(line) + 1 + len(word) > per_line:
                lines.append(line)
                line = word
            else:
                line = (line + ' ' + word).strip()
        lines.append(line)
    return [l for l in lines if l] or [''], size


def _clip_motion(clip, W, H, fps):
    """(выражения сдвига X и Y кадрирования, фильтр масштаба, фильтр поворота) по ключевым кадрам и эффектам."""
    import video_effects as fx
    keys = sorted(clip.keyframes, key=lambda k: k.t)
    xs = [(k.t, k.x) for k in keys] or [(0.0, 0.5)]
    ys = [(k.t, k.y) for k in keys] or [(0.0, 0.5)]
    zooms = [(k.t, k.zoom) for k in keys]
    zoom = None
    effect = fx.zoom_effect(clip.effects, clip.duration)
    var = f'(in/{fps})'
    if any(abs(z - 1.0) > 1e-3 for _t, z in zooms) or effect:
        base = piecewise(zooms, var) if zooms else '1'
        if effect:
            z0, z1 = effect
            base = f'({base})*({_n(z0)}+({_n(z1 - z0)})*min(1,{var}/{_n(max(clip.duration, 0.1))}))'
        zoom = (f"zoompan=z='{base}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={W}x{H}:fps={fps}")
    rotate = None
    if any(abs(k.rotate) > 1e-3 for k in keys):
        angle = piecewise([(k.t, k.rotate) for k in keys], 't')
        rotate = f"rotate=a='({angle})*PI/180':fillcolor=black"
    return piecewise(xs, 't'), piecewise(ys, 't'), zoom, rotate


def _sticker_input(path, duration, fps):
    """Аргументы входа для наклейки: анимированный GIF или PNG крутится по кругу, обычная картинка стоит."""
    suffix = Path(path).suffix.lower()
    if suffix == '.gif':
        return ['-ignore_loop', '0', '-t', _n(duration + 0.1), '-i', path]
    if suffix == '.png':
        try:
            head = Path(path).read_bytes()[:4096]
        except OSError:
            head = b''
        if b'acTL' in head:
            return ['-f', 'apng', '-ignore_loop', '0', '-t', _n(duration + 0.1), '-i', path]
    return ['-loop', '1', '-framerate', str(fps), '-t', _n(duration + 0.1), '-i', path]


def prepare(project: VideoProject, output, work_dir, *, preview=False, frame_at=None, nvenc=False, stab=None):
    """Аргументы FFmpeg для сборки; файлы-помощники кладутся в ``work_dir``."""
    if not project.clips:
        raise ProjectError('Добавьте на основную дорожку хотя бы один клип')
    missing = project.missing_files()
    if missing:
        raise ProjectError('Не найдены файлы: ' + ', '.join(Path(m).name for m in missing))
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    W, H = project.size
    fps = int(project.fps)
    total = project.duration()
    args = ['ffmpeg', '-hide_banner', '-nostdin', '-y']
    graph = []
    inputs = 0

    def add_input(extra):
        nonlocal inputs
        args.extend(extra)
        inputs += 1
        return inputs - 1

    lut_names = {}

    def lut_for(path):
        if not path:
            return None
        if path not in lut_names:
            name = f'lut{len(lut_names)}.cube'
            shutil.copyfile(path, work / name)
            lut_names[path] = name
        return lut_names[path]

    # ---- основная дорожка
    import video_effects as fx
    stab = stab or {}
    durations = []
    for i, clip in enumerate(project.clips):
        d = clip.duration
        durations.append(d)
        if clip.kind == 'image':
            k = add_input(['-loop', '1', '-framerate', str(fps), '-t', _n(d + 0.1), '-i', clip.path])
            speed = ''
        else:
            k = add_input(['-ss', _n(clip.src_in), '-t', _n(clip.src_out - clip.src_in), '-i', clip.path])
            speed = f'setpts=(PTS-STARTPTS)/{_n(clip.speed)},'
        # 1.5: стабилизация — первым делом, по исходным кадрам (как их видел первый проход vidstab)
        steady = ''
        if clip.kind == 'video' and clip.stabilize and clip.id in stab:
            steady = fx.stabilize_filter(clip.stabilize, stab[clip.id]) + ','
        pan_x, pan_y, zoom, rotate = _clip_motion(clip, W, H, fps)
        if clip.fit == 'contain':
            fit = (f'scale=w={W}:h={H}:force_original_aspect_ratio=decrease,'
                   f'pad=w={W}:h={H}:x=(ow-iw)/2:y=(oh-ih)/2:color=black')
        else:
            # Сдвиг кадрирования по ключевым кадрам (автокадрирование следует за объектом).
            fit = (f"scale=w={W}:h={H}:force_original_aspect_ratio=increase,"
                   f"crop=w={W}:h={H}:x='(iw-ow)*({pan_x})':y='(ih-oh)*({pan_y})'")
        motion = [m for m in (zoom, rotate) if m]
        chain = ([f'{steady}{speed}{fit}', 'setsar=1', f'fps={fps}', f'trim=duration={_n(d)}', 'setpts=PTS-STARTPTS']
                 + motion + (['setsar=1'] if zoom else []) + fx.effect_filters(clip.effects, W, H, d)
                 + ['format=yuv420p'] + look_filters(clip.look) + ['settb=AVTB'])
        graph.append(f'[{k}:v]' + ','.join(chain) + f'[cc{i}]')
        _with_lut(f'cc{i}', f'cv{i}', clip.look, lut_for(clip.look.lut), graph)
        if clip.kind == 'video' and clip.has_audio and not clip.mute and clip.volume > 0:
            chain = ['asetpts=PTS-STARTPTS'] + atempo_chain(clip.speed) + [
                f'volume={_n(clip.volume)}', 'aresample=48000'] + fx.voice_filters(clip.voice) + [
                'aformat=sample_fmts=fltp:channel_layouts=stereo', 'apad', f'atrim=0:{_n(d)}']
            graph.append(f'[{k}:a]' + ','.join(chain) + f'[ca{i}]')
        else:
            graph.append(f'anullsrc=r=48000:cl=stereo,atrim=0:{_n(d)}[ca{i}]')

    cur_v, cur_a, length = 'cv0', 'ca0', durations[0]
    for i in range(1, len(project.clips)):
        t = project.transition_of(i)
        if t > 0:
            graph.append(f'[{cur_v}][cv{i}]xfade=transition={project.clips[i].transition}:duration={_n(t)}'
                         f':offset={_n(length - t)}[jv{i}]')
            graph.append(f'[{cur_a}][ca{i}]acrossfade=d={_n(t)}:c1=tri:c2=tri[ja{i}]')
        else:
            graph.append(f'[{cur_v}][cv{i}]concat=n=2:v=1:a=0[jv{i}]')
            graph.append(f'[{cur_a}][ca{i}]concat=n=2:v=0:a=1[ja{i}]')
        cur_v, cur_a, length = f'jv{i}', f'ja{i}', length + durations[i] - t
    extra = total - length
    if extra > 0.01:
        graph.append(f'[{cur_v}]tpad=stop_mode=clone:stop_duration={_n(extra)}[padv]')
        cur_v = 'padv'
    graph.append(f'[{cur_a}]apad,atrim=0:{_n(total)}[maina]')
    cur_a = 'maina'

    # ---- наложения
    extra_audio = []
    for j, ov in enumerate(project.overlays):
        if ov.kind == 'image' or Path(ov.path).suffix.lower() == '.gif':
            k = add_input(_sticker_input(ov.path, ov.duration, fps))
        else:
            k = add_input(['-ss', _n(ov.src_in), '-t', _n(ov.duration), '-i', ov.path])
        frames = sorted(ov.keyframes, key=lambda f: f.t)
        points = [(f.t, f) for f in frames] or [(0.0, None)]
        xs = [(t, (f.x if f else ov.x)) for t, f in points]
        ys = [(t, (f.y if f else ov.y)) for t, f in points]
        ss = [(t, (f.scale if f else ov.scale)) for t, f in points]
        var = f'(t-{_n(ov.start)})'
        width = f'trunc(max(2,{W}*({piecewise(ss, var)}))/2)*2'
        chain = [f'setpts=PTS-STARTPTS+{_n(ov.start)}/TB'] + look_filters(ov.look) + ['format=rgba'] + \
            (fx.chroma_filters(ov.chroma, ov.chroma_similarity, ov.chroma_blend) if ov.chroma else []) + \
            [f"scale=w='{width}':h=-2:eval=frame"]
        if ov.opacity < 0.999:
            chain.append(f'colorchannelmixer=aa={_n(max(0.0, ov.opacity))}')
        if ov.fade > 0:
            f = min(ov.fade, ov.duration / 2)
            chain += [f'fade=t=in:st={_n(ov.start)}:d={_n(f)}:alpha=1',
                      f'fade=t=out:st={_n(ov.end - f)}:d={_n(f)}:alpha=1']
        graph.append(f'[{k}:v]' + ','.join(chain) + f'[ovs{j}]')
        x = f'{W}*({piecewise(xs, var)})-w/2'
        y = f'{H}*({piecewise(ys, var)})-h/2'
        graph.append(f"[{cur_v}][ovs{j}]overlay=x='{x}':y='{y}':enable='between(t,{_n(ov.start)},{_n(ov.end)})'"
                     f':eval=frame:eof_action=pass[ovb{j}]')
        cur_v = f'ovb{j}'
        # A silent clip has no [k:a]: asking for it failed the whole export (review 28.12.2026).
        if ov.kind == 'video' and Path(ov.path).suffix.lower() != '.gif' and ov.volume > 0 and _overlay_has_audio(ov):
            ms = int(ov.start * 1000)
            graph.append(f'[{k}:a]asetpts=PTS-STARTPTS,volume={_n(ov.volume)},adelay={ms}|{ms},aresample=48000,'
                         f'aformat=sample_fmts=fltp:channel_layouts=stereo[ova{j}]')
            extra_audio.append(f'ova{j}')

    # ---- надписи
    if project.texts:
        bold, regular = find_fonts()
        shutil.copyfile(bold, work / 'font_bold.ttf')
        shutil.copyfile(regular, work / 'font.ttf')
    n = 0
    for item in project.texts:
        font = 'font_bold.ttf' if item.bold else 'font.ttf'
        all_lines, size = wrap_lines(item.text, max(10, int(item.size / 100 * H)), W)
        step = int(size * 1.35)
        block = len(all_lines) * step
        centre = max(block / 2 + H * 0.03, min(H - block / 2 - H * 0.03, H * item.y))
        top = centre - (len(all_lines) - 1) * step / 2
        fade = min(0.35, item.duration / 3)
        for a, b, text in _text_steps(item):
            # «Печать»: уже напечатанные строки стоят на своих местах.
            lines, _ = wrap_lines(text, size, W)
            for row, line in enumerate(lines):
                name = f'text{n}.txt'
                (work / name).write_text(line, encoding='utf-8')
                alpha = '1'
                if item.animation == 'fade':
                    alpha = (f"if(lt(t,{_n(item.start + fade)}),(t-{_n(item.start)})/{_n(fade)},"
                             f"if(gt(t,{_n(item.end - fade)}),({_n(item.end)}-t)/{_n(fade)},1))")
                y = f'{_n(top + row * step)}-(ascent-descent)/2'
                if item.animation == 'slide_up':
                    y += f'+{H}*0.06*(1-min(1,(t-{_n(item.start)})/0.45))'
                    alpha = f'min(1,(t-{_n(item.start)})/0.3)'
                opts = [f'fontfile={font}', f'textfile={name}', 'expansion=none', f'fontsize={size}',
                        f'fontcolor=0x{_hex(item.color)}', f"x='{W}*{_n(item.x)}-text_w/2'", f"y='{y}'",
                        f"alpha='{alpha}'", f"enable='between(t,{_n(a)},{_n(b)})'"]
                if item.box:
                    opts += ['box=1', f'boxcolor=0x{_hex(item.box_color)}@{_n(item.box_opacity)}',
                             f'boxborderw={max(4, size // 3)}']
                else:
                    opts += ['borderw=2', 'bordercolor=0x000000@0.6']
                graph.append(f'[{cur_v}]drawtext=' + ':'.join(opts) + f'[tx{n}]')
                cur_v = f'tx{n}'
                n += 1

    # ---- субтитры
    if any(str(c.text).strip() for c in project.cues):
        write_srt(project.cues, work / 'subs.srt')
        style = subtitle_style(project.subtitle_style)
        graph.append(f"[{cur_v}]subtitles=filename=subs.srt:charenc=UTF-8:force_style='{style}'[subv]")
        cur_v = 'subv'

    # ---- музыка
    tracks = []
    for j, m in enumerate(project.music):
        k = add_input(['-stream_loop', '-1', '-ss', _n(m.src_in), '-t', _n(m.duration), '-i', m.path])
        ms = int(m.start * 1000)
        chain = ['asetpts=PTS-STARTPTS', f'volume={_n(m.volume)}']
        if m.fade_in > 0:
            chain.append(f'afade=t=in:st=0:d={_n(min(m.fade_in, m.duration / 2))}')
        if m.fade_out > 0:
            f = min(m.fade_out, m.duration / 2)
            chain.append(f'afade=t=out:st={_n(m.duration - f)}:d={_n(f)}')
        chain += ['aresample=48000', 'aformat=sample_fmts=fltp:channel_layouts=stereo', f'adelay={ms}|{ms}']
        graph.append(f'[{k}:a]' + ','.join(chain) + f'[mu{j}]')
        tracks.append((f'mu{j}', m.duck))
    speech = any(c.kind == 'video' and c.has_audio and not c.mute and c.volume > 0 for c in project.clips)
    ducked = [label for label, duck in tracks if duck] if speech else []
    if ducked:
        graph.append(f'[{cur_a}]asplit={len(ducked) + 1}[mainmix]' + ''.join(f'[side{i}]' for i in range(len(ducked))))
        cur_a = 'mainmix'
        for i, label in enumerate(ducked):
            graph.append(f'[{label}][side{i}]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=400[{label}d]')
        tracks = [(label + 'd' if label in ducked else label, duck) for label, duck in tracks]
    mix = [cur_a] + extra_audio + [label for label, _ in tracks]
    if len(mix) > 1:
        graph.append(''.join(f'[{m}]' for m in mix) + f'amix=inputs={len(mix)}:duration=first:normalize=0,'
                     f'atrim=0:{_n(total)}[aout]')
    else:
        graph.append(f'[{cur_a}]anull[aout]')

    if preview or frame_at is not None:
        graph.append(f'[{cur_v}]scale=w={W // 2 // 2 * 2}:h=-2[vout]')
    else:
        graph.append(f'[{cur_v}]null[vout]')
    args += ['-filter_complex', ';'.join(graph), '-map', '[vout]']
    if frame_at is not None:
        args[args.index('-filter_complex') + 1] += ';[aout]anullsink'
        args += ['-ss', _n(max(0.0, min(frame_at, total - 1.0 / fps))), '-frames:v', '1', '-update', '1',
                 str(output)]
        return args
    args += ['-map', '[aout]', '-t', _n(total), '-r', str(fps)]
    if preview:
        args += ['-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '30']
    elif nvenc:
        args += ['-c:v', 'h264_nvenc', '-preset', 'p5', '-cq', '19', '-b:v', '0']
    else:
        args += ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18']
    args += ['-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart', str(output)]
    return args


def _run(args, cwd, *, total, progress=None, cancel=None, popen=subprocess.Popen):
    args = args[:4] + ['-progress', 'pipe:1', '-nostats'] + args[4:]
    proc = popen(args, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                 encoding='utf-8', errors='replace', creationflags=_NO_WINDOW)
    tail = []
    import threading

    def drain():
        for line in proc.stderr:
            tail.append(line)
            del tail[:-60]
    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    for line in proc.stdout:
        if cancel and cancel():
            proc.kill()
            proc.wait()
            raise RenderError('Сборка остановлена')
        if line.startswith(('out_time_us=', 'out_time_ms=')) and progress and total:
            try:
                done = int(line.split('=', 1)[1]) / 1_000_000
                progress(max(0.0, min(1.0, done / total)))
            except ValueError:
                pass
    code = proc.wait()
    reader.join(timeout=5)
    return code, ''.join(tail)


def _overlay_has_audio(ov) -> bool:
    if ov.has_audio is not None:
        return bool(ov.has_audio)
    try:
        from video_extras import probe
        ov.has_audio = bool(probe(ov.path).has_audio)
    except Exception:
        ov.has_audio = False
    return ov.has_audio


def stabilize_prepass(project: VideoProject, work, *, cancel=None, run=subprocess.run) -> dict:
    """Первый проход стабилизации: файл движений для каждого клипа (vidstab); без vidstab — deshake.

    Возвращает {id клипа: имя файла движений или None (тогда однопроходный deshake)}."""
    import video_effects as fx
    out = {}
    clips = [c for c in project.clips if c.kind == 'video' and c.stabilize]
    if not clips:
        return out
    if not fx.has_filter('vidstabdetect'):
        return {c.id: None for c in clips}
    for i, clip in enumerate(clips):
        if cancel and cancel():
            raise RenderError('Сборка остановлена')
        name = f'stab{i}.trf'
        proc = run(fx.stabilize_detect_args(clip.path, clip.src_in, clip.src_out, name), cwd=str(work),
                   capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=3600,
                   creationflags=_NO_WINDOW)
        out[clip.id] = name if proc.returncode == 0 and (Path(work) / name).is_file() else None
    return out


def render(project: VideoProject, output, *, preview=False, progress=None, cancel=None, nvenc=None,
           popen=subprocess.Popen, keep_work=False) -> Path:
    """Собрать ролик. ``progress(доля)``; ``cancel()`` → True останавливает сборку."""
    if not shutil.which('ffmpeg'):
        raise RenderError('FFmpeg не найден. Установите FFmpeg (winget install Gyan.FFmpeg) и перезапустите программу.')
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    if nvenc is None:
        try:
            from video_tools import has_nvenc
            nvenc = (not preview) and has_nvenc()
        except Exception:
            nvenc = False
    work = Path(tempfile.mkdtemp(prefix='aismm_render_'))
    try:
        target = work / ('out' + output.suffix)
        stab = stabilize_prepass(project, work, cancel=cancel)
        code, log = _run(prepare(project, target, work, preview=preview, nvenc=nvenc, stab=stab), work,
                         total=project.duration(), progress=progress, cancel=cancel, popen=popen)
        if code and nvenc:
            code, log = _run(prepare(project, target, work, preview=preview, nvenc=False, stab=stab), work,
                             total=project.duration(), progress=progress, cancel=cancel, popen=popen)
        if code or not target.is_file() or target.stat().st_size == 0:
            raise RenderError('FFmpeg не смог собрать ролик: ' + log[-1500:])
        shutil.move(str(target), str(output))
        if progress:
            progress(1.0)
        return output
    finally:
        if not keep_work:
            shutil.rmtree(work, ignore_errors=True)


def render_frame(project: VideoProject, t: float, output, *, run=subprocess.run) -> Path:
    """Кадр итогового ролика в момент ``t`` (для предпросмотра на шкале)."""
    if not shutil.which('ffmpeg'):
        raise RenderError('FFmpeg не найден')
    output = Path(output)
    work = Path(tempfile.mkdtemp(prefix='aismm_frame_'))
    try:
        target = work / 'frame.png'
        proc = run(prepare(project, target, work, frame_at=t), cwd=str(work), capture_output=True, text=True,
                   encoding='utf-8', errors='replace', timeout=300, creationflags=_NO_WINDOW)
        if proc.returncode or not target.is_file():
            raise RenderError('Не удалось показать кадр: ' + (proc.stderr or '')[-800:])
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(target), str(output))
        return output
    finally:
        shutil.rmtree(work, ignore_errors=True)
