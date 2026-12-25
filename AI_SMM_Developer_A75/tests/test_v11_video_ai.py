"""Version 1.1: AI edit of a video fragment and upscaling on Kie.ai (decision Q32)."""
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import media_commands as mc
import video_ai as va
import video_tools as vt
from kie_client import KieTaskFailed


class Plans(unittest.TestCase):
    def describe(self, text):
        return [(s.tool, s.prompt, s.start, s.end, s.resolution) for s in mc.fallback_video_plan(text).steps]

    def test_object_removal_with_range_is_an_edit_not_a_trim(self):
        self.assertEqual(self.describe('Убери коробку со стола с 5-й по 12-ю секунду'),
                         [('video_generative', 'Убери коробку со стола', 5.0, 12.0, '')])

    def test_style_and_upscale_are_two_steps(self):
        tools = [t for t, *_ in self.describe('сделай в стиле аниме и повысь разрешение до 4K')]
        self.assertEqual(tools, ['video_generative', 'video_upscale'])
        self.assertEqual(self.describe('улучши качество до 2K')[0][4], '2k')

    def test_old_requests_keep_their_meaning(self):
        self.assertEqual([t for t, *_ in self.describe('Сделай это видео 9:16, обрежь первую секунду и добавь субтитры')],
                         ['video_crop', 'video_trim', 'video_subtitles'])
        self.assertEqual(self.describe('убери первые 2 секунды'), [('video_trim', '', 2.0, None, '')])

    def test_model_steps_are_validated(self):
        steps = mc.validate_steps([{'tool': 'video_generative', 'prompt': 'убери провод', 'start': 2, 'end': 9},
                                   {'tool': 'video_upscale'}], 'video')
        self.assertEqual(steps[1].resolution, '1080p')
        with self.assertRaises(ValueError):
            mc.validate_steps([{'tool': 'video_generative', 'prompt': ''}], 'video')
        with self.assertRaises(ValueError):
            mc.validate_steps([{'tool': 'video_upscale', 'resolution': '8k'}], 'video')

    def test_named_trim_is_not_taken_from_the_edit_clause(self):
        plan = mc.plan_for('убери коробку с 5 по 12 секунду', 'video',
                           [{'tool': 'video_generative', 'prompt': 'убери коробку', 'start': 5, 'end': 12},
                            {'tool': 'video_trim', 'start': 1}])
        self.assertEqual(plan.steps[1].start, 1.0)


class Fragments(unittest.TestCase):
    def test_short_video_whole(self):
        self.assertEqual(va.fragment(7.0), (0.0, 7.0))

    def test_long_video_needs_a_range(self):
        with self.assertRaises(va.VideoAIError) as err:
            va.fragment(40.0)
        self.assertIn('с 5-й по 12-ю', str(err.exception))
        self.assertEqual(va.fragment(40.0, 5, 12), (5.0, 12.0))
        with self.assertRaises(va.VideoAIError):
            va.fragment(40.0, 0, 20)

    def test_short_range_widened_to_three_seconds(self):
        self.assertEqual(va.fragment(20.0, 10, 11), (10.0, 13.0))
        self.assertEqual(va.fragment(20.0, 19, 20), (17.0, 20.0))

    def test_prices(self):
        info = va.VideoInfo(duration=20, width=1920, height=1080, fps=25, audio=True)
        steps = mc.validate_steps([{'tool': 'video_generative', 'prompt': 'x', 'start': 0, 'end': 5},
                                   {'tool': 'video_trim', 'start': 0, 'end': 10}, {'tool': 'video_upscale'}], 'video')
        quotes = va.quote([steps[0], steps[2]], info)
        self.assertEqual(quotes[0].resolution, '1080p')
        self.assertAlmostEqual(quotes[0].usd, 0.755)          # 30.2 credits/s × 5 s
        quotes = va.quote(steps, info)
        self.assertAlmostEqual(quotes[1].usd, 0.075)          # 1.5 credits/s × 10 s after the trim
        self.assertIn('Итого около $0.83', va.confirmation_text(quotes))


class FakeKie:
    def __init__(self, fail_models=()):
        self.fail_models, self.tasks = set(fail_models), []

    def upload(self, path):
        return 'file://' + str(path)

    def create_task(self, model, task_input, *, approved_usd):
        self.tasks.append((model, dict(task_input), approved_usd))
        return model

    def wait(self, task_id, timeout=0, poll=0):
        if task_id in self.fail_models:
            raise KieTaskFailed(task_id, '500')
        return {'result_urls': ['https://result'], 'credits': 68}

    def download(self, url, destination):
        Path(destination).write_bytes(b'video')
        return Path(destination)


