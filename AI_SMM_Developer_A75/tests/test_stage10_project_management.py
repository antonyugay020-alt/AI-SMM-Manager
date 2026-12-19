"""Stage 10: project management (decisions Q22, Q23).

«Принять проект»: reading files, sorting, duplicates, the Instagram archive,
gaps and the report.  «Что дальше»: local urgent items, «Позже» / «Не
напоминать», daily AI advice with a fake model, notifications once a day,
and the real window running the intake and the panel.
"""
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import unittest
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

import project_advisor as adv
import project_intake as pi

HERE = Path(__file__).resolve().parent


def make_db():
    db = sqlite3.connect(':memory:')
    from application_bootstrap import install_schema
    install_schema(db)
    db.execute("INSERT INTO projects(id,name,created_at,category,description) "
               "VALUES('p1','Аптека','2026-12-01','Аптека','')")
    db.execute("INSERT INTO projects(id,name,created_at) VALUES('p2','Другой','2026-12-01')")
    db.commit()
    return db


def add_doc(db, doc_id, kind, content, project='p1', title=None):
    db.execute('INSERT INTO manager_documents VALUES(?,?,?,?,?,?,?)',
               (doc_id, project, kind, title or kind + ' ' + doc_id, content,
                '2026-12-10T10:00:00', '2026-12-10T10:00:00'))
    db.commit()


def dated_plan(today):
    d = lambda n: (today + timedelta(days=n)).strftime('%d.%m.%Y')
    return ('| Дата | Формат | Тема | Подпись |\n|---|---|---|---|\n'
            f'| {d(0)} | Reels | Витамины зимой | Как не заболеть |\n'
            f'| {d(1)} | Пост | Советы фармацевта | Спросите нас |\n'
            f'| {d(-3)} | Пост | Забытый пост | Был в плане |\n'
            f'| {d(5)} | Stories | Опрос | Что вы пьёте зимой? |\n')


def docx_bytes(paragraphs):
    body = ''.join(f'<w:p><w:r><w:t>{p}</w:t></w:r></w:p>' for p in paragraphs)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        z.writestr('word/document.xml', f'<w:document><w:body>{body}</w:body></w:document>')
    return buf.getvalue()


def archive_zip(path, posts):
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('your_instagram_activity/content/posts_1.json', json.dumps(
            [{'media': [{'uri': f'media/posts/{i}.jpg', 'creation_timestamp': int(ts.timestamp()),
                         'title': cap.encode('utf-8').decode('latin-1')}]} for i, (ts, cap) in enumerate(posts)]))


def project_folder(root: Path):
    (root / 'Документы').mkdir(parents=True)
    (root / 'Документы' / 'Стратегия аптеки.docx').write_bytes(
        docx_bytes(['Позиционирование: аптека рядом с домом', 'Целевая аудитория: семьи с детьми']))
    (root / 'Документы' / 'контент-план декабрь.csv').write_text(
        'Дата;Формат;Тема\n01.12.2026;Reels;Витамины\n03.12.2026;Пост;Акция', encoding='utf-8')
    (root / 'Документы' / 'отчёт ноябрь.md').write_text('# Отчёт\nОхват 12 000, ER 3%', encoding='utf-8')
    (root / 'Документы' / 'задачи.txt').write_text('Задачи: снять витрину, дедлайн пятница', encoding='cp1251')
    from PIL import Image
    (root / 'Фото').mkdir()
    Image.new('RGB', (40, 30), (200, 10, 10)).save(root / 'Фото' / 'витрина.jpg')
    (root / 'Фото' / 'витрина копия.jpg').write_bytes((root / 'Фото' / 'витрина.jpg').read_bytes())
    (root / 'Фото' / 'notes.xyz').write_text('?', encoding='utf-8')
    (root / '.git').mkdir()
    (root / '.git' / 'config').write_text('x', encoding='utf-8')


