"""Версия 1.5: поиск музыки с открытой лицензией (Openverse, Jamendo) и генерация трека в Kie.

Сеть подменяется: проверяется разбор настоящей формы ответов, отсев лицензий, подпись автора,
что ключ не попадает в сообщения, что без подтверждённой цены Kie не вызывается. Окно и чат —
роботом в отдельном процессе; итог судится по данным (файл в проекте, частота звука в ролике).
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import kie_client  # noqa: E402
import music_search as ms  # noqa: E402
from test_v141_scenarios import FIXTURE  # noqa: E402

MUSIC_ROBOT = 'import sys; sys.path.insert(0, sys.argv[2]); from fixture import *\nimport json, shutil, subprocess\nimport numpy as np\nfrom PySide6.QtWidgets import QApplication\nimport music_search as ms\nOUT = {}\ndef check(name, ok, detail=\'\'): OUT[name] = \'ok\' if ok else [\'ОШИБКА\', str(detail)[:400]]\nsubprocess.run([\'ffmpeg\', \'-v\', \'error\', \'-y\', \'-f\', \'lavfi\', \'-i\', \'sine=frequency=1000:sample_rate=44100\', \'-t\', \'12\',\n                \'-ac\', \'2\', str(MEDIA / \'tone.wav\')], check=True)\nTONE = (MEDIA / \'tone.wav\').resolve().as_uri()\nSEARCHED = []\ndef fake_openverse(query, urlopen=None):\n    SEARCHED.append(query)\n    return [ms.Track(\'openverse\', \'Тихий вечер\', \'Автор А\', 12.0, \'cc0\', TONE, \'https://example.org/a\'),\n            ms.Track(\'openverse\', \'Calm Piano\', \'Jane Doe\', 12.0, \'by\', TONE, \'https://example.org/b\',\n                     \'https://creativecommons.org/licenses/by/4.0/\')]\nms.search_openverse = fake_openverse\npid = make_project(\'Музыка\')\neditor = studio.video_editor\ndef wait_job(limit=60):\n    for _ in range(int(limit / 0.2)):\n        pump(0.2)\n        if editor.job is None:\n            return True\n    return False\n# 1. a chat phrase opens «Найти музыку» and searches; no AI dialogue turn is started\nstudio.message.setPlainText(\'подбери спокойную музыку для ролика\')\nbefore_worker = getattr(studio, \'dialogue_worker\', None)\nstudio.send_message(); pump(1); wait_job(); pump(0.5)\nd = getattr(editor, \'music_dialog\', None)\nchat = studio.chat.toPlainText()\ncheck(\'Чат: открыт монтаж и окно «Найти музыку»\', d is not None and d.isVisible() and studio.active_section == \'content\'\n      and studio.media_mode.currentIndex() == 1, (d, studio.active_section, studio.media_mode.currentIndex()))\ncheck(\'Чат: запрос передан словами владельца\', d is not None and d.query.text() == \'спокойную\' and SEARCHED == [\'спокойную\'],\n      (d and d.query.text(), SEARCHED))\ncheck(\'Чат: ответ в чате, AI-диалог не запускался\', \'Найти музыку\' in chat[-400:] and \'не сохранён\' not in chat[-400:]\n      and studio.db.execute("SELECT state FROM ai_task_intake WHERE project_id=? ORDER BY rowid DESC LIMIT 1", (pid,)).fetchone()[0] not in (\'received\', \'resolving\')\n      and getattr(studio, \'dialogue_worker\', None) is before_worker, chat[-300:])\ncheck(\'Поиск: два трека в списке\', d is not None and d.results.count() == 2, d and d.results.count())\n# 2. add a CC BY track: downloaded into the project, on the music track, credit copied\nd.results.setCurrentRow(1); pump()\nd.add_button.click(); pump(0.5); wait_job(); pump(0.5)\nmusic = editor.project.music\npath = Path(music[-1].path) if music else None\ncheck(\'Добавить: трек скачан в папку проекта\', path is not None and path.exists()\n      and path.parent == Path(studio.core.workspace(pid)) / \'music\', path)\ncheck(\'Добавить: трек на дорожке «Музыка» с подписью автора\', len(music) == 1 and \'Jane Doe\' in music[0].credit\n      and \'creativecommons.org/licenses/by/4.0\' in music[0].credit, music and music[0].credit)\ncheck(\'Добавить: подпись скопирована и сказана в чате\', QApplication.clipboard().text() == music[0].credit\n      and \'Укажите в тексте поста\' in studio.chat.toPlainText()[-600:], QApplication.clipboard().text())\n# 3. export: the music is audible in the clip and the credit is repeated in the chat\neditor.add_files([str(MEDIA / \'VID_1.mp4\')], row=\'main\'); pump()\nstudio.chat.clear()\neditor.export(); wait_job(300); pump(1)\nout = getattr(editor, \'last_export\', None)\ncheck(\'Экспорт: ролик собран\', out is not None and Path(out).exists(), out)\nif out is not None and Path(out).exists():\n    raw = subprocess.run([\'ffmpeg\', \'-v\', \'error\', \'-i\', str(out), \'-ac\', \'1\', \'-ar\', \'16000\', \'-f\', \'f32le\', \'-\'],\n                         capture_output=True).stdout\n    a = np.frombuffer(raw, dtype=np.float32)[8000:40000]\n    spec = np.abs(np.fft.rfft(a)); freqs = np.fft.rfftfreq(len(a), 1 / 16000)\n    tone = spec[(freqs > 980) & (freqs < 1020)].max(); base = spec[(freqs > 420) & (freqs < 460)].max()\n    check(\'Экспорт: музыка 1000 Гц звучит в ролике\', tone > 0.2 * base, (tone, base))\ncheck(\'Экспорт: подпись CC BY повторена в чате\', \'Jane Doe\' in studio.chat.toPlainText(), studio.chat.toPlainText()[-300:])\n# 4. generation in Kie: price asked, two variants downloaded, nothing charged without consent\nimport cloud_credentials, kie_client\ncloud_credentials.set_api_key(\'kie\', \'test-key\', remember=False)\nRUNS = []\nclass FakeKie:\n    def __init__(self, *a, **k): pass\n    def run(self, model, task_input, *, approved_usd, purpose=\'\', timeout=900):\n        RUNS.append((model, task_input, approved_usd))\n        return {\'state\': \'success\', \'result_urls\': [],\n                \'result\': {\'data\': [{\'audio_url\': TONE, \'duration\': 12.0}, {\'audio_url\': TONE, \'duration\': 11.0}]}}\n    def download(self, url, destination):\n        Path(destination).parent.mkdir(parents=True, exist_ok=True)\n        shutil.copy(MEDIA / \'tone.wav\', destination); return Path(destination)\nkie_client.KieClient = FakeKie\nANSWER[\'question\'] = QMessageBox.StandardButton.No\nLOG.clear()\nd.query.setText(\'бодрая электронная\')\nd.generate(); pump(0.5)\ncheck(\'Генерация: без согласия ничего не списано\', RUNS == [] and any(e[0] == \'ask\' and \'$0.06\' in e[1] for e in LOG), LOG[-3:])\nANSWER[\'question\'] = QMessageBox.StandardButton.Yes\nd.generate(); pump(0.5); wait_job(); pump(0.5)\ncheck(\'Генерация: Kie получил описание, длину и цену\', len(RUNS) == 1 and RUNS[0][0] == \'ai-music-api/generate\'\n      and RUNS[0][1][\'instrumental\'] is True and \'upbeat\' in RUNS[0][1][\'style\'] and RUNS[0][2] == 0.06\n      and 10 <= RUNS[0][1].get(\'duration\', 0) <= 360, RUNS)\ntop = d.tracks[:2]\ncheck(\'Генерация: два варианта сверху, файлы в проекте\', len(top) == 2 and all(t.source == \'kie\' and Path(t.local_path).exists()\n      for t in top) and d.results.count() == 4, [(t.source, t.local_path) for t in d.tracks])\nd.results.setCurrentRow(0); d.add_button.click(); pump(0.5)\ncheck(\'Генерация: вариант встал на дорожку без подписи\', len(editor.project.music) == 2 and editor.project.music[-1].credit == \'\',\n      [(m.path, m.credit) for m in editor.project.music])\n# 5. the chat asks to generate: the window opens and asks the price\nANSWER[\'question\'] = QMessageBox.StandardButton.No\nLOG.clear()\nstudio.message.setPlainText(\'сгенерируй музыку в стиле лоу-фай для кафе\'); studio.send_message(); pump(1)\ncheck(\'Чат: генерация спрашивает цену\', d.query.text() == \'лоу-фай кафе\' and any(e[0] == \'ask\' for e in LOG), (d.query.text(), LOG[-3:]))\n# 6. other phrases go to the usual assistant\nstudio.message.setPlainText(\'сделай музыку тише\')\nfrom music_search import music_request\ncheck(\'Чат: «сделай музыку тише» — не поиск\', music_request(\'сделай музыку тише\') is None)\nd.close(); pump()\nOUT[\'exceptions\'] = [e for e in LOG if e[0] == \'EXCEPTION\']\nprint(\'RESULT\' + json.dumps(OUT, ensure_ascii=False, default=str))\n'
HAS_FFMPEG = bool(shutil.which('ffmpeg') and shutil.which('ffprobe'))


class Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def fake_open(payload, calls=None):
    def opener(request, timeout=None):
        if calls is not None:
            calls.append(request.full_url)
        if isinstance(payload, Exception):
            raise payload
        return Reply(payload if isinstance(payload, bytes) else json.dumps(payload).encode())
    return opener


OPENVERSE = {'result_count': 5, 'results': [
    {'title': 'Calm Piano', 'creator': 'Jane Doe', 'license': 'by', 'license_version': '4.0',
     'license_url': 'https://creativecommons.org/licenses/by/4.0/', 'url': 'https://cdn.example/calm.mp3',
     'foreign_landing_url': 'https://freesound.example/calm', 'duration': 95000, 'tags': [{'name': 'piano'}]},
    {'title': 'Short Sting', 'creator': 'A', 'license': 'cc0', 'url': 'https://cdn.example/sting.wav', 'duration': 4000},
    {'title': 'NC track', 'creator': 'B', 'license': 'by-nc', 'url': 'https://cdn.example/nc.mp3', 'duration': 60000},
    {'title': 'SA track', 'creator': 'C', 'license': 'by-sa', 'url': 'https://cdn.example/sa.mp3', 'duration': 60000},
    {'title': 'Old song', 'creator': 'D', 'license': 'pdm', 'url': 'https://cdn.example/old.ogg', 'duration': None},
]}
JAMENDO = {'headers': {'status': 'success'}, 'results': [
    {'name': 'Morning', 'artist_name': 'Band', 'duration': 180, 'audiodownload': 'https://jam.example/m.mp3',
     'audiodownload_allowed': True, 'license_ccurl': 'http://creativecommons.org/licenses/by/3.0/',
     'shareurl': 'https://jamendo.example/m', 'musicinfo': {'tags': {'genres': ['pop'], 'instruments': ['piano']}}},
    {'name': 'NoDownload', 'artist_name': 'X', 'duration': 100, 'audiodownload': 'https://jam.example/x.mp3',
     'audiodownload_allowed': False, 'license_ccurl': 'http://creativecommons.org/licenses/by/3.0/'},
    {'name': 'NCND', 'artist_name': 'Y', 'duration': 100, 'audiodownload': 'https://jam.example/y.mp3',
     'license_ccurl': 'http://creativecommons.org/licenses/by-nc-nd/3.0/'},
]}


class Licences(unittest.TestCase):
    def test_only_commercial_and_sync_friendly_licences_pass(self):
        self.assertEqual(ms.license_code('cc0'), 'cc0')
        self.assertEqual(ms.license_code('PDM'), 'pdm')
        self.assertEqual(ms.license_code('by'), 'by')
        for bad in ('by-sa', 'by-nc', 'by-nd', 'by-nc-sa', 'by-nc-nd', 'sampling+', ''):
            self.assertIsNone(ms.license_code(bad), bad)
        self.assertEqual(ms.license_code(url='https://creativecommons.org/publicdomain/zero/1.0/'), 'cc0')
        self.assertEqual(ms.license_code(url='http://creativecommons.org/licenses/by/3.0/'), 'by')
        self.assertIsNone(ms.license_code(url='http://creativecommons.org/licenses/by-nc-sa/3.0/'))

    def test_credit_only_for_cc_by(self):
        by = ms.Track('openverse', 'Calm', 'Jane', 60, 'by', 'u', 'https://page', 'https://creativecommons.org/licenses/by/4.0/')
        self.assertIn('«Calm» — Jane', by.credit)
        self.assertIn('https://creativecommons.org/licenses/by/4.0/', by.credit)
        self.assertIn('https://page', by.credit)
        self.assertEqual(ms.Track('openverse', 'X', 'Y', 1, 'cc0', 'u').credit, '')
        self.assertEqual(ms.Track('kie', 'X', 'Kie', 1, 'kie', 'u').credit, '')


class Sources(unittest.TestCase):
    def test_openverse_reply_is_read_and_filtered(self):
        calls = []
        tracks = ms.search_openverse('спокойная пианино', urlopen=fake_open(OPENVERSE, calls))
        self.assertEqual([t.title for t in tracks], ['Calm Piano', 'Short Sting', 'Old song'])
        self.assertAlmostEqual(tracks[0].duration, 95.0)
        self.assertEqual(tracks[0].tags, ['piano'])
        self.assertIsNone(tracks[2].duration)
        self.assertIn('q=calm+piano', calls[0])
        self.assertIn('license_type=commercial%2Cmodification', calls[0])

    def test_jamendo_reply_is_read_and_filtered(self):
        calls = []
        tracks = ms.search_jamendo('бодрая', 'CLIENT123', urlopen=fake_open(JAMENDO, calls))
        self.assertEqual([t.title for t in tracks], ['Morning'])
        self.assertEqual(tracks[0].license, 'by')
        self.assertIn('pop', tracks[0].tags)
        self.assertIn('client_id=CLIENT123', calls[0])

    def test_key_never_appears_in_errors(self):
        err = urllib.error.HTTPError('https://api.jamendo.com/v3.0/tracks/?client_id=SECRET42', 401, 'no', {}, None)
        with self.assertRaises(ms.MusicError) as ctx:
            ms.search_jamendo('x', 'SECRET42', urlopen=fake_open(err))
        self.assertNotIn('SECRET42', str(ctx.exception))
        with self.assertRaises(ms.MusicError):
            ms.search_jamendo('x', '')

    def test_throttled_source_becomes_a_note(self):
        err = urllib.error.HTTPError('https://api.openverse.org/v1/audio/', 429, 'slow', {}, None)
        tracks, notes = ms.search('спокойная', urlopen=fake_open(err))
        self.assertEqual(tracks, [])
        self.assertTrue(any('попробуйте позже' in n for n in notes), notes)

    def test_tracks_as_long_as_the_clip_come_first(self):
        tracks, notes = ms.search('спокойная', length=30, urlopen=fake_open(OPENVERSE))
        self.assertEqual(tracks[0].title, 'Calm Piano')
        self.assertEqual(notes, [])

    def test_download_into_project_and_rejects_empty_or_huge(self):
        with tempfile.TemporaryDirectory() as folder:
            track = ms.Track('openverse', 'Calm Piano', 'J', 1, 'cc0', 'https://cdn.example/calm.mp3?x=1')
            path = ms.download(track, Path(folder) / 'music', urlopen=fake_open(b'\x00' * 5000))
            self.assertTrue(path.exists() and path.suffix == '.mp3' and path.stat().st_size == 5000)
            with self.assertRaises(ms.MusicError):
                ms.download(track, folder, urlopen=fake_open(b'tiny'))
            old = ms.MAX_DOWNLOAD
            ms.MAX_DOWNLOAD = 70000
            try:
                with self.assertRaises(ms.MusicError):
                    ms.download(track, folder, urlopen=fake_open(b'\x00' * 200000))
            finally:
                ms.MAX_DOWNLOAD = old
            self.assertEqual(sorted(p.name for p in Path(folder).iterdir()), ['music'])


class Generation(unittest.TestCase):
    def test_request_shape_and_price(self):
        payload = ms.generation_input('спокойная пианино', 31.6)
        self.assertEqual(payload['model'], 'V6')
        self.assertTrue(payload['custom_mode'] and payload['instrumental'])
        self.assertIn('calm piano', payload['style'])
        self.assertEqual(payload['duration'], 32)
        self.assertEqual(ms.generation_input('x', 3)['duration'], 10)
        self.assertNotIn('duration', ms.generation_input('x'))
        self.assertEqual(ms.generation_price(), 0.06)

    def test_no_call_without_confirmed_price(self):
        class Boom:
            def run(self, *a, **k):
                raise AssertionError('Kie must not be called')
        with self.assertRaises(ms.MusicError):
            ms.generate('x', '.', approved_usd=None, client=Boom())

    def test_two_variants_are_downloaded(self):
        runs = []

        class Fake:
            def run(self, model, task_input, *, approved_usd, purpose='', timeout=900):
                runs.append((model, approved_usd, purpose))
                return {'result': {'data': [{'audio_url': 'https://k/a.mp3', 'duration': 30.5},
                                            {'audio_url': 'https://k/b.mp3', 'duration': 29}]}, 'result_urls': []}

            def download(self, url, destination):
                Path(destination).write_bytes(b'x' * 2000)
                return Path(destination)
        with tempfile.TemporaryDirectory() as folder:
            tracks = ms.generate('бодрая', folder, seconds=30, approved_usd=0.06, client=Fake())
            self.assertEqual(runs, [('ai-music-api/generate', 0.06, 'music')])
            self.assertEqual(len(tracks), 2)
            self.assertTrue(all(Path(t.local_path).exists() and t.license == 'kie' for t in tracks))
            self.assertEqual(tracks[0].duration, 30.5)

    def test_kie_status_keeps_suno_tracks(self):
        client = kie_client.KieClient('k', urlopen=fake_open({'code': 200, 'data': {
            'state': 'success', 'response': {'data': [{'audio_url': 'https://k/a.mp3'}]}}}))
        status = client.task_status('t1')
        self.assertEqual(ms._audio_items(status['result'])[0]['audio_url'], 'https://k/a.mp3')
        client = kie_client.KieClient('k', urlopen=fake_open({'code': 200, 'data': {
            'state': 'success', 'resultJson': json.dumps({'resultUrls': ['https://k/x.png']})}}))
        self.assertEqual(client.task_status('t2')['result_urls'], ['https://k/x.png'])


class ChatPhrases(unittest.TestCase):
    def test_free_phrases(self):
        cases = {
            'подбери спокойную музыку для ролика': ('search', 'спокойную', None),
            'найди бодрый трек на 30 секунд, пожалуйста': ('search', 'бодрый', 30.0),
            'нужна фоновая музыка': ('search', 'фоновая', None),
            'поставь какую-нибудь весёлую мелодию под ролик на 1 минуту': ('search', 'весёлую', 60.0),
            'сгенерируй музыку в стиле лоу-фай для кафе': ('generate', 'лоу-фай кафе', None),
            'создай саундтрек эпичный': ('generate', 'эпичный', None),
            'добавь музыку': ('search', '', None),
        }
        for phrase, expected in cases.items():
            self.assertEqual(ms.music_request(phrase), expected, phrase)

    def test_other_requests_are_left_to_the_assistant(self):
        for phrase in ('сделай музыку тише', 'убери музыку', 'напиши пост про музыку',
                       'добавь в контент-план пост о музыке', 'Сделай видео ярче и добавь музыку',
                       'сделай ролик чёрно-белым'):
            self.assertIsNone(ms.music_request(phrase), phrase)

    def test_mood_words_become_library_tags(self):
        self.assertEqual(ms.english_query('спокойную'), 'calm')
        self.assertEqual(ms.english_query('бодрая электронная'), 'upbeat energetic electronic')
        self.assertEqual(ms.english_query('guitar acoustic'), 'guitar acoustic')
        self.assertEqual(ms.english_query(''), 'background music')


@unittest.skipUnless(HAS_FFMPEG, 'ffmpeg is needed')
class MusicWindowRobot(unittest.TestCase):
    def test_find_add_export_generate(self):
        env = dict(os.environ, QT_QPA_PLATFORM='offscreen', AI_SMM_DISABLE_KEYRING='1', ANTHROPIC_API_KEY='',
                   KIE_AI_API_KEY='', DEEPINFRA_API_KEY='', JAMENDO_CLIENT_ID='', PYTHONPATH=str(HERE))
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as media, \
                tempfile.TemporaryDirectory() as code:
            env['AI_SMM_TEST_ROOT'] = home
            Path(code, 'fixture.py').write_text(FIXTURE, encoding='utf-8')
            Path(code, 'robot.py').write_text(MUSIC_ROBOT, encoding='utf-8')
            proc = subprocess.run([sys.executable, str(Path(code, 'robot.py')), media, code], cwd=str(HERE), env=env,
                                  capture_output=True, text=True, timeout=900)
        lines = [l for l in proc.stdout.splitlines() if l.startswith('RESULT')]
        self.assertTrue(lines, proc.stdout[-3000:] + proc.stderr[-3000:])
        out = json.loads(lines[-1][len('RESULT'):])
        failed = {k: v for k, v in out.items() if k != 'exceptions' and v != 'ok'}
        self.assertEqual(failed, {})
        self.assertEqual(out.get('exceptions'), [])
        self.assertGreaterEqual(sum(1 for v in out.values() if v == 'ok'), 16)


if __name__ == '__main__':
    unittest.main()
