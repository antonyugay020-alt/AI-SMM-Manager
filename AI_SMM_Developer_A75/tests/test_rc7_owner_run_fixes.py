"""rc7: fixes from the owner's rc6 self-test run (subtitles, stray modal windows)."""
import os
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np

import owner_self_test as ost
import video_extras as vx


def _wav(path, samples, *, rate=16000, channels=1, width=2):
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(rate)
        w.writeframes(samples)


class ReadWavTest(unittest.TestCase):
    def test_samples_are_float32_in_range(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'a.wav'
            _wav(path, np.array([0, 16384, -32768, 32767], dtype='<i2').tobytes())
            audio = vx.read_wav_16k(path)
        self.assertEqual(audio.dtype, np.float32)
        self.assertEqual(list(np.round(audio, 3)), [0.0, 0.5, -1.0, 1.0])

    def test_stereo_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'b.wav'
            _wav(path, b'\x00\x00' * 8, channels=2)
            with self.assertRaises(ValueError):
                vx.read_wav_16k(path)


class _Model:
    def __init__(self, fail=False):
        self.fail, self.inputs = fail, []

    def transcribe(self, audio, **kw):
        self.inputs.append(audio)
        if self.fail:
            raise RuntimeError('Library cublas64_12.dll is not found')
        return iter([SimpleNamespace(start=0.0, end=1.0, text=' привет', words=[])]), None


class _Transcriber:
    def __init__(self, model, device='cuda'):
        self.model, self.device, self.created = model, device, []

    def load(self):
        return self.model

    def _create(self, device):
        self.created.append(device)
        return _Model()


class SubtitleTranscribeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.wav = Path(self.tmp.name) / 's.wav'
        _wav(self.wav, np.zeros(1600, dtype='<i2').tobytes())

    def tearDown(self):
        self.tmp.cleanup()

    def test_samples_not_a_path_reach_whisper(self):
        model = _Model()
        segments = vx.transcribe(_Transcriber(model), self.wav)
        self.assertEqual(len(segments), 1)
        self.assertIsInstance(model.inputs[0], np.ndarray)  # no PyAV file decoding

    def test_gpu_failure_retries_on_cpu(self):
        transcriber = _Transcriber(_Model(fail=True))
        segments = vx.transcribe(transcriber, self.wav)
        self.assertEqual(transcriber.created, ['cpu'])
        self.assertEqual(transcriber.device, 'cpu')
        self.assertEqual(len(segments), 1)

    def test_cpu_failure_is_reported(self):
        with self.assertRaises(vx.VideoExtraError):
            vx.transcribe(_Transcriber(_Model(fail=True), device='cpu'), self.wav)


class ModalGuardTest(unittest.TestCase):
    def test_stray_modal_window_is_recorded_and_closed(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QDialog, QLabel, QVBoxLayout
        qapp = QApplication.instance() or QApplication([])
        session = SimpleNamespace(qapp=qapp, messages=[])
        session._note = lambda kind, args: ost.Session._note(session, kind, args)
        session._close_stray_modal = lambda: ost.Session._close_stray_modal(session)
        ost.Session._arm_modal_guard(session)
        session._modal_timer.setInterval(50)
        dialog = QDialog()
        dialog.setWindowTitle('Непредвиденное окно')
        QVBoxLayout(dialog).addWidget(QLabel('Выберите файл'))
        QTimer.singleShot(5000, dialog.accept)  # safety: never block the suite
        code = dialog.exec()
        session._modal_timer.stop()
        self.assertEqual(code, QDialog.DialogCode.Rejected)
        self.assertTrue(any('Непредвиденное окно' in m and 'Выберите файл' in m
                            for m in session.messages), session.messages)


class StepWatchdogTest(unittest.TestCase):
    def test_limits_cover_long_steps(self):
        self.assertGreater(ost.STEP_HANG_LIMITS['launch'], ost.TURN_TIMEOUT)
        self.assertGreaterEqual(ost.STEP_HANG_LIMIT, ost.TURN_TIMEOUT)


if __name__ == '__main__':
    unittest.main()
