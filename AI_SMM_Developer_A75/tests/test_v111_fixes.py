"""Version 1.1.1: release window title, project operation blocked by a running task."""
import ast
import re
import unittest
import unittest.mock
from pathlib import Path
from unittest import mock

A75 = Path(__file__).resolve().parent
APP = Path(__file__).with_name('app.py').read_text(encoding='utf-8')


def method(name):
    tree = ast.parse(APP)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return ast.get_source_segment(APP, node)
    raise AssertionError(name)


class ReleaseTitle(unittest.TestCase):
    def test_candidate_mark_only_for_non_release_builds(self):
        line = next(i for i, l in enumerate(APP.splitlines()) if 'ТЕСТОВЫЙ КАНДИДАТ' in l)
        guard = APP.splitlines()[line - 1]
        self.assertIn("RELEASE_STATUS != 'RELEASE'", guard)
        self.assertIn('from version_info import APP_VERSION, BUILD_LABEL, RELEASE_STATUS', APP)


class ProjectControlStatuses(unittest.TestCase):
    def test_every_status_of_execute_project_control_is_handled(self):
        produced = set(re.findall(r"'status':'(\w+)'", method('execute_project_control')))
        self.assertIn('blocked', produced)
        caller = method('_apply_dialogue_finished')
        accepted = re.search(r"result\.get\('status'\) not in \(([^)]*)\)", caller).group(1)
        self.assertEqual(produced, set(re.findall(r"'(\w+)'", accepted)))

    def test_blocked_turn_is_answered_and_not_marked_done(self):
        caller = method('_apply_dialogue_finished')
        block = caller[caller.index("if status=='blocked':"):]
        block = block[:block.index('return')]
        self.assertIn('_dialogue_reply', block)
        self.assertIn('_fail_dialogue_intake', block)
        self.assertNotIn('_finish_dialogue_intake', block)


if __name__ == '__main__':
    unittest.main()


class OwnDialogueIsNotABusyOperation(unittest.TestCase):
    def test_busy_check_ignores_the_applying_dialogue_turn(self):
        body = method('execute_project_control')
        i = body.index('project_operation_busy(self)')
        self.assertIn('self._dialogue_applying=False', body[:i])
        self.assertIn('self._dialogue_applying=applying', body[i:])


class AddToTasks(unittest.TestCase):
    def test_explicit_request_shows_the_card_for_one_task(self):
        import task_extraction as te
        card = {'tasks': [{'title': 'Снять рилс в пятницу'}], 'requirements': []}
        self.assertTrue(te.card_needs_confirmation(card, 'respond', 'Добавь задачу снять рилс в пятницу без цен.'))
        self.assertTrue(te.card_needs_confirmation(card, 'clarify', 'Запиши в задачи: пост про витамины'))
        self.assertFalse(te.card_needs_confirmation(card, 'respond', 'Как лучше снять рилс?'))
        self.assertFalse(te.card_needs_confirmation({'tasks': [], 'requirements': []}, 'respond', 'добавь задачу'))

    def test_plain_answer_card_saves_selected_tasks(self):
        import assistant_controller as ac
        src = Path(ac.__file__).read_text(encoding='utf-8')
        block = src[src.index('        if not executes:'):src.index('        if choice == RUN:\n            rest')]
        self.assertIn('add_tasks(', block)
        self.assertIn('choice in (RUN, SAVE) and selected', block)


class VoiceSpeed(unittest.TestCase):
    def test_cpu_fallback_uses_small_model_and_times_the_phrase(self):
        import numpy as np
        import voice_engine as ve

        class Model:
            def __init__(self, device):
                self.device = device

            def transcribe(self, *_a, **_k):
                if self.device == 'cuda':
                    raise RuntimeError('cublas64_12.dll is not found')
                return iter([type('S', (), {'text': ' привет '})()]), None
        made = []
        t = ve.Transcriber({'whisper_model': 'medium', 'whisper_device': 'cuda'},
                           factory=lambda name, device, compute_type: made.append((name, device)) or Model(device))
        import cuda_runtime
        with unittest.mock.patch.object(cuda_runtime, 'activate'):
            self.assertEqual(t.transcribe(np.zeros(16000, dtype='float32')), 'привет')
        self.assertEqual(made[-1], ('small', 'cpu'))
        self.assertEqual(t.where(), 'процессор')
        self.assertIsNotNone(t.last_seconds)

    def test_gpu_keeps_profile_model(self):
        import voice_engine as ve
        t = ve.Transcriber({'whisper_model': 'medium', 'whisper_device': 'cuda'},
                           factory=lambda *a, **k: object())
        import cuda_runtime
        with unittest.mock.patch.object(cuda_runtime, 'activate'):
            t.load()
        self.assertEqual((t.model_name, t.where()), ('medium', 'видеокарта'))

    def test_warm_up_loads_once_in_background(self):
        import os
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        import voice_ui
        loads = []

        class T:
            loaded = False

            def load(self):
                loads.append(1)
                T.loaded = True
        c = voice_ui.VoiceController(voices_dir=Path('.'), transcriber=T(), synthesizer=object())
        with mock.patch.dict(os.environ, {'QT_QPA_PLATFORM': 'windows'}):   # as in the real program
            job = c.warm_up()
        job.wait(5000)
        app.processEvents()
        self.assertEqual(loads, [1])
        self.assertIsNone(c.warm_up())


