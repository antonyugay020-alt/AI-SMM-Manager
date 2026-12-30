"""Stage 8: Qt side of the local video edit (``video_tools.run_plan``).

``start_video_edit`` is the one entry point for Studio: it checks the selected
video and FFmpeg, gathers what the steps need from the window (the reference
photo, the clips to join, speech recognition), tells the owner the whole plan,
including the steps that cannot run and why, and starts the worker.  The
result goes through Studio's existing ``video_done`` path, so ownership and
publication stay the same as for the stage-1 trim.
"""
from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QThread, Signal

import media_commands as mc
import video_tools as vt


class VideoEditWorker(QThread):
    done = Signal(str)
    failed = Signal(str)
    note = Signal(str)       # sentences for the owner, after ``done``
    progress = Signal(str)   # short lines while the work runs

    def __init__(self, source, output, steps, ctx=None):
        super().__init__()
        self.source, self.output, self.steps = source, output, list(steps)
        self.ctx = ctx or vt.VideoContext()
        self.skipped = []

    def run(self):
        try:
            path, _done, skipped, notes = vt.run_plan(self.source, self.output, self.steps,
                                                      ctx=self.ctx, notify=self.progress.emit)
            self.skipped = [mc.describe_step(step) for step in skipped]
            self.done.emit(str(path))
            for text in notes:
                self.note.emit(text)
        except Exception as exc:
            self.failed.emit(str(exc))


def _video(path) -> bool:
    return bool(path) and Path(path).suffix.lower() in vt.VIDEO_EXTENSIONS and Path(path).is_file()


def clips_for_join(studio, source) -> tuple:
    """The montage timeline in its order; otherwise the selected or all video sources."""
    editor = getattr(studio, 'video_editor', None)
    if editor is not None:
        clips = [str(c) for c in editor.timeline_videos() if _video(c)]
        if len(clips) >= 2:
            return tuple(clips)
    timeline = getattr(studio, 'video_timeline', None)
    if timeline is not None:
        clips = [timeline.item(i).data(_user_role()) for i in range(timeline.count())]
        clips = [str(c) for c in clips if _video(c)]
        if len(clips) >= 2:
            return tuple(clips)
    sources = [str(p) for p in (getattr(studio, 'working_sources', None) or []) if _video(p)]
    listing = getattr(studio, 'source_list', None)
    if listing is not None:
        rows = sorted(listing.row(item) for item in listing.selectedItems())
        picked = [str(studio.working_sources[r]) for r in rows
                  if 0 <= r < len(studio.working_sources) and _video(studio.working_sources[r])]
        if len(picked) >= 2:
            return tuple(picked)
    if len(sources) >= 2:
        return tuple(sources)
    return ()


def _user_role():
    from PySide6.QtCore import Qt
    return Qt.UserRole


def speech_transcriber(studio):
    """The window's recognition model when voice is on, else a new one; None without faster-whisper."""
    voice = getattr(studio, 'voice', None)
    transcriber = getattr(voice, 'transcriber', None)
    if transcriber is not None and getattr(transcriber, '_factory', None) is not None:
        return transcriber
    if importlib.util.find_spec('faster_whisper') is None:
        return None
    if transcriber is not None:
        return transcriber
    import voice_engine as ve
    from voice_ui import _hardware_profile
    return ve.Transcriber(_hardware_profile)


def kie_client():
    """The Kie client when a key is saved, else None (cloud steps are then explained, not run)."""
    try:
        from kie_client import KieClient, KieError
        return KieClient()
    except (ImportError, KieError):
        return None


def video_context(studio, source, steps) -> vt.VideoContext:
    tools = {s.tool for s in steps}
    reference = getattr(getattr(studio, 'reference', None), 'path', None)
    if not reference or not Path(reference).is_file() or Path(reference).resolve() == Path(source).resolve():
        reference = None
    return vt.VideoContext(
        reference=str(reference) if reference else None,
        clips=clips_for_join(studio, source) if 'video_join' in tools else (),
        transcriber=speech_transcriber(studio) if 'video_subtitles' in tools else None,
        kie=kie_client() if tools & set(mc.CLOUD_VIDEO_TOOLS) else None)


def confirm_cloud(studio, source, steps, ctx):
    """Price every paid Kie step and ask the owner once (version 1.1, decision Q32).

    Returns the confirmed quotes, () when the owner declined, or None when the
    plan cannot run (the reason is already in the chat)."""
    import video_ai as va
    cloud = [s for s in steps if s.tool in mc.CLOUD_VIDEO_TOOLS and vt.executable(s, ctx)]
    if not cloud:
        return ()
    if not shutil.which('ffprobe'):
        studio.append_chat('AI-менеджер', 'Для ИИ-правки видео нужен ffprobe из комплекта FFmpeg. ' + FFMPEG_MISSING)
        return None
    try:
        quotes = va.quote(cloud, va.probe(source))
    except (va.VideoAIError, OSError, ValueError) as exc:
        studio.append_chat('AI-менеджер', str(exc))
        return None
    chain = getattr(studio, 'task_chain', None)
    if chain is not None and chain.covers(sum(q.usd for q in quotes)):
        return tuple(quotes)   # 1.3: within the estimate the owner approved for the task chain
    from PySide6.QtWidgets import QMessageBox
    answer = QMessageBox.question(studio, 'Платная обработка видео в Kie.ai', va.confirmation_text(quotes))
    if answer != QMessageBox.StandardButton.Yes:
        studio.append_chat('AI-менеджер', 'Облачная обработка видео отменена, деньги не списаны.')
        return ()
    return tuple(quotes)


