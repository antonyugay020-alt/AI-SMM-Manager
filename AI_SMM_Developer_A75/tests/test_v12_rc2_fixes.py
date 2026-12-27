"""Owner run 1.2-rc1: launch steps pinned, project deletion from the chat, stale project, session limits."""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import project_launch as L  # noqa: E402
from dialogue_runtime import DialoguePlan  # noqa: E402
from test_rc2_project_launch import FakeStudio  # noqa: E402


def plan(turn, **action):
    base = {'operation': 'create_bundle', 'artifact_kind': 'bundle', 'schedule': {'weeks': 12, 'per_week': 3, 'total': 36},
            'requested_media': False, 'target_ids': ['doc1'], 'source_id': 'current', 'control_scope': 'none'}
    base.update(action)
    return DialoguePlan('p1', 'Сделай стратегию', turn, {}, base, ())


class LaunchStepPinned(unittest.TestCase):
    def setUp(self):
        self.s = FakeStudio()
        self.launcher = L.ProjectLauncher(self.s)
        self.launcher._start_timer = lambda: None
        self.launcher.start('p1', L.build_steps(('strategy', 'plans')))

    def test_bundle_for_a_strategy_step_becomes_one_strategy_document(self):
        pinned = self.launcher.pin_plan(plan('t1'))
        self.assertEqual(pinned.action['operation'], 'create_text')
        self.assertEqual(pinned.action['artifact_kind'], 'strategy')
        self.assertIsNone(pinned.action['schedule'])
        self.assertEqual(pinned.action['target_ids'], [])
        self.assertEqual(pinned.normalizations[-1]['basis'], 'project_launch_step')

    def test_other_turns_and_other_operations_are_untouched(self):
        other = plan('t9')
        self.assertIs(self.launcher.pin_plan(other), other)
        video = plan('t1', operation='video_edit', artifact_kind='none')
        self.assertIs(self.launcher.pin_plan(video), video)
        exact = plan('t1', operation='create_text', artifact_kind='strategy', schedule=None)
        self.assertIs(self.launcher.pin_plan(exact), exact)


class SessionLimits(unittest.TestCase):
    def test_chat_model_comparison_gets_its_time_in_session_two(self):
        import owner_self_test as ost
        self.assertEqual(ost.session_plan(SimpleNamespace(chat_models_only=False, chat_models=True)),
                         ((1, 3 * 3600), (2, 7 * 3600)))
        self.assertEqual(ost.session_plan(SimpleNamespace(chat_models_only=False, chat_models=False)),
                         ((1, 3 * 3600), (2, 3600)))
        self.assertEqual(ost.session_plan(SimpleNamespace(chat_models_only=True, chat_models=False)),
                         ((1, 7 * 3600),))


WINDOW_SCRIPT = textwrap.dedent(r'''
import faulthandler, json, sys, time
faulthandler.dump_traceback_later(120, exit=True)
from PySide6.QtWidgets import QApplication, QMessageBox
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
QMessageBox.critical = staticmethod(lambda *a, **k: None)
QMessageBox.warning = staticmethod(lambda *a, **k: None)
import app as appmod
qapp = QApplication.instance() or QApplication([])
st = appmod.Studio(); st.show()
def pump(n=5):
    for _ in range(n): qapp.processEvents(); time.sleep(0.01)
def project(name):
    pid = st.core.projects.create(appmod.storage_base(), name, 'Аптека', '', appmod.now())
    doc = 'd' + pid[:12]
    st.core.create_document(st._export_document_files, project_id=pid, document_id=doc, kind='plans',
                            title='План', content='# План', created_at=appmod.now())
    return pid, doc
out = {}
keep, _ = project('Остаётся')
gone, doc = project('Удаляется')
st.refresh_projects(gone); pump()
st.active_document_id = doc
# The chat model added the open document to «удали этот проект».
result = st.execute_project_control('project', [doc]); pump()
out['delete_status'] = result['status']
out['deleted'] = st.db.execute('SELECT 1 FROM projects WHERE id=?', (gone,)).fetchone() is None
# A project deleted behind the window's back must not block opening another one.
third, doc3 = project('Удаляется в обход')
st.refresh_projects(third); pump()
st.active_document_id = doc3
st.core.controls.backup_and_delete(third, 'project')
try:
    st.refresh_projects(keep); pump()
    out['switched'] = st.current_project == keep
except Exception as exc:
    out['switched'] = repr(exc)
st.close(); pump()
print('RESULT' + json.dumps(out, ensure_ascii=False))
''')


