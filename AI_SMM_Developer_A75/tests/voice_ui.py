"""Qt adapter for the voice mode (decision Q19, stage 4).

* hold the 🎤 button or F9: speak, release, the phrase is sent;
* «Разговор» mode: the program hears the end of a phrase itself, answers by
  voice and listens again; talking over the answer interrupts it, and the
  phrase «стоп» ends the mode.

Every phrase and reply stays in the project chat as text.  Audio is processed
on this computer only (faster-whisper + Piper); no sound is sent anywhere.
"""
from __future__ import annotations

import os

import queue
import threading
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QThread, QTimer, Qt, Signal

import voice_engine as ve

IDLE, PUSH, LISTEN, WAIT, SPEAK = 'idle', 'push', 'listen', 'wait', 'speak'
REPLY_TIMEOUT_S = 180


class _Listener(QThread):
    """Reads microphone frames and turns them into finished utterances."""

    utterance = Signal(object)
    barge_in = Signal()
    failed = Signal(str)

    def __init__(self, controller, stream_factory=None):
        super().__init__()
        self.controller = controller
        self.frames: queue.Queue = queue.Queue(maxsize=2000)
        self._stop = threading.Event()
        self._stream_factory = stream_factory
        self._push_buffer: list = []
        self._push_lock = threading.Lock()

    def stop(self):
        self._stop.set()

    def take_push_audio(self):
        np = ve._numpy()
        with self._push_lock:
            data, self._push_buffer = self._push_buffer, []
        return np.concatenate(data) if data else np.zeros(0, dtype='float32')

    def _callback(self, indata, _frames, _time, _status):
        try:
            self.frames.put_nowait(indata[:, 0].copy() if getattr(indata, 'ndim', 1) > 1 else indata.copy())
        except queue.Full:
            pass

    def _open(self):
        if self._stream_factory is not None:
            return self._stream_factory(self._callback)
        sd = ve.sound_module()
        return sd.InputStream(samplerate=ve.SAMPLE_RATE, channels=1, dtype='float32',
                              blocksize=ve.FRAME_SAMPLES, callback=self._callback)

    def run(self):
        try:
            stream = self._open()
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        detector = ve.UtteranceDetector()
        barge = ve.BargeInDetector()
        try:
            with stream:
                for frame in ve.frames(self._frames_until_stop()):
                    state = self.controller.state
                    if state == PUSH:
                        with self._push_lock:
                            self._push_buffer.append(frame)
                        detector.feed(frame)  # keeps the noise floor current
                        continue
                    if state == LISTEN:
                        audio = detector.feed(frame)
                        if audio is not None:
                            self.utterance.emit(audio)
                        continue
                    detector.reset()
                    if state == SPEAK:
                        barge.noise = max(detector.noise, 0.005)
                        if barge.feed(frame):
                            barge.reset()
                            self.barge_in.emit()
                    else:
                        barge.reset()
        except Exception as exc:
            self.failed.emit(str(exc))

    def _frames_until_stop(self):
        while not self._stop.is_set():
            try:
                yield self.frames.get(timeout=0.1)
            except queue.Empty:
                continue


class _Job(QThread):
    """Runs one blocking call (recognition, synthesis, download) off the UI."""

    done = Signal(object)
    failed = Signal(str)

    def __init__(self, func, *args):
        super().__init__()
        self.func, self.args = func, args

    def run(self):
        try:
            self.done.emit(self.func(*self.args))
        except Exception as exc:
            self.failed.emit(str(exc))