def plan_message(plan, ctx=None) -> str:
    lines = ['План обработки видео:', mc.describe_plan(plan.steps)]
    blocked = [mc.describe_step(s) + ' (' + vt.blocker(s, ctx) + ')'
               for s in plan.steps if vt.blocker(s, ctx)]
    partly = [s for s in plan.steps if s.tool == 'video_color' and s.use_reference
              and not (ctx and ctx.reference) and vt.executable(s, ctx)]
    if partly:
        blocked.append('подгонка цвета под эталон (перетащите фото-эталон в область «Эталон»)')
    if blocked:
        lines.append('Не могу выполнить: ' + '; '.join(blocked) + '.')
    if ctx and len(ctx.clips) >= 2 and any(s.tool == 'video_join' for s in plan.steps):
        lines.append('Склеиваю по порядку: ' + ', '.join(Path(c).name for c in ctx.clips) + '.')
    if plan.unparsed:
        lines.append('Не понял часть просьбы: «' + '», «'.join(plan.unparsed) + '». Уточните её отдельно.')
    return '\n'.join(lines)


FFMPEG_MISSING = ('Для обработки видео нужен бесплатный FFmpeg, а он не найден. Установите его один раз: '
                  'откройте PowerShell и выполните  winget install --id Gyan.FFmpeg -e  '
                  'затем закройте и снова запустите программу. Автоматически ничего не скачиваю.')


def start_video_edit(studio, steps, instruction=''):
    """Start the worker for the current project, or explain why not. Returns the worker or None."""
    source = getattr(getattr(studio, 'source', None), 'path', None)
    project_id = studio.current_project
    if not project_id or not source or Path(source).suffix.lower() not in vt.VIDEO_EXTENSIONS:
        studio.append_chat('AI-менеджер', 'Для обработки выберите видеофайл как исходник.')
        return None
    if not shutil.which('ffmpeg'):
        studio.append_chat('AI-менеджер', FFMPEG_MISSING)
        return None
    try:
        plan = mc.plan_for(instruction, 'video', steps)
    except ValueError as exc:
        studio.append_chat('AI-менеджер', 'План обработки видео не принят: ' + str(exc))
        return None
    if not plan.steps:
        studio.append_chat('AI-менеджер', 'Не понял, что сделать с видео. Опишите обрезку, склейку, '
                           'формат кадра, цвет, скорость, субтитры, эффект (ч/б, винтаж, наезд…), голос, '
                           'стабилизацию, автокадр, ИИ-правку отрезка или повышение разрешения.')
        return None
    ctx = video_context(studio, source, plan.steps)
    studio.append_chat('AI-менеджер', plan_message(plan, ctx))
    if not any(vt.executable(s, ctx) for s in plan.steps):
        return None
    quotes = confirm_cloud(studio, source, plan.steps, ctx)
    if quotes is None:
        return None
    ctx.quotes = quotes
    local = [s for s in plan.steps if s.tool not in mc.CLOUD_VIDEO_TOOLS and vt.executable(s, ctx)]
    if not quotes and not local:
        return None
    output = studio.core.workspace(project_id) / 'processed' / (uuid4().hex + '.mp4')
    worker = VideoEditWorker(source, output, plan.steps, ctx)
    worker.done.connect(lambda path, pid=project_id: studio.video_done(path, project_id=pid))
    worker.failed.connect(lambda err: studio.append_chat('Ошибка обработки видео', err))
    worker.note.connect(lambda text, pid=project_id: studio.current_project == pid
                        and studio.append_chat('AI-менеджер', text))
    worker.progress.connect(lambda text: studio.ai_status.setText(text)
                            if getattr(studio, 'ai_status', None) is not None else None)
    # Each stage also goes to the chat, so a slow or stuck stage is visible in the log.
    worker.progress.connect(lambda text, pid=project_id: studio.current_project == pid
                            and studio.append_chat('Система', 'Видео: ' + text))
    worker.finished.connect(studio.video_finished)
    worker.start()
    studio.append_chat('AI-менеджер', ('Обрабатываю видео: платные шаги в Kie.ai, остальное локально. '
                                       if quotes else 'Обрабатываю видео локально. ') + 'Исходник не изменяется.')
    return worker