class ProjectDeletion(unittest.TestCase):
    def test_delete_from_chat_and_stale_project(self):
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, AI_SMM_TEST_ROOT=home, QT_QPA_PLATFORM='offscreen',
                       AI_SMM_DISABLE_KEYRING='1', ANTHROPIC_API_KEY='', KIE_AI_API_KEY='')
            proc = subprocess.run([sys.executable, '-c', WINDOW_SCRIPT], cwd=str(HERE), env=env, capture_output=True,
                                  text=True, encoding='utf-8', errors='replace', timeout=200)
        line = [l for l in proc.stdout.splitlines() if l.startswith('RESULT')]
        self.assertTrue(line, proc.stdout[-2000:] + proc.stderr[-4000:])
        out = json.loads(line[0][6:])
        self.assertEqual(out['delete_status'], 'applied')
        self.assertTrue(out['deleted'])
        self.assertIs(out['switched'], True)


if __name__ == '__main__':
    unittest.main()


EDITOR_STEPS = textwrap.dedent(r'''
import faulthandler, json, sys
faulthandler.dump_traceback_later(400, exit=True)
from pathlib import Path
from types import SimpleNamespace
import owner_self_test as ost
run = Path(sys.argv[1]); run.mkdir(parents=True, exist_ok=True)
args = SimpleNamespace(run_dir=str(run), session=1, home=sys.argv[2], chat_models=False, chat_models_only=False,
                       skip_local=True, no_downloads=True, yes=True, no_open=True)
s = ost.Session(args)
s.boot()
s.studio = s.appmod.Studio(); s.studio.resize(1500, 950); s.studio.show()
pid = s.studio.core.projects.create(s.appmod.storage_base(), 'Аптека', 'Аптека', '', s.appmod.now())
s.studio.refresh_projects(pid); s.state['pid'] = pid
s.pump(5)
out = {}
for name in ('photo_manual', 'video_editor'):
    try:
        out[name] = getattr(s, name)([])
    except Exception as exc:
        out[name] = 'ERROR ' + repr(exc)
print('RESULT' + json.dumps(out, ensure_ascii=False, default=str), flush=True)
import os; os._exit(0)
''')


class SelfTestEditorSteps(unittest.TestCase):
    @unittest.skipUnless(__import__('shutil').which('ffmpeg'), 'FFmpeg is not installed')
    def test_new_self_test_steps_pass_in_the_real_window(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as run:
            env = dict(os.environ, AI_SMM_TEST_ROOT=home, QT_QPA_PLATFORM='offscreen', AI_SMM_SELF_TEST='1',
                       AI_SMM_DISABLE_KEYRING='1', ANTHROPIC_API_KEY='', KIE_AI_API_KEY='')
            proc = subprocess.run([sys.executable, '-c', EDITOR_STEPS, str(Path(run) / 'r'), home], cwd=str(HERE),
                                  env=env, capture_output=True, text=True, encoding='utf-8', errors='replace',
                                  timeout=500)
        line = [l for l in proc.stdout.splitlines() if l.startswith('RESULT')]
        self.assertTrue(line, proc.stdout[-2000:] + proc.stderr[-4000:])
        out = json.loads(line[0][6:])
        self.assertIsInstance(out['photo_manual'], dict, out)
        self.assertEqual(out['photo_manual']['пропорции'], 0.8)
        self.assertIsInstance(out['video_editor'], dict, out)
        self.assertEqual(out['video_editor']['размер'], '1080×1920')
        self.assertTrue(out['video_editor']['в результатах проекта'])