class VoiceController(QObject):
    """Owns the microphone, recognition and speech for one Studio window."""

    text_ready = Signal(str)
    notice = Signal(str)
    state_changed = Signal(str)
    conversation_changed = Signal(bool)
    measured = Signal(dict)

    def __init__(self, parent=None, *, voices_dir: Path, profile: dict | None = None,
                 transcriber=None, synthesizer=None, player=None, stream_factory=None):
        super().__init__(parent)
        self.voices_dir = Path(voices_dir)
        self.transcriber = transcriber or ve.Transcriber(profile)
        self.synthesizer = synthesizer or ve.Synthesizer(self.voices_dir)
        self._player = player
        self._stream_factory = stream_factory
        self.state = IDLE
        self.conversation = False
        self._listener: _Listener | None = None
        self._jobs: list[_Job] = []
        self._speech_queue: list[str] = []
        self._play_until = 0.0
        self._wait_since = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._tick)

    # ------------------------------------------------------------- state
    def _set_state(self, state):
        if state != self.state:
            self.state = state
            self.state_changed.emit(state)

    def _ensure_listener(self) -> bool:
        if self._listener is not None and self._listener.isRunning():
            return True
        listener = _Listener(self, self._stream_factory)
        listener.utterance.connect(self._utterance)
        listener.barge_in.connect(self.stop_speaking)
        listener.failed.connect(self._listener_failed)
        self._listener = listener
        listener.start()
        self._timer.start()
        return True

    def _listener_failed(self, message):
        self.notice.emit('Микрофон недоступен: ' + message)
        self.conversation = False
        self.conversation_changed.emit(False)
        self._set_state(IDLE)

    def _run(self, func, *args, done=None, failed=None):
        job = _Job(func, *args)
        if done:
            job.done.connect(done)
        job.failed.connect(failed or (lambda msg: self.notice.emit(msg)))

        def finished():
            if job in self._jobs:
                self._jobs.remove(job)
            job.deleteLater()
        job.finished.connect(finished)
        self._jobs.append(job)
        job.start()
        return job

    # --------------------------------------------------------- push-to-talk
    def ptt_press(self):
        if self.state == SPEAK:
            self.stop_speaking()
        if self.state not in (IDLE, LISTEN, WAIT):
            return
        self._ensure_listener()
        if self._listener is not None:
            self._listener.take_push_audio()
        self._set_state(PUSH)
        self.notice.emit('Говорите… отпустите кнопку, чтобы отправить')

    def ptt_release(self):
        if self.state != PUSH:
            return
        audio = self._listener.take_push_audio() if self._listener else None
        self._set_state(LISTEN if self.conversation else IDLE)
        if audio is None or len(audio) < ve.SAMPLE_RATE // 4:
            self.notice.emit('Фраза слишком короткая — не отправлено')
            return
        self._recognize(audio)

    # --------------------------------------------------------- conversation
    def set_conversation(self, enabled: bool):
        enabled = bool(enabled)
        if enabled == self.conversation:
            return
        self.conversation = enabled
        if enabled:
            self._ensure_listener()
            self._set_state(LISTEN)
            self.notice.emit('Режим «Разговор» включён: говорите, я слушаю. '
                             'Скажите «стоп», чтобы закончить.')
        else:
            self.stop_speaking()
            self._speech_queue.clear()
            self._set_state(IDLE)
            self.notice.emit('Режим «Разговор» выключен')
        self.conversation_changed.emit(enabled)

    def _utterance(self, audio):
        if self.state != LISTEN:
            return
        self._set_state(WAIT)
        self._wait_since = time.monotonic()
        self._recognize(audio)

    def _recognize(self, audio):
        if not getattr(self.transcriber, 'loaded', True):
            self.notice.emit('Первое распознавание: загружаю модель речи (один раз, '
                             'может занять несколько минут)…')
        else:
            self.notice.emit('Распознаю речь…')
        self._run(self.transcriber.transcribe, audio,
                  done=self._recognized, failed=self._recognition_failed)

    def warm_up(self):
        """Load the speech model in the background so the first phrase is not slow."""
        if getattr(self.transcriber, 'loaded', True) or not hasattr(self.transcriber, 'load'):
            return None
        if os.environ.get('AI_SMM_NO_VOICE_WARMUP', '').strip() == '1':
            return None
        if os.environ.get('QT_QPA_PLATFORM', '').strip() == 'offscreen':
            # Window tests without a screen end their process without closing the window;
            # a warm-up thread still running then aborts the process (CI run of 1.1.1-rc4).
            return None

        def load_if_cached():
            # Never download at program start: the first phrase downloads the model as before.
            cached = getattr(self.transcriber, 'cached', None)
            if callable(cached) and not cached():
                return None
            return self.transcriber.load()
        return self._run(load_if_cached, failed=lambda _msg: None)

    def _recognition_failed(self, message):
        self.notice.emit('Не удалось распознать речь: ' + message)
        if self.conversation:
            self._set_state(LISTEN)

    def _recognized(self, text):
        text = str(text or '').strip()
        seconds = getattr(self.transcriber, 'last_seconds', None)
        where = self.transcriber.where() if hasattr(self.transcriber, 'where') else ''
        if seconds is not None:
            self.measured.emit({'seconds': seconds, 'device': getattr(self.transcriber, 'device', None),
                                'model': getattr(self.transcriber, 'model_name', None), 'chars': len(text)})
            self.notice.emit(f'Распознано за {seconds:.1f} с ({where})')
        if not text:
            self.notice.emit('Речь не распознана, повторите, пожалуйста')
            if self.conversation:
                self._set_state(LISTEN)
            return
        if self.conversation and ve.is_stop_phrase(text):
            self.set_conversation(False)
            return
        if self.conversation:
            self._set_state(WAIT)
            self._wait_since = time.monotonic()
        self.text_ready.emit(text)

    def message_not_accepted(self):
        """The window could not take the phrase (for example, AI is busy)."""
        if self.conversation:
            self._set_state(LISTEN)

    # --------------------------------------------------------------- speech
    def assistant_replied(self, text):
        if not self.conversation:
            return
        spoken = ve.speakable_text(text)
        if not spoken:
            return
        if not self.synthesizer.available():
            self.notice.emit('Ответы голосом: скачайте голос в «Настройки голоса»')
            self._set_state(LISTEN)
            return
        self._speech_queue.append(spoken)
        if self.state != SPEAK:
            self._speak_next()

    def _speak_next(self):
        if not self._speech_queue or not self.conversation:
            if self.conversation and self.state in (SPEAK, WAIT):
                self._set_state(LISTEN)
            return
        text = self._speech_queue.pop(0)
        self._set_state(SPEAK)
        self._play_until = time.monotonic() + 3600  # until audio is ready
        self._run(self.synthesizer.synthesize, text, done=self._play,
                  failed=self._speech_failed)

    def _speech_failed(self, message):
        self.notice.emit('Озвучка не удалась: ' + message)
        self._speech_queue.clear()
        if self.conversation:
            self._set_state(LISTEN)

    def _play(self, result):
        if self.state != SPEAK:
            return
        audio, rate = result
        if len(audio) == 0:
            self._speak_next()
            return
        try:
            self.player.play(audio, rate)
        except Exception as exc:
            self._speech_failed(str(exc))
            return
        self._play_until = time.monotonic() + len(audio) / float(rate) + 0.2

    def stop_speaking(self):
        if self.state != SPEAK:
            return
        try:
            self.player.stop()
        except Exception:
            pass
        self._speech_queue.clear()
        self._set_state(LISTEN if self.conversation else IDLE)

    @property
    def player(self):
        if self._player is None:
            self._player = _SoundDevicePlayer()
        return self._player

    def _tick(self):
        now = time.monotonic()
        if self.state == SPEAK and now >= self._play_until:
            self._speak_next()
        elif self.state == WAIT and now - self._wait_since > REPLY_TIMEOUT_S:
            self._set_state(LISTEN if self.conversation else IDLE)

    # ------------------------------------------------------------ lifecycle
    def download_voice(self, done=None):
        self.notice.emit('Скачиваю голос для озвучки (около 60 МБ)…')
        return self._run(ve.download_voice, self.voices_dir,
                         done=done or (lambda _p: self.notice.emit('Голос установлен')))

    def busy(self) -> bool:
        return any(job.isRunning() for job in self._jobs)

    def shutdown(self, wait_ms: int = 3000):
        self.conversation = False
        self._timer.stop()
        try:
            if self._player is not None:
                self._player.stop()
        except Exception:
            pass
        if self._listener is not None:
            self._listener.stop()
            self._listener.wait(wait_ms)
            self._listener = None
        for job in list(self._jobs):
            job.wait(wait_ms)
        self.transcriber.unload()
        self._set_state(IDLE)


