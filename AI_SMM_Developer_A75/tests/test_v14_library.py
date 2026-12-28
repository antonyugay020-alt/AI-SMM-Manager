"""1.4: «Справочные материалы» — contracts and price lists get their own section."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import document_kinds as dk  # noqa: E402
import project_intake as pi  # noqa: E402


class Sorting(unittest.TestCase):
    CASES = [
        ('IMG 20261203 101512', 'Договор поставки № 14\nПоставщик обязуется поставлять витамины и средства\n'
         'гигиены в аптеки сети ежемесячно.\nСрок действия договора — 12 месяцев.', 'library'),
        ('прайс таблица', '| Товар | Упаковка | Цена |\n|---|---|---|\n| Витамин С | 30 таблеток | 320 |', 'library'),
        ('скан прайса', 'ПРАЙС-ЛИСТ АПТЕКИ\nВитамин С 500 мг — 320 руб.', 'library'),
        ('реквизиты', 'ООО «Здоровье рядом», ОГРН 1027700132195, расчётный счёт 4070…', 'library'),
        ('Бриф аптеки', 'Бриф. Целевая аудитория: жители района. Конкуренты: сетевые аптеки.', 'strategy'),
        ('контент-план ноябрь', '| Дата | Формат | Тема |\n| 01.11 | Reels | советы |', 'calendar'),
        ('идеи', 'Посты на неделю: пост про витамины, 3 поста про доставку', 'calendar'),
        ('отчёт октябрь', 'Охват 12 000, ER 3%', 'analytics'),
    ]

    def test_each_document_lands_in_its_section(self):
        for name, text, want in self.CASES:
            with self.subTest(name=name):
                self.assertEqual(pi.classify_document(name, text), want)

    def test_words_count_only_at_word_start(self):
        self.assertEqual(pi._hits('пост=', 'поставщик и поставка'), 0)
        self.assertEqual(pi._hits('пост=', 'один пост, два поста'), 1)
        self.assertEqual(pi._hits('рубрик', 'подрубрика'), 0)

    def test_model_cannot_turn_a_contract_into_a_plan(self):
        fields = {f: None for f in pi.IntakeItem.__dataclass_fields__}
        fields.update(path=Path('договор.docx'), kind='document', include=True, target='library', text='Договор')
        item = pi.IntakeItem(**{k: v for k, v in fields.items() if k in pi.IntakeItem.__dataclass_fields__})
        answer = {'message': {'content': json.dumps({'sections': {'0': 'calendar'}})}}
        from unittest import mock
        with mock.patch('ollama_resilience.request_chat', return_value=answer):
            pi.classify_with_model([item], model='local-model')
        self.assertEqual(item.target, 'library')

    def test_one_list_of_sections(self):
        import home_page
        import object_actions
        import document_links
        import manual_document_projection as mdp
        self.assertIn('library', dk.KINDS)
        self.assertEqual(object_actions.KINDS, dk.KINDS)
        self.assertIn('library', [k for k, *_ in home_page.SECTIONS])
        self.assertIn('library', document_links.UPSTREAM)
        self.assertEqual(set(mdp.FOLDERS), set(dk.KINDS))
        self.assertIn('library', pi.KINDS)
        self.assertIn('library', pi.MODEL_SYSTEM)


WINDOW = r'''
import faulthandler, json, sys
faulthandler.dump_traceback_later(150, exit=True)
from PySide6.QtWidgets import QApplication, QMessageBox
QMessageBox.information = staticmethod(lambda *a, **k: None)
import app as appmod
qapp = QApplication.instance() or QApplication([])
studio = appmod.Studio(); studio.show()
pid = studio.core.projects.create(appmod.storage_base(), 'Аптека', 'Аптека', 'Сеть аптек', appmod.now())
studio.refresh_projects(pid)
for _ in range(6): qapp.processEvents()
out = {'button': 'library' in studio.nav_buttons and studio.nav_buttons['library'].isVisible(),
       'drop': studio.nav_buttons['library'].acceptDrops()}
studio.show_section('strategy')
from uuid import uuid4
ident = uuid4().hex
studio.db.execute("INSERT INTO manager_documents(id,project_id,kind,title,content,created_at,updated_at) "
                  "VALUES(?,?,?,?,?,?,?)", (ident, pid, 'strategy', 'Договор поставки', 'Договор', appmod.now(), appmod.now()))
studio.db.commit()
out['moved'] = bool(studio.relocate_document(ident, 'library'))
out['kind'] = studio.db.execute('SELECT kind FROM manager_documents WHERE id=?', (ident,)).fetchone()[0]
studio.show_section('library')
for _ in range(6): qapp.processEvents()
out['title'] = studio.section_title.text()
out['listed'] = [studio.document_list.item(i).text() for i in range(studio.document_list.count())]
print('RESULT' + json.dumps(out, ensure_ascii=False))
'''


class Window(unittest.TestCase):
    def test_section_in_the_real_window(self):
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, AI_SMM_TEST_ROOT=home, QT_QPA_PLATFORM='offscreen',
                       AI_SMM_DISABLE_KEYRING='1', ANTHROPIC_API_KEY='', KIE_AI_API_KEY='')
            proc = subprocess.run([sys.executable, '-c', WINDOW], cwd=str(HERE), env=env,
                                  capture_output=True, text=True, timeout=240)
        line = [l for l in proc.stdout.splitlines() if l.startswith('RESULT')]
        self.assertTrue(line, proc.stdout[-2000:] + proc.stderr[-4000:])
        out = json.loads(line[0][6:])
        self.assertTrue(out['button'])
        self.assertTrue(out['drop'])
        self.assertTrue(out['moved'])
        self.assertEqual(out['kind'], 'library')
        self.assertEqual(out['title'], 'Справочные материалы')
        self.assertTrue(any('Договор поставки' in t for t in out['listed']), out['listed'])


if __name__ == '__main__':
    unittest.main()


class LocalRunnerCrash(unittest.TestCase):
    """Owner run 1.4-rc3: Ollama's model process died (0xc0000409) and the dialogue gave up at once."""

    CRASH = (b'{"error": "llama-server process has terminated: exit status 0xc0000409: '
             b'The system detected an overrun of a stack-based buffer"}')

    def call(self, replies):
        import io
        import urllib.error
        from unittest import mock
        import ollama_resilience as orz
        calls = []

        def urlopen(req, timeout=None):
            calls.append(1)
            reply = replies.pop(0)
            if reply == 'crash':
                raise urllib.error.HTTPError('http://localhost', 500, 'failed', {}, io.BytesIO(self.CRASH))
            if reply == 'other':
                raise urllib.error.HTTPError('http://localhost', 500, 'failed', {}, io.BytesIO(b'{"error":"x"}'))
            body = json.dumps({'message': {'role': 'assistant', 'content': '{"ok": true}'}, 'done': True})
            response = mock.MagicMock()
            response.__enter__.return_value.read.return_value = body.encode()
            return response
        with mock.patch('urllib.request.urlopen', urlopen), mock.patch('time.sleep'):
            try:
                out = orz.request_chat({'model': 'local-model', 'stream': False, 'messages': []},
                                       stage='AI: понимание диалога', timeout=30, attempts=1)
            except Exception as exc:
                return calls, exc
        return calls, out

    def test_one_more_try_after_a_crash(self):
        calls, out = self.call(['crash', 'ok'])
        self.assertEqual(len(calls), 2)
        self.assertNotIsInstance(out, Exception)

    def test_only_one_extra_try(self):
        calls, out = self.call(['crash', 'crash', 'ok'])
        self.assertEqual(len(calls), 2)
        self.assertIsInstance(out, Exception)

    def test_other_errors_are_not_retried(self):
        calls, out = self.call(['other', 'ok'])
        self.assertEqual(len(calls), 1)
        self.assertIsInstance(out, Exception)
