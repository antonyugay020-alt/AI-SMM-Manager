"""Version 1.1-rc6: tables without outer pipes, CUDA libraries for Whisper."""
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import cuda_runtime as cr
import document_model as dm

KPI = """1. Цели и KPI

Показатель | Месяц 1 | Месяц 2 | Месяц 3
Прирост охвата, % | 30 | 70 | 110
Доля публикаций с геометкой, % | 70 | 85 | 100
Выполнение контент-плана, % | 85 | 95 | 100

Стартовый уровень фиксируется за 14–30 дней до запуска.
"""


class BareTables(unittest.TestCase):
    def test_owner_run_kpi_table_feeds_kpi_and_charts(self):
        table = dm.kpi_table(KPI)
        self.assertEqual(table.header, ['Показатель', 'Месяц 1', 'Месяц 2', 'Месяц 3'])
        self.assertEqual(len(table.rows), 3)
        self.assertEqual(len(dm.chart_series(KPI)), 3)

    def test_optional_separator_and_edit_write_back(self):
        text = 'a | b\n--- | ---\n1 | 2\n3 | 4\n'
        table = dm.tables(text)[0]
        self.assertEqual(table.rows, [['1', '2'], ['3', '4']])
        self.assertIn('| a | b |', dm.replace_table(text, table, table.header, table.rows))

    def test_prose_with_one_pipe_is_not_a_table(self):
        self.assertEqual(dm.tables('Формат | Reels\nпросто строка\nещё одна'), [])
        self.assertEqual(dm.tables('a | b\n1 | 2'), [])          # a header and one row is too little

    def test_markdown_tables_unchanged(self):
        text = '| Этап | Срок |\n|---|---|\n| Старт | Дни 1–3 |\n'
        self.assertEqual(dm.stages_table(text).rows, [['Старт', 'Дни 1–3']])


class CudaRuntime(unittest.TestCase):
    def make(self, root, *libs):
        for lib in libs:
            folder = Path(root) / 'nvidia' / lib / 'bin'
            folder.mkdir(parents=True)
            if lib == 'cublas':
                (folder / cr.MARKER).write_bytes(b'')
        return root

    def test_activate_adds_library_folders(self):
        with TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'PATH': 'x'}), \
                mock.patch.object(cr, '_activated', []):
            self.make(tmp, 'cublas', 'cudnn')
            self.assertTrue(cr.activate(Path(tmp)))
            self.assertIn(str(Path(tmp) / 'nvidia' / 'cudnn' / 'bin'), os.environ['PATH'])
            self.assertTrue(cr.activate(Path(tmp)))          # second call adds nothing twice
            self.assertEqual(os.environ['PATH'].count('cublas'), 1)

    def test_nothing_without_files(self):
        with TemporaryDirectory() as tmp:
            self.assertFalse(cr.activate(Path(tmp)))
            self.assertFalse(cr.installed(Path(tmp)))

    def test_ensure_skips_without_nvidia_card(self):
        with TemporaryDirectory() as tmp:
            run = mock.Mock()
            self.assertEqual(cr.ensure(Path(tmp), which=lambda _n: None, run=run, out=lambda _t: None), 'no-gpu')
            run.assert_not_called()

    def test_ensure_installs_once_into_shared_folder(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / 'cuda12'
            calls = []

            def run(cmd, **_kw):
                calls.append(cmd)
                if cmd[1:3] == ['-m', 'pip']:
                    self.make(root, 'cublas')
                    return subprocess.CompletedProcess(cmd, 0)
                return subprocess.CompletedProcess(cmd, 0, stdout='GPU 0: NVIDIA GeForce RTX 2080')
            self.assertEqual(cr.ensure(root, which=lambda _n: 'nvidia-smi', run=run, out=lambda _t: None),
                             'installed')
            self.assertIn('--target', calls[-1])
            self.assertIn(str(root), calls[-1])
            self.assertEqual(cr.ensure(root, which=lambda _n: 'nvidia-smi', run=run, out=lambda _t: None), 'ready')

    def test_whisper_on_cuda_activates_libraries(self):
        import voice_engine as ve
        made = []
        t = ve.Transcriber({'whisper_model': 'small', 'whisper_device': 'cuda'},
                           factory=lambda *a, **k: made.append(k) or object())
        with mock.patch.object(cr, 'activate') as activate:
            t.load()
        activate.assert_called_once()
        self.assertEqual(made[0]['device'], 'cuda')


if __name__ == '__main__':
    unittest.main()
