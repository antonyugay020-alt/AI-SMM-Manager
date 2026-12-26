"""rc8: fixes from the owner's rc7 self-test run on the RTX 2080 PC."""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import dialogue_runtime as dr
import document_model as dm
import media_commands as mc
import publication_package as pk
import publication_posts as pp
import text_providers as tp
from provider_errors import ProviderHTTPError

HERE = Path(__file__).resolve().parent

PLAN = """План запуска. Старт — день 1.

| Этап | Срок | Цель |
|---|---|---|
| 1. Подготовка профиля | Дни 1–3 | Оформить аккаунт |
| 2. Контент-банк | Дни 4–7 | Собрать материалы |
| 3. Запуск | Неделя 2 | Первые публикации |
"""

CALENDAR = """Контент-план на неделю. День 1 — завтра.

| День | Рубрика | Формат | Тема |
|---|---|---|---|
| День 1 (завтра) | Знакомство | Карусель | Кто мы |
| День 2 | Фармацевт | Reels | Что спросить у фармацевта |

1. День 1 (завтра). Рубрика «Знакомство». Формат: карусель.
Подпись: «Здравствуйте! Мы — аптека рядом с домом, у нас бесплатная консультация.»
CTA: «Сохраните пост.»
Хэштеги: #здоровьерядом #аптеканарайоне

2. День 2. Рубрика «Фармацевт». Формат: Reels.
Подпись: «Что можно спросить у фармацевта? Как хранить лекарства дома и многое другое.»
Призыв к действию: «Приходите на консультацию.»
Хэштеги: #здоровьерядом #фармацевт
"""


class KieOutageTest(unittest.TestCase):
    def _run(self, keys, outcomes, environ=None):
        calls = []

        def fake(provider, model_id, messages, timeout, api_key, temperature, response_format=None, route='direct'):
            calls.append((route, api_key))
            result = outcomes[len(calls) - 1]
            if isinstance(result, Exception):
                raise result
            return result, {}
        with mock.patch.object(tp, '_chat_request', fake), \
                mock.patch.object(tp, '_kie_backup_model', lambda *a, **k: None), \
                mock.patch('claude_route._key', lambda provider, environ=None: keys.get(provider, '')), \
                mock.patch.object(tp.time, 'sleep') as sleep:
            text = tp.call_text('anthropic/claude-sonnet-5-5', [{'role': 'user', 'content': 'x'}],
                                environ={} if environ is None else environ)
        return text, calls, sleep

    def test_direct_key_takes_over_at_once(self):
        text, calls, sleep = self._run({'kie': 'K', 'anthropic': 'A'},
                                       [ProviderHTTPError('anthropic API', 500), 'готово'],
                                       environ={'AI_SMM_ALLOW_DIRECT_FALLBACK': '1'})
        self.assertEqual(text['message']['content'], 'готово')
        self.assertEqual(calls, [('kie', 'K'), ('direct', 'A')])
        sleep.assert_not_called()

    def test_direct_key_without_consent_stays_on_kie(self):
        # 26.12.2026: a saved Anthropic key alone is not consent; Kie retries after a pause.
        text, calls, sleep = self._run({'kie': 'K', 'anthropic': 'A'},
                                       [ProviderHTTPError('anthropic API', 500), 'готово'])
        self.assertEqual(calls, [('kie', 'K'), ('kie', 'K')])
        sleep.assert_called_once_with(tp.KIE_OUTAGE_PAUSE)

    def test_kie_only_retries_after_pause(self):
        text, calls, sleep = self._run({'kie': 'K'}, [ProviderHTTPError('anthropic API', 503), 'ок'])
        self.assertEqual(calls, [('kie', 'K'), ('kie', 'K')])
        sleep.assert_called_once_with(tp.KIE_OUTAGE_PAUSE)

    def test_client_errors_are_not_retried(self):
        with self.assertRaises(ProviderHTTPError):
            self._run({'kie': 'K', 'anthropic': 'A'}, [ProviderHTTPError('anthropic API', 401)])


