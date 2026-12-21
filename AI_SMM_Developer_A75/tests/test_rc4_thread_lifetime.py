"""Background jobs must survive their owner dropping them inside the done slot.

The publication, project and photo panels set ``self.job = None`` as soon as a
result arrives, while the worker thread is still returning from ``run()``. A
QThread collected in that window aborts the process ("QThread: Destroyed while
thread is still running"), which crashed hashtag picking and the stage 9 test.
"""
import os
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent

SCRIPT = textwrap.dedent(r'''
import gc, sys, time
from PySide6.QtWidgets import QApplication
mod = __import__(sys.argv[1])
app = QApplication.instance() or QApplication([])
holder = {'job': None}
for i in range(150):
    def done(*args):
        holder['job'] = None
        gc.collect()
    work = (lambda job: 1) if sys.argv[1] == 'photo_panel' else (lambda: 1)
    holder['job'] = mod._Job(work)
    holder['job'].done.connect(done)
    holder['job'].start()
    started = time.time()
    while holder['job'] is not None and time.time() - started < 5:
        app.processEvents()
deadline = time.time() + 5
while mod._Job._alive and time.time() < deadline:
    app.processEvents()
print('SURVIVED', i + 1, len(mod._Job._alive))
''')


class ThreadLifetimeTests(unittest.TestCase):
    def test_jobs_outlive_their_owner_reference(self):
        env = dict(os.environ, QT_QPA_PLATFORM='offscreen', AI_SMM_DISABLE_KEYRING='1')
        for module in ('publication_panel', 'project_panel', 'photo_panel'):
            with self.subTest(module=module):
                proc = subprocess.run([sys.executable, '-c', SCRIPT, module], cwd=str(HERE), env=env,
                                      capture_output=True, text=True, timeout=240)
                self.assertEqual(proc.returncode, 0, proc.stdout[-1000:] + proc.stderr[-2000:])
                self.assertIn('SURVIVED 150 0', proc.stdout)


if __name__ == '__main__':
    unittest.main()
