"""rc11: the self-test explains how a session ended (rc9/rc10 runs ended with no report)."""
import json
import signal
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path

import crash_diagnostics as cd
import owner_self_test as ost

HERE = Path(__file__).resolve().parent


class ExitCodeTest(unittest.TestCase):
    def test_known_codes_are_explained(self):
        self.assertEqual(cd.describe_exit(0), 'нормальное завершение')
        self.assertIn('извне', cd.describe_exit(1))
        self.assertIn('недопустимой памяти', cd.describe_exit(0xC0000005))
        self.assertIn('недопустимой памяти', cd.describe_exit(-1073741819))  # signed form from Popen
        self.assertIn('fastfail', cd.describe_exit(0xC0000409))
        self.assertIn('прерывания консоли', cd.describe_exit(0xC000013A))
        self.assertIn('сторожем', cd.describe_exit(3))

    def test_posix_signal_and_format(self):
        self.assertIn('SIGTERM', cd.describe_exit(-signal.SIGTERM))
        self.assertTrue(cd.format_exit(-1073741819).startswith('-1073741819 (0xC0000005)'))
        self.assertEqual(cd.format_exit(None), 'процесс ещё не завершён')


class HeartbeatTest(unittest.TestCase):
    def test_heartbeat_records_step_and_extra(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'heartbeat_1.json'
            beat = cd.Heartbeat(path, who='программа', interval=0.05, extra=lambda: {'chat_lines': 7}).start()
            beat.step = 'launch'
            time.sleep(0.2)
            beat.stop()
            data = cd.read_heartbeat(path)
            self.assertEqual(data['step'], 'launch')
            self.assertEqual(data['chat_lines'], 7)
            self.assertIn('self-test-heartbeat', data['threads'])
            self.assertFalse(path.with_suffix('.json.tmp').exists())

    def test_broken_extra_does_not_stop_heartbeat(self):
        with tempfile.TemporaryDirectory() as tmp:
            beat = cd.Heartbeat(Path(tmp) / 'h.json', who='x', extra=lambda: 1 / 0)
            self.assertIn('ZeroDivisionError', beat.snapshot()['extra_error'])

    def test_missing_heartbeat_reads_empty(self):
        self.assertEqual(cd.read_heartbeat(Path('/nonexistent/heartbeat.json')), {})


class HooksTest(unittest.TestCase):
    def test_thread_error_is_logged(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = cd.DiagnosticLog(Path(tmp) / 'diag.log')
            saved = sys.excepthook, threading.excepthook
            try:
                threading.excepthook = lambda args: None
                cd.install_error_hooks(log, who='программа')
                t = threading.Thread(target=lambda: 1 / 0, name='worker-x')
                t.start()
                t.join()
            finally:
                sys.excepthook, threading.excepthook = saved
            text = (Path(tmp) / 'diag.log').read_text(encoding='utf-8')
            self.assertIn('worker-x', text)
            self.assertIn('ZeroDivisionError', text)

    def test_console_interrupt_is_logged_and_ignored(self):
        script = textwrap.dedent('''
            import os, signal, sys, time
            from pathlib import Path
            import crash_diagnostics as cd
            log = cd.DiagnosticLog(Path(sys.argv[1]))
            print(cd.install_console_guard(log, who='автотест'), flush=True)
            signal.raise_signal(signal.SIGINT)  # os.kill terminates the process on Windows
            time.sleep(0.2)
            print('alive', flush=True)
        ''')
        with tempfile.TemporaryDirectory() as tmp:
            out = subprocess.run([sys.executable, '-c', script, str(Path(tmp) / 'd.log')], cwd=str(HERE),
                                 capture_output=True, text=True, timeout=60)
            self.assertIn('alive', out.stdout, out.stderr)
            self.assertIn('SIGINT', (Path(tmp) / 'd.log').read_text(encoding='utf-8'))

    def test_qt_messages_are_logged(self):
        try:
            from PySide6.QtCore import qWarning
        except Exception:
            self.skipTest('PySide6 недоступен')
        with tempfile.TemporaryDirectory() as tmp:
            log = cd.DiagnosticLog(Path(tmp) / 'qt.log')
            self.assertTrue(cd.install_qt_message_log(log))
            try:
                qWarning('QThread: Destroyed while thread is still running')
            finally:
                from PySide6.QtCore import qInstallMessageHandler
                qInstallMessageHandler(None)
            self.assertIn('QThread: Destroyed', (Path(tmp) / 'qt.log').read_text(encoding='utf-8'))


class OrchestratorTest(unittest.TestCase):
    def test_child_exit_is_saved_and_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            (run_dir / 'state.json').write_text(json.dumps({'preflight': {}}), encoding='utf-8')
            code = ost.run_child([sys.executable, '-c', 'import sys; print("hi"); sys.exit(7)'], None,
                                 run_dir / 'session.log', 60)
            self.assertEqual(code, 7)
            ost._save_exits(run_dir, [{'session': 1, 'code': code, 'verdict': cd.format_exit(code),
                                       'last_step': 'launch', 'last_heartbeat': '2026-12-21T21:57:20'}])
            state = json.loads((run_dir / 'state.json').read_text(encoding='utf-8'))
            self.assertEqual(state['session_exits'][0]['code'], 7)
            self.assertIn('preflight', state)
            report = ost.write_report(run_dir).read_text(encoding='utf-8')
            self.assertIn('Завершение сессий', report)
            self.assertIn('launch', report)

    def test_launcher_prints_exit_code_and_module_ships(self):
        import release_guard
        self.assertIn('crash_diagnostics.py', release_guard.REQUIRED_FILES)
        cmd = HERE / 'RUN_SELF_TEST.cmd'
        if not cmd.exists():
            cmd = HERE.parent.parent / 'AI_SMM_Work_Architecture_A75' / 'RUN_SELF_TEST.cmd'
        data = cmd.read_bytes()
        self.assertIn(b'Self-test exit code: %TEST_EXIT%', data)
        release_guard._validate_windows_launchers({'RUN_SELF_TEST.cmd': data})


if __name__ == '__main__':
    unittest.main()