class VideoPlanTest(unittest.TestCase):
    REQUEST = 'Сделай это видео 9:16, обрежь первую секунду и добавь субтитры'

    def test_incomplete_model_step_falls_back_to_reading_the_request(self):
        notes = []
        steps = dr.validate_media_steps('video_edit', [{'tool': 'video_crop'}, {'tool': 'video_subtitles'}], notes)
        self.assertEqual(steps, [])
        self.assertIn('invalid_media_steps_dropped', notes[0]['basis'])
        plan = mc.plan_for(self.REQUEST, 'video', steps)
        self.assertEqual([(s.tool, s.aspect, s.start) for s in plan.steps],
                         [('video_crop', '9:16', None), ('video_trim', '', 1.0), ('video_subtitles', '', None)])

    def test_word_form_trims(self):
        self.assertEqual(mc.plan_for('убери первые две секунды', 'video').steps[0].start, 2.0)
        self.assertEqual(mc.plan_for('обрежь первую секунду', 'video').steps[0].start, 1.0)
        self.assertEqual(mc.plan_for('обрежь последние 2 секунды', 'video').steps, [])

    def test_valid_steps_still_pass(self):
        steps = dr.validate_media_steps('video_edit', [{'tool': 'video_crop', 'aspect': '9:16'}], [])
        self.assertEqual(steps[0]['aspect'], '9:16')


class RelativeTermsTest(unittest.TestCase):
    def test_gantt_reads_days_and_weeks(self):
        bars = dm.gantt(PLAN)
        self.assertEqual(len(bars), 3)
        self.assertEqual((bars[0].end - bars[0].start).days, 2)
        self.assertEqual((bars[2].end - bars[2].start).days, 6)
        self.assertEqual((bars[1].start - bars[0].start).days, 3)

    def test_parse_relative(self):
        day1 = date(2026, 12, 22)
        self.assertEqual(dm.parse_relative('Дни 1–3', day1), (day1, date(2026, 12, 24)))
        self.assertEqual(dm.parse_relative('1–2 недели', day1), (day1, date(2027, 1, 4)))
        self.assertEqual(dm.parse_relative('01.12–15.12', day1), (None, None))


class ContentPlanDetailsTest(unittest.TestCase):
    def test_captions_cta_tags_and_days_come_from_blocks(self):
        posts = pp.read_posts('d', CALENDAR, start=date(2026, 12, 28), day_one=date(2026, 12, 22))
        self.assertEqual([p.day for p in posts], [date(2026, 12, 22), date(2026, 12, 23)])
        self.assertTrue(posts[0].caption.startswith('Здравствуйте!'))
        self.assertEqual(posts[1].cta, 'Приходите на консультацию.')
        self.assertEqual(posts[1].hashtags, ['#здоровьерядом', '#фармацевт'])

    def test_table_cells_win_over_blocks(self):
        text = CALENDAR.replace('| День | Рубрика | Формат | Тема |\n|---|---|---|---|',
                                '| День | Рубрика | Формат | Тема | Подпись |\n|---|---|---|---|---|')
        text = text.replace('| Кто мы |', '| Кто мы | Своя подпись из таблицы |')
        text = text.replace('| Что спросить у фармацевта |', '| Что спросить у фармацевта | |')
        posts = pp.read_posts('d', text, day_one=date(2026, 12, 22))
        self.assertEqual(posts[0].caption, 'Своя подпись из таблицы')
        self.assertTrue(posts[1].caption.startswith('Что можно спросить'))


class PackagePathTest(unittest.TestCase):
    def test_long_is_a_no_op_off_windows(self):
        if os.name == 'nt':
            self.skipTest('Windows adds the prefix')
        self.assertEqual(pk._long('/a/b'), Path('/a/b'))

    def test_wrong_kind_steps_are_still_refused(self):
        with self.assertRaises(ValueError):
            dr.validate_media_steps('video_edit', [{'tool': 'photo_color', 'warmth': 10}], [])
        with self.assertRaises(ValueError):
            dr.validate_media_steps('image_edit', [{'tool': 'video_crop', 'aspect': '9:16'}], [])

    def test_deep_folder_builds(self):
        with tempfile.TemporaryDirectory() as tmp:
            deep = Path(tmp, *(['папка-проекта-длинная'] * 6))
            posts = pp.read_posts('d', CALENDAR, day_one=date(2026, 12, 22))
            receipt = pk.build(deep, posts, {}, project_name='Аптека', plan_title='Контент-план — Аптека')
            self.assertTrue(pk._long(receipt['index']).is_file())