class AddTaskWithoutCard(unittest.TestCase):
    """Owner 1.1.1-rc1, local mode: «Добавь задачу снять рилс в пятницу» → «Задача добавлена», nothing saved."""

    def run_gate(self, utterance, choice, card=None, op='respond'):
        import sqlite3
        import types
        import assistant_controller as ac
        import assistant_ui
        from assistant_tasks import list_tasks
        db = sqlite3.connect(':memory:')
        chat, settled = [], []

        class Studio:
            pass
        studio = Studio()
        studio.db = db
        studio.append_chat = lambda who, text: chat.append((who, text))
        controller = ac.AssistantController(studio)
        controller.sync_tasks_document = lambda _pid: None
        controller._settle = lambda plan, reply, status: settled.append((reply, status))
        controller._parent = lambda: None

        class Dialog:
            def __init__(self, card, **_kw):
                self.card = card
                self.choice = choice

            def exec(self):
                return 0

            def selected_requirements(self):
                return []

            def selected_tasks(self):
                return list(self.card['tasks'])
        plan = types.SimpleNamespace(action={'operation': op}, utterance=utterance, project_id='p1', turn_id='t1')
        with unittest.mock.patch.object(assistant_ui, 'TaskCardDialog', Dialog):
            go_on = controller.card_gate(plan, card, {'cloud': False})
        return go_on, settled, [t['title'] for t in list_tasks(db, 'p1')]

    def test_task_taken_from_words_and_saved(self):
        import assistant_ui
        go_on, settled, titles = self.run_gate('Добавь задачу снять рилс в пятницу.', assistant_ui.RUN)
        self.assertFalse(go_on)                       # the model's own «добавлена» is not shown
        self.assertEqual(titles, ['Снять рилс в пятницу'])
        self.assertEqual(settled[0], ('Сохранено в «Задачи»: Снять рилс в пятницу.', 'saved_to_tasks'))

    def test_declined_card_says_not_saved(self):
        import assistant_ui
        go_on, settled, titles = self.run_gate('Добавь задачу снять рилс', assistant_ui.EDIT)
        self.assertFalse(go_on)
        self.assertEqual(titles, [])
        self.assertEqual(settled[0][1], 'not_saved')

    def test_plain_question_goes_on_untouched(self):
        import assistant_ui
        go_on, settled, titles = self.run_gate('Как лучше снять рилс?', assistant_ui.RUN)
        self.assertTrue(go_on)
        self.assertEqual((settled, titles), ([], []))


class HonestPlainAnswers(unittest.TestCase):
    def test_claims_get_a_note_offers_do_not(self):
        import reply_honesty as rh
        for text in ('Задача добавлена.', 'Добавляю в «Задачи»: снять рилс в пятницу.', 'Я удалил старый план.',
                     'Стратегия обновлена с учётом доставки.'):
            self.assertIn(rh.NOTE, rh.honest_reply(text, 'respond'), text)
        for text in ('Могу создать документ с задачами. Создать?', 'До свидания! Если понадобится — напишите.',
                     'В контент-плане 7 постов, хэштеги указаны.', 'Готов помочь со стратегией.'):
            self.assertEqual(rh.honest_reply(text, 'respond'), text, text)
        self.assertEqual(rh.honest_reply('Задача добавлена.', 'clarify'), 'Задача добавлена.')

    def test_dialogue_shows_the_checked_reply(self):
        caller = method('_apply_dialogue_finished')
        block = caller[caller.index("if op in ('respond','clarify'):"):caller.index("if op=='cancel_pending':")]
        self.assertIn('honest_reply(', block)
        self.assertIn("append_chat('AI-менеджер',reply)", block)


class MediaStartNeverSilent(unittest.TestCase):
    def test_not_started_media_answers_when_nothing_was_said(self):
        caller = method('_apply_dialogue_finished')
        block = caller[caller.index("elif op in ('image_edit','video_trim','video_edit'):"):]
        block = block[:block.index('            else:\n                request,context')]
        self.assertIn("said=getattr(self,'_chat_serial',0)", block)
        self.assertIn("getattr(self,'_chat_serial',0)==said", block)
        self.assertIn('Обработка не запущена', block)
        self.assertIn("self._chat_serial=getattr(self,'_chat_serial',0)+1", method('append_chat'))


