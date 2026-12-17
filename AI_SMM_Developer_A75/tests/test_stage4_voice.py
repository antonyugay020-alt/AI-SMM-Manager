"""Stage 4: local voice mode (push-to-talk, F9, conversation, barge-in, stop)."""
import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import numpy as np

import voice_engine as ve

HERE = Path(__file__).resolve().parent
PROD = HERE.parent.parent / 'AI_SMM_Work_Architecture_A75'


def silence(ms, level=0.001):
    n = ve.SAMPLE_RATE * ms // 1000
    rng = np.random.default_rng(1)
    return (rng.standard_normal(n) * level).astype('float32')


def speech(ms, amp=0.2):
    n = ve.SAMPLE_RATE * ms // 1000
    t = np.arange(n) / ve.SAMPLE_RATE
    return (np.sin(2 * np.pi * 220 * t) * amp).astype('float32')


def run_frames(detector, *parts):
    results = []
    for frame in ve.frames(parts):
        out = detector.feed(frame)
        if out is not None:
            results.append(out)
    return results


class DetectorTests(unittest.TestCase):
    def test_phrase_ends_after_silence_and_keeps_preroll(self):
        det = ve.UtteranceDetector()
        out = run_frames(det, silence(600), speech(1000), silence(1200))
        self.assertEqual(len(out), 1)
        seconds = len(out[0]) / ve.SAMPLE_RATE
        self.assertGreater(seconds, 1.0)   # speech plus pre-roll and tail
        self.assertLess(seconds, 2.5)

    def test_noise_alone_is_not_a_phrase(self):
        det = ve.UtteranceDetector()
        self.assertEqual(run_frames(det, silence(3000, 0.004)), [])

    def test_click_shorter_than_start_is_ignored(self):
        det = ve.UtteranceDetector()
        self.assertEqual(run_frames(det, silence(600), speech(60), silence(2000)), [])

    def test_long_monologue_is_cut_at_max(self):
        det = ve.UtteranceDetector(max_ms=2000)
        out = run_frames(det, silence(600), speech(5000))
        self.assertGreaterEqual(len(out), 1)

    def test_barge_in_needs_sustained_loud_sound(self):
        barge = ve.BargeInDetector(noise=0.005)
        hits = [barge.feed(f) for f in ve.frames([speech(100, 0.3)])]
        self.assertFalse(any(hits))
        barge.reset()
        hits = [barge.feed(f) for f in ve.frames([speech(500, 0.3)])]
        self.assertTrue(any(hits))
        barge.reset()
        quiet = [barge.feed(f) for f in ve.frames([speech(1000, 0.01)])]
        self.assertFalse(any(quiet))

    def test_frames_splits_uneven_blocks(self):
        blocks = [np.zeros(100, 'float32'), np.zeros(900, 'float32')]
        sizes = [len(f) for f in ve.frames(blocks)]
        self.assertEqual(sizes, [ve.FRAME_SAMPLES, ve.FRAME_SAMPLES])


class TextTests(unittest.TestCase):
    def test_stop_phrase_is_the_whole_utterance_only(self):
        self.assertTrue(ve.is_stop_phrase('Стоп!'))
        self.assertTrue(ve.is_stop_phrase('  закончить разговор. '))
        self.assertFalse(ve.is_stop_phrase('стоп, сделай пост про витамины'))
        self.assertFalse(ve.is_stop_phrase(''))

    def test_speakable_text_drops_links_and_marks(self):
        text = '## План\n- **Пост** про [витамины](https://x.ru)\n```code```\nСм. https://a.b/c'
        spoken = ve.speakable_text(text)
        self.assertNotIn('http', spoken)
        self.assertNotIn('*', spoken)
        self.assertNotIn('#', spoken)
        self.assertIn('витамины', spoken)

    def test_long_reply_is_cut_with_pointer_to_chat(self):
        spoken = ve.speakable_text('Первое предложение. ' * 100, limit=200)
        self.assertLess(len(spoken), 260)
        self.assertTrue(spoken.endswith('Полный ответ — в чате.'))


class FakeWhisper:
    created = []

    def __init__(self, name, device, compute_type):
        FakeWhisper.created.append((name, device, compute_type))
        if device == 'cuda' and getattr(FakeWhisper, 'no_cuda', False):
            raise RuntimeError('CUDA driver missing')

    def transcribe(self, audio, **kwargs):
        self.kwargs = kwargs
        return iter([SimpleNamespace(text=' Сделай пост '), SimpleNamespace(text='про витамины. ')]), None