GUI_SCRIPT = textwrap.dedent(r'''
import faulthandler, json, time
faulthandler.dump_traceback_later(200, exit=True)
from PySide6.QtWidgets import QApplication, QMessageBox
QMessageBox.warning = staticmethod(lambda *a, **k: None)
QMessageBox.information = staticmethod(lambda *a, **k: None)
import app as appmod
qapp = QApplication.instance() or QApplication([])
def pump(n=8):
    for _ in range(n): qapp.processEvents(); time.sleep(0.02)
studio = appmod.Studio(); studio.show(); pump()
pid = studio.core.projects.create(appmod.storage_base(), 'Аптека', 'Аптека', 'Сеть аптек', appmod.now())
studio.refresh_projects(pid); pump()
from uuid import uuid4
noop = lambda *a, **k: None
ids = [uuid4().hex, uuid4().hex]
studio.core.create_document(noop, project_id=pid, document_id=ids[0], kind='strategy',
                            title='Стратегия', content='Стратегия: исходный текст', created_at=appmod.now())
studio.core.create_document(noop, project_id=pid, document_id=ids[1], kind='plans',
                            title='План', content='План: исходный текст', created_at=appmod.now())
studio.show_section('strategy'); pump(10)
studio.open_document(studio.document_ids.index(ids[0])); pump(5)
before = studio.document_editor.toPlainText()
ok = studio.save_manager_document(doc_id_override=ids[0], title_override=None,
                                  content_override=before + '\n\nПРАВКА ВЛАДЕЛЬЦА\n')
pump(5)
editor = studio.document_editor.toPlainText()
studio.show_section('plans'); pump(10)
row = studio.db.execute('SELECT title,content FROM manager_documents WHERE id=?', (ids[0],)).fetchone()
print('RESULT ' + json.dumps({'ok': ok, 'editor': editor, 'title': row[0], 'content': row[1]},
                             ensure_ascii=False), flush=True)
''')


class EditorStaysInStepTest(unittest.TestCase):
    def test_saved_edition_is_not_overwritten_when_leaving(self):
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, AI_SMM_TEST_ROOT=home, QT_QPA_PLATFORM='offscreen',
                       AI_SMM_DISABLE_KEYRING='1', ANTHROPIC_API_KEY='', KIE_AI_API_KEY='',
                       OLLAMA_HOST='http://127.0.0.1:9')
            proc = subprocess.run([sys.executable, '-c', GUI_SCRIPT], cwd=str(HERE), env=env,
                                  capture_output=True, text=True, timeout=400)
        line = next((l for l in proc.stdout.splitlines() if l.startswith('RESULT ')), None)
        self.assertIsNotNone(line, f'exit={proc.returncode}\n' + proc.stdout[-2000:] + proc.stderr[-4000:])
        out = json.loads(line[7:])
        self.assertTrue(out['ok'])
        self.assertIn('ПРАВКА ВЛАДЕЛЬЦА', out['editor'])
        self.assertIn('ПРАВКА ВЛАДЕЛЬЦА', out['content'])
        self.assertEqual(out['title'], 'Стратегия')


if __name__ == '__main__':
    unittest.main()