class IntakeReadingTests(unittest.TestCase):
    def test_formats_are_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            (t / 'a.docx').write_bytes(docx_bytes(['Первый &amp; абзац', 'Второй']))
            self.assertEqual(pi.extract_text(t / 'a.docx'), 'Первый & абзац\nВторой')
            (t / 'b.csv').write_text('Дата;Тема\n01.12;Витамины|зимой', encoding='utf-8')
            self.assertEqual(pi.extract_text(t / 'b.csv').splitlines(),
                             ['| Дата | Тема |', '|---|---|', '| 01.12 | Витамины\\|зимой |'])
            (t / 'c.txt').write_bytes('Привет'.encode('cp1251'))
            self.assertEqual(pi.extract_text(t / 'c.txt'), 'Привет')
            from openpyxl import Workbook
            book = Workbook()
            book.active.title = 'План'
            book.active.append(['Дата', 'Формат'])
            book.active.append(['01.12.2026', 'Reels'])
            book.save(t / 'd.xlsx')
            self.assertIn('| 01.12.2026 | Reels |', pi.extract_text(t / 'd.xlsx'))
            with zipfile.ZipFile(t / 'e.pptx', 'w') as z:
                z.writestr('ppt/slides/slide2.xml', '<a:p><a:t>Второй слайд</a:t></a:p>')
                z.writestr('ppt/slides/slide1.xml', '<a:p><a:t>Первый слайд</a:t></a:p>')
            self.assertLess(pi.extract_text(t / 'e.pptx').index('Первый'),
                            pi.extract_text(t / 'e.pptx').index('Второй'))
            (t / 'broken.docx').write_bytes(b'not a zip')
            self.assertEqual(pi.extract_text(t / 'broken.docx'), '')

    def test_pdf_when_pypdf_is_installed(self):
        try:
            import pypdf  # noqa: F401
        except ImportError:
            self.skipTest('pypdf is not installed')
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'scan.pdf'
            Image.new('RGB', (50, 50), 'white').save(path)      # a page without text
            self.assertEqual(pi.extract_text(path).strip(), '')

    def test_classification_by_name_and_text(self):
        self.assertEqual(pi.classify_document('Стратегия.docx', ''), 'strategy')
        self.assertEqual(pi.classify_document('report.md', 'Отчёт: охват и статистика за месяц'), 'analytics')
        self.assertEqual(pi.classify_document('декабрь.xlsx', '| Дата | Формат |\n| 01.12 | Reels пост |'), 'calendar')
        self.assertEqual(pi.classify_document('todo.txt', 'задачи и дедлайн'), 'tasks')
        self.assertEqual(pi.classify_document('notes.txt', 'просто текст'), 'strategy')

    def test_scan_sorts_skips_and_finds_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'Аптека'
            project_folder(root)
            before = {p: p.read_bytes() for p in root.rglob('*') if p.is_file()}
            items = pi.scan([root])
            after = {p: p.read_bytes() for p in root.rglob('*') if p.is_file()}
        self.assertEqual(before, after)                         # originals untouched
        by = {it.name: it for it in items}
        self.assertNotIn('config', by)                          # hidden folders skipped
        self.assertEqual(by['Стратегия аптеки.docx'].target, 'strategy')
        self.assertEqual(by['контент-план декабрь.csv'].target, 'calendar')
        self.assertEqual(by['отчёт ноябрь.md'].target, 'analytics')
        self.assertEqual(by['задачи.txt'].target, 'tasks')
        self.assertIn('Задачи', by['задачи.txt'].text)          # cp1251 read
        dup = [by['витрина.jpg'], by['витрина копия.jpg']]
        self.assertEqual(sum(1 for d in dup if d.duplicate_of is not None), 1)
        self.assertEqual(sum(1 for d in dup if d.include), 1)
        self.assertFalse(by['notes.xyz'].include)
        self.assertEqual(by['notes.xyz'].kind, 'other')

    def test_archive_is_detected_and_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            arch = Path(tmp) / 'instagram-apteka.zip'
            archive_zip(arch, [(datetime(2026, 11, 20, 12), 'Пост про витамины')])
            other = Path(tmp) / 'other.zip'
            with zipfile.ZipFile(other, 'w') as z:
                z.writestr('readme.txt', 'x')
            self.assertTrue(pi.is_instagram_archive(arch))
            self.assertFalse(pi.is_instagram_archive(other))
            items = pi.scan([arch])
            self.assertEqual([i.kind for i in items], ['archive'])
            from publication_results import read_archive
            self.assertEqual(read_archive(arch)[0].caption, 'Пост про витамины')

    def test_model_refines_sections_and_failure_keeps_heuristics(self):
        items = [pi.IntakeItem(Path('a.txt'), 'document', text='текст', target='strategy'),
                 pi.IntakeItem(Path('b.jpg'), 'media')]
        reply = {'message': {'content': json.dumps({'sections': {'0': 'plans', '1': 'tasks', '7': 'x'}})}}
        with mock.patch('text_providers.call_text', return_value=reply) as call:
            self.assertEqual(pi.classify_with_model(items, model='anthropic/claude-haiku-5-5'), 1)
        self.assertEqual(call.call_args.kwargs['response_format'], 'json_object')
        self.assertEqual(items[0].target, 'plans')
        self.assertIsNone(items[1].target)
        with mock.patch('text_providers.call_text', side_effect=RuntimeError('нет сети')):
            self.assertEqual(pi.classify_with_model(items, model='anthropic/claude-haiku-5-5'), 0)
        self.assertEqual(items[0].target, 'plans')

    def test_links(self):
        self.assertEqual(pi.parse_links('сайт https://apteka.example. и @apteka, www.x.ru; https://apteka.example'),
                         ['https://apteka.example', '@apteka', 'www.x.ru'])


