"""rc6: fixes from the owner's rc5 self-test run on the RTX 2080 PC."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import claim_support as cs
import generic_text_review as G
import review_remarks as R
import voice_engine as ve

HERE = Path(__file__).resolve().parent


class FragmentTest(unittest.TestCase):
    def test_cut_off_piece_is_not_a_claim(self):
        self.assertTrue(cs.is_sentence_fragment('к базе.'))
        self.assertTrue(cs.is_sentence_fragment('и повторно'))
        self.assertFalse(cs.is_sentence_fragment('#НеяснаяМетка'))

    def test_real_statements_are_still_reviewed(self):
        for text in ('доставка за 2 часа', 'Мы доставляем лекарства за два часа',
                     'Консультация фармацевта бесплатна для всех клиентов', ''):
            self.assertFalse(cs.is_sentence_fragment(text), text)


class SecondRevisionRoundTest(unittest.TestCase):
    """Q11: up to two targeted revision rounds before giving up."""

    def _run(self, verdicts):
        calls = {'review': 0, 'repair': []}

        def reviewer(request, draft, context, **kw):
            verdict = verdicts[calls['review']]
            calls['review'] += 1
            return dict(verdict)

        def repairer(request, draft, issues, context, **kw):
            calls['repair'].append([i['reason'] for i in issues])
            return draft + ' +правка'

        roles = SimpleNamespace(revision_author='kie/claude-sonnet-5-5', reviewer_pool=(), reason='test')
        with mock.patch.object(G, 'review_text', reviewer), \
                mock.patch.object(G, 'repair_text', repairer), \
                mock.patch.object(G, '_validate_text_applicability', lambda r, d, c, v, m, **k: v), \
                mock.patch.object(G, '_reviewer_pool_is_prevalidated', lambda: True), \
                mock.patch.object(G, 'allocate_revision_roles', lambda *a, **k: roles):
            result = G.run_quality_cycle('Сделай стратегию', {'action': 'write', 'answer': 'Черновик'}, {},
                                         reviewer=reviewer, repairer=repairer,
                                         model='kie/claude-sonnet-5-5')
        return result, calls

    def test_second_round_runs_and_can_pass(self):
        bad = {'pass': False, 'issues': [{'reason': 'KPI'}], 'review_errors': {}}
        result, calls = self._run([bad, {**bad, 'issues': [{'reason': 'возраст'}]},
                                   {'pass': True, 'issues': [], 'review_errors': {}}])
        self.assertEqual(result['action'], 'write')
        self.assertEqual(calls['repair'], [['KPI'], ['возраст']])
        self.assertEqual(result['quality_review']['revision_rounds'], 2)
        self.assertEqual(result['answer'], 'Черновик +правка +правка')

    def test_stops_after_two_rounds(self):
        bad = {'pass': False, 'issues': [{'reason': 'KPI'}], 'review_errors': {}}
        result, calls = self._run([bad, bad, bad, bad])
        self.assertEqual(result['action'], 'write_blocked')
        self.assertEqual(len(calls['repair']), 2)
        self.assertEqual(calls['review'], 3)


class RemarksStoreTest(unittest.TestCase):
    def test_summary_drops_internal_suffixes(self):
        review = {'issues': [
            {'reason': 'KPI не измеряет повторные заказы. Дополнительная сверка источника: служебно'},
            {'reason': 'KPI не измеряет повторные заказы. Дополнительная сверка источника: служебно'},
            {'reason': 'Возраст 25–45 лет неясно к кому относится.'}]}
        self.assertEqual(R.summarize(review), ['KPI не измеряет повторные заказы.',
                                               'Возраст 25–45 лет неясно к кому относится.'])

    def test_save_rules(self):
        long_text = 'Стратегия. ' * 10
        self.assertTrue(R.can_save_with_remarks(long_text, {'issues': []}))
        self.assertFalse(R.can_save_with_remarks('коротко', {}))
        self.assertFalse(R.can_save_with_remarks(long_text, {'execution_error': 'X', 'completed_dimensions': []}))

    def test_record_get_clear(self):
        db = sqlite3.connect(':memory:')
        R.record(db, 'p', 'd', ['a', 'b'])
        self.assertEqual(R.get(db, 'd'), ['a', 'b'])
        R.record(db, 'p', 'd', [])
        self.assertEqual(R.get(db, 'd'), [])
        self.assertIn('«План»', R.revision_request('План', ['x']))


class _CudaBroken:
    def transcribe(self, audio, **kw):
        def gen():
            raise RuntimeError('Library cublas64_12.dll is not found or cannot be loaded')
            yield  # pragma: no cover
        return gen(), None


class _Cpu:
    def transcribe(self, audio, **kw):
        return iter([SimpleNamespace(text=' привет ')]), None


class WhisperFallbackTest(unittest.TestCase):
    def test_cuda_failure_during_decoding_retries_on_cpu(self):
        made = []

        def factory(name, device, compute_type):
            made.append(device)
            return _CudaBroken() if device == 'cuda' else _Cpu()
        t = ve.Transcriber({'whisper_model': 'medium', 'whisper_device': 'cuda'}, factory=factory)
        import numpy as np
        self.assertEqual(t.transcribe(np.zeros(16000, dtype='float32')), 'привет')
        self.assertEqual(made, ['cuda', 'cpu'])
        self.assertEqual(t.device, 'cpu')

    def test_cpu_failure_is_not_hidden(self):
        def factory(name, device, compute_type):
            return _CudaBroken()
        t = ve.Transcriber({'whisper_model': 'small', 'whisper_device': 'cpu'}, factory=factory)
        import numpy as np
        with self.assertRaises(RuntimeError):
            t.transcribe(np.zeros(16000, dtype='float32'))


class FfmpegHintTest(unittest.TestCase):
    def test_hint_names_the_install_command(self):
        import video_edit_worker as vw
        self.assertIn('winget install --id Gyan.FFmpeg -e', vw.FFMPEG_MISSING)


GUI_SCRIPT = textwrap.dedent(r'''
import faulthandler, json, os, time
faulthandler.dump_traceback_later(200, exit=True)
from PySide6.QtWidgets import QApplication, QMessageBox
QMessageBox.warning = staticmethod(lambda *a, **k: None)
QMessageBox.information = staticmethod(lambda *a, **k: None)
import app as appmod
import review_remarks as R
qapp = QApplication.instance() or QApplication([])
def pump(n=8):
    for _ in range(n): qapp.processEvents(); time.sleep(0.02)
studio = appmod.Studio(); studio.show(); pump()
pid = studio.core.projects.create(appmod.storage_base(), 'Аптека', 'Аптека', 'Сеть аптек', appmod.now())
studio.refresh_projects(pid); pump()
instr = 'Сделай SMM-стратегию проекта на 3 месяца'
draft = ('SMM-СТРАТЕГИЯ НА 3 МЕСЯЦА\n\n1. Цели и задачи\nУзнаваемость и заказы с доставкой.\n'
         '2. Аудитория\nСемьи и пенсионеры.\n3. Позиционирование\nЗаботливая аптека рядом.\n'
         '4. Этапы реализации\nМесяц 1 — запуск рубрик.')
review = {'status': 'BLOCKED', 'pass': False, 'completed_dimensions': ['requirements', 'completeness'],
          'repair_applied': True, 'revision_rounds': 2,
          'issues': [{'reason': 'KPI не измеряет повторные заказы.'}]}
studio.task_project_id = pid; studio.task_instruction = instr
studio.task_semantic_kind = None; studio.task_execution_claim = None
studio.task_ready({'action': os.environ['RC6_ACTION'], 'instruction': instr, 'answer': draft, 'quality_review': review})
pump(30)
doc = studio.core.data.latest_document(pid)
out = {'saved': bool(doc and doc[1] == draft), 'remarks': R.get(studio.db, doc[0]) if doc else None,
       'chat': studio.chat.toPlainText()}
studio.show_section(doc[2]); pump(10)
studio.open_document(studio.document_ids.index(doc[0])); pump(5)
out['bar'] = studio.remarks_bar.bar.isVisible()
sent = []
studio.send_message = lambda: sent.append(studio.message.toPlainText())
studio.remarks_bar.revise()
out['revision'] = sent
studio.remarks_bar.dismiss(); pump(3)
out['after'] = [studio.remarks_bar.bar.isVisible(), R.get(studio.db, doc[0])]
print('RESULT ' + json.dumps(out, ensure_ascii=False), flush=True)
''')


class SaveWithRemarksWindowTest(unittest.TestCase):
    def test_blocked_draft_is_saved_with_bar_and_revision_button(self):
        # rc7: the review cycle itself returns action=write_blocked (owner rc6 run).
        for action in ('write_blocked', 'write'):
            with self.subTest(action=action):
                self._check(action)

    def _check(self, action):
        # Same launch as the other real-window tests (rc2): inline script, own root.
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, AI_SMM_TEST_ROOT=home, QT_QPA_PLATFORM='offscreen',
                       AI_SMM_DISABLE_KEYRING='1', ANTHROPIC_API_KEY='', KIE_AI_API_KEY='',
                       OLLAMA_HOST='http://127.0.0.1:9', RC6_ACTION=action)
            proc = subprocess.run([sys.executable, '-c', GUI_SCRIPT], cwd=str(HERE), env=env,
                                  capture_output=True, text=True, timeout=400)
        line = next((l for l in proc.stdout.splitlines() if l.startswith('RESULT ')), None)
        self.assertIsNotNone(line, f'exit={proc.returncode}\n' + proc.stdout[-2000:] + proc.stderr[-4000:])
        out = json.loads(line[7:])
        self.assertTrue(out['saved'])
        self.assertEqual(out['remarks'], ['KPI не измеряет повторные заказы.'])
        self.assertIn('сохранён с замечаниями проверки', out['chat'])
        self.assertTrue(out['bar'])
        self.assertEqual(len(out['revision']), 1)
        self.assertIn('по замечаниям проверки', out['revision'][0])
        self.assertEqual(out['after'], [False, []])


if __name__ == '__main__':
    unittest.main()