class LocalUnreviewedDraftTest(unittest.TestCase):
    """Owner decision (rc8): local draft without a second reviewer is saved with a remark."""

    def _run(self, model):
        import agent_runtime, generic_text_review, text_workflow
        from review_qualification import ReviewerQualificationUnavailable
        def no_reviewers(*a, **k):
            raise ReviewerQualificationUnavailable('Не найдена независимая модель-рецензент с подтверждёнными контрольными решениями', [])
        draft = 'Стратегия на месяц.\n\n' + 'Рубрики, форматы и частота публикаций. ' * 5
        patches = [
            mock.patch.object(generic_text_review, 'select_reviewer_models', no_reviewers),
            mock.patch.object(agent_runtime, 'route_text_intent', lambda *a, **k: {'action': 'write'}),
            mock.patch.object(agent_runtime, 'write_requested_artifact',
                              lambda *a, **k: {'action': 'write', 'instruction': 'x', 'answer': draft}),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return text_workflow.run_text_task('Сделай короткую стратегию продвижения на месяц', {}, model=model)

    def test_local_author_draft_saved_with_unreviewed_remark(self):
        from review_remarks import can_save_with_remarks, summarize, chat_note
        from unreviewed_local import UNREVIEWED_REMARK
        result = self._run('qwen3:8b')
        self.assertEqual(result['action'], 'write_blocked')
        self.assertTrue(result['unreviewed_local'])
        self.assertTrue(can_save_with_remarks(result['answer'], result['quality_review']))
        remarks = summarize(result['quality_review'])
        self.assertEqual(remarks, [UNREVIEWED_REMARK])
        self.assertIn('без независимой проверки', chat_note(remarks))
        self.assertFalse(result['quality_review']['pass'])

    def test_cloud_author_still_fails_without_reviewers(self):
        with self.assertRaises(ValueError):
            self._run('anthropic/claude-sonnet-5-5')

    def test_local_detection(self):
        from unreviewed_local import is_local_author, reviewer_unavailable
        self.assertTrue(is_local_author('qwen3:8b'))
        self.assertFalse(is_local_author('gemma4:cloud'))
        self.assertFalse(is_local_author('anthropic/claude-sonnet-5-5'))
        self.assertFalse(reviewer_unavailable(ValueError('Сеть недоступна')))


class OutageBackoffTest(unittest.TestCase):
    """rc9: Kie returned HTTP 500 for about 4 minutes; content calls wait it out."""

    def _run(self, outcomes, **kw):
        calls = []

        def fake(provider, model_id, messages, timeout, api_key, temperature, response_format=None, route='direct'):
            calls.append(route)
            result = outcomes[len(calls) - 1]
            if isinstance(result, Exception):
                raise result
            return result, {}
        with mock.patch.object(tp, '_chat_request', fake), \
                mock.patch.object(tp, '_kie_backup_model', lambda *a, **k: None), \
                mock.patch('claude_route._key', lambda provider, environ=None: {'kie': 'K'}.get(provider, '')), \
                mock.patch.object(tp.time, 'sleep') as sleep:
            text = tp.call_text('anthropic/claude-sonnet-5-5', [{'role': 'user', 'content': 'x'}], environ={}, **kw)
        return text, calls, sleep

    def test_long_outage_is_waited_out(self):
        err = lambda: ProviderHTTPError('anthropic API', 500)
        text, calls, sleep = self._run([err(), err(), err(), 'ок'])
        self.assertEqual(text['message']['content'], 'ок')
        self.assertEqual(len(calls), 4)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], list(tp.KIE_OUTAGE_PAUSES))

    def test_gives_up_after_the_schedule(self):
        err = lambda: ProviderHTTPError('anthropic API', 500)
        with self.assertRaises(ProviderHTTPError):
            self._run([err(), err(), err(), err()])

    def test_chat_uses_a_short_schedule(self):
        err = lambda: ProviderHTTPError('anthropic API', 500)
        with self.assertRaises(ProviderHTTPError):
            self._run([err(), err()], outage_pauses=(10.0,))


class LaunchOutageRetryTest(unittest.TestCase):
    def test_outage_step_is_retried_once_then_stops(self):
        import project_launch as L
        from test_rc2_project_launch import FakeStudio
        s = FakeStudio()
        launcher = L.ProjectLauncher(s)
        launcher._start_timer = lambda: None
        launcher.start('p1', L.build_steps(('strategy', 'plans')))
        s.last_task_error = 'anthropic: API HTTP 500 (api_error); запрос не завершён'
        s.finish('failed')
        launcher.poll()
        self.assertTrue(launcher.active)
        self.assertIn('будет повторён', s.chat[-1][1])
        sent = len(s.sent)
        launcher.poll()                      # пауза ещё идёт
        self.assertEqual(len(s.sent), sent)
        launcher.retry_at = 0                # пауза прошла
        launcher.poll()
        self.assertEqual(len(s.sent), sent + 1)
        s.finish('failed')
        launcher.poll()                      # второй сбой того же шага — остановка
        self.assertFalse(launcher.active)

    def test_other_failures_still_stop_at_once(self):
        import project_launch as L
        from test_rc2_project_launch import FakeStudio
        s = FakeStudio()
        launcher = L.ProjectLauncher(s)
        launcher._start_timer = lambda: None
        launcher.start('p1', L.build_steps(('strategy',)))
        s.last_task_error = 'Не задан ключ Claude'
        s.finish('failed')
        launcher.poll()
        self.assertFalse(launcher.active)