class IntakeReportTests(unittest.TestCase):
    def test_gaps_follow_project_state(self):
        db = make_db()
        today = date(2026, 12, 19)
        state = pi.project_state(db, 'p1')
        gaps = pi.find_gaps(state, today=today)
        self.assertTrue(any('стратегии' in g for g in gaps))
        self.assertTrue(any('контент-плана' in g for g in gaps))
        self.assertTrue(any('хэштегов' in g for g in gaps))
        items = [pi.IntakeItem(Path('s.docx'), 'document', text='x', target='strategy'),
                 pi.IntakeItem(Path('c.csv'), 'document', text='x', target='calendar'),
                 pi.IntakeItem(Path('p.jpg'), 'media')]
        from publication_results import ArchivePost
        posts = [ArchivePost(datetime(2026, 11, 20, 12), 'post', 'старый пост', [])]
        state = pi.project_state(db, 'p1', items, posts)
        gaps = pi.find_gaps(state, today=today)
        self.assertFalse(any('стратегии' in g for g in gaps))
        self.assertFalse(any('Нет фото' in g for g in gaps))
        self.assertTrue(any('29 дн. назад' in g for g in gaps))
        report = pi.build_report('Аптека', items, archive_posts=posts, links=['https://a.example'],
                                 story='Клиент — аптека', gaps=gaps, research_text='Конкуренты делают Reels',
                                 today=today)
        for part in ('# Отчёт о приёме проекта «Аптека»', '## Пробелы и противоречия', '29 дн. назад',
                     '| s.docx | Стратегии | принят |', 'Конкуренты делают Reels', '## План дальнейшего ведения',
                     'Вернуть регулярность', 'Оригиналы файлов не изменялись'):
            self.assertIn(part, report)


