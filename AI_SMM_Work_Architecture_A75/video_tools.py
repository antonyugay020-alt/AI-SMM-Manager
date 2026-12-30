"""Stage 8: local video engine for a typed edit plan (decision Q18).

One FFmpeg pass applies the steps of a ``media_commands`` plan: trim, crop to
an Instagram aspect, colour (sliders and a LUT matched to a reference photo),
speed and burned-in subtitles.  Joining clips runs first, as a pass of its own
(``video_extras``).  NVENC is used when FFmpeg offers it, with the CPU encoder
as the fallback.  The source is never changed; the output is a new file.

What a step needs besides the video (a reference photo, two or more clips,
faster-whisper) is described by ``VideoContext``.  A step that cannot run is
returned as ``skipped`` with the reason, so the owner is told about it; steps
are never silently dropped.
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import media_commands as mc
import video_ai as va
import video_extras as vx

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


@dataclass
class VideoContext:
    """What the window can give the steps besides the video itself."""
    reference: str | None = None     # reference photo (or video) for colour matching
    clips: tuple = ()                # clips to join, in order
    transcriber: object = None       # voice_engine.Transcriber, None without faster-whisper
    kie: object = None               # kie_client.KieClient, None without a Kie key (version 1.1)
    quotes: tuple = ()               # video_ai.CloudQuote of each cloud step the owner confirmed


def blocker(step, ctx=None) -> str | None:
    """Why ``step`` cannot run with ``ctx``, or None when it can (at least in part)."""
    ctx = ctx or VideoContext()
    if step.tool in mc.CLOUD_VIDEO_TOOLS and ctx.kie is None:
        return 'нужен ключ Kie.ai: «Ключи API и расходы» → Kie.ai'
    if step.tool == 'video_subtitles' and ctx.transcriber is None:
        return 'нужен пакет faster-whisper для распознавания речи'
    if step.tool == 'video_join' and len(ctx.clips) < 2:
        return 'положите на монтажную шкалу или выберите в исходниках хотя бы два ролика'
    if (step.tool == 'video_color' and step.use_reference and not ctx.reference
            and not any(step.adjustments().values())):
        return 'перетащите фото-эталон в область «Эталон»'
    return None


def executable(step, ctx=None) -> bool:
    return step.tool in mc.VIDEO_TOOLS and blocker(step, ctx) is None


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


def aspect_size(width, height, aspect):
    """Размер кадра после обрезки под ``aspect`` (как crop_filter), чётные стороны."""
    if not aspect:
        return width // 2 * 2, height // 2 * 2
    a, b = (int(x) for x in aspect.split(':'))
    w, h = min(width, height * a / b), min(height, width * b / a)
    return int(w) // 2 * 2, int(h) // 2 * 2


def geometry(source, steps, *, run=subprocess.run, which=shutil.which):
    """(ширина, высота, длительность) итогового кадра: после обрезки по времени, кадрирования и скорости."""
    info = vx.probe(source, run=run, which=which)
    start, end = _trim(steps)
    length = max(0.1, (end if end is not None else (info.duration or 0.0)) - start)
    speed = next((s.speed for s in steps if s.tool == 'video_speed' and s.speed), 1.0)
    aspect = next((s.aspect for s in steps if s.tool in ('video_reframe', 'video_crop') and s.aspect), '')
    width, height = aspect_size(info.width, info.height, aspect)
    return width, height, length / speed, length


def reframe_filter(aspect, pan_x) -> str:
    a, b = (int(x) for x in aspect.split(':'))
    return (f"crop=w=min(iw\\,ih*{a}/{b}):h=min(ih\\,iw*{b}/{a}):x='(iw-ow)*({pan_x})':y=(ih-oh)/2,"
            'scale=w=trunc(iw/2)*2:h=trunc(ih/2)*2,setsar=1')


def effect_chain(steps, size, duration) -> list:
    """Фильтры эффектов 1.5 по готовому кадру (после кадрирования и скорости)."""
    import video_effects as fx
    effects = [[s.effect, s.amount or fx.EFFECTS[s.effect][1]] for s in steps if s.tool == 'video_effect']
    if not effects:
        return []
    width, height = size
    out = []
    zoom = fx.zoom_effect(effects, duration)
    if zoom:
        z0, z1 = zoom
        out += ['fps=30', f"zoompan=z='{_num(z0)}+({_num(z1 - z0)})*min(1,(on/30)/{_num(max(duration, 0.1))})'"
                f":x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={width}x{height}:fps=30", 'setsar=1']
    return out + fx.effect_filters(effects, width, height, duration)


def build_job(source, output, steps, *, nvenc=False, has_audio=True, ctx=None,
              lut=None, subtitles=None, size=None, duration=None, stab=None, pan_x=None) -> VideoJob:
    """``lut`` and ``subtitles`` are bare file names in the folder FFmpeg runs in.

    1.5: ``size`` and ``duration`` of the final frame (for effects), ``stab`` — the vidstab motion file
    (None: deshake), ``pan_x`` — the time expression of the auto-reframe."""
    steps = [s for s in steps if s.tool not in mc.CLOUD_VIDEO_TOOLS]
    if not steps:
        raise VideoToolError('В плане нет шагов обработки видео')
    wrong = [s.tool for s in steps if s.tool not in mc.VIDEO_TOOLS]
    if wrong:
        raise VideoToolError('Шаги не для видео: ' + ', '.join(wrong))
    ready = [s for s in steps if executable(s, ctx)]
    done = [s for s in ready if s.tool != 'video_subtitles' or subtitles]
    skipped = [s for s in steps if s not in done]
    # Sliders of a colour step run even when its reference part cannot.
    skipped += [s for s in done if s.tool == 'video_color' and s.use_reference and not lut]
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
    import video_effects as fx
    stabilize = next((s for s in done if s.tool == 'video_stabilize'), None)
    if stabilize is not None:
        filters.append(fx.stabilize_filter(stabilize.amount or 15, stab))
    reframe = next((s for s in done if s.tool == 'video_reframe'), None)
    if reframe is not None:
        if pan_x is None:
            # Объект не найден: кадр всё равно нужного формата, по центру (просили вертикальный ролик).
            skipped.append(reframe)
            done.remove(reframe)
            filters.append(crop_filter(reframe.aspect or '9:16'))
            reframe = None
        else:
            filters.append(reframe_filter(reframe.aspect or '9:16', pan_x))
    for step in done:
        if step.tool == 'video_crop' and reframe is not None:
            continue            # кадр уже обрезан автокадром
        if step.tool == 'video_crop':
            filters.append(crop_filter(step.aspect))
        elif step.tool == 'video_color':
            if step.use_reference and lut:
                filters.append('lut3d=file=' + lut)
            filters += color_filters(step)
        elif step.tool == 'video_speed':
            filters.append('setpts=PTS/' + _num(step.speed))
            audio += atempo_chain(step.speed)
    voice = next((s for s in done if s.tool == 'video_voice'), None)
    if voice is not None:
        audio += ['aresample=48000'] + fx.voice_filters(voice.voice)
    if any(s.tool == 'video_effect' for s in done):
        if size is None or duration is None:
            for step in [s for s in done if s.tool == 'video_effect']:
                done.remove(step)
                skipped.append(step)
        else:
            filters += effect_chain(done, size, duration)
    if subtitles:
        # After crop and speed: the text sits on the final frame and timeline.
        filters.append(vx.subtitles_filter(subtitles))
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
        proc = run(['ffmpeg', '-hide_banner', '-encoders'], capture_output=True, text=True, encoding='utf-8', errors='replace',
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
                    '-of', 'csv=p=0', str(source)], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30,
                   creationflags=_flags())
    except (OSError, subprocess.SubprocessError):
        return True
    return proc.returncode != 0 or bool((proc.stdout or '').strip())


def _trim(steps):
    trim = next((s for s in steps if s.tool == 'video_trim'), None)
    start = (trim.start or 0.0) if trim else 0.0
    end = trim.end if trim else None
    return start, end


def _speed(steps):
    step = next((s for s in steps if s.tool == 'video_speed'), None)
    return step.speed if step else 1.0


SUBTITLE_LIMIT_S = 600   # speech recognition for subtitles; the video is finished without them after this
FFMPEG_LIMIT_S = 1200    # one FFmpeg pass of a short Instagram clip


def _isolatable(transcriber):
    """A real faster-whisper recogniser (not a test fake) runs in its own process."""
    try:
        import voice_engine as ve
    except ImportError:
        return False
    return isinstance(transcriber, ve.Transcriber) and getattr(transcriber, '_factory', None) is None


def _transcribe_with_limit(transcriber, wav, limit=None):
    """Recognition in a helper thread with a deadline (owner run rc9: the video
    step never finished). A stuck recogniser no longer holds the whole edit:
    the video is produced without subtitles and the owner is told why."""
    import threading
    limit = SUBTITLE_LIMIT_S if limit is None else limit
    if _isolatable(transcriber):
        import subtitle_recognition as sr
        try:
            transcriber._resolve()
            segments = sr.recognise(wav, transcriber.model_name, transcriber.device, limit=limit)
        except (RuntimeError, OSError, ValueError) as exc:
            raise vx.VideoExtraError(str(exc) + '; видео собрано без субтитров') from exc
        return vx.cues_from_segments(segments)
    box = {}

    def work():
        try:
            box['cues'] = vx.transcribe(transcriber, wav)
        except BaseException as exc:  # handed back to the caller below
            box['error'] = exc
    thread = threading.Thread(target=work, name='subtitle-recognition', daemon=True)
    thread.start()
    thread.join(limit)
    if thread.is_alive():
        raise vx.VideoExtraError(f'распознавание речи не уложилось в {int(limit // 60)} мин; '
                                 'видео собрано без субтитров')
    if 'error' in box:
        error = box['error']
        if isinstance(error, vx.VideoExtraError):
            raise error
        raise vx.VideoExtraError('распознавание речи не удалось: ' + str(error)) from error
    return box.get('cues') or []


def _make_subtitles(base, work, srt_copy, steps, ctx, notes, run):
    """Recognise speech of the fragment and write ``subs.srt``. Returns its name or None."""
    start, end = _trim(steps)
    try:
        wav = work / 'speech.wav'
        if not vx.extract_audio(base, wav, start=start, length=None if end is None else end - start, run=run):
            notes.append('Субтитры: в этом отрезке видео нет звука')
            return None
        cues = _transcribe_with_limit(ctx.transcriber, wav)
    except vx.VideoExtraError as exc:
        notes.append('Субтитры: ' + str(exc))
        return None
    if not cues:
        notes.append('Субтитры: речь в видео не найдена')
        return None
    text = vx.to_srt(cues, speed=_speed(steps))
    (work / 'subs.srt').write_text(text, encoding='utf-8')
    srt_copy.write_text(text, encoding='utf-8')
    notes.append('Текст субтитров сохранён рядом с видео: ' + srt_copy.name
                 + '. Его можно поправить или загрузить в соцсеть отдельно.')
    return 'subs.srt'


def _quote_for(step, ctx):
    return next((q for q in ctx.quotes if q.step is step), None)


def _upscale(source, step, quote, output, ctx, run, notify, notes, done, skipped):
    """Raise the resolution; on failure the owner still gets the video as it is."""
    try:
        va.upscale(source, step, output, approved_usd=quote.usd, client=ctx.kie, run=run, notify=notify)
        done.append(step)
    except (va.VideoAIError, OSError) as exc:
        notes.append('Разрешение не повышено: ' + str(exc) + '. Сохранено видео в исходном разрешении.')
        skipped.append(step)
        if Path(output).exists():
            Path(output).unlink()
        va.copy_result(source, output)


def _prepare_15(base, steps, work, start, end, run, which, notify, notes) -> dict:
    """Размер кадра для эффектов, файл движений для стабилизации, путь кадра для автокадра."""
    tools = {s.tool for s in steps}
    extra = {}
    if not tools & {'video_effect', 'video_stabilize', 'video_reframe'}:
        return extra
    import video_effects as fx
    try:
        width, height, duration, length = geometry(base, steps, run=run, which=which)
    except vx.VideoExtraError as exc:
        notes.append('Эффекты: ' + str(exc))
        return extra
    extra.update(size=(width, height), duration=duration)
    if 'video_stabilize' in tools and fx.has_filter('vidstabdetect'):
        notify('Анализирую дрожание камеры…')
        proc = run(fx.stabilize_detect_args(base, start, start + length, 'stab.trf'), cwd=str(work),
                   capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=FFMPEG_LIMIT_S,
                   creationflags=_flags())
        if proc.returncode == 0 and (Path(work) / 'stab.trf').is_file():
            extra['stab'] = 'stab.trf'
        else:
            notes.append('Стабилизация: подробный анализ не удался, применена простая (deshake).')
    if 'video_reframe' in tools:
        notify('Ищу главный объект в кадре…')
        try:
            points = fx.reframe_points(base, start, start + length, 1.0, (width, height), run=run)
            extra['pan_x'] = fx.piecewise(points, 't')
        except (ValueError, OSError) as exc:
            notes.append('Автокадр не выполнен, кадр обрезан по центру: ' + str(exc))
    return extra


def run_plan(source, output, steps, *, ctx=None, run=subprocess.run, which=shutil.which,
             notify=None):
    """Execute the plan into ``output``. Returns (path, done, skipped, notes).

    ``notes`` are sentences for the owner found during the run (no speech, a
    failed colour match, where the subtitle text is); the steps that ``ctx``
    cannot serve at all are told beforehand from ``blocker``.  ``notify`` receives short progress lines.
    """
    ctx = ctx or VideoContext()
    notify = notify or (lambda _text: None)
    steps = list(steps)
    if not which('ffmpeg'):
        raise VideoToolError('FFmpeg не найден. Установите FFmpeg и добавьте его в PATH.')
    source, output = Path(source).resolve(), Path(output).resolve()
    if not source.is_file():
        raise VideoToolError('Исходное видео не найдено')
    if source.suffix.lower() not in VIDEO_EXTENSIONS:
        raise VideoToolError('Это не видеофайл: ' + source.name)
    if output.exists():
        raise FileExistsError(str(output))
    if output.resolve() == source.resolve():
        raise VideoToolError('Результат не может заменить исходник')
    notes = []
    output.parent.mkdir(parents=True, exist_ok=True)
    srt_copy = output.with_suffix('.srt')
    nvenc = has_nvenc(run)
    try:
        with tempfile.TemporaryDirectory(prefix='ai_smm_video_') as tmp:
            work = Path(tmp)
            base = source
            if any(s.tool == 'video_join' for s in steps) and executable(
                    next(s for s in steps if s.tool == 'video_join'), ctx):
                notify('Склеиваю ролики…')
                try:
                    base = vx.join_clips(ctx.clips, work / 'joined.mp4', nvenc=nvenc, run=run, which=which)
                except vx.VideoExtraError as exc:
                    raise VideoToolError(str(exc)) from exc
            cloud_done, cloud_skipped = [], []
            for index, step in enumerate(s for s in steps if s.tool == 'video_generative'):
                quote = _quote_for(step, ctx)
                if quote is None or not executable(step, ctx):
                    cloud_skipped.append(step)
                    continue
                folder = work / f'ai{index}'
                folder.mkdir()
                try:
                    base = va.generative_edit(base, step, folder, approved_usd=quote.usd, client=ctx.kie,
                                              run=run, notify=notify, nvenc=nvenc)
                    cloud_done.append(step)
                except (va.VideoAIError, OSError) as exc:
                    notes.append('ИИ-правка видео не выполнена: ' + str(exc))
                    cloud_skipped.append(step)
            local = [s for s in steps if s.tool not in mc.CLOUD_VIDEO_TOOLS]
            lift = next((s for s in steps if s.tool == 'video_upscale'), None)
            lift_quote = _quote_for(lift, ctx) if lift is not None and executable(lift, ctx) else None
            if lift is not None and lift_quote is None:
                cloud_skipped.append(lift)
            target = work / 'local.mp4' if lift_quote is not None else output
            if not any(executable(s, ctx) for s in local):
                if base == source and lift_quote is None:
                    raise VideoToolError('Ни один шаг обработки не выполнен')
                if lift_quote is None:
                    va.copy_result(base, output)
                    return output, cloud_done, cloud_skipped + local, notes
                _upscale(base, lift, lift_quote, output, ctx, run, notify, notes, cloud_done, cloud_skipped)
                return output, cloud_done, cloud_skipped + local, notes
            steps, final_output, output = local, output, target
            start, end = _trim(steps)
            audio = has_audio_stream(base, run, which)
            lut = subtitles = None
            color = next((s for s in steps if s.tool == 'video_color' and s.use_reference), None)
            if color is not None and ctx.reference:
                notify('Подбираю цвет под эталон…')
                try:
                    lut = vx.reference_lut(base, ctx.reference, work, start=start, end=end,
                                           run=run, which=which).name
                except vx.VideoExtraError as exc:
                    notes.append('Цвет по эталону: ' + str(exc))
            if any(s.tool == 'video_subtitles' for s in steps) and ctx.transcriber is not None:
                if not audio:
                    notes.append('Субтитры: в видео нет звука')
                else:
                    notify('Распознаю речь для субтитров. Это может занять несколько минут.')
                    subtitles = _make_subtitles(base, work, srt_copy, steps, ctx, notes, run)
            extra = _prepare_15(base, steps, work, start, end, run, which, notify, notes)
            notify('Собираю итоговое видео…')
            job = build_job(base, output, steps, nvenc=nvenc, has_audio=audio, ctx=ctx,
                            lut=lut, subtitles=subtitles, **extra)
            proc = run(job.args, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=FFMPEG_LIMIT_S,
                       creationflags=_flags(), cwd=str(work))
            if proc.returncode and nvenc:
                job = build_job(base, output, steps, nvenc=False, has_audio=audio, ctx=ctx,
                                lut=lut, subtitles=subtitles, **extra)
                proc = run(job.args, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=FFMPEG_LIMIT_S,
                           creationflags=_flags(), cwd=str(work))
            if proc.returncode or not output.is_file() or output.stat().st_size == 0:
                raise VideoToolError('FFmpeg не смог обработать видео: ' + (proc.stderr or '')[-1500:])
            if output != final_output:
                output = final_output
                _upscale(target, lift, lift_quote, output, ctx, run, notify, notes, cloud_done, cloud_skipped)
            job.done[:0] = cloud_done
            job.skipped[:0] = cloud_skipped
    except BaseException:
        output = locals().get('final_output', output)
        for path in (output, srt_copy):
            try:
                path.unlink()
            except OSError:
                pass
        raise
    return output, job.done, job.skipped, notes