class SelfTestChatActions(unittest.TestCase):
    def test_step_is_registered_and_checks_the_database(self):
        import owner_self_test as st
        self.assertIn('chat_actions', [k for k, _n, _t in st.STEPS])
        src = Path(st.__file__).read_text(encoding='utf-8')
        body = src[src.index('    def chat_actions(self, shots):'):src.index('    def intake(self, shots):')]
        for needle in ('list_tasks(', 'list_rules(', 'active_section', 'SELECT title FROM manager_documents',
                       'SELECT 1 FROM projects'):
            self.assertIn(needle, body)


class KieOnlyRouting(unittest.TestCase):
    """26.12.2026: models only through Kie; the owner's own Anthropic/OpenAI keys only as an agreed reserve."""
    def tearDown(self):
        import direct_fallback
        direct_fallback.allow(False)

    def test_saved_key_is_not_consent(self):
        import claude_route as cr, direct_fallback
        env = {'AI_SMM_DISABLE_KEYRING': '1', 'ANTHROPIC_API_KEY': 'sk-ant-x'}
        self.assertEqual(cr.claude_credentials(env), (None, ''))
        direct_fallback.allow(True)
        self.assertEqual(cr.claude_credentials(env), ('direct', 'sk-ant-x'))
        self.assertEqual(cr.claude_credentials(dict(env, KIE_AI_API_KEY='k')), ('kie', 'k'))

    def test_openai_text_needs_consent(self):
        import text_providers as tp
        env = {'AI_SMM_DISABLE_KEYRING': '1', 'OPENAI_API_KEY': 'sk-x', 'AI_SMM_ENABLE_OPENAI_API': '1'}
        with mock.patch.object(tp, '_chat_request') as sent:
            with self.assertRaisesRegex(RuntimeError, 'Разрешить резерв'):
                tp.call_text('openai/gpt-x', [{'role': 'user', 'content': 'x'}], environ=env)
        sent.assert_not_called()

    def test_cloud_photo_goes_to_kie(self):
        src = (A75 / 'app.py').read_text(encoding='utf-8')
        self.assertNotIn('api.openai.com', src)
        self.assertNotIn('get_openai_key', src)
        self.assertIn('pt.kie_edit(', src[src.index('class CloudEditWorker(QThread):'):])
        self.assertIn("get_api_key('kie')", method('cloud_generate'))
        self.assertIn('kie_edit_price()', method('cloud_generate'))

    def test_keys_dialog_offers_session_consent(self):
        src = (A75 / 'api_keys_panel.py').read_text(encoding='utf-8')
        self.assertIn('direct_fallback.allow', src)
        self.assertIn('Разрешить резерв в этой сессии', src)


class VideoSourcePreview(unittest.TestCase):
    def test_first_frame_and_caption(self):
        import shutil, subprocess, tempfile
        import video_preview as vp
        if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
            self.skipTest('FFmpeg не установлен')
        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / 'clip.mp4'
            subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i',
                            'testsrc=size=320x240:rate=25', '-t', '2', str(clip)], check=True)
            frame = vp.frame(clip)
            self.assertTrue(frame and frame.is_file() and frame.stat().st_size > 0)
            self.assertIn('320×240', vp.caption(clip))
            self.assertTrue(vp.is_video(clip))

    def test_source_pane_uses_the_frame(self):
        block = APP
        start = block.index("        pix = load_preview(self.path, self.image.size())")
        self.assertIn('vp.frame(self.path)', block[start:start + 1200])
        self.assertNotIn('(видео/аудио или неподдерживаемый формат)', block)


class SelfTestDocumentButtons(unittest.TestCase):
    def test_step_is_registered_and_checks_each_button(self):
        import owner_self_test as st
        self.assertIn('document_buttons', [k for k, _n, _t in st.STEPS])
        src = Path(st.__file__).read_text(encoding='utf-8')
        body = src[src.index('    def document_buttons(self, shots):'):src.index('    def intake(self, shots):')]
        for needle in ('create_manager_document()', 'save_manager_document()', 'rename_manager_document()',
                       'move_manager_document()', 'delete_manager_document()', 'backup_and_delete(pid'):
            self.assertIn(needle, body)