class TranscriberTests(unittest.TestCase):
    def setUp(self):
        FakeWhisper.created = []
        FakeWhisper.no_cuda = False

    def test_profile_drives_model_and_text_is_joined(self):
        tr = ve.Transcriber({'whisper_model': 'medium', 'whisper_device': 'cuda'}, factory=FakeWhisper)
        self.assertEqual(tr.transcribe(speech(1000)), 'Сделай пост про витамины.')
        self.assertEqual(FakeWhisper.created, [('medium', 'cuda', 'float16')])
        self.assertEqual(tr._model.kwargs['language'], 'ru')

    def test_cuda_failure_falls_back_to_cpu(self):
        FakeWhisper.no_cuda = True
        tr = ve.Transcriber({'whisper_model': 'small', 'whisper_device': 'cuda'}, factory=FakeWhisper)
        tr.load()
        self.assertEqual(tr.device, 'cpu')
        self.assertEqual(FakeWhisper.created[-1], ('small', 'cpu', 'int8'))

    def test_profile_callable_runs_only_on_first_use(self):
        calls = []
        tr = ve.Transcriber(lambda: calls.append(1) or {'whisper_model': 'small'}, factory=FakeWhisper)
        self.assertEqual(calls, [])
        tr.transcribe(speech(500))
        self.assertEqual(calls, [1])

    def test_too_short_audio_is_not_sent_to_model(self):
        tr = ve.Transcriber({}, factory=FakeWhisper)
        self.assertEqual(tr.transcribe(speech(100)), '')
        self.assertFalse(tr.loaded)


class SynthAndDownloadTests(unittest.TestCase):
    def test_voice_urls(self):
        model, config = ve.voice_urls('ru_RU-irina-medium')
        self.assertIn('/ru/ru_RU/irina/medium/ru_RU-irina-medium.onnx', model)
        self.assertTrue(config.split('?')[0].endswith('.onnx.json'))

    def test_download_writes_both_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            def urlopen(url, timeout):
                return io.BytesIO(b'{"audio": {"sample_rate": 22050}}' if '.json' in url else b'ONNX')
            ve.download_voice(Path(tmp), urlopen=urlopen)
            self.assertTrue(ve.voice_installed(Path(tmp)))
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()),
                             ['ru_RU-irina-medium.onnx', 'ru_RU-irina-medium.onnx.json'])

    def test_broken_download_leaves_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            urlopen = lambda url, timeout: io.BytesIO(b'<html>error</html>')
            with self.assertRaises(Exception):
                ve.download_voice(Path(tmp), urlopen=urlopen)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_synthesize_returns_int16(self):
        with tempfile.TemporaryDirectory() as tmp:
            model, config = ve.voice_files(Path(tmp))
            model.write_bytes(b'x')
            config.write_text('{}')
            chunk = SimpleNamespace(sample_rate=22050, audio_float_array=np.array([0.0, 0.5, -2.0], 'float32'))
            voice = SimpleNamespace(synthesize=lambda text: [chunk])
            synth = ve.Synthesizer(Path(tmp), loader=lambda m, config_path: voice)
            audio, rate = synth.synthesize('Привет')
            self.assertEqual(rate, 22050)
            self.assertEqual(audio.dtype, np.int16)
            self.assertEqual(int(audio[2]), -32767)

    def test_missing_voice_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ve.VoiceUnavailable):
                ve.Synthesizer(Path(tmp)).load()


class FakeStream:
    def __init__(self, callback):
        self.callback = callback

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def push(self, audio):
        for frame in ve.frames([audio]):
            self.callback(frame.reshape(-1, 1), len(frame), None, None)


class FakePlayer:
    def __init__(self):
        self.played, self.stopped = [], 0

    def play(self, audio, rate):
        self.played.append((len(audio), rate))

    def stop(self):
        self.stopped += 1


class FakeSynth:
    def available(self):
        return True

    def synthesize(self, text):
        return np.zeros(ve.SAMPLE_RATE * 5, 'int16'), ve.SAMPLE_RATE


class ControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        import voice_ui
        self.vu = voice_ui
        self.streams = []
        self.texts = []
        self.player = FakePlayer()
        self.heard = []

        def factory(callback):
            stream = FakeStream(callback)
            self.streams.append(stream)
            return stream

        class Tr:
            def __init__(inner):
                inner.reply = 'Сделай пост'

            def transcribe(inner, audio):
                self.heard.append(len(audio))
                return inner.reply

            def unload(inner):
                pass

        self.tr = Tr()
        self.ctl = voice_ui.VoiceController(None, voices_dir=Path(tempfile.gettempdir()),
                                            transcriber=self.tr, synthesizer=FakeSynth(),
                                            player=self.player, stream_factory=factory)
        self.ctl.text_ready.connect(self.texts.append)

    def tearDown(self):
        self.ctl.shutdown()

    def wait(self, predicate, timeout=5.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return True
            time.sleep(0.01)
        return False

    def test_push_to_talk_sends_recognised_text(self):
        self.ctl.ptt_press()
        self.assertTrue(self.wait(lambda: self.streams))
        self.streams[0].push(speech(800))
        self.assertTrue(self.wait(lambda: self.ctl._listener.frames.empty()))
        time.sleep(0.2)
        self.ctl.ptt_release()
        self.assertTrue(self.wait(lambda: self.texts))
        self.assertEqual(self.texts, ['Сделай пост'])
        self.assertGreater(self.heard[0], ve.SAMPLE_RATE // 2)
        self.assertEqual(self.ctl.state, self.vu.IDLE)

    def test_short_press_is_not_sent(self):
        self.ctl.ptt_press()
        self.ctl.ptt_release()
        self.app.processEvents()
        self.assertEqual(self.heard, [])

    def test_conversation_hears_phrase_answers_and_listens_again(self):
        self.ctl.set_conversation(True)
        self.assertTrue(self.wait(lambda: self.streams))
        self.streams[0].push(np.concatenate([silence(600), speech(900), silence(1200)]))
        self.assertTrue(self.wait(lambda: self.texts))
        self.assertEqual(self.ctl.state, self.vu.WAIT)
        self.ctl.assistant_replied('Готово, пост в контент-плане.')
        self.assertTrue(self.wait(lambda: self.player.played))
        self.assertEqual(self.ctl.state, self.vu.SPEAK)
        # Talking over the reply interrupts it and listening resumes.
        self.streams[0].push(speech(600, 0.4))
        self.assertTrue(self.wait(lambda: self.player.stopped))
        self.assertEqual(self.ctl.state, self.vu.LISTEN)

    def test_stop_phrase_ends_conversation(self):
        changes = []
        self.ctl.conversation_changed.connect(changes.append)
        self.tr.reply = 'Стоп.'
        self.ctl.set_conversation(True)
        self.assertTrue(self.wait(lambda: self.streams))
        self.streams[0].push(np.concatenate([silence(600), speech(600), silence(1200)]))
        self.assertTrue(self.wait(lambda: changes == [True, False]))
        self.assertEqual(self.texts, [])
        self.assertFalse(self.ctl.conversation)

    def test_replies_are_silent_outside_conversation(self):
        self.ctl.assistant_replied('Ответ')
        self.app.processEvents()
        self.assertEqual(self.player.played, [])

    def test_busy_window_returns_to_listening(self):
        self.ctl.set_conversation(True)
        self.ctl._set_state(self.vu.WAIT)
        self.ctl.message_not_accepted()
        self.assertEqual(self.ctl.state, self.vu.LISTEN)

    def test_f9_press_and_release_ignore_autorepeat(self):
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent
        calls = []
        fake = SimpleNamespace(ptt_press=lambda: calls.append('press'),
                               ptt_release=lambda: calls.append('release'))
        key = self.vu.PushToTalkKey(fake)
        press = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_F9, Qt.KeyboardModifier.NoModifier)
        repeat = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_F9, Qt.KeyboardModifier.NoModifier, '', True)
        release = QKeyEvent(QEvent.Type.KeyRelease, Qt.Key.Key_F9, Qt.KeyboardModifier.NoModifier)
        other = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_A, Qt.KeyboardModifier.NoModifier)
        self.assertTrue(key.eventFilter(None, press))
        self.assertTrue(key.eventFilter(None, repeat))
        self.assertTrue(key.eventFilter(None, release))
        self.assertFalse(key.eventFilter(None, other))
        self.assertEqual(calls, ['press', 'release'])


class WiringTests(unittest.TestCase):
    def test_studio_connects_voice_and_speaks_only_live_replies(self):
        source = (PROD / 'app.py').read_text(encoding='utf-8')
        self.assertIn("attach_voice(self, mic, talk, voices_dir=ROOT/'voices')", source)
        self.assertIn('if assistant and created_at is None and voice is not None:voice.assistant_replied(message)', source)
        self.assertIn('if voice is not None:voice.shutdown()', source)

    def test_launcher_reinstalls_when_requirements_change(self):
        launcher = (PROD / 'RUN_AI_SMM_MANAGER.cmd').read_bytes().decode('ascii')
        self.assertIn('fc /b "requirements.txt" ".venv\\requirements.installed"', launcher)
        self.assertIn('copy /y "requirements.txt" ".venv\\requirements.installed"', launcher)
        self.assertTrue(launcher.endswith('\r\n'))

    def test_voice_packages_are_required(self):
        req = (PROD / 'requirements.txt').read_text(encoding='utf-8')
        for name in ('faster-whisper', 'sounddevice', 'piper-tts'):
            self.assertIn(name, req)

    def test_audio_never_leaves_the_computer(self):
        for name in ('voice_engine.py', 'voice_ui.py'):
            source = (PROD / name).read_text(encoding='utf-8')
            self.assertNotIn('anthropic', source)
            self.assertNotIn('call_text', source)


if __name__ == '__main__':
    unittest.main()


class SpokenEndingTests(unittest.TestCase):
    def test_dangling_colon_after_link_is_closed(self):
        self.assertEqual(ve.speakable_text('Готово. Подробности: https://y'), 'Готово. Подробности.')
