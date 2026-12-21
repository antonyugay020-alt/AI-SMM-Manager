"""Stage 8: typed photo/video step plans and the local video engine.

The dialogue model returns ``media_steps``; the host validates them and keeps
every part of a mixed request.  The keyword plan is only the marked fallback.
The video engine (trim, crop, colour, speed, joining, colour by a reference,
subtitles) is checked as FFmpeg arguments and, where FFmpeg exists, on real
generated clips; speech recognition is replaced by a fake model.  The Studio
wiring is checked in a real offscreen window.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

import media_commands as mc
import video_extras as vx
import video_tools as vt
from dialogue_runtime import FIELDS, DialogueContract, understand_dialogue

HERE = Path(__file__).resolve().parent
FFMPEG = bool(shutil.which('ffmpeg') and shutil.which('ffprobe'))


def decision(op='respond', **kw):
    value = dict(operation=op, artifact_kind='none', target_ids=[], source_id='current', message_ids=[],
                 reply='Готово.', reason='Решение по контексту переписки.', include_current_instruction=False,
                 new_title='', control_scope='none', use_reference=False, start=None, end=None, offset=0,
                 length=20000, schedule=None, requested_media=False, reuse_structure=False)
    value.update(kw)
    return value


def snapshot(source):
    caps = {'image_cloud_optional': True, 'video_trim_ffmpeg': True}
    return {'project_id': 'p', 'project': {'id': 'p', 'name': 'P'}, 'selected_id': None, 'messages': {},
            'documents': {}, 'sources': {'current': None}, 'current_message_id': None,
            'ui_context': {'source_path': source, 'reference_path': None, 'capabilities': caps}}


MIXED = 'убери провод и сделай потеплее, как на прошлых постах'


class KeywordFallbackTests(unittest.TestCase):
    def test_mixed_photo_request_keeps_every_part(self):
        plan = mc.fallback_photo_plan(MIXED)
        self.assertEqual(plan.source, 'keywords')
        self.assertEqual(plan.tools(), ['photo_remove', 'photo_color'])
        self.assertEqual(plan.steps[0].target, 'провод')
        self.assertEqual(plan.steps[1].warmth, 25)
        self.assertEqual(plan.unparsed, ['как на прошлых постах'])

    def test_colour_words_merge_into_one_step(self):
        plan = mc.fallback_photo_plan('сделай ярче и теплее, сочнее, как на эталоне')
        self.assertEqual(plan.tools(), ['photo_color'])
        step = plan.steps[0]
        self.assertEqual((step.brightness, step.warmth, step.saturation, step.use_reference), (15, 25, 20, True))

    def test_stage7_routing_is_unchanged(self):
        import photo_panel as pp
        self.assertEqual(pp.classify('сделай теплее, как на эталоне'), 'color')
        self.assertEqual(pp.classify('убери провод слева'), 'remove')
        self.assertEqual(pp.classify('убери фон'), 'generative')
        self.assertEqual(pp.classify('добавь на стол чашку'), 'generative')
        self.assertEqual(pp.classify('замени цвет вывески'), 'generative')
        self.assertEqual(pp.classify('просто так'), 'generative')

    def test_video_request_with_several_steps(self):
        plan = mc.fallback_video_plan('обрежь первые 3 секунды, сделай 9:16 и субтитры, чуть теплее')
        self.assertEqual(plan.tools(), ['video_trim', 'video_crop', 'video_subtitles', 'video_color'])
        self.assertEqual((plan.steps[0].start, plan.steps[0].end), (3.0, None))
        self.assertEqual(plan.steps[1].aspect, '9:16')
        plan = mc.fallback_video_plan('с 5 по 12 секунду, замедли в 2 раза, квадрат')
        self.assertEqual([(s.tool, s.start, s.end, s.speed, s.aspect) for s in plan.steps],
                         [('video_trim', 5.0, 12.0, None, ''), ('video_speed', None, None, 0.5, ''),
                          ('video_crop', None, None, None, '1:1')])
        self.assertEqual(mc.fallback_video_plan('что-то непонятное').unparsed, ['что-то непонятное'])


class StepValidationTests(unittest.TestCase):
    def test_model_steps_round_trip(self):
        raw = [{'tool': 'photo_remove', 'target': 'провод'}, {'tool': 'photo_color', 'warmth': 20, 'use_reference': True}]
        steps = mc.validate_steps(raw, 'photo')
        self.assertEqual([s.tool for s in steps], ['photo_remove', 'photo_color'])
        self.assertEqual(mc.from_dicts([s.to_dict() for s in steps]), steps)
        text = mc.describe_plan(steps)
        self.assertIn('1. Удалить объект: провод', text)
        self.assertIn('2. Цвет: по эталону, теплота +20', text)

    def test_bad_steps_are_rejected(self):
        bad = [
            ([{'tool': 'video_crop', 'aspect': '9:16'}], 'photo'),
            ([{'tool': 'photo_color', 'warmth': 20}], 'video'),
            ([{'tool': 'photo_color'}], 'photo'),
            ([{'tool': 'photo_color', 'warmth': 200}], 'photo'),
            ([{'tool': 'photo_color', 'warmth': 2.5}], 'photo'),
            ([{'tool': 'photo_color', 'warmth': 10, 'extra': 1}], 'photo'),
            ([{'tool': 'photo_remove'}], 'photo'),
            ([{'tool': 'photo_generative', 'prompt': '  '}], 'photo'),
            ([{'tool': 'video_trim'}], 'video'),
            ([{'tool': 'video_trim', 'start': 5, 'end': 2}], 'video'),
            ([{'tool': 'video_trim', 'start': -1}], 'video'),
            ([{'tool': 'video_trim', 'start': float('nan')}], 'video'),
            ([{'tool': 'video_crop', 'aspect': '3:2'}], 'video'),
            ([{'tool': 'video_speed', 'speed': 8}], 'video'),
            ([{'tool': 'video_crop', 'aspect': '9:16'}, {'tool': 'video_crop', 'aspect': '1:1'}], 'video'),
            ([{'tool': 'unknown'}], 'photo'),
            ({'tool': 'photo_color'}, 'photo'),
            ([{'tool': 'photo_color', 'warmth': 5}] * 9, 'photo'),
        ]
        for raw, kind in bad:
            with self.subTest(raw=raw, kind=kind), self.assertRaises(ValueError):
                mc.validate_steps(raw, kind)

    def test_plan_for_prefers_model_steps(self):
        plan = mc.plan_for(MIXED, 'photo', [{'tool': 'photo_color', 'warmth': 30}])
        self.assertEqual((plan.source, plan.tools()), ('model', ['photo_color']))
        self.assertEqual(mc.plan_for(MIXED, 'photo', []).source, 'keywords')


class DialogueContractTests(unittest.TestCase):
    def test_schema_offers_optional_media_steps(self):
        contract = DialogueContract('сделай', snapshot('clip.mp4'))
        schema = contract.schema()
        self.assertIn('media_steps', schema['properties'])
        self.assertNotIn('media_steps', schema['required'])
        self.assertEqual(schema['properties']['media_steps']['items']['properties']['tool']['enum'], list(mc.TOOLS))
        self.assertIn('video_edit', contract.available_operations())
        self.assertNotIn('video_edit', DialogueContract('сделай', snapshot('photo.jpg')).available_operations())
        no_ffmpeg = snapshot('clip.mp4')
        no_ffmpeg['ui_context']['capabilities']['video_trim_ffmpeg'] = False
        self.assertNotIn('video_edit', DialogueContract('сделай', no_ffmpeg).available_operations())

    def test_image_edit_carries_validated_steps(self):
        contract = DialogueContract(MIXED, snapshot('photo.jpg'))
        steps = [{'tool': 'photo_remove', 'target': 'провод'}, {'tool': 'photo_color', 'warmth': 20}]
        plan = contract.validate(decision('image_edit', media_steps=steps))
        self.assertEqual([s['tool'] for s in plan.action['media_steps']], ['photo_remove', 'photo_color'])
        self.assertEqual(plan.action['media_steps'][1]['warmth'], 20)
        # The model may leave steps out: the photo window then uses the marked fallback.
        self.assertEqual(contract.validate(decision('image_edit')).action['media_steps'], [])
        with self.assertRaises(ValueError):
            contract.validate(decision('image_edit', media_steps=[{'tool': 'video_crop', 'aspect': '9:16'}]))

    def test_video_edit_needs_steps(self):
        contract = DialogueContract('обрежь и сделай вертикально', snapshot('clip.mp4'))
        plan = contract.validate(decision('video_edit', media_steps=[{'tool': 'video_trim', 'start': 3},
                                                                     {'tool': 'video_crop', 'aspect': '9:16'}]))
        self.assertEqual([s['tool'] for s in plan.action['media_steps']], ['video_trim', 'video_crop'])
        for steps in ([], [{'tool': 'photo_color', 'warmth': 10}]):
            with self.subTest(steps=steps), self.assertRaises(ValueError):
                contract.validate(decision('video_edit', media_steps=steps))

    def test_other_actions_keep_their_shape(self):
        contract = DialogueContract('привет', snapshot('photo.jpg'))
        plan = contract.validate(decision())
        self.assertEqual(set(plan.action), set(FIELDS) | {'media_steps'})
        plan = contract.validate(decision(media_steps=[{'tool': 'photo_color', 'warmth': 10}]))
        self.assertEqual(plan.action['media_steps'], [])
        self.assertIn('media_steps_apply_only_to_media_operations', [n['basis'] for n in plan.normalizations])
        with self.assertRaises(ValueError):
            contract.validate(decision(extra=True))

    def test_model_is_told_to_split_mixed_requests(self):
        seen = {}

        def fake(payload, **_kw):
            seen['payload'] = payload
            return {'message': {'content': json.dumps(decision(
                'image_edit', media_steps=[{'tool': 'photo_remove', 'target': 'провод'},
                                           {'tool': 'photo_color', 'warmth': 20}]), ensure_ascii=False)}}
        with patch('central_dialogue_transport.request_central_dialogue', side_effect=fake):
            plan = understand_dialogue(MIXED, snapshot('photo.jpg'), model='qwen3:8b')
        self.assertIn('media_steps', seen['payload']['messages'][0]['content'])
        self.assertIn('media_steps', seen['payload']['format']['properties'])
        self.assertEqual(len(plan.action['media_steps']), 2)


class VideoEngineTests(unittest.TestCase):
    def steps(self, raw):
        return mc.validate_steps(raw, 'video')

    def test_arguments_for_trim_crop_colour_speed(self):
        job = vt.build_job('in.mp4', 'out.mp4', self.steps([
            {'tool': 'video_trim', 'start': 2, 'end': 6}, {'tool': 'video_crop', 'aspect': '9:16'},
            {'tool': 'video_color', 'brightness': 10, 'warmth': 25}, {'tool': 'video_speed', 'speed': 4}]))
        a = job.args
        # Trim bounds are input options, so the fragment is measured before the speed change.
        self.assertLess(a.index('-ss'), a.index('-i'))
        self.assertLess(a.index('-t'), a.index('-i'))
        self.assertEqual(a[a.index('-t') + 1], '4')
        vf = a[a.index('-vf') + 1]
        self.assertIn('crop=w=min(iw\\,ih*9/16):h=min(ih\\,iw*16/9)', vf)
        self.assertIn('eq=brightness=0.03', vf)
        self.assertIn('colorbalance=rs=0.1', vf)
        self.assertIn('setpts=PTS/4', vf)
        self.assertEqual(a[a.index('-af') + 1], 'atempo=2,atempo=2')
        self.assertIn('libx264', a)
        self.assertEqual(a[-1], 'out.mp4')
        self.assertEqual(vt.atempo_chain(0.25), ['atempo=0.5', 'atempo=0.5'])
        self.assertIn('h264_nvenc', vt.build_job('in.mp4', 'o.mp4', job.done, nvenc=True).args)
        silent = vt.build_job('in.mp4', 'o.mp4', job.done, has_audio=False).args
        self.assertNotIn('-af', silent)
        self.assertNotIn('0:a:0?', silent)

    def test_steps_without_what_they_need_are_reported(self):
        job = vt.build_job('in.mp4', 'out.mp4', self.steps([
            {'tool': 'video_crop', 'aspect': '4:5'}, {'tool': 'video_subtitles'},
            {'tool': 'video_color', 'use_reference': True, 'warmth': 10}]))
        self.assertEqual([s.tool for s in job.done], ['video_crop', 'video_color'])
        self.assertEqual([s.tool for s in job.skipped], ['video_subtitles', 'video_color'])
        with self.assertRaises(vt.VideoToolError):
            vt.build_job('in.mp4', 'out.mp4', self.steps([{'tool': 'video_subtitles'},
                                                          {'tool': 'video_join', 'target': 'прошлый ролик'}]))
        subs, join, ref = self.steps([{'tool': 'video_subtitles'}, {'tool': 'video_join', 'target': 'все'},
                                      {'tool': 'video_color', 'use_reference': True}])
        self.assertIn('faster-whisper', vt.blocker(subs))
        self.assertIn('два ролика', vt.blocker(join))
        self.assertIn('Эталон', vt.blocker(ref))
        ctx = vt.VideoContext(reference='ref.jpg', clips=('a.mp4', 'b.mp4'), transcriber=object())
        self.assertEqual([vt.blocker(s, ctx) for s in (subs, join, ref)], [None, None, None])
        full = vt.build_job('in.mp4', 'out.mp4', [ref, subs], ctx=ctx, lut='grade.cube', subtitles='subs.srt')
        vf = full.args[full.args.index('-vf') + 1]
        self.assertTrue(vf.startswith('lut3d=file=grade.cube'))
        self.assertTrue(vf.endswith("'"))
        self.assertIn('subtitles=filename=subs.srt:charenc=UTF-8', vf)
        self.assertEqual(full.skipped, [])
        # Recognition found no speech: the subtitle step is reported, the rest runs.
        no_text = vt.build_job('in.mp4', 'out.mp4', [ref, subs], ctx=ctx, lut='grade.cube')
        self.assertEqual([s.tool for s in no_text.skipped], ['video_subtitles'])
        with self.assertRaises(vx.VideoExtraError):
            vx.subtitles_filter('C:/x/subs.srt')
        from video_edit_worker import plan_message
        text = plan_message(mc.plan_for('', 'video', [{'tool': 'video_crop', 'aspect': '9:16'},
                                                      {'tool': 'video_subtitles'}]))
        self.assertIn('Не могу выполнить: Субтитры (нужен пакет faster-whisper', text)
        text = plan_message(mc.plan_for('', 'video', [{'tool': 'video_join', 'target': 'все'}]), ctx)
        self.assertIn('Склеиваю по порядку: a.mp4, b.mp4.', text)
        self.assertNotIn('Не могу', text)

    def test_runner_falls_back_to_cpu_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as home:
            src = Path(home) / 'in.mp4'
            src.write_bytes(b'video')
            out = Path(home) / 'processed' / 'out.mp4'
            calls = []

            def run(args, **_kw):
                calls.append(args)
                if args[0] == 'ffprobe':
                    return subprocess.CompletedProcess(args, 0, '0\n', '')
                if args[:3] == ['ffmpeg', '-hide_banner', '-encoders']:
                    return subprocess.CompletedProcess(args, 0, 'V..... h264_nvenc', '')
                if 'h264_nvenc' in args:
                    return subprocess.CompletedProcess(args, 1, '', 'no device')
                Path(args[-1]).write_bytes(b'result')
                return subprocess.CompletedProcess(args, 0, '', '')
            steps = self.steps([{'tool': 'video_crop', 'aspect': '1:1'}])
            path, done, skipped, notes = vt.run_plan(src, out, steps, run=run,
                                                     which=lambda _n: '/usr/bin/ffmpeg')
            self.assertEqual(path.read_bytes(), b'result')
            self.assertEqual(notes, [])
            self.assertTrue(any('h264_nvenc' in c for c in calls))
            self.assertIn('libx264', calls[-1])
            self.assertEqual(src.read_bytes(), b'video')
            with self.assertRaises(FileExistsError):
                vt.run_plan(src, out, steps, run=run, which=lambda _n: '/usr/bin/ffmpeg')
            with self.assertRaises(vt.VideoToolError):
                vt.run_plan(src, out.with_name('x.mp4'), steps, run=run, which=lambda _n: None)

    @unittest.skipUnless(FFMPEG, 'FFmpeg is not installed on this runner')
    def test_real_clip(self):
        with tempfile.TemporaryDirectory() as home:
            src = Path(home) / 'clip.mp4'
            subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i',
                            'testsrc=size=640x360:rate=25:duration=6', '-f', 'lavfi', '-i',
                            'sine=frequency=440:duration=6', '-shortest', '-c:v', 'libx264', '-pix_fmt', 'yuv420p',
                            '-c:a', 'aac', str(src)], check=True, capture_output=True, timeout=120)
            plan = mc.fallback_video_plan('с 1 по 5, сделай 9:16, ускорь в 2 раза, ярче и субтитры')
            out = Path(home) / 'out.mp4'
            path, done, skipped, _notes = vt.run_plan(src, out, plan.steps)
            info = json.loads(subprocess.run(
                ['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type,width,height:format=duration',
                 '-of', 'json', str(path)], capture_output=True, text=True, check=True).stdout)
            video = next(s for s in info['streams'] if s['codec_type'] == 'video')
            self.assertLess(video['width'], video['height'])
            self.assertAlmostEqual(video['width'] / video['height'], 9 / 16, delta=0.02)
            self.assertAlmostEqual(float(info['format']['duration']), 2.0, delta=0.3)
            self.assertIn('audio', [s['codec_type'] for s in info['streams']])
            self.assertEqual([s.tool for s in skipped], ['video_subtitles'])


class FakeWord:
    def __init__(self, word, start, end):
        self.word, self.start, self.end = word, start, end


class FakeSegment:
    def __init__(self, start, end, text, words=()):
        self.start, self.end, self.text, self.words = start, end, text, list(words)


class FakeTranscriber:
    """Stands in for voice_engine.Transcriber: no model download in tests."""
    _factory = object()

    def __init__(self, text='Привет это проверка субтитров на русском языке и ещё немного слов'):
        self.text, self.calls = text, []

    def load(self):
        return self

    def transcribe(self, audio, **kw):
        # rc7: samples (float32 array) reach the model, never a file path.
        self.calls.append(('samples' if hasattr(audio, 'dtype') else Path(audio).name, kw))
        words = [FakeWord(w, 0.2 + i * 0.3, 0.45 + i * 0.3) for i, w in enumerate(self.text.split())]
        return [FakeSegment(0.2, 0.45 + len(words) * 0.3, self.text, words)] if words else [], None


class VideoExtrasTests(unittest.TestCase):
    def test_cues_are_short_and_follow_speed(self):
        words = [FakeWord(w, i * 0.5, i * 0.5 + 0.4) for i, w in enumerate(
            'один два три четыре пять шесть семь восемь девять десять одиннадцать двенадцать'.split())]
        cues = vx.cues_from_segments([FakeSegment(0, 6, 'x', words), FakeSegment(7, 8, ' Финал. ')])
        self.assertTrue(all(len(c.text) <= vx.CUE_CHARS for c in cues))
        self.assertTrue(all(c.end - c.start <= vx.CUE_SECONDS + 0.5 for c in cues))
        self.assertEqual(cues[-1].text, 'Финал.')
        self.assertEqual(' '.join(c.text for c in cues[:-1]), ' '.join(w.word for w in words))
        srt = vx.to_srt([vx.Cue(1.0, 3.0, 'Строка\nодна'), vx.Cue(62.5, 64.0, 'два')], speed=2)
        self.assertEqual(srt, '1\n00:00:00,500 --> 00:00:01,500\nСтрока одна\n\n'
                              '2\n00:00:31,250 --> 00:00:32,000\nдва\n')

    def test_join_arguments(self):
        infos = [vx.ClipInfo(1081, 1920, 5.0, True), vx.ClipInfo(640, 360, 3.25, False)]
        args = vx.join_args(['a.mp4', 'b.mp4'], infos, 'joined.mp4')
        graph = args[args.index('-filter_complex') + 1]
        self.assertIn('anullsrc=r=48000:cl=stereo', args)
        self.assertEqual(args[args.index('anullsrc=r=48000:cl=stereo') - 2], '3.25')
        self.assertIn('[0:v:0]scale=w=1080:h=1920:force_original_aspect_ratio=decrease,pad=w=1080:h=1920', graph)
        self.assertIn('[2:a]aresample=48000', graph)       # the silence of clip 2
        self.assertIn('[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]', graph)
        silent = vx.join_args(['a.mp4', 'b.mp4'], [vx.ClipInfo(640, 360, None, False)] * 2, 'j.mp4')
        self.assertIn('concat=n=2:v=1:a=0[v]', silent[silent.index('-filter_complex') + 1])
        self.assertNotIn('-c:a', silent)
        with self.assertRaises(vx.VideoExtraError):
            vx.join_args(['a.mp4'], infos[:1], 'j.mp4')

    def test_probe_reads_rotation(self):
        data = {'streams': [{'codec_type': 'video', 'width': 1920, 'height': 1080,
                             'side_data_list': [{'rotation': -90}]}, {'codec_type': 'audio'}],
                'format': {'duration': '12.5'}}

        def run(args, **_kw):
            return subprocess.CompletedProcess(args, 0, json.dumps(data), '')
        info = vx.probe('phone.mp4', run=run, which=lambda _n: '/usr/bin/ffprobe')
        self.assertEqual((info.width, info.height, info.duration, info.has_audio), (1080, 1920, 12.5, True))
        with self.assertRaises(vx.VideoExtraError):
            vx.probe('phone.mp4', run=run, which=lambda _n: None)

    def test_reference_lut(self):
        import numpy as np
        same = (np.array([50.0, 0.0, 0.0]), np.array([20.0, 10.0, 10.0]))
        lines = vx.lut_text(same, same, size=5).splitlines()
        self.assertEqual(lines[1], 'LUT_3D_SIZE 5')
        values = np.array([[float(v) for v in line.split()] for line in lines[2:]])
        self.assertEqual(values.shape, (125, 3))
        axis = np.arange(5) / 4
        b, g, r = np.meshgrid(axis, axis, axis, indexing='ij')
        grid = np.stack([r, g, b], axis=-1).reshape(-1, 3)
        self.assertLess(np.abs(values - grid).max(), 2 / 255)   # equal statistics change nothing
        warm = (np.array([50.0, 10.0, 25.0]), np.array([20.0, 10.0, 10.0]))
        moved = np.array([[float(v) for v in line.split()] for line in vx.lut_text(same, warm, size=5).splitlines()[2:]])
        self.assertGreater((moved[:, 0] - moved[:, 2]).mean(), (grid[:, 0] - grid[:, 2]).mean())

    def test_failed_subtitles_do_not_stop_the_edit(self):
        with tempfile.TemporaryDirectory() as home:
            src = Path(home) / 'in.mp4'
            src.write_bytes(b'video')
            out = Path(home) / 'out.mp4'

            def run(args, **kw):
                if args[0] == 'ffprobe':
                    return subprocess.CompletedProcess(args, 0, '0\n', '')
                if '-encoders' in args:
                    return subprocess.CompletedProcess(args, 0, '', '')
                if args[-1].endswith('.wav'):
                    return subprocess.CompletedProcess(args, 1, '', 'broken audio')
                self.assertIn('cwd', kw)
                Path(args[-1]).write_bytes(b'result')
                return subprocess.CompletedProcess(args, 0, '', '')
            steps = mc.validate_steps([{'tool': 'video_crop', 'aspect': '1:1'}, {'tool': 'video_subtitles'}], 'video')
            path, done, skipped, notes = vt.run_plan(src, out, steps, ctx=vt.VideoContext(transcriber=FakeTranscriber()),
                                                     run=run, which=lambda _n: '/usr/bin/' + _n)
            self.assertEqual(path.read_bytes(), b'result')
            self.assertEqual([s.tool for s in skipped], ['video_subtitles'])
            self.assertTrue(notes[0].startswith('Субтитры: Не удалось извлечь звук'), notes)
            self.assertFalse(out.with_suffix('.srt').exists())

    @unittest.skipUnless(FFMPEG, 'FFmpeg is not installed on this runner')
    def test_real_join_reference_colour_and_subtitles(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as home:
            home = Path(home)
            a, b, ref = home / 'a.mp4', home / 'b.mp4', home / 'warm.jpg'
            make = ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi']
            subprocess.run(make + ['-i', 'testsrc=size=640x360:rate=25:duration=4', '-f', 'lavfi', '-i',
                                   'sine=frequency=440:duration=4', '-shortest', '-c:v', 'libx264',
                                   '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(a)], check=True, timeout=120)
            subprocess.run(make + ['-i', 'testsrc2=size=360x640:rate=30:duration=3', '-c:v', 'libx264',
                                   '-pix_fmt', 'yuv420p', str(b)], check=True, timeout=120)
            Image.new('RGB', (200, 200), (210, 120, 50)).save(ref)
            transcriber = FakeTranscriber()
            ctx = vt.VideoContext(reference=str(ref), clips=(str(a), str(b)), transcriber=transcriber)
            steps = mc.validate_steps([{'tool': 'video_join', 'target': 'оба ролика'},
                                       {'tool': 'video_crop', 'aspect': '9:16'},
                                       {'tool': 'video_color', 'use_reference': True},
                                       {'tool': 'video_subtitles'}, {'tool': 'video_speed', 'speed': 2}], 'video')
            progress = []
            path, done, skipped, notes = vt.run_plan(a, home / 'out' / 'result.mp4', steps, ctx=ctx,
                                                     notify=progress.append)
            self.assertEqual(skipped, [])
            self.assertEqual(len(done), 5)
            self.assertEqual(transcriber.calls[0][0], 'samples')
            self.assertTrue(transcriber.calls[0][1]['word_timestamps'])
            self.assertIn('Склеиваю ролики…', progress)
            srt = (home / 'out' / 'result.srt').read_text(encoding='utf-8')
            self.assertIn('00:00:00,100 --> ', srt)          # 0.2 s at double speed
            self.assertIn('result.srt', notes[-1])
            info = json.loads(subprocess.run(
                ['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type,width,height:format=duration',
                 '-of', 'json', str(path)], capture_output=True, text=True, check=True).stdout)
            video = next(s for s in info['streams'] if s['codec_type'] == 'video')
            self.assertAlmostEqual(video['width'] / video['height'], 9 / 16, delta=0.02)
            self.assertAlmostEqual(float(info['format']['duration']), 3.5, delta=0.3)
            self.assertIn('audio', [s['codec_type'] for s in info['streams']])
            frame = home / 'frame.png'
            subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-ss', '2.5', '-i', str(path),
                            '-frames:v', '1', str(frame)], check=True, timeout=60)
            r, g, bl = Image.open(frame).convert('RGB').resize((1, 1), Image.BILINEAR).getpixel((0, 0))
            self.assertGreater(r, bl)                        # moved towards the warm reference
            self.assertEqual(a.stat().st_size > 0 and b.stat().st_size > 0, True)


GUI_SCRIPT = textwrap.dedent(r'''
import faulthandler, json, subprocess, sys, time
faulthandler.dump_traceback_later(150, exit=True)
from pathlib import Path
from PySide6.QtWidgets import QApplication, QMessageBox
messages = []
QMessageBox.warning = staticmethod(lambda *a, **k: messages.append(a[1:]))
QMessageBox.information = staticmethod(lambda *a, **k: messages.append(a[1:]))
import app as appmod
from test_stage7_photo_tools import gradient
qapp = QApplication.instance() or QApplication([])
studio = appmod.Studio(); studio.resize(1400, 900); studio.show()
chat = []
original_append = studio.append_chat
def record(who, text, *a, **k):
    chat.append([who, text]); return original_append(who, text, *a, **k)
studio.append_chat = record
pid = studio.core.projects.create(appmod.storage_base(), 'Кофейня', 'Кофейня', 'Кофейня у дома', appmod.now())
studio.refresh_projects(pid)
media = Path(sys.argv[1])
def pump(n=6):
    for _ in range(n):
        qapp.processEvents()
out = {}
studio.show_section('content'); pump()
photo = media / 'photo.jpg'; gradient(400, 300).save(photo)
studio.source.show_file(str(photo))
steps = [{'tool': 'photo_remove', 'target': 'провод'}, {'tool': 'photo_color', 'warmth': 20, 'contrast': 10}]
out['routed'] = studio.route_photo_tools('убери провод и сделай потеплее', None, steps)
d = studio.photo_tools_dialog; pump()
out['tab'] = d.tabs.tabText(d.tabs.currentIndex())
out['sliders'] = [d.warmth.value(), d.contrast.value()]
out['plan_label'] = d.plan_label.text()
d.reject(); pump()
out['video'] = None
if sys.argv[2] == '1':
    clip = media / 'clip.mp4'
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i',
                    'testsrc=size=640x360:rate=25:duration=4', '-f', 'lavfi', '-i', 'sine=duration=4',
                    '-shortest', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(clip)],
                   check=True, timeout=120)
    studio.source.show_file(str(clip))
    from types import SimpleNamespace
    from test_stage8_media_commands import FakeTranscriber
    studio.voice = SimpleNamespace(transcriber=FakeTranscriber(), assistant_replied=lambda text: None,
                                   shutdown=lambda: None)
    from video_edit_worker import start_video_edit
    worker = start_video_edit(studio, [{'tool': 'video_crop', 'aspect': '9:16'}, {'tool': 'video_subtitles'}])
    studio.video_worker = worker
    t = time.time()
    while studio.video_worker is not None and time.time() - t < 120:
        pump(2); time.sleep(0.05)
    pump()
    out['video'] = studio.db.execute("SELECT COUNT(*) FROM project_files WHERE project_id=? AND kind='video' "
                                     "AND path LIKE '%.mp4' AND path LIKE '%processed%'", (pid,)).fetchone()[0]
out['chat'] = chat
out['messages'] = [list(m) for m in messages]
print('RESULT' + json.dumps(out, ensure_ascii=False))
''')


class StudioStage8Tests(unittest.TestCase):
    def test_real_window_uses_model_steps(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as media:
            env = dict(os.environ, AI_SMM_TEST_ROOT=home, QT_QPA_PLATFORM='offscreen',
                       AI_SMM_DISABLE_KEYRING='1', ANTHROPIC_API_KEY='', KIE_AI_API_KEY='')
            proc = subprocess.run([sys.executable, '-c', GUI_SCRIPT, media, '1' if FFMPEG else '0'],
                                  cwd=str(HERE), env=env, capture_output=True, text=True, timeout=300)
        line = [l for l in proc.stdout.splitlines() if l.startswith('RESULT')]
        self.assertTrue(line, proc.stdout[-2000:] + proc.stderr[-4000:])
        out = json.loads(line[0][6:])
        self.assertTrue(out['routed'])
        self.assertEqual(out['tab'], 'Удалить объект')
        self.assertEqual(out['sliders'], [20, 10])       # the colour part is not lost
        self.assertIn('1. Удалить объект: провод', out['plan_label'])
        self.assertIn('2. Цвет: контраст +10, теплота +20', out['plan_label'])
        said = '\n'.join(text for _who, text in out['chat'])
        self.assertIn('План по вашей просьбе', said)
        if FFMPEG:
            self.assertEqual(out['video'], 1, said)
            self.assertNotIn('Не могу выполнить', said)
            self.assertIn('Видео сохранено отдельным файлом', said)
            self.assertIn('Текст субтитров сохранён рядом с видео', said)
        self.assertEqual(out['messages'], [])


if __name__ == '__main__':
    unittest.main()