class _SoundDevicePlayer:
    def play(self, audio, rate):
        ve.sound_module().play(audio, int(rate))

    def stop(self):
        ve.sound_module().stop()


class PushToTalkKey(QObject):
    """Application-wide F9: hold to speak, release to send."""

    def __init__(self, controller: VoiceController, key=Qt.Key.Key_F9, parent=None):
        super().__init__(parent)
        self.controller = controller
        self.key = key

    def eventFilter(self, _obj, event):
        kind = event.type()
        if kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            if event.key() == self.key:
                if not event.isAutoRepeat():
                    if kind == QEvent.Type.KeyPress:
                        (getattr(self, 'press', None) or self.controller.ptt_press)()
                    else:
                        self.controller.ptt_release()
                return True
        return False


def voice_settings_text(voices_dir: Path, profile: dict | None) -> str:
    status = ve.voice_status(voices_dir)
    profile = profile or {}
    mark = lambda ok: '✅' if ok else '❌'
    lines = [
        f"{mark(status['microphone'])} Микрофон (sounddevice)",
        f"{mark(status['recognition'])} Распознавание речи: Whisper "
        f"{profile.get('whisper_model', 'small')} ({profile.get('whisper_device', 'cpu')})",
        f"{mark(status['speech'])} Озвучка ответов (Piper)",
        f"{mark(status['voice_model'])} Голос «{ve.DEFAULT_VOICE}»",
        '',
        'Речь распознаётся и озвучивается на этом компьютере; звук никуда не отправляется.',
        'Удерживайте 🎤 или F9, чтобы сказать фразу. «Разговор» — непрерывный диалог голосом.',
        'В режиме «Разговор» лучше использовать наушники: так ассистент не услышит сам себя.',
    ]
    return '\n'.join(lines)