class AdvisorTests(unittest.TestCase):
    def setUp(self):
        self.db = make_db()
        self.today = date(2026, 12, 19)
        add_doc(self.db, 'plan', 'calendar', dated_plan(self.today))

    def keys(self, items):
        return [a.key.split(':')[0] for a in items]

    def test_urgent_items(self):
        items = adv.urgent_items(self.db, 'p1', today=self.today)
        kinds = self.keys(items)
        self.assertEqual(kinds.count('nomedia'), 2)              # today and tomorrow, no media
        self.assertIn('overdue', kinds)
        self.assertIn('gap', kinds)                              # no strategy
        texts = ' '.join(a.text for a in items)
        self.assertIn('Сегодня публикация «Витамины зимой» (Reels), но к ней нет видео', texts)
        self.assertIn('Завтра публикация «Советы фармацевта»', texts)
        self.assertIn('Пропущено 1 публикаций: «Забытый пост»', texts)
        import post_media
        from publication_posts import plan_posts
        today_post = [p for p in plan_posts(self.db, 'p1', 'plan') if p.day == self.today][0]
        post_media._ensure(self.db)
        self.db.execute('INSERT INTO post_media_links(project_id,post_key,media_path,position,linked_at) '
                        'VALUES(?,?,?,?,?)', ('p1', today_post.key, 'media/a.mp4', 0, '2026-12-18'))
        self.db.commit()
        items = adv.urgent_items(self.db, 'p1', today=self.today)
        self.assertIn('publish', self.keys(items))
        from publication_results import mark_published
        mark_published(self.db, 'p1', today_post.key, self.today)
        self.assertNotIn('publish', self.keys(adv.urgent_items(self.db, 'p1', today=self.today)))

    def test_order_limit_later_and_never(self):
        items = adv.advice(self.db, 'p1', today=self.today)
        self.assertLessEqual(len(items), adv.MAX_ITEMS)
        self.assertEqual(items[0].level, 'red')
        levels = [adv.LEVELS[a.level] for a in items]
        self.assertEqual(levels, sorted(levels))
        first = [a for a in items if a.key == 'gap:strategy'][0]      # a key that lasts
        adv.postpone(self.db, 'p1', first.key, today=self.today)
        self.assertNotIn(first.key, [a.key for a in adv.advice(self.db, 'p1', today=self.today)])
        self.assertIn(first.key, [a.key for a in adv.advice(self.db, 'p1', today=self.today + timedelta(days=1))])
        adv.dismiss(self.db, 'p1', first.key)
        self.assertNotIn(first.key, [a.key for a in adv.advice(self.db, 'p1', today=self.today + timedelta(days=9))])
        self.assertTrue(adv.advice(self.db, 'p2', today=self.today))      # other project unaffected

    def test_notifications_once_a_day(self):
        items = adv.advice(self.db, 'p1', today=self.today)
        first = adv.to_notify(self.db, 'p1', items, today=self.today)
        self.assertTrue(first)
        self.assertTrue(all(a.level == 'red' for a in first))
        self.assertEqual(adv.to_notify(self.db, 'p1', items, today=self.today), [])
        self.assertTrue(adv.to_notify(self.db, 'p1', items, today=self.today + timedelta(days=1)))

    def test_briefing(self):
        items = adv.advice(self.db, 'p1', today=self.today)
        text = adv.briefing(items)
        self.assertTrue(text.startswith('Сегодня важно: 1) '))
        self.assertNotIn('стратегии', text)                     # gaps stay in the panel
        self.assertEqual(adv.briefing([]), '')

    def test_ai_advice_cached_per_day(self):
        reply = {'message': {'content': json.dumps({'advice': [
            {'title': 'Раскадровка', 'text': '1) витрина 2) фармацевт 3) товар', 'request': 'Сделай раскадровку'},
            {'title': '', 'text': ''}]}, ensure_ascii=False)}}
        snap = adv.snapshot(self.db, 'p1', today=self.today)
        self.assertEqual(snap['project']['name'], 'Аптека')
        self.assertTrue(snap['posts_near_today'])
        with mock.patch('text_providers.call_text', return_value=reply):
            got = adv.ask_model(snap, model='anthropic/claude-sonnet-5-5')
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].payload, 'Сделай раскадровку')
        self.assertEqual(got[0].action, 'ask')
        self.assertFalse(adv.has_ai_today(self.db, 'p1', today=self.today))
        adv.store_ai(self.db, 'p1', got, model='m', today=self.today)
        self.assertTrue(adv.has_ai_today(self.db, 'p1', today=self.today))
        self.assertIn(got[0].key, [a.key for a in adv.advice(self.db, 'p1', today=self.today)] +
                      [a.key for a in adv.cached_ai(self.db, 'p1', today=self.today)])
        self.assertEqual(adv.cached_ai(self.db, 'p1', today=self.today + timedelta(days=1)), [])
        self.assertEqual(adv.parse_ai('не json'), [])

    def test_local_model_is_used_without_cloud(self):
        reply = {'message': {'content': '{"advice": [{"title": "Идея", "text": "Сделать опрос"}]}'}}
        with mock.patch('ollama_resilience.request_chat', return_value=reply) as call:
            got = adv.ask_model({'today': '2026-12-19'}, model='qwen3:8b')
        self.assertEqual(call.call_args.args[0]['model'], 'qwen3:8b')
        self.assertEqual(got[0].text, 'Идея: Сделать опрос')

    def test_tables_are_removed_with_the_project(self):
        adv.postpone(self.db, 'p1', 'k', today=self.today)
        adv.store_ai(self.db, 'p1', [], today=self.today)
        adv.to_notify(self.db, 'p1', adv.advice(self.db, 'p1', today=self.today), today=self.today)
        for table in ('project_advice_state', 'project_advice_cache', 'project_notified'):
            cols = [r[1] for r in self.db.execute(f'PRAGMA table_info({table})')]
            self.assertIn('project_id', cols)


