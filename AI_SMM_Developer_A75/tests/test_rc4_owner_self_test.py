# -*- coding: utf-8 -*-
"""rc4: автономный тестер владельца (owner_self_test.py)."""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import owner_self_test as st  # noqa: E402

CONTENT_PLAN = '''# Контент-план: аптека

| Дата | Формат | Тема | Подпись | CTA | Хэштеги |
|---|---|---|---|---|---|
| 1/Пн | Пост | Как работает доставка | Привезём лекарства за 2 часа по району, курьер позвонит заранее. | Закажите в директ | #здоровьерядом #аптеканарайоне #доставка |
| 1/Вт | Reels | Один день фармацевта | Показываем, как фармацевт помогает подобрать средство без спешки. | Подпишитесь | #здоровьерядом #аптеканарайоне #фармацевт |
| 1/Ср | Карусель | Аптечка для поездки | Собрали список того, что стоит взять с собой в дорогу зимой. | Сохраните пост | #здоровьерядом #аптеканарайоне #аптечка |
| 1/Чт | Stories | Вопрос фармацевту | Задайте вопрос — ответим в следующих историях без диагнозов. | Задайте вопрос | #здоровьерядом #аптеканарайоне |
| 1/Пт | Пост | Накопительная карта | Рассказываем, как копить скидку до 7% на каждой покупке. | Оформите карту | #здоровьерядом #аптеканарайоне #скидка |
'''

STRATEGY = '''# Стратегия на 3 месяца

## Цели и KPI
| Цель | Метрика | План |
|---|---|---|
| Узнаваемость | Охват | 30000 |
| Заказы | Заявки | 120 |

## Рубрики
- Советы фармацевта
- Доставка
'''

PLAN = '''# План запуска

| Этап | Начало | Конец | Ответственный |
|---|---|---|---|
| Оформление профиля | 01.01.2027 | 05.01.2027 | SMM |
| Первые публикации | 06.01.2027 | 20.01.2027 | SMM |
| Анализ | 21.01.2027 | 31.01.2027 | SMM |

## Шаги
1. Оформить профиль
2. Выпустить первые посты
3. Проанализировать отклик
'''

TASKS = '''# Задачи на съёмки

| Задача | Срок | Статус |
|---|---|---|
| Снять витрину | 03.01.2027 | К работе |
| Снять фармацевта | 05.01.2027 | К работе |

Кадр 1: общий план витрины
Кадр 2: фармацевт за стойкой
'''


class ReportTests(unittest.TestCase):
    def test_summary_requires_every_checklist_item(self):
        rows = {key: {'id': key, 'status': 'pass'} for key, num, _ in st.STEPS}
        self.assertTrue(st.summary(rows)['ready'])
        rows['local'] = {'status': 'fail'}       # дополнительный пункт не блокирует
        rows['photo_kie'] = {'status': 'skip'}   # пропуск не равен ошибке
        self.assertTrue(st.summary(rows)['ready'])
        rows['video'] = {'status': 'fail'}
        del rows['restart']
        self.assertEqual(st.summary(rows)['failed_required'], ['video', 'restart'])

    def test_report_and_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            (run / 'screens').mkdir()
            (run / 'screens' / '1_launch.png').write_bytes(b'png')
            (run / 'media').mkdir()
            (run / 'media' / 'clip.mp4').write_bytes(b'x' * 10)
            res = st.Results(run / 'results.jsonl')
            res.write('launch', 'fail', error='не созданы: план', details={'чат': ['a', 'b']},
                      shots=['1_launch.png'])
            res.write('strategy', 'pass', details={'виды': {'Ментальная карта': True}})
            (run / 'state.json').write_text(json.dumps({'preflight': {'version': '1.0-rc4'}}), encoding='utf-8')
            report = st.write_report(run).read_text(encoding='utf-8')
            self.assertIn('не созданы: план', report)
            self.assertIn('screens/1_launch.png', report)
            self.assertIn('не выполнялось', report)
            self.assertIn('1.0-rc4', report)
            archive = st.pack(run)
            names = zipfile.ZipFile(archive).namelist()
            self.assertIn('report.html', names)
            self.assertIn('results.jsonl', names)
            self.assertNotIn('media/clip.mp4', names)

    def test_launcher_is_ascii_crlf_and_required(self):
        import release_guard
        data = (HERE / 'RUN_SELF_TEST.cmd').read_bytes() if (HERE / 'RUN_SELF_TEST.cmd').exists() else \
            (HERE.parent.parent / 'AI_SMM_Work_Architecture_A75' / 'RUN_SELF_TEST.cmd').read_bytes()
        release_guard._validate_windows_launchers({'RUN_SELF_TEST.cmd': data})
        self.assertIn(b'owner_self_test.py', data)
        self.assertIn('owner_self_test.py', release_guard.REQUIRED_FILES)
        self.assertIn('RUN_SELF_TEST.cmd', release_guard.REQUIRED_FILES)

    def test_materials(self):
        with tempfile.TemporaryDirectory() as tmp:
            media = st.make_media(Path(tmp))
            self.assertTrue(media['photo'].is_file() and media['reference'].is_file())
            folder, archive = st.make_intake_folder(Path(tmp))
            self.assertEqual(len([p for p in folder.rglob('*') if p.is_file()]), 10)   # 1.3: + .doc, .xls, scan; 1.4: + table scan, page photo
            import project_intake as pi
            self.assertIn('Бриф', pi.extract_text(folder / 'Документы' / 'Бриф аптеки.docx'))
            self.assertTrue(zipfile.is_zipfile(archive))

    def test_cost_line(self):
        self.assertIn('ключа Kie нет', st.cost_estimate({'claude_key': True, 'kie_key': False}))
        self.assertIn('$0.09', st.cost_estimate({'claude_key': True, 'kie_key': True, 'kie_price': 0.09}))


