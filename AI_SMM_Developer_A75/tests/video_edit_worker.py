"""Stage 8: Qt side of the local video edit (``video_tools.run_plan``).

``start_video_edit`` is the one entry point for Studio: it checks the selected
video and FFmpeg, tells the owner the whole plan (including the steps the
engine does not perform yet), and starts the worker.  The result goes through
Studio's existing ``video_done`` path, so ownership and publication stay the
same as for the stage-1 trim.
"""
from __future__ import annotations

import shutil
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QThread, Signal

import media_commands as mc
import video_tools as vt


class VideoEditWorker(QThread):
    done = Signal(str)
    failed = Signal(str)

    def __init__(self, source, output, steps):
        super().__init__()
        self.source, self.output, self.steps = source, output, list(steps)
        self.skipped = []

    def run(self):
        try:
            path, _done, skipped = vt.run_plan(self.source, self.output, self.steps)
            self.skipped = [mc.describe_step(step) for step in skipped]
            self.done.emit(str(path))
        except Exception as exc:
            self.failed.emit(str(exc))


def plan_message(plan) -> str:
    lines = ['План обработки видео:', mc.describe_plan(plan.steps)]
    later = [mc.describe_step(s) for s in plan.steps if not vt.executable(s)]
    later += ['подгонка цвета под эталон' for s in plan.steps
              if s.tool == 'video_color' and s.use_reference and vt.executable(s)]
    if later:
        lines.append('Пока не выполняю: ' + '; '.join(later) + '. Это следующая часть этапа 8.')
    if plan.unparsed:
        lines.append('Не понял часть просьбы: «' + '», «'.join(plan.unparsed) + '». Уточните её отдельно.')
    return '\n'.join(lines)


def start_video_edit(studio, steps, instruction=''):
    """Start the worker for the current project, or explain why not. Returns the worker or None."""
    source = getattr(getattr(studio, 'source', None), 'path', None)
    project_id = studio.current_project
    if not project_id or not source or Path(source).suffix.lower() not in vt.VIDEO_EXTENSIONS:
        studio.append_chat('AI-менеджер', 'Для обработки выберите видеофайл как исходник.')
        return None
    if not shutil.which('ffmpeg'):
        studio.append_chat('AI-менеджер', 'Для обработки видео нужен бесплатный FFmpeg. Он не установлен '
                           'или не найден в PATH. Автоматически ничего не скачиваю.')
        return None
    try:
        plan = mc.plan_for(instruction, 'video', steps)
    except ValueError as exc:
        studio.append_chat('AI-менеджер', 'План обработки видео не принят: ' + str(exc))
        return None
    if not plan.steps:
        studio.append_chat('AI-менеджер', 'Не понял, что сделать с видео. Опишите обрезку, формат кадра, '
                           'цвет или скорость.')
        return None
    studio.append_chat('AI-менеджер', plan_message(plan))
    if not any(vt.executable(s) for s in plan.steps):
        return None
    output = studio.core.workspace(project_id) / 'processed' / (uuid4().hex + '.mp4')
    worker = VideoEditWorker(source, output, plan.steps)
    worker.done.connect(lambda path, pid=project_id: studio.video_done(path, project_id=pid))
    worker.failed.connect(lambda err: studio.append_chat('Ошибка обработки видео', err))
    worker.finished.connect(studio.video_finished)
    worker.start()
    studio.append_chat('AI-менеджер', 'Обрабатываю видео локально. Исходник не изменяется.')
    return worker