GUI_SCRIPT = textwrap.dedent(r'''
import faulthandler, json, sys, time
faulthandler.dump_traceback_later(200, exit=True)
from pathlib import Path
from datetime import date, timedelta
from PySide6.QtWidgets import QApplication, QMessageBox
messages = []
QMessageBox.warning = staticmethod(lambda *a, **k: messages.append(a[1:]))
QMessageBox.information = staticmethod(lambda *a, **k: messages.append(a[1:]))
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
import app as appmod
from test_stage10_project_management import project_folder, archive_zip, dated_plan
from datetime import datetime
qapp = QApplication.instance() or QApplication([])
studio = appmod.Studio(); studio.resize(1400, 900); studio.show()
pid = studio.core.projects.create(appmod.storage_base(), 'Аптека', 'Аптека', '', appmod.now())
def pump(n=8):
    for _ in range(n):
        qapp.processEvents(); time.sleep(0.02)
media = Path(sys.argv[1]); project_folder(media / 'Аптека')
archive = media / 'instagram.zip'
archive_zip(archive, [(datetime(2026, 11, 1, 12), 'Старый пост про витамины')])
studio.refresh_projects(pid); pump()
studio.show_section('overview'); pump()
m = studio.management
out = {'panel_visible': m.panel.isVisible(), 'cards': len(m.panel.items),
       'intake_button': m.panel.intake_button.text()}
dlg = m.open_intake(); pump()
dlg._add([str(media / 'Аптека'), str(archive)])
dlg.links_edit.setPlainText('https://apteka.example')
dlg.story_edit.setPlainText('Сеть из трёх аптек, раньше вели сами, посты выходили редко.')
dlg.start_scan()
for _ in range(300):
    pump(1)
    if dlg.pages.currentIndex() == 1: break
out['page'] = dlg.pages.currentIndex()
out['rows'] = dlg.table.rowCount()
out['gaps'] = dlg.gaps_view.toPlainText()
result = dlg.apply(); pump()
out['result'] = {k: (len(v) if isinstance(v, list) else v) for k, v in result.items() if k != 'report'}
docs = studio.db.execute('SELECT kind,title FROM manager_documents WHERE project_id=? ORDER BY kind,title', (pid,)).fetchall()
out['docs'] = docs
report = studio.db.execute("SELECT content FROM manager_documents WHERE project_id=? AND title='Отчёт о приёме проекта'", (pid,)).fetchone()[0]
out['report_has'] = [s in report for s in ('Архив Instagram', 'https://apteka.example', 'Последний пост', 'Дубль файла')]
out['description'] = studio.db.execute('SELECT description FROM projects WHERE id=?', (pid,)).fetchone()[0]
out['assets'] = studio.db.execute('SELECT COUNT(*) FROM assets WHERE project_id=?', (pid,)).fetchone()[0]
out['section'] = studio.active_section
out['originals'] = sorted(p.name for p in (media / 'Аптека').rglob('*') if p.is_file())
# «Что дальше» with a plan for today
today = date.today()
doc_id = 'plan10'
studio.core.create_document(studio._export_document_files, project_id=pid, document_id=doc_id, kind='calendar',
                            title='Декабрь', content=dated_plan(today), created_at=appmod.now())
studio.show_section('overview'); pump()
items = m.refresh()
out['advice'] = [a.key.split(':')[0] for a in items]
cards = m.panel.cards.count()
out['card_count'] = cards
first = items[0]
m.later(first); pump()
out['after_later'] = first.key in [a.key for a in m.panel.items]
sent = m.check_reminders()
out['notified'] = len(sent)
out['notified_again'] = len(m.check_reminders())
ask = [a for a in m.panel.items if a.action == 'ask']
out['ask_payload'] = ask[0].payload if ask else None
m.do([a for a in m.panel.items if a.action == 'publishing'][0]); pump()
out['after_do_section'] = studio.active_section
out['messages'] = [list(map(str, x)) for x in messages]
print('RESULT' + json.dumps(out, ensure_ascii=False))
''')


