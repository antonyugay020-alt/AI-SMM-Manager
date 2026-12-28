"""1.2-rc12: fixes from the whole-code review of 28.12.2026 (one test per reported defect)."""
import inspect
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import dialogue_runtime as dr  # noqa: E402
import execution_time_budget as etb  # noqa: E402
import local_chat as lc  # noqa: E402
import task_extraction as te  # noqa: E402
import video_project as vp  # noqa: E402
import video_render as vr  # noqa: E402
from ollama_resilience import StructuredResponseError  # noqa: E402
from test_stage8_media_commands import decision, snapshot  # noqa: E402

HAS_FFMPEG = bool(shutil.which('ffmpeg') and shutil.which('ffprobe'))


class ColdChatModelGetsItsLoadTime(unittest.TestCase):
    def test_budget_grows_by_the_load_time(self):
        plain = etb.worker_budget('dialogue')
        cold = etb.worker_budget('dialogue', 420)
        self.assertEqual(plain['seconds'], 180)
        self.assertEqual(plain['max_call_seconds'], 180)
        self.assertEqual(cold['seconds'], 600)
        self.assertEqual(cold['max_call_seconds'], 600)

    def test_only_a_local_model_that_is_not_in_memory(self):
        with mock.patch.object(lc, 'is_loaded', return_value=False):
            self.assertEqual(lc.cold_start_seconds(lc.DEFAULT_MODEL), lc.COLD_EXTRA_TIMEOUT)
            self.assertEqual(lc.cold_start_seconds('openai/gpt-5'), 0)
        with mock.patch.object(lc, 'is_loaded', return_value=True):
            self.assertEqual(lc.cold_start_seconds(lc.DEFAULT_MODEL), 0)

    def test_dialogue_worker_uses_it(self):
        import app
        src = inspect.getsource(app.DialogueWorker.run)
        self.assertIn("worker_model_budget('dialogue',cold_start_seconds(central))", src)


class TaskFallbackIsSafe(unittest.TestCase):
    def test_no_fallback_after_a_failed_transition_and_errors_are_reported(self):
        import app
        src = inspect.getsource(app.Studio._apply_dialogue_finished)
        handler = src.index("self._dialogue_error='Не удалось подтвердить состояние задания: '")
        self.assertIn('fallback_task=None', src[handler:handler + 300])
        save = src.index('self.assistant.save_task_without_model(intake_pid,intake_turn,fallback_task)')
        self.assertIn('try:', src[save - 60:save])
        self.assertIn("self.task_failed('Задача не сохранена: '", src[save:save + 300])


class CutOffAnswerBecomesAQuestion(unittest.TestCase):
    def test_room_for_a_long_reply(self):
        self.assertGreaterEqual(dr.DIALOGUE_NUM_PREDICT, 4096)

    def test_broken_json_twice_asks_the_owner(self):
        def cut(payload, **kw):
            raise StructuredResponseError('AI: понимание диалога', 'JSON обрезан', '{"operation": "respond", "reply": "Сов')
        with mock.patch('central_dialogue_transport.request_central_dialogue', side_effect=cut):
            plan = dr.understand_dialogue('Дай подробные советы, как вести аптеку', snapshot('clip.mp4'), model='m')
        self.assertEqual(plan.action['operation'], 'clarify')
        self.assertEqual(plan.normalizations[-1]['basis'], 'invalid_plan_asks_user')

    def test_one_cut_answer_then_a_good_one(self):
        good = decision('respond', reply='Вот советы: публикуйте регулярно.')
        calls = []

        def answer(payload, **kw):
            calls.append(1)
            if len(calls) == 1:
                raise StructuredResponseError('AI', 'JSON обрезан', '{"operation": "res')
            return {'message': {'content': json.dumps(good, ensure_ascii=False)}}
        with mock.patch('central_dialogue_transport.request_central_dialogue', side_effect=answer):
            plan = dr.understand_dialogue('Дай советы', snapshot('clip.mp4'), model='m')
        self.assertEqual(plan.action['operation'], 'respond')


class DocumentNamedAsBasis(unittest.TestCase):
    def test_one_document_with_the_other_as_its_basis(self):
        for words, kind in (('Сделай контент-план на неделю по нашей стратегии', 'calendar'),
                            ('Напиши контент-план, опираясь на стратегию проекта', 'calendar'),
                            ('Обнови стратегию с учётом контент-плана', 'strategy')):
            self.assertFalse(te.asks_for_bundle(words), words)
            self.assertTrue(te.names_one_document(words), words)
            self.assertEqual(te.single_document_kind(words, 'bundle'), kind, words)

    def test_a_real_bundle_is_still_a_bundle(self):
        for words in ('Сделай стратегию и контент-план на месяц', 'Подготовь комплект документов',
                      'Нужны стратегия, а также контент-план на две недели'):
            self.assertTrue(te.asks_for_bundle(words), words)
            self.assertFalse(te.names_one_document(words), words)