GUI_SCRIPT = textwrap.dedent(r'''
import json, sys, time
from argparse import Namespace
from pathlib import Path
import owner_self_test as st
from test_rc4_owner_self_test import CONTENT_PLAN, STRATEGY, PLAN, TASKS
run = Path(sys.argv[1]); home = Path(sys.argv[2])
s = st.Session(Namespace(run_dir=str(run), home=str(home), session=1, skip_local=True))
s.boot()
appmod = s.appmod
pid = s.studio.core.projects.create(appmod.storage_base(), 'Аптека', 'Аптека', 'Сеть аптек', appmod.now())
s.studio.refresh_projects(pid); s.pump(10)
noop = lambda *a, **k: None
docs = {}
for key, kind, title, text in (('strategy', 'strategy', 'Стратегия', STRATEGY), ('plans', 'plans', 'План', PLAN),
                               ('calendar', 'calendar', 'Контент-план', CONTENT_PLAN),
                               ('tasks', 'tasks', 'Задачи на съёмки', TASKS)):
    docs[key] = 'doc_' + key
    s.studio.core.create_document(noop, project_id=pid, document_id=docs[key], kind=kind, title=title,
                                  content=text, created_at=appmod.now())
    time.sleep(0.01)
s.state.update({'pid': pid, 'docs': docs, 'ok': {'preflight': True, 'project': True}})
s.save_state()
for key in ('mode', 'strategy', 'plan', 'content_plan', 'tasks_doc', 'photo_color', 'photo_kie', 'publications',
            'advice'):
    s.step(key, getattr(s, key), needs=('project',))
s.close()
print('RESULT' + json.dumps(st.Results(run / 'results.jsonl').read(), ensure_ascii=False, default=str))
''')


class SessionTests(unittest.TestCase):
    def test_real_window_steps_on_seeded_project(self):
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as run, \
                tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, AI_SMM_TEST_ROOT=root, QT_QPA_PLATFORM='offscreen', AI_SMM_DISABLE_KEYRING='1',
                       ANTHROPIC_API_KEY='', KIE_AI_API_KEY='', OLLAMA_HOST='http://127.0.0.1:9')
            proc = subprocess.run([sys.executable, '-c', GUI_SCRIPT, run, home], cwd=str(HERE), env=env,
                                  capture_output=True, text=True, timeout=400)
            line = [l for l in proc.stdout.splitlines() if l.startswith('RESULT')]
            self.assertTrue(line, proc.stdout[-3000:] + proc.stderr[-4000:])
            rows = json.loads(line[0][6:])
            shots = sorted(p.name for p in (Path(run) / 'screens').iterdir())
        status = {k: v['status'] for k, v in rows.items()}
        errors = {k: (v['error'], v['details']) for k, v in rows.items() if v['status'] == 'fail'}
        self.assertEqual(status['mode'], 'fail')                  # без ключа — честная ошибка
        self.assertIn('Ключ Claude не найден', rows['mode']['error'])
        for key in ('strategy', 'plan', 'publications', 'photo_color', 'advice'):
            self.assertEqual(status[key], 'pass', errors.get(key))
        self.assertIn(status['content_plan'], ('pass', 'warn'), errors.get('content_plan'))
        self.assertIn(status['tasks_doc'], ('pass', 'warn'), errors.get('tasks_doc'))
        self.assertEqual(status['photo_kie'], 'skip')
        self.assertTrue(rows['strategy']['details']['план помечен «устарел»'])
        self.assertEqual(rows['content_plan']['details']['постов'], 5)
        self.assertGreaterEqual(rows['publications']['details']['привязано медиа'], 1)
        self.assertTrue(any(n.startswith('1_strategy') for n in shots))


if __name__ == '__main__':
    unittest.main()