class StudioStage10Tests(unittest.TestCase):
    def test_real_window_intake_and_what_next(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as media:
            env = dict(os.environ, AI_SMM_TEST_ROOT=home, QT_QPA_PLATFORM='offscreen',
                       AI_SMM_DISABLE_KEYRING='1', ANTHROPIC_API_KEY='', KIE_AI_API_KEY='')
            proc = subprocess.run([sys.executable, '-c', GUI_SCRIPT, media],
                                  cwd=str(HERE), env=env, capture_output=True, text=True, timeout=400)
        line = [l for l in proc.stdout.splitlines() if l.startswith('RESULT')]
        self.assertTrue(line, proc.stdout[-2000:] + proc.stderr[-4000:])
        out = json.loads(line[0][6:])
        self.assertTrue(out['panel_visible'])
        self.assertEqual(out['page'], 1)
        self.assertEqual(out['rows'], 8)                 # 4 docs, 2 photos, 1 unknown, 1 archive
        self.assertIn('Нет плана работ', out['gaps'])
        self.assertEqual(out['result']['documents'], 6)  # 4 files + archive history + report
        self.assertEqual(out['result']['media'], 1)      # the duplicate is not copied
        kinds = [k for k, _ in out['docs']]
        for kind in ('strategy', 'calendar', 'tasks', 'analytics'):
            self.assertIn(kind, kinds)
        titles = [t for _, t in out['docs']]
        self.assertIn('История публикаций (архив Instagram)', titles)
        self.assertEqual(out['report_has'], [True, True, True, True])
        self.assertIn('Сеть из трёх аптек', out['description'])
        self.assertEqual(out['assets'], 1)
        self.assertEqual(out['section'], 'analytics')
        self.assertIn('notes.xyz', out['originals'])
        self.assertEqual(len(out['originals']), 8)      # nothing removed (incl. .git/config)
        self.assertIn('nomedia', out['advice'])
        self.assertGreaterEqual(out['card_count'], 1)
        self.assertFalse(out['after_later'])
        self.assertGreaterEqual(out['notified'], 1)
        self.assertEqual(out['notified_again'], 0)
        self.assertEqual(out['after_do_section'], 'publishing')
        self.assertEqual(out['messages'], [])


if __name__ == '__main__':
    unittest.main()