class Rc10OwnerRunTest(unittest.TestCase):
    """Owner rc9 run: a paraphrased fiction quote stopped the strategy; the model inverted a trim."""

    def test_model_trim_that_contradicts_the_request_is_corrected(self):
        raw = [{'tool': 'video_crop', 'aspect': '9:16'}, {'tool': 'video_trim', 'start': 0.0, 'end': 1.0},
               {'tool': 'video_subtitles'}]
        plan = mc.plan_for('Сделай это видео 9:16, обрежь первую секунду и добавь субтитры', 'video', raw)
        trim = [s for s in plan.steps if s.tool == 'video_trim'][0]
        self.assertEqual((trim.start, trim.end), (1.0, None))
        keep = mc.plan_for('оставь первые 5 секунд', 'video', [{'tool': 'video_trim', 'start': 0.0, 'end': 5.0}])
        self.assertEqual((keep.steps[0].start, keep.steps[0].end), (0.0, 5.0))

    def test_unbindable_fiction_proposal_is_dropped_not_fatal(self):
        import agent_runtime, generic_text_review, text_workflow
        seen = {}
        draft = 'Стратегия. ' + 'Цели и KPI по месяцам. ' * 6
        proposal = {'mode': 'hypothetical', 'permission_quote': 'цитата, которой нет в задании'}

        def cycle(request, initial, state, **kw):
            seen['contract'] = initial.get('content_contract')
            seen['proposed'] = state.get('proposed_content_contract')
            return {'action': 'write', 'answer': initial['answer']}
        with mock.patch.object(agent_runtime, 'route_text_intent', lambda *a, **k: {'action': 'write'}), \
                mock.patch.object(agent_runtime, 'write_requested_artifact',
                                  lambda *a, **k: {'action': 'write', 'answer': draft, 'content_contract': proposal}), \
                mock.patch.object(generic_text_review, 'select_reviewer_models', lambda *a, **k: (None, [])), \
                mock.patch.object(generic_text_review, 'run_quality_cycle', cycle):
            result = text_workflow.run_text_task('Сделай стратегию на 3 месяца', {}, model='anthropic/claude-sonnet-5-5')
        self.assertEqual(result['action'], 'write')
        self.assertEqual(seen['contract'], {'mode': 'factual'})
        self.assertIsNone(seen['proposed'])


class VideoDeadlineTest(unittest.TestCase):
    """Owner rc9 run: the video step never finished; recognition now has a deadline."""

    def test_stuck_recognition_gives_up_and_the_video_goes_on(self):
        import threading
        import video_tools as vt
        import video_extras as vx
        release = threading.Event()
        with mock.patch.object(vx, 'transcribe', lambda *a, **k: release.wait(5) or []):
            with self.assertRaises(vx.VideoExtraError) as caught:
                vt._transcribe_with_limit(object(), 'x.wav', limit=0.2)
        release.set()
        self.assertIn('без субтитров', str(caught.exception))

    def test_recognition_result_and_errors_pass_through(self):
        import video_tools as vt
        import video_extras as vx
        with mock.patch.object(vx, 'transcribe', lambda *a, **k: ['cue']):
            self.assertEqual(vt._transcribe_with_limit(object(), 'x.wav', limit=5), ['cue'])

        def broken(*a, **k):
            raise RuntimeError('cublas64_12.dll')
        with mock.patch.object(vx, 'transcribe', broken):
            with self.assertRaises(vx.VideoExtraError):
                vt._transcribe_with_limit(object(), 'x.wav', limit=5)

    def test_ffmpeg_pass_has_a_bounded_timeout(self):
        import video_tools as vt
        self.assertLessEqual(vt.FFMPEG_LIMIT_S, 1800)
        self.assertNotIn('timeout=3600', Path(vt.__file__).read_text(encoding='utf-8'))


class IsolatedSubtitlesTest(unittest.TestCase):
    """A native crash of the recogniser on the graphics card must not take the program down."""

    def test_crash_on_cuda_retries_on_cpu(self):
        import subtitle_recognition as sr
        calls = []

        def run(args, **kw):
            calls.append(args[-1])
            if args[-1] == 'cuda':
                return subprocess.CompletedProcess(args, 3221225477, '', 'access violation')
            return subprocess.CompletedProcess(args, 0, json.dumps({'segments': [
                {'start': 0.0, 'end': 1.2, 'text': 'привет', 'words': [{'word': 'привет', 'start': 0.0, 'end': 1.2}]}]}), '')
        segments = sr.recognise('a.wav', 'medium', 'cuda', limit=60, run=run)
        self.assertEqual(calls, ['cuda', 'cpu'])
        self.assertEqual(segments[0].words[0].word, 'привет')

    def test_both_failing_is_an_error_not_a_crash(self):
        import subtitle_recognition as sr
        run = lambda args, **kw: subprocess.CompletedProcess(args, 1, '', 'boom')
        with self.assertRaises(RuntimeError):
            sr.recognise('a.wav', 'small', 'cpu', limit=60, run=run)

    def test_only_real_recognisers_are_isolated(self):
        import video_tools as vt
        import voice_engine as ve
        self.assertTrue(vt._isolatable(ve.Transcriber({'whisper_model': 'small', 'whisper_device': 'cpu'})))
        self.assertFalse(vt._isolatable(ve.Transcriber({}, factory=lambda *a, **k: None)))
        self.assertFalse(vt._isolatable(object()))