class Backup(unittest.TestCase):
    def run_edit(self, kie, start, end):
        step = mc.MediaStep(tool='video_generative', prompt='убери коробку', start=start, end=end)
        info = va.VideoInfo(duration=20, width=1280, height=720, fps=25, audio=True)
        with TemporaryDirectory() as tmp, mock.patch.object(va, 'cut', return_value=Path(tmp) / 'f.mp4'), \
                mock.patch.object(va, 'splice', return_value=Path(tmp) / 'out.mp4'), \
                mock.patch('usage_ledger.record_usage'):
            return va.generative_edit('src.mp4', step, tmp, approved_usd=0.34, client=kie, info=info)

    def test_wan_after_kling_fails_on_short_fragment(self):
        kie = FakeKie(fail_models={va.EDIT_MODEL})
        self.run_edit(kie, 0, 5)
        self.assertEqual([t[0] for t in kie.tasks], [va.EDIT_MODEL, va.EDIT_BACKUP_MODEL])
        self.assertEqual(kie.tasks[0][1]['video_urls'], kie.tasks[1][1]['video_url'] and [kie.tasks[1][1]['video_url']])
        self.assertFalse(kie.tasks[0][1]['audio'])

    def test_no_backup_for_long_fragment(self):
        kie = FakeKie(fail_models={va.EDIT_MODEL})
        with self.assertRaises(va.VideoAIError):
            self.run_edit(kie, 0, 14)
        self.assertEqual([t[0] for t in kie.tasks], [va.EDIT_MODEL])

    def test_needs_confirmed_price(self):
        step = mc.MediaStep(tool='video_generative', prompt='x')
        with self.assertRaises(va.VideoAIError):
            va.generative_edit('src.mp4', step, '.', approved_usd=None, client=FakeKie())

    def test_cloud_step_without_key_is_explained(self):
        step = mc.MediaStep(tool='video_upscale', resolution='1080p')
        self.assertIn('Kie', vt.blocker(step, vt.VideoContext()))
        self.assertIsNone(vt.blocker(step, vt.VideoContext(kie=FakeKie())))


class Splice(unittest.TestCase):
    def test_graph_keeps_sound_and_timing(self):
        info = va.VideoInfo(duration=20, width=1281, height=720, fps=25, audio=True)
        args = va.splice_args('a.mp4', 'b.mp4', 5, 12, info, 'out.mp4')
        graph = args[args.index('-filter_complex') + 1]
        self.assertIn('trim=0:5', graph)
        self.assertIn('trim=start=12', graph)
        self.assertIn('tpad=stop_mode=clone:stop_duration=7', graph)
        self.assertIn('scale=1280:720', graph)
        self.assertIn('concat=n=3', graph)
        self.assertIn('0:a:0', args)

    def test_fragment_at_the_start(self):
        info = va.VideoInfo(duration=7, width=1280, height=720, fps=25, audio=False)
        args = va.splice_args('a.mp4', 'b.mp4', 0, 3, info, 'out.mp4')
        self.assertIn('concat=n=2', args[args.index('-filter_complex') + 1])
        self.assertNotIn('0:a:0', args)


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg не установлен')
class RealFFmpeg(unittest.TestCase):
    def test_edit_crop_and_upscale_with_fake_kie(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            src = work / 'src.mp4'
            subprocess.run(['ffmpeg', '-loglevel', 'error', '-f', 'lavfi', '-i',
                            'testsrc2=size=640x360:rate=25:duration=8', '-f', 'lavfi', '-i', 'sine=duration=8',
                            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest', str(src)],
                           check=True)

            class Kie(FakeKie):
                def download(self, url, destination):
                    task = self.tasks[-1]
                    source = (task[1].get('video_urls') or [task[1].get('video_url')])[0][len('file://'):]
                    vf = 'scale=1280:720' if task[0] == va.UPSCALE_MODEL else 'negate,scale=480:272'
                    extra = ['-c:a', 'copy'] if task[0] == va.UPSCALE_MODEL else ['-an', '-t', '2.5']
                    subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-i', source, '-vf', vf, *extra,
                                    str(destination)], check=True)
                    return Path(destination)

            plan = mc.fallback_video_plan('убери коробку с 2 по 5 секунду, сделай 1:1 и повысь разрешение')
            kie = Kie()
            info = va.probe(src)
            quotes = va.quote([s for s in plan.steps if s.tool in mc.CLOUD_VIDEO_TOOLS], info)
            ctx = vt.VideoContext(kie=kie, quotes=tuple(quotes))
            with mock.patch('usage_ledger.record_usage'):
                out, done, skipped, notes = vt.run_plan(src, work / 'out.mp4', plan.steps, ctx=ctx)
            self.assertEqual((skipped, notes), ([], []))
            self.assertEqual({s.tool for s in done}, {'video_generative', 'video_crop', 'video_upscale'})
            result = va.probe(out)
            self.assertAlmostEqual(result.duration, 8, delta=0.3)
            self.assertTrue(result.audio)
            self.assertEqual([t[0] for t in kie.tasks], [va.EDIT_MODEL, va.UPSCALE_MODEL])

    def test_declined_cloud_steps_leave_local_work(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            src = work / 'src.mp4'
            subprocess.run(['ffmpeg', '-loglevel', 'error', '-f', 'lavfi', '-i',
                            'testsrc2=size=640x360:rate=25:duration=4', '-c:v', 'libx264', '-pix_fmt', 'yuv420p',
                            str(src)], check=True)
            plan = mc.fallback_video_plan('убери коробку и сделай 9:16')
            ctx = vt.VideoContext(kie=FakeKie(), quotes=())
            out, done, skipped, _notes = vt.run_plan(src, work / 'out.mp4', plan.steps, ctx=ctx)
            self.assertEqual([s.tool for s in done], ['video_crop'])
            self.assertEqual([s.tool for s in skipped], ['video_generative'])


if __name__ == '__main__':
    unittest.main()