class MusicLength(unittest.TestCase):
    def test_empty_timeline_gets_the_track_or_ten_seconds(self):
        p = vp.VideoProject()
        self.assertEqual(p.add_music('m.mp3').duration, 10.0)
        self.assertEqual(p.add_music('m.mp3', source_duration=42.5).duration, 42.5)

    def test_up_to_the_end_of_the_video_but_not_longer_than_the_track(self):
        p = vp.VideoProject()
        p.add_clip('a.mp4', duration=20.0)
        self.assertEqual(p.add_music('m.mp3', start=5).duration, 15.0)
        self.assertEqual(p.add_music('m.mp3', start=5, source_duration=6.0).duration, 6.0)
        self.assertEqual(p.add_music('m.mp3', start=30, source_duration=8.0).duration, 8.0)


@unittest.skipUnless(HAS_FFMPEG, 'FFmpeg не установлен')
class SilentOverlayWithVolume(unittest.TestCase):
    def test_export_does_not_ask_for_missing_sound(self):
        run = lambda *a: subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', *a], check=True)
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            run('-f', 'lavfi', '-i', 'testsrc=size=320x180:rate=25', '-t', '2', '-c:v', 'libx264', str(d / 'mute.mp4'))
            p = vp.VideoProject(aspect='16:9')
            p.add_clip(str(d / 'mute.mp4'), duration=2.0, has_audio=False)
            ov = p.add_overlay(str(d / 'mute.mp4'), 0.0, 1.5, volume=0.5)
            self.assertIsNone(ov.has_audio)  # an old montage file: checked at render time
            out = vr.render(p, d / 'out.mp4', preview=True)
            self.assertTrue(out.is_file())
            self.assertFalse(ov.has_audio)


from PySide6.QtWidgets import QApplication  # noqa: E402

qapp = QApplication.instance() or QApplication([])


class EditorWindow(unittest.TestCase):
    def setUp(self):
        import video_editor_ui as ve
        self.ve = ve
        self.tmp = tempfile.TemporaryDirectory()
        self.editor = ve.VideoEditorWidget(None)

    def tearDown(self):
        self.editor.deleteLater()
        self.tmp.cleanup()

    def test_each_preview_goes_to_a_new_file_and_the_player_lets_go(self):
        ed = self.editor
        ed.project.add_clip('c.jpg')
        released, targets = [], []

        class Player:
            def stop(self):
                released.append('stop')

            def setSource(self, url):
                released.append(url.isEmpty())

            def playbackState(self):
                return None

            class PlaybackState:
                PlayingState = 'playing'
        ed.player = Player()
        ed.run_job = lambda work, done, title: targets.append(work)
        ed.preview_file = str(Path(self.tmp.name) / 'old.mp4')
        ed.play()
        ed.preview_stamp = 'other'
        ed.play()
        self.assertEqual(released, ['stop', True, 'stop', True])
        src = inspect.getsource(self.ve.VideoEditorWidget.play)
        self.assertIn('uuid4().hex', src)

    def test_subtitles_for_another_project_are_dropped(self):
        ed = self.editor
        ed.studio = object()
        ed.project.add_clip('c.jpg')
        ed.project_id = 'A'
        jobs = []
        ed.run_job = lambda work, done, title: jobs.append(done)
        with mock.patch('video_edit_worker.speech_transcriber', return_value=object()):
            ed.recognise_subtitles()
        ed.project_id = 'B'
        jobs[0]([vp.Cue(0.0, 1.0, 'фраза проекта А')])
        self.assertEqual(ed.project.cues, [])
        self.assertIn('другой проект', ed.message.text())

    def test_editor_export_is_not_tied_to_a_chat_turn(self):
        src = inspect.getsource(self.ve.VideoEditorWidget.export)
        self.assertIn('from_editor=True', src)


class VideoDoneFromEditor(unittest.TestCase):
    def test_a_running_chat_photo_job_does_not_reject_the_export(self):
        import app
        published, accepted = [], []

        class Core:
            def publish_result(self, pid, kind, path, **kw):
                published.append(kw)

        class Fake:
            current_project = 'other'
            core = Core()
            _semantic_media_identity = ('p1', 'turn', 'image_edit')
            _semantic_media_publication = app.Studio._semantic_media_publication

            def _semantic_media_accepted(self, *a):
                accepted.append(a)

            def statusBar(self):
                raise AssertionError('the export must not be rejected')
        fake = Fake()
        app.Studio.video_done(fake, 'x.mp4', project_id='p1', from_editor=True)
        self.assertEqual(published, [{'active_project_id': 'p1'}])
        self.assertEqual(accepted, [])
        self.assertEqual(fake._semantic_media_identity, ('p1', 'turn', 'image_edit'))


if __name__ == '__main__':
    unittest.main()
