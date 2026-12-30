"""1.2: extended video editor — timeline model and FFmpeg render."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import video_project as vp  # noqa: E402
import video_render as vr  # noqa: E402

HAS_FFMPEG = bool(shutil.which('ffmpeg') and shutil.which('ffprobe'))


def media(folder: Path):
    """Two short clips (one with sound), a photo, a transparent sticker, music and a LUT."""
    run = lambda *a: subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', *a], check=True)
    run('-f', 'lavfi', '-i', 'testsrc=size=320x180:rate=30', '-f', 'lavfi', '-i', 'sine=f=440:r=48000',
        '-t', '2', '-c:v', 'libx264', '-c:a', 'aac', str(folder / 'a.mp4'))
    run('-f', 'lavfi', '-i', 'testsrc2=size=180x320:rate=25', '-t', '2', '-c:v', 'libx264', str(folder / 'b.mp4'))
    run('-f', 'lavfi', '-i', 'sine=f=220:r=44100', '-t', '1.5', str(folder / 'm.mp3'))
    from PIL import Image, ImageDraw
    Image.new('RGB', (200, 150), (250, 160, 0)).save(folder / 'c.jpg')
    sticker = Image.new('RGBA', (100, 100), (0, 0, 0, 0))
    ImageDraw.Draw(sticker).ellipse((10, 10, 90, 90), fill=(230, 0, 60, 255))
    sticker.save(folder / 'st.png')
    lines = ['LUT_3D_SIZE 2'] + [f'{r * 0.9 + 0.1} {g} {b * 0.8}' for b in (0, 1) for g in (0, 1) for r in (0, 1)]
    (folder / 'warm.cube').write_text('\n'.join(lines), encoding='utf-8')


def probe(path):
    out = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type,width,height:format=duration',
                          '-of', 'json', str(path)], capture_output=True, text=True, check=True).stdout
    data = json.loads(out)
    video = next(s for s in data['streams'] if s['codec_type'] == 'video')
    return video['width'], video['height'], float(data['format']['duration']), \
        any(s['codec_type'] == 'audio' for s in data['streams'])


class Timeline(unittest.TestCase):
    def project(self):
        p = vp.VideoProject(aspect='9:16')
        p.add_clip('a.mp4', duration=4.0)
        p.add_clip('b.mp4', duration=3.0, has_audio=False)
        p.add_clip('c.jpg')
        return p

    def test_durations_with_transitions_and_speed(self):
        p = self.project()
        self.assertEqual(p.main_duration(), 10.0)
        p.clips[1].transition, p.clips[1].transition_s = 'fade', 0.5
        self.assertEqual(p.clip_starts(), [0.0, 3.5, 6.5])
        self.assertEqual(p.main_duration(), 9.5)
        p.set_speed(p.clips[0].id, 2.0)
        self.assertEqual(p.clips[0].duration, 2.0)
        self.assertEqual(p.main_duration(), 7.5)
        p.set_speed(p.clips[0].id, 99)
        self.assertEqual(p.clips[0].speed, vp.SPEED_RANGE[1])
        p.clips[1].transition_s = 10          # never longer than half of a neighbour (1 s at x4)
        self.assertEqual(p.transition_of(1), 0.5)
        p.add_text('Заголовок', start=9.0, duration=3.0)
        self.assertGreater(p.duration(), p.main_duration())

    def test_split_trim_move_remove(self):
        p = self.project()
        right = p.split(1.5)
        self.assertEqual([round(c.duration, 3) for c in p.clips[:2]], [1.5, 2.5])
        self.assertEqual(right.src_in, 1.5)
        self.assertEqual(p.main_duration(), 10.0)
        with self.assertRaises(vp.ProjectError):
            p.split(0.05)
        p.trim_clip(right.id, src_in=2.0, src_out=3.5)
        self.assertEqual(right.duration, 1.5)
        with self.assertRaises(vp.ProjectError):
            p.trim_clip(right.id, src_in=3.45)
        p.trim_clip(right.id, src_out=99)
        self.assertEqual(right.src_out, 4.0)          # clamped to the source length
        p.move_clip(right.id, 0)
        self.assertIs(p.clips[0], right)
        p.clips[1].transition = 'fade'
        p.remove(right.id)
        self.assertEqual(p.clips[0].transition, 'none')   # the first clip has no transition in
        with self.assertRaises(vp.ProjectError):
            p.add_clip('song.mp3', duration=10)

    def test_overlays_keyframes_text_music_cues(self):
        p = self.project()
        ov = p.add_overlay('st.png', 1.0, 4.0)
        p.set_keyframe(ov.id, 0, x=0.2, scale=0.2)
        p.set_keyframe(ov.id, 4, x=0.8, scale=0.6)
        self.assertEqual([round(v, 3) for v in vp.position_at(ov, 2.0)], [0.5, 0.5, 0.4])
        p.set_keyframe(ov.id, 2.0, y=0.1)              # an existing position is kept, y changes
        self.assertEqual(len(ov.keyframes), 3)
        self.assertAlmostEqual(vp.position_at(ov, 2.0)[1], 0.1)
        p.move_item(ov.id, start=2.5, duration=1.0)
        self.assertEqual((ov.start, ov.end), (2.5, 3.5))
        with self.assertRaises(vp.ProjectError):
            p.move_item(p.clips[0].id, start=3)
        with self.assertRaises(vp.ProjectError):
            p.add_text('   ')
        m = p.add_music('song.mp3')
        self.assertEqual(m.duration, p.main_duration())
        with self.assertRaises(vp.ProjectError):
            p.add_music('clip.mp4')
        p.set_cues([vp.Cue(2.0, 3.0, 'два'), vp.Cue(0.5, 1.5, 'раз')])
        self.assertEqual([c.text for c in p.cues], ['раз', 'два'])
        p.edit_cue(p.cues[1].id, text='Два!', start=0.1)
        self.assertEqual([c.text for c in p.cues], ['Два!', 'раз'])

    def test_save_load_and_history(self):
        p = self.project()
        p.add_overlay('st.png', 1.0, 2.0)
        p.set_keyframe(p.overlays[0].id, 1.0, x=0.3)
        p.clips[0].look.lut = 'warm.cube'
        with tempfile.TemporaryDirectory() as tmp:
            path = p.save(Path(tmp) / 'edit.json')
            again = vp.VideoProject.load(path)
        self.assertEqual(again.to_dict(), p.to_dict())
        self.assertIsInstance(again.overlays[0].keyframes[0], vp.Keyframe)
        self.assertIsInstance(again.clips[0].look, vp.Look)
        history = vp.History(p)
        history.checkpoint()
        p.split(1.0)
        history.checkpoint()
        p.remove(p.clips[0].id)
        self.assertEqual(len(p.clips), 3)
        self.assertTrue(history.undo())
        self.assertEqual(len(p.clips), 4)
        self.assertTrue(history.undo())
        self.assertEqual(len(p.clips), 3)
        self.assertEqual(p.clips[0].src_out, 4.0)
        self.assertTrue(history.redo())
        self.assertEqual(len(p.clips), 4)
        self.assertFalse(vp.History(p).undo())
        with self.assertRaises(vp.ProjectError):
            vp.VideoProject.from_dict({'aspect': '7:3'})

    def test_templates(self):
        p = self.project()
        vp.apply_template(p, vp.BUILTIN_TEMPLATES['Яркое промо'], title_text='Скидки недели')
        self.assertEqual(p.clips[1].transition, 'slideleft')
        self.assertEqual(p.clips[0].transition, 'none')
        self.assertEqual(p.clips[2].look.saturation, 22)
        self.assertEqual(p.texts[0].text, 'Скидки недели')
        self.assertEqual(p.texts[0].animation, 'slide_up')
        own = vp.template_from(p)
        with tempfile.TemporaryDirectory() as tmp:
            vp.save_template(tmp, 'Мой стиль', own)
            loaded = vp.load_templates(tmp)
            with self.assertRaises(vp.ProjectError):
                vp.save_template(tmp, 'Чистый Reels', own)
        self.assertIn('Мой стиль', loaded)
        self.assertIn('Чистый Reels', loaded)
        q = self.project()
        vp.apply_template(q, loaded['Мой стиль'], title_text='Ещё')
        self.assertEqual(q.clips[2].transition, 'slideleft')


class Expressions(unittest.TestCase):
    def test_piecewise_and_wrap(self):
        expr = vr.piecewise([(0, 0.2), (2, 0.8)], var='T')
        ops = {'lt': lambda a, b: float(a < b), 'gte': lambda a, b: float(a >= b)}
        for t, want in ((-1, 0.2), (0, 0.2), (1, 0.5), (2, 0.8), (5, 0.8)):
            self.assertAlmostEqual(eval(expr, {'T': t, **ops}), want, places=4)
        self.assertNotIn('if(', expr)   # 1.5: flat sum, FFmpeg rejects deep nesting
        self.assertEqual(vr.piecewise([(1, 0.5)]), '0.5')
        lines, size = vr.wrap_lines('Доставка лекарств за час по всему району без очередей', 115, 1080)
        self.assertGreater(len(lines), 1)
        self.assertTrue(all(len(l) * size * vr.CHAR_WIDTH <= 1080 * 0.9 for l in lines))
        lines, size = vr.wrap_lines('Сверхдлинноесловобезпробеловкотороененапечататьвстроку', 115, 1080)
        self.assertLess(size, 115)
        self.assertEqual(vr.atempo_chain(4.0), ['atempo=2', 'atempo=2'])
        self.assertEqual(vr.atempo_chain(1.0), [])
        self.assertIn('Alignment=2', vr.subtitle_style(vp.SubtitleStyle()))

    def test_text_is_passed_by_file_not_on_the_command_line(self):
        p = vp.VideoProject()
        p.add_clip('c.jpg')
        p.add_text("Скидка 50%: 'кавычки', двоеточие; [скобки]")
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, 'c.jpg').write_bytes(b'x')
            p.clips[0].path = str(Path(tmp, 'c.jpg'))
            try:
                args = vr.prepare(p, Path(tmp) / 'o.mp4', Path(tmp) / 'w')
            except vr.RenderError:
                self.skipTest('нет шрифта')
            graph = args[args.index('-filter_complex') + 1]
            self.assertNotIn('кавычки', graph)
            self.assertIn('textfile=text0.txt', graph)
            self.assertIn('expansion=none', graph)
            written = ' '.join(f.read_text(encoding='utf-8') for f in sorted((Path(tmp) / 'w').glob('text*.txt')))
            self.assertIn("'кавычки'", written)
            self.assertIn('[скобки]', written)

    def test_missing_files_are_reported(self):
        p = vp.VideoProject()
        p.add_clip('/nope/a.mp4', duration=2)
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(vp.ProjectError) as err:
            vr.prepare(p, Path(tmp) / 'o.mp4', tmp)
        self.assertIn('a.mp4', str(err.exception))


@unittest.skipUnless(HAS_FFMPEG, 'FFmpeg не установлен')
class RealRender(unittest.TestCase):
    def test_full_project_renders(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            media(d)
            p = vp.VideoProject(aspect='9:16')
            p.add_clip(str(d / 'a.mp4'), duration=2.0, has_audio=True)
            p.add_clip(str(d / 'b.mp4'), duration=2.0, has_audio=False)
            p.add_clip(str(d / 'c.jpg'), image_seconds=1.5)
            p.clips[1].transition = 'slideleft'
            p.clips[2].transition, p.clips[2].fit = 'fade', 'contain'
            p.set_speed(p.clips[1].id, 2.0)
            p.clips[0].look.saturation = 30
            p.clips[0].look.lut, p.clips[0].look.lut_strength = str(d / 'warm.cube'), 60
            p.split(1.0)
            ov = p.add_overlay(str(d / 'st.png'), 0.3, 2.0, fade=0.3, opacity=0.8)
            p.set_keyframe(ov.id, 0, x=0.2, y=0.3, scale=0.2)
            p.set_keyframe(ov.id, 2, x=0.8, y=0.6, scale=0.5)
            p.add_overlay(str(d / 'a.mp4'), 2.0, 1.0, scale=0.35, x=0.75, y=0.25, volume=0.3)
            for i, anim in enumerate(vp.TEXT_ANIMATIONS):
                p.add_text('Доставка лекарств за час по всему району', start=i * 0.8, duration=1.2, animation=anim)
            p.add_music(str(d / 'm.mp3'), start=0.3)
            p.set_cues([vp.Cue(0.2, 1.2, 'Первая фраза'), vp.Cue(1.3, 2.5, 'Вторая: «тест», 100%')])
            steps = []
            out = vr.render(p, d / 'out' / 'final.mp4', progress=steps.append)
            w, h, dur, audio = probe(out)
            self.assertEqual((w, h), (1080, 1920))
            self.assertAlmostEqual(dur, p.duration(), delta=0.15)
            self.assertTrue(audio)
            self.assertEqual(steps[-1], 1.0)
            preview = vr.render(p, d / 'preview.mp4', preview=True)
            self.assertEqual(probe(preview)[:2], (540, 960))
            frame = vr.render_frame(p, 1.0, d / 'frame.png')
            from PIL import Image
            with Image.open(frame) as im:
                self.assertEqual(im.size, (540, 960))
            # The sticker is drawn where its keyframes put it.
            frame = vr.render_frame(p, 1.3, d / 'sticker.png')
            with Image.open(frame) as im:
                x, y, _ = vp.position_at(ov, 1.0)
                r, g, b = im.convert('RGB').getpixel((int(540 * x), int(960 * y)))
                self.assertGreater(r, 150)
                self.assertLess(g, 90)

    def test_cancel_stops_the_render(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            media(d)
            p = vp.VideoProject(aspect='16:9')
            p.add_clip(str(d / 'a.mp4'), duration=2.0)
            with self.assertRaises(vr.RenderError):
                vr.render(p, d / 'x.mp4', cancel=lambda: True)
            self.assertFalse((d / 'x.mp4').exists())


if __name__ == '__main__':
    unittest.main()