# --------------------------------------------------------------------------
# Studio wiring (kept here so app.py only connects the buttons)
# --------------------------------------------------------------------------

def recognition_installed() -> bool:
    import importlib.util
    return (importlib.util.find_spec('faster_whisper') is not None
            and importlib.util.find_spec('sounddevice') is not None)


def _hardware_profile():
    from hardware_profile import select_profile
    return select_profile()


def attach_voice(studio, mic_button, talk_button, *, voices_dir: Path):
    """Connect the 🎤 button, F9 and «Разговор» to a new VoiceController."""
    from PySide6.QtWidgets import QApplication, QMenu

    controller = VoiceController(studio, voices_dir=voices_dir, profile=_hardware_profile)
    state = {'fallback': False}
    record = getattr(studio, 'record_project_diagnostic', None)
    if callable(record):
        controller.measured.connect(lambda info: record('voice_recognized', info))
    if recognition_installed():
        from PySide6.QtCore import QTimer
        QTimer.singleShot(5000, controller.warm_up)

    def press():
        if not recognition_installed():
            state['fallback'] = True
            studio.start_dictation()
            return
        state['fallback'] = False
        controller.ptt_press()

    def release():
        if not state['fallback']:
            controller.ptt_release()

    def recognized(text):
        studio.message.setPlainText(text)
        studio.send_message()
        if studio.message.toPlainText().strip():
            controller.message_not_accepted()

    def notice(text):
        status = getattr(studio, 'ai_status', None)
        if status is not None:
            status.setText(text)

    def toggled(enabled):
        if enabled and not recognition_installed():
            talk_button.setChecked(False)
            studio.append_chat('Система', 'Режим «Разговор» недоступен: не установлены '
                               'faster-whisper и sounddevice. Перезапустите программу через '
                               'RUN_AI_SMM_MANAGER.cmd, чтобы зависимости установились.')
            return
        controller.set_conversation(enabled)

    def conversation_changed(enabled):
        if talk_button.isChecked() != enabled:
            talk_button.blockSignals(True)
            talk_button.setChecked(enabled)
            talk_button.blockSignals(False)

    def menu(pos):
        popup = QMenu(mic_button)
        popup.addAction('Настройки голоса…', lambda: show_voice_settings(studio, controller))
        popup.addAction('Диктовка Windows (Win+H)', studio.start_dictation)
        popup.exec(mic_button.mapToGlobal(pos))

    mic_button.pressed.connect(press)
    mic_button.released.connect(release)
    mic_button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    mic_button.customContextMenuRequested.connect(menu)
    mic_button.setToolTip('Удерживайте (или F9), говорите, отпустите — фраза отправится.\n'
                          'Правая кнопка: настройки голоса и диктовка Windows.')
    talk_button.setCheckable(True)
    talk_button.setToolTip('Режим «Разговор»: ассистент слушает, отвечает голосом и снова '
                           'слушает. Скажите «стоп», чтобы закончить.')
    talk_button.toggled.connect(toggled)
    controller.conversation_changed.connect(conversation_changed)
    controller.text_ready.connect(recognized)
    controller.notice.connect(notice)
    key_filter = PushToTalkKey(controller, parent=studio)
    key_filter.press = press  # F9 follows the same fallback as the button
    app = QApplication.instance()
    if app is not None:
        app.installEventFilter(key_filter)
    controller.key_filter = key_filter
    return controller


def show_voice_settings(parent, controller: VoiceController):
    from PySide6.QtWidgets import QDialog, QLabel, QPushButton, QVBoxLayout

    dialog = QDialog(parent)
    dialog.setWindowTitle('Настройки голоса')
    layout = QVBoxLayout(dialog)
    label = QLabel(voice_settings_text(controller.voices_dir, _hardware_profile()))
    label.setWordWrap(True)
    layout.addWidget(label)
    download = QPushButton('Скачать голос для озвучки (~60 МБ)')
    download.setEnabled(not ve.voice_installed(controller.voices_dir))

    def refresh(_result=None):
        label.setText(voice_settings_text(controller.voices_dir, _hardware_profile()))
        download.setEnabled(not ve.voice_installed(controller.voices_dir))

    def start():
        download.setEnabled(False)
        job = controller.download_voice(done=lambda p: (controller.notice.emit('Голос установлен'), refresh()))
        job.failed.connect(lambda _m: refresh())

    download.clicked.connect(start)
    layout.addWidget(download)
    close = QPushButton('Закрыть')
    close.clicked.connect(dialog.accept)
    layout.addWidget(close)
    dialog.exec()