class Rc3OwnerRunFixes(unittest.TestCase):
    """Owner 1.1.1-rc2 self-test, 26.12.2026."""

    def test_save_choice_on_plain_answer_keeps_the_task(self):
        # Voice step: «Добав в задачи, снятился про витамины…» → card choice «save» → «Задача не сохранена».
        import assistant_ui
        go_on, settled, titles = AddTaskWithoutCard.run_gate(
            AddTaskWithoutCard(), 'Добав в задачи, снятился про витамины зимой без медицинских обещаний.',
            assistant_ui.SAVE)
        self.assertFalse(go_on)
        self.assertEqual(titles, ['Снятился про витамины зимой без медицинских обещаний'])
        self.assertEqual(settled[0][1], 'saved_to_tasks')

    def test_advice_for_a_deleted_project_is_not_stored(self):
        import sqlite3
        import project_advisor as pa
        db = sqlite3.connect(':memory:')
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('CREATE TABLE projects(id TEXT PRIMARY KEY, name TEXT)')
        db.execute("INSERT INTO projects VALUES('p','P')")
        self.assertTrue(pa.store_ai(db, 'p', []))
        self.assertFalse(pa.store_ai(db, 'gone', []))       # was sqlite3.IntegrityError in a Qt slot

    def test_saved_rule_answer_drops_the_denial(self):
        import reply_honesty as rh
        text = ('Запомнил правило: не использовать слово «дёшево». В настройки проекта правило автоматически '
                'не сохраняется, но в рамках нашего диалога я его учту. Могу проверить готовые документы.')
        out = rh.honest_reply(text, 'respond', saved=True)
        self.assertNotIn('не сохраняется', out)
        self.assertIn('Запомнил правило', out)
        self.assertNotIn(rh.NOTE, rh.honest_reply('Задача добавлена.', 'respond', saved=True))
        self.assertIn('studio._card_saved_turn = turn_id', (A75 / 'assistant_controller.py').read_text(encoding='utf-8'))
        self.assertIn("_card_saved_turn',None)==plan.turn_id", method('_apply_dialogue_finished'))

    def test_deleted_project_is_answered_in_the_window(self):
        body = method('_apply_dialogue_finished')
        block = body[body.index("elif op=='project_control':"):body.index("elif op=='research':")]
        deleted = block[block.index("if status=='applied' and a['control_scope']=='project':"):]
        deleted = deleted[:deleted.index('return') + 6]
        self.assertIn("self.append_chat('AI-менеджер'", deleted)
        self.assertNotIn('_dialogue_reply', deleted)
        self.assertNotIn('_record_dialogue_projection', deleted)
        self.assertIn('Проект удалён', method('execute_project_control'))

    def test_self_test_session_ends_after_a_clean_close(self):
        import owner_self_test as st
        src = Path(st.__file__).read_text(encoding='utf-8')
        self.assertIn('self.clean_exit = closed and not left', src)
        run = src[src.index('def run_session(args):'):src.index('STATUS_RU')]
        self.assertLess(run.index('session.save_state()'), run.index('os._exit(0)'))


class SubprocessOutputEncoding(unittest.TestCase):
    """Owner 1.1.1-rc3 run: FFmpeg output read as cp1251 raised UnicodeDecodeError in subprocess reader threads."""

    def test_every_text_mode_process_call_names_its_encoding(self):
        bad = []
        for path in sorted(A75.glob('*.py')):
            if path.name.startswith('test_'):
                continue
            tree = ast.parse(path.read_text(encoding='utf-8'))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                kws = {k.arg: k.value for k in node.keywords if k.arg}
                flag = kws.get('text', kws.get('universal_newlines'))
                if isinstance(flag, ast.Constant) and flag.value is True and 'encoding' not in kws:
                    bad.append(f'{path.name}:{node.lineno}')
        self.assertEqual(bad, [])


class VoiceWarmUpNeverDownloads(unittest.TestCase):
    """CI run of 1.1.1-rc4: the start-up warm-up began a Hugging Face download and the window test died."""

    def test_warm_up_skips_a_model_that_is_not_on_disk(self):
        import os
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        self.assertIn("os.environ.get('QT_QPA_PLATFORM', '').strip() == 'offscreen'",
                      Path(__file__).with_name('voice_ui.py').read_text(encoding='utf-8'))
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        import voice_ui
        loads = []

        class T:
            loaded = False

            def cached(self):
                return False

            def load(self):
                loads.append(1)
        controller = voice_ui.VoiceController(None, voices_dir=Path('.'), transcriber=T())
        with mock.patch.dict(os.environ, {'QT_QPA_PLATFORM': 'windows'}):
            job = controller.warm_up()
        if job is not None:
            job.wait(5000)
        app.processEvents()
        self.assertEqual(loads, [])

    def test_cached_check_never_downloads(self):
        import voice_engine as ve
        src = Path(ve.__file__).read_text(encoding='utf-8')
        body = src[src.index('    def cached(self)'):src.index('    def load(self)')]
        self.assertIn('local_files_only=True', body)
