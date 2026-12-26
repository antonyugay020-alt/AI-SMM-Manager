"""Stage 9: publications — hashtags, post ↔ media, the package, marks and statistics.

The Qt-free modules are checked on a generated content plan (week/day slots)
and on a hand-written one (real dates): hashtag limits and the brand set
(Q8), media suggestions by format and date (Q7), the package folders,
``caption.txt`` and ``index.html`` (Q6), the «Опубликовано» mark, the
reminder after three days, figures by hand and from a screenshot (fake Claude
client), and matching an Instagram archive with its escaped UTF-8 (Q24).  The
«Посты и пакет» tab is checked in a real offscreen Studio window.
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
from types import SimpleNamespace

import hashtags as ht
import post_media as pm
import publication_package as pk
import publication_posts as pp
import publication_results as pr

HERE = Path(__file__).resolve().parent

GENERATED_PLAN = '''# Контент-план: кофейня

| Неделя/день | Площадка и формат | Конкретная тема | Цель | Сценарий/визуал | Текст/ключевые реплики | CTA | KPI |
|---|---|---|---|---|---|---|---|
| 1/Пн | Instagram, Карусель | Как выбрать кофейное зерно | Сохранения | 5 слайдов | Зерно бывает разным.<br>Смотрите на дату обжарки. | Сохраните пост | сохранения |
| 1/Ср | Instagram, Reels | Утро бариста за 30 секунд | Охват | видео | Как начинается смена. | Подпишитесь | просмотры |
| 1/Пт | Instagram, Stories | Опрос о любимом напитке | Ответы | опрос | Что вы пьёте утром? | Ответьте в опросе | ответы |
| 2/Пн | Instagram, Карусель | Как выбрать кофейное зерно, часть 2 | Сохранения | слайды | Продолжение. | Сохраните | сохранения |
'''

DATED_PLAN = '''| Дата | Формат | Тема | Подпись | Хэштеги |
|---|---|---|---|---|
| 05.12.2026 | Пост | Новый десерт | Попробуйте наш чизкейк | #десерт #Десерт #кофейня |
| 05.12.2026 | Reels | Как мы печём | Смотрите до конца | |
'''



def setUpModule():
    # 26.12.2026: direct Anthropic/OpenAI are a reserve the owner allows per session.
    # These tests exercise those transports, so the reserve is allowed here.
    import direct_fallback
    direct_fallback.allow(True)


def tearDownModule():
    import direct_fallback
    direct_fallback.allow(False)

def make_db():
    db = sqlite3.connect(':memory:')
    from application_bootstrap import install_schema
    install_schema(db)
    db.execute("INSERT INTO projects(id,name,created_at) VALUES('p1','Кофейня','2026-12-01')")
    db.execute("INSERT INTO projects(id,name,created_at) VALUES('p2','Другой','2026-12-01')")
    db.commit()
    return db


def add_plan(db, doc_id, text, project='p1', created='2026-12-16T10:00:00'):
    db.execute('INSERT INTO manager_documents VALUES(?,?,?,?,?,?,?)',
               (doc_id, project, 'calendar', 'План ' + doc_id, text, created, created))
    db.commit()


class HashtagTests(unittest.TestCase):
    def test_normalize_and_repeats(self):
        self.assertEqual(ht.normalize_tag(' кофе '), '#кофе')
        self.assertEqual(ht.normalize_tag('#Кофе-с-собой!'), '#Кофессобой')
        self.assertEqual(ht.normalize_tag('#2026'), '')          # numbers only is not a tag
        self.assertEqual(ht.parse_tags('#кофе #Кофе, #латте'), ['#кофе', '#латте'])
        self.assertEqual(ht.parse_tags('кофе, латте\nкапучино'), ['#кофе', '#латте', '#капучино'])

    def test_brand_first_and_limit_of_thirty(self):
        brand = ' '.join(f'#бренд{i}' for i in range(25))
        picked = [f'#тема{i}' for i in range(10)] + ['#Бренд1']
        tags = ht.combine(brand, picked)
        self.assertEqual(len(tags), ht.MAX_TAGS)
        self.assertEqual(tags[0], '#бренд0')
        self.assertEqual(len({t.casefold() for t in tags}), len(tags))
        self.assertIn('Instagram принимает не больше 30', ht.check([f'#t{i}' for i in range(31)])[0])
        self.assertEqual(ht.check(['#a', '#A']), ['есть повторы'])

    def test_model_answer_is_filtered(self):
        raw = 'Вот: {"hashtags": ["кофе", "#Кофейня", "#латте", "утро", "#зерно", "#обжарка", "#кофе"]}'
        self.assertEqual(ht.picked_from_response(raw, ['#кофейня']),
                         ['#кофе', '#латте', '#утро', '#зерно', '#обжарка'])
        with self.assertRaises(ht.HashtagError):
            ht.picked_from_response('{"hashtags": ["#a1", "#b1"]}')
        with self.assertRaises(ht.HashtagError):
            ht.picked_from_response('нет json')

    def test_suggest_uses_cloud_or_local_model(self):
        calls = []
        answer = {'message': {'content': json.dumps({'hashtags': [f'#тег{i}' for i in range(12)]})}}
        import text_providers, ollama_resilience
        orig_cloud, orig_local = text_providers.call_text, ollama_resilience.request_chat
        text_providers.call_text = lambda model, messages, **kw: calls.append(('cloud', model, messages)) or answer
        ollama_resilience.request_chat = lambda payload, **kw: calls.append(('local', payload['model'])) or answer
        try:
            cloud = ht.suggest({'topic': 'Зерно', 'caption': 'текст'}, model='anthropic/claude-sonnet-5-5',
                               brand=['#кофейня'])
            local = ht.suggest({'topic': 'Зерно'}, model='qwen3:8b')
        finally:
            text_providers.call_text, ollama_resilience.request_chat = orig_cloud, orig_local
        self.assertEqual(len(cloud), ht.AI_MAX)
        self.assertEqual(len(local), ht.AI_MAX)
        self.assertEqual([c[0] for c in calls], ['cloud', 'local'])
        payload = json.loads(calls[0][2][1]['content'])
        self.assertEqual(payload['brand_hashtags_already_added'], ['#кофейня'])

    def test_brand_set_is_per_project(self):
        db = make_db()
        self.assertEqual(ht.set_brand_tags(db, 'p1', '#кофейня кофе #Кофейня'), ['#кофейня', '#кофе'])
        self.assertEqual(ht.brand_tags(db, 'p1'), ['#кофейня', '#кофе'])
        self.assertEqual(ht.brand_tags(db, 'p2'), [])
        ht.set_brand_tags(db, 'p1', '')
        self.assertEqual(ht.brand_tags(db, 'p1'), [])


class PlanPostTests(unittest.TestCase):
    def test_generated_plan_slots_become_dates(self):
        posts = pp.read_posts('d1', GENERATED_PLAN, start=date(2026, 12, 23))   # a Wednesday
        self.assertEqual([p.day for p in posts], [date(2026, 12, 21), date(2026, 12, 23),
                                                  date(2026, 12, 25), date(2026, 12, 28)])
        self.assertEqual([p.media_kind for p in posts], ['image', 'video', 'any', 'image'])
        self.assertEqual(posts[0].caption, 'Зерно бывает разным.\nСмотрите на дату обжарки.')
        self.assertEqual(posts[0].cta, 'Сохраните пост')
        self.assertEqual(len({p.key for p in posts}), 4)
        self.assertEqual(pp.default_start('2026-12-16T10:00:00'), date(2026, 12, 21))

    def test_dated_plan_keeps_identity_when_topic_changes(self):
        posts = pp.read_posts('d2', DATED_PLAN)
        self.assertEqual([p.day for p in posts], [date(2026, 12, 5)] * 2)
        self.assertEqual(posts[0].hashtags, ['#десерт', '#кофейня'])
        self.assertNotEqual(posts[0].key, posts[1].key)               # same day, two posts
        edited = DATED_PLAN.replace('Новый десерт', 'Чизкейк недели')
        self.assertEqual([p.key for p in pp.read_posts('d2', edited)], [p.key for p in posts])

    def test_hashtags_written_back_into_the_plan(self):
        posts = pp.read_posts('d1', GENERATED_PLAN, start=date(2026, 12, 21))
        text = pp.set_hashtags(GENERATED_PLAN, posts[1], ['#кофе', 'бариста', '#Кофе'])
        self.assertIn('| KPI | Хэштеги |', text)
        again = pp.read_posts('d1', text, start=date(2026, 12, 21))
        self.assertEqual(again[1].hashtags, ['#кофе', '#бариста'])
        self.assertEqual(again[0].hashtags, [])
        self.assertEqual(text.splitlines()[0], '# Контент-план: кофейня')   # the rest is untouched
        text2 = pp.set_hashtags(text, again[0], ['#зерно'])
        self.assertEqual(text2.count('Хэштеги'), 1)                     # the column is added once
        with self.assertRaises(ValueError):
            pp.set_hashtags('нет таблицы', posts[0], ['#a'])

    def test_plan_start_stored_per_plan(self):
        db = make_db()
        add_plan(db, 'd1', GENERATED_PLAN)
        self.assertEqual(pp.plan_posts(db, 'p1', 'd1')[0].day, date(2026, 12, 21))
        pp.set_plan_start(db, 'p1', 'd1', date(2027, 1, 7))              # any day → its Monday
        self.assertEqual(pp.plan_posts(db, 'p1', 'd1')[0].day, date(2027, 1, 4))
        self.assertEqual(pp.plan_posts(db, 'p2', 'd1'), [])               # another project sees nothing
        self.assertEqual([r[0] for r in pp.content_plans(db, 'p1')], ['d1'])


class MediaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / 'project'
        for folder in ('ready', 'processed', 'video', 'originals'):
            (self.root / folder).mkdir(parents=True)
        self.posts = pp.read_posts('d1', GENERATED_PLAN, start=date(2026, 12, 21))

    def tearDown(self):
        self.tmp.cleanup()

    def file(self, folder, name, day=None):
        path = self.root / folder / name
        path.write_bytes(b'x' * 10)
        if day:
            stamp = datetime(day.year, day.month, day.day, 12).timestamp()
            os.utime(path, (stamp, stamp))
        return path

    def test_suggestions_follow_format_date_and_topic(self):
        photo_same_day = self.file('ready', 'a.jpg', date(2026, 12, 21))
        photo_topic = self.file('processed', 'kofejnoe-zerno.png', date(2026, 11, 1))
        photo_named = self.file('ready', 'зерно_крупно_2026-12-22.jpg', date(2026, 11, 1))
        clip = self.file('video', 'barista.mp4', date(2026, 12, 23))
        files = pm.project_media(self.root)
        self.assertEqual(len(files), 4)
        carousel = pm.suggest(self.posts[0], files)
        self.assertNotIn(str(clip), [s.path for s in carousel])           # no video for a carousel
        self.assertEqual(carousel[0].path, str(photo_same_day))
        self.assertIn('та же дата', carousel[0].reasons)
        named = [s for s in carousel if s.path == str(photo_named)][0]
        self.assertIn('слова темы в имени файла', named.reasons)
        self.assertIn('дата рядом (1 дн.)', named.reasons)
        reels = pm.suggest(self.posts[1], files)
        self.assertEqual([s.path for s in reels], [str(clip)])
        stories = pm.suggest(self.posts[2], files)
        self.assertEqual(len(stories), 4)                                  # stories take either
        lowered = pm.suggest(self.posts[0], files, linked_elsewhere=[str(photo_same_day)])
        self.assertNotEqual(lowered[0].path, str(photo_same_day))
        self.assertTrue(photo_topic.exists())

    def test_links_are_project_media_in_order(self):
        db = make_db()
        a, b = self.file('ready', 'a.jpg'), self.file('processed', 'b.jpg')
        outside = Path(self.tmp.name) / 'outside.jpg'
        outside.write_bytes(b'x')
        source = self.file('originals', 'source.jpg')
        key = self.posts[0].key
        self.assertEqual(pm.link(db, 'p1', key, [a, b], project_root=self.root), [str(a), str(b)])
        for bad in (outside, source):
            with self.assertRaises(ValueError):
                pm.link(db, 'p1', key, [bad], project_root=self.root)
        self.assertEqual(pm.move(db, 'p1', key, str(b), -1), [str(b), str(a)])
        self.assertEqual(pm.links(db, 'p1', key), [str(b), str(a)])
        self.assertEqual(pm.links(db, 'p2', key), [])
        a.unlink()
        cover = pm.coverage(self.posts, pm.all_links(db, 'p1'))
        self.assertEqual([p.key for p in cover['with_media']], [key])
        self.assertEqual(cover['missing_files'], {key: [str(a)]})
        self.assertEqual(pm.unlink(db, 'p1', key, [str(a)]), [str(b)])


class PackageTests(unittest.TestCase):
    def test_package_layout_caption_and_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'project'
            (root / 'ready').mkdir(parents=True)
            posts = pp.read_posts('d1', GENERATED_PLAN, start=date(2026, 12, 21))
            posts[0].hashtags = ['#кофе', '#зерно']
            one, two = root / 'ready' / 'one.jpg', root / 'ready' / 'two.png'
            one.write_bytes(b'jpeg')
            two.write_bytes(b'png')
            links = {posts[0].key: [str(two), str(one)], posts[1].key: [str(root / 'ready' / 'gone.mp4')]}
            receipt = pk.build(root, posts, links, project_name='Кофейня', plan_title='План: декабрь',
                               published={posts[0].key: '21.12.2026'}, now=datetime(2026, 12, 20, 9, 30))
            folder = Path(receipt['folder'])
            self.assertEqual(folder.parent, root / 'packages')
            self.assertTrue(folder.name.startswith('2026-12-20_09-30-00_План-декабрь'))
            names = sorted(p.name for p in folder.iterdir())
            self.assertEqual(names, ['2026-12-21_Карусель_Как-выбрать-кофейное-зерно',
                                     '2026-12-23_Reels_Утро-бариста-за-30-секунд',
                                     '2026-12-25_Stories_Опрос-о-любимом-напитке',
                                     '2026-12-28_Карусель_Как-выбрать-кофейное-зерно-часть',
                                     'index.html', 'package.json'])
            first = folder / names[0]
            self.assertEqual(sorted(p.name for p in first.iterdir()), ['01_two.png', '02_one.jpg', 'caption.txt'])
            self.assertEqual((first / 'caption.txt').read_text(encoding='utf-8'),
                             'Зерно бывает разным.\nСмотрите на дату обжарки.\n\nСохраните пост\n\n#кофе #зерно\n')
            self.assertEqual(receipt['without_media'], ['Утро бариста за 30 секунд', 'Опрос о любимом напитке',
                                                        'Как выбрать кофейное зерно, часть 2'])
            self.assertEqual(receipt['missing_files'], 1)
            index = (folder / 'index.html').read_text(encoding='utf-8')
            self.assertIn('src="2026-12-21_Карусель_Как-выбрать-кофейное-зерно/01_two.png"', index)
            self.assertIn('Копировать подпись целиком', index)
            self.assertIn('Нет медиа', index)
            self.assertIn('Файл(ы) не найдены: gone.mp4', index)
            self.assertIn('Опубликовано 21.12.2026', index)
            manifest = json.loads((folder / 'package.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['posts'][0]['media'], ['01_two.png', '02_one.jpg'])
            self.assertEqual(one.read_bytes(), b'jpeg')                    # sources untouched
            self.assertFalse([p for p in (root / 'packages').iterdir() if p.name.startswith('.')])
            again = pk.build(root, posts, links, now=datetime(2026, 12, 20, 9, 30))
            self.assertNotEqual(again['folder'], receipt['folder'])         # never overwrites a package

    def test_unsafe_names_and_html(self):
        post = pp.PlanPost('k', 'd', 0, '05.12.2026', date(2026, 12, 5), 'Пост', 'CON: <script>alert(1)</script>?',
                           '<b>текст</b> & "кавычки"', '', [])
        self.assertEqual(pk.post_folder_name(post), '2026-12-05_Пост_CON-script-alert(1)-script')
        with tempfile.TemporaryDirectory() as tmp:
            receipt = pk.build(tmp, [post], {})
            index = Path(receipt['index']).read_text(encoding='utf-8')
        self.assertNotIn('<script>alert', index)
        self.assertIn('&lt;b&gt;текст&lt;/b&gt; &amp; &quot;кавычки&quot;', index)
        self.assertEqual(pk.safe_part('con', 10), '')
        with self.assertRaises(ValueError):
            pk.build('/nonexistent', [], {})

    def test_failed_build_leaves_no_partial_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            posts = pp.read_posts('d1', GENERATED_PLAN, start=date(2026, 12, 21))
            original = pk.render_index
            pk.render_index = lambda manifest: (_ for _ in ()).throw(OSError('disk full'))
            try:
                with self.assertRaises(OSError):
                    pk.build(tmp, posts, {})
            finally:
                pk.render_index = original
            self.assertEqual(list((Path(tmp) / 'packages').iterdir()), [])


def archive_zip(path, posts=(), reels=(), stories=()):
    def esc(text):   # Instagram's way: UTF-8 bytes as \u00XX
        return text.encode('utf-8').decode('latin-1')
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('your_instagram_activity/content/posts_1.json', json.dumps(
            [{'media': [{'uri': f'media/posts/{i}.jpg', 'creation_timestamp': int(ts.timestamp()),
                         'title': esc(cap)}]} for i, (ts, cap) in enumerate(posts)]))
        z.writestr('your_instagram_activity/content/reels.json', json.dumps(
            {'ig_reels_media': [{'media': [{'uri': f'media/reels/{i}.mp4', 'creation_timestamp': int(ts.timestamp()),
                                            'title': esc(cap)}]} for i, (ts, cap) in enumerate(reels)]}))
        z.writestr('your_instagram_activity/content/stories.json', json.dumps(
            {'ig_stories': [{'uri': f'media/stories/{i}.jpg', 'creation_timestamp': int(ts.timestamp()),
                             'title': ''} for i, ts in enumerate(stories)]}))
        z.writestr('ads_information/ads_and_topics/posts_viewed.json', json.dumps(
            {'impressions_history_posts_seen': [{'creation_timestamp': 1}]}))


class ResultTests(unittest.TestCase):
    def setUp(self):
        self.db = make_db()
        self.posts = pp.read_posts('d1', GENERATED_PLAN, start=date(2026, 12, 7))

    def test_mark_reminder_metrics_and_statistics(self):
        today = date(2026, 12, 17)
        k0, k1 = self.posts[0].key, self.posts[1].key
        pr.mark_published(self.db, 'p1', k0, date(2026, 12, 7))
        pr.mark_published(self.db, 'p1', k1, date(2026, 12, 16))
        with self.assertRaises(ValueError):
            pr.mark_published(self.db, 'p1', k1, date.today() + timedelta(days=5))
        due = pr.due_reminders(self.db, 'p1', today=today)
        self.assertEqual([p.post_key for p in due], [k0])                  # only 3+ days after publishing
        self.assertIn('«Как выбрать кофейное зерно»', pr.reminder_text(due, {p.key: p for p in self.posts}))
        self.assertEqual(pr.due_reminders(self.db, 'p2', today=today), [])
        with self.assertRaises(ValueError):
            pr.save_metrics(self.db, 'p1', self.posts[2].key, {'likes': 3})  # not published
        with self.assertRaises(ValueError):
            pr.save_metrics(self.db, 'p1', k0, {'likes': 'много'})
        saved = pr.save_metrics(self.db, 'p1', k0, {'reach': '1,2 тыс.', 'likes': '90', 'saves': 30, 'comments': ''})
        self.assertEqual(saved, {'reach': 1200, 'likes': 90, 'saves': 30})
        self.assertEqual(pr.due_reminders(self.db, 'p1', today=today + timedelta(days=5))[0].post_key, k1)
        pr.stop_reminder(self.db, 'p1', k1)
        self.assertEqual(pr.due_reminders(self.db, 'p1', today=today + timedelta(days=5)), [])
        stats = pr.statistics(self.posts, pr.publications(self.db, 'p1'))
        self.assertEqual((stats['planned'], stats['published'], stats['with_metrics']), (4, 2, 1))
        self.assertEqual(stats['by_format']['Карусель']['engagement'], 10.0)
        self.assertTrue(pr.unmark(self.db, 'p1', k0))
        self.assertNotIn(k0, pr.publications(self.db, 'p1'))

    def test_counts(self):
        self.assertEqual(pr.parse_count('12 345'), 12345)
        self.assertEqual(pr.parse_count('3,4 млн'), 3400000)
        self.assertEqual(pr.parse_count('2.5K'), 2500)
        self.assertIsNone(pr.parse_count('примерно сто'))

    def test_screenshot_figures_with_fake_claude(self):
        from PIL import Image
        sent = {}

        class Client:
            def __init__(self, key, timeout):
                sent['key'] = key
                self.messages = self

            def create(self, **kw):
                sent.update(kw)
                text = 'Вижу: {"reach": "2,1 тыс.", "likes": 150, "saves": 12, "invented": 5}'
                return SimpleNamespace(content=[SimpleNamespace(type='text', text=text)],
                                       usage=SimpleNamespace(input_tokens=900, output_tokens=40))

        with tempfile.TemporaryDirectory() as tmp:
            shot = Path(tmp) / 'shot.png'
            Image.new('RGB', (3000, 1500), 'white').save(shot)
            env = {'ANTHROPIC_API_KEY': 'test-key', 'AI_SMM_DISABLE_KEYRING': '1'}
            metrics = pr.metrics_from_screenshot(shot, environ=env, client_factory=Client)
            with self.assertRaises(RuntimeError):
                pr.metrics_from_screenshot(shot, environ={'ANTHROPIC_API_KEY': '', 'AI_SMM_DISABLE_KEYRING': '1'},
                                           client_factory=Client)
        self.assertEqual(metrics, {'reach': 2100, 'likes': 150, 'saves': 12})
        self.assertEqual(sent['model'], pr.VISION_MODEL)
        image = sent['messages'][0]['content'][0]
        self.assertEqual(image['source']['media_type'], 'image/jpeg')
        from PIL import Image as Im
        import base64
        with Im.open(io.BytesIO(base64.b64decode(image['source']['data']))) as decoded:
            self.assertLessEqual(max(decoded.size), pr.MAX_IMAGE_SIDE)
        with self.assertRaises(ValueError):
            pr.metrics_from_response('{"other": 1}')

    def test_instagram_archive_is_matched(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'instagram.zip'
            archive_zip(path,
                        posts=[(datetime(2026, 12, 7, 19, 5), 'Зерно бывает разным. Смотрите на дату обжарки! #кофе'),
                               (datetime(2026, 12, 14, 10, 0), 'Совсем другой пост')],
                        reels=[(datetime(2026, 12, 10, 8, 0), 'Как начинается смена')],
                        stories=[datetime(2026, 12, 11, 9, 0)])
            items = pr.read_archive(path)
            self.assertEqual([i.kind for i in items], ['post', 'reel', 'story', 'post'])
            self.assertTrue(items[0].caption.startswith('Зерно бывает разным'))   # escaped UTF-8 fixed
            pr.mark_published(self.db, 'p1', self.posts[3].key, date(2026, 12, 13))   # by hand, kept
            applied = pr.apply_archive(self.db, 'p1', self.posts, items)
            folder = Path(tmp) / 'unpacked'
            with zipfile.ZipFile(path) as z:
                z.extractall(folder)
            self.assertEqual(len(pr.read_archive(folder)), 4)
            with self.assertRaises(ValueError):
                pr.read_archive(Path(tmp) / 'missing.zip')
        matched = {post.key: (item.taken.date(), reason) for post, item, reason in applied}
        self.assertEqual(matched[self.posts[0].key], (date(2026, 12, 7), 'подпись совпадает'))
        self.assertEqual(matched[self.posts[1].key][0], date(2026, 12, 9 + 1))   # reel, one day late
        self.assertEqual(matched[self.posts[2].key], (date(2026, 12, 11), 'единственная публикация в этот день'))
        self.assertNotIn(self.posts[3].key, matched)
        pubs = pr.publications(self.db, 'p1')
        self.assertEqual(pubs[self.posts[0].key].source, 'instagram_archive')
        self.assertEqual(pubs[self.posts[3].key].published_on, date(2026, 12, 13))

    def test_archive_does_not_guess_between_unrelated_posts(self):
        posts = pp.read_posts('d2', DATED_PLAN)
        items = [pr.ArchivePost(datetime(2026, 12, 5, 12), 'post', 'Совсем про другое', []),
                 pr.ArchivePost(datetime(2026, 12, 5, 18), 'post', 'И это тоже другое', [])]
        self.assertEqual(pr.match_archive(posts[:1], items), [])          # two candidates, no caption match
        self.assertEqual(len(pr.match_archive(posts[:1], items[:1])), 1)  # one on that day: matched


GUI_SCRIPT = textwrap.dedent(r'''
import faulthandler, json, sys, time
faulthandler.dump_traceback_later(150, exit=True)
from pathlib import Path
from datetime import date, timedelta
from PySide6.QtWidgets import QApplication, QMessageBox
messages = []
QMessageBox.warning = staticmethod(lambda *a, **k: messages.append(a[1:]))
QMessageBox.information = staticmethod(lambda *a, **k: messages.append(a[1:]))
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
import app as appmod
from test_stage9_publications import GENERATED_PLAN, archive_zip
from PIL import Image
qapp = QApplication.instance() or QApplication([])
studio = appmod.Studio(); studio.resize(1400, 900); studio.show()
pid = studio.core.projects.create(appmod.storage_base(), 'Кофейня', 'Кофейня', 'Кофейня у дома', appmod.now())
studio.refresh_projects(pid)
def pump(n=6):
    for _ in range(n):
        qapp.processEvents()
media = Path(sys.argv[1])
photo = media / 'зерно.jpg'; Image.new('RGB', (320, 320), (120, 80, 40)).save(photo)
studio.register_ready_result(str(photo), project_id=pid)
saved = studio.core.create_document(studio._export_document_files, project_id=pid, document_id='plan1',
                                    kind='calendar', title='План на декабрь', content=GENERATED_PLAN,
                                    created_at=appmod.now())
out = {}
studio.show_section('publishing'); pump()
panel = studio.pub_plan_panel
out['tab'] = [studio.pub_tabs.tabText(i) for i in range(studio.pub_tabs.count())]
out['plans'] = [panel.plan.itemText(i) for i in range(panel.plan.count())]
out['rows'] = panel.table.rowCount()
out['media_cells'] = [panel.table.item(r, 3).text() for r in range(panel.table.rowCount())]
panel.table.setCurrentCell(0, 0); pump()
out['candidates'] = panel.candidates.count()
panel.candidates.setCurrentRow(0); panel.candidates.item(0).setSelected(True)
out['linked'] = panel.link_media()
out['media_after'] = panel.table.item(0, 3).text()
panel.tags.setText('#кофе #зерно #Кофе')
out['saved_tags'] = panel.save_tags()
content = studio.core.data.document(pid, 'plan1')[2]
out['plan_has_tags'] = '| #кофе #зерно |' in content
out['tags_cell'] = panel.table.item(0, 4).text()
from hashtags import set_brand_tags
set_brand_tags(studio.db, pid, '#кофейня')
import hashtags
hashtags.suggest = lambda post, **kw: ['#утро', '#бариста', '#латте', '#капучино', '#эспрессо']
out['picked'] = panel.pick_tags()
t = time.time()
while panel.job is not None and time.time() - t < 20:
    pump(2); time.sleep(0.02)
out['tags_after_pick'] = panel.tags.text()
panel.load_plan()
receipt = panel.build_package()
out['package_posts'] = receipt['posts']
out['package_without'] = len(receipt['without_media'])
out['index_exists'] = Path(receipt['index']).is_file()
first = sorted(p for p in Path(receipt['folder']).iterdir() if p.is_dir())[0]
out['package_first'] = sorted(p.name for p in first.iterdir())
out['caption_has_tags'] = '#кофе #зерно' in (first / 'caption.txt').read_text(encoding='utf-8')
panel.table.setCurrentCell(0, 0); pump()
out['marked'] = panel.mark_published(date.today() - timedelta(days=4))
out['reminder'] = panel.reminder.text()
out['metrics'] = panel.enter_metrics({'reach': '500', 'likes': '40'})
out['reminder_after'] = panel.reminder.isVisible()
out['stats_rows'] = panel.stats.rowCount()
out['status_cell'] = panel.table.item(0, 5).text()
panel.table.setCurrentCell(1, 0); pump()
day = panel.posts[1].day
from datetime import datetime
if day and day <= date.today():
    archive = media / 'ig.zip'
    archive_zip(archive, reels=[(datetime(day.year, day.month, day.day, 9), 'Как начинается смена.')])
    out['archive'] = len(panel.load_archive(str(archive)) or [])
else:
    out['archive'] = None
studio.show_section('publishing'); pump()
out['rows_after_refresh'] = panel.table.rowCount()
out['messages'] = [list(map(str, m)) for m in messages]
print('RESULT' + json.dumps(out, ensure_ascii=False))
''')


class StudioStage9Tests(unittest.TestCase):
    def test_real_window_posts_and_package(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as media:
            env = dict(os.environ, AI_SMM_TEST_ROOT=home, QT_QPA_PLATFORM='offscreen',
                       AI_SMM_DISABLE_KEYRING='1', ANTHROPIC_API_KEY='', KIE_AI_API_KEY='')
            proc = subprocess.run([sys.executable, '-c', GUI_SCRIPT, media],
                                  cwd=str(HERE), env=env, capture_output=True, text=True, timeout=300)
        line = [l for l in proc.stdout.splitlines() if l.startswith('RESULT')]
        self.assertTrue(line, proc.stdout[-2000:] + proc.stderr[-4000:])
        out = json.loads(line[0][6:])
        self.assertIn('Посты и пакет', out['tab'])
        self.assertEqual(out['plans'], ['План на декабрь'])
        self.assertEqual(out['rows'], 4)
        self.assertEqual(out['media_cells'], ['нет медиа'] * 4)
        self.assertGreaterEqual(out['candidates'], 1)
        self.assertTrue(out['linked'])
        self.assertEqual(out['media_after'], '1 файл(ов)')
        self.assertTrue(out['saved_tags'])
        self.assertTrue(out['plan_has_tags'])
        self.assertEqual(out['tags_cell'], '2')
        self.assertTrue(out['picked'])
        self.assertEqual(out['tags_after_pick'],
                         '#кофейня #кофе #зерно #утро #бариста #латте #капучино #эспрессо')
        self.assertEqual((out['package_posts'], out['package_without']), (4, 3))
        self.assertTrue(out['index_exists'])
        self.assertEqual(len(out['package_first']), 2)
        self.assertIn('caption.txt', out['package_first'])
        self.assertTrue(out['caption_has_tags'])
        self.assertTrue(out['marked'])
        self.assertIn('Пора внести цифры', out['reminder'])
        self.assertTrue(out['metrics'])
        self.assertFalse(out['reminder_after'])
        self.assertEqual(out['stats_rows'], 1)
        self.assertIn('цифры есть', out['status_cell'])
        if out['archive'] is not None:
            self.assertEqual(out['archive'], 1)
        self.assertEqual(out['rows_after_refresh'], 4)
        self.assertEqual(out['messages'], [])


if __name__ == '__main__':
    unittest.main()
