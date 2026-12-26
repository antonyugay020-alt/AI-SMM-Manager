"""Local voice engine for the assistant (decision Q19, stage 4).

Speech never leaves the computer: recognition runs in faster-whisper and
replies are spoken by Piper, both on the local machine.  Only the recognised
text enters the dialogue, exactly like a typed message.

The module holds no Qt code so the signal processing can be tested headless.
Heavy libraries (faster-whisper, Piper, sounddevice) are imported lazily: the
application keeps working without them and falls back to Windows dictation.
"""
from __future__ import annotations

import json
import re
import shutil
import tempfile
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

SAMPLE_RATE = 16000
FRAME_MS = 30
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000

DEFAULT_VOICE = 'ru_RU-irina-medium'
VOICE_URL = ('https://huggingface.co/rhasspy/piper-voices/resolve/main/'
             '{family}/{code}/{name}/{quality}/{code}-{name}-{quality}{ext}?download=true')
SPOKEN_LIMIT = 700

# The whole utterance must be one of these to end conversation mode.  This is
# a voice-control command of the microphone itself (Q19), not intent detection
# of dialogue content: anything longer goes to the assistant unchanged.
STOP_PHRASES = frozenset({
    'стоп', 'хватит', 'стоп разговор', 'закончить разговор', 'конец разговора',
    'выключи разговор', 'выключить разговор',
})


class VoiceUnavailable(RuntimeError):
    """A voice component is not installed or has no model yet."""


def _numpy():
    try:
        import numpy
    except ImportError as exc:  # pragma: no cover - numpy ships with the deps
        raise VoiceUnavailable('Для голоса нужен пакет numpy') from exc
    return numpy


def frame_level(frame) -> float:
    """Root-mean-square level of one float32 frame in [-1, 1]."""
    np = _numpy()
    data = np.asarray(frame, dtype='float32')
    if data.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(data))))


@dataclass
class UtteranceDetector:
    """Energy voice-activity detector with an adaptive noise floor.

    ``feed`` takes consecutive frames and returns the finished utterance
    (a float32 array) once the speaker has been silent for ``end_silence_ms``,
    otherwise ``None``.  A short pre-roll keeps the first syllable.
    """

    start_ms: int = 150
    end_silence_ms: int = 800
    max_ms: int = 60000
    preroll_ms: int = 300
    min_level: float = 0.006
    factor: float = 3.0
    calibration_frames: int = 10
    noise: float = 0.0
    _calibrated: int = 0
    _speech_frames: int = 0
    _silence_frames: int = 0
    _active: bool = False
    _buffer: list = field(default_factory=list)
    _preroll: list = field(default_factory=list)

    def threshold(self) -> float:
        return max(self.min_level, self.noise * self.factor)

    def reset(self) -> None:
        self._speech_frames = self._silence_frames = 0
        self._active = False
        self._buffer = []
        self._preroll = []

    @property
    def active(self) -> bool:
        return self._active

    def feed(self, frame):
        np = _numpy()
        frame = np.asarray(frame, dtype='float32').reshape(-1)
        level = frame_level(frame)
        if self._calibrated < self.calibration_frames:
            self.noise = (self.noise * self._calibrated + level) / (self._calibrated + 1)
            self._calibrated += 1
            return None
        loud = level >= self.threshold()
        if not self._active:
            if not loud:
                # Follow slow changes of the room noise while nobody speaks.
                self.noise = self.noise * 0.95 + level * 0.05
            self._preroll.append(frame)
            keep = max(1, self.preroll_ms // FRAME_MS)
            self._preroll = self._preroll[-keep:]
            self._speech_frames = self._speech_frames + 1 if loud else 0
            if self._speech_frames * FRAME_MS >= self.start_ms:
                self._active = True
                self._buffer = list(self._preroll)
                self._silence_frames = 0
            return None
        self._buffer.append(frame)
        self._silence_frames = 0 if loud else self._silence_frames + 1
        too_long = len(self._buffer) * FRAME_MS >= self.max_ms
        if self._silence_frames * FRAME_MS >= self.end_silence_ms or too_long:
            audio = np.concatenate(self._buffer) if self._buffer else np.zeros(0, 'float32')
            self.reset()
            return audio
        return None


@dataclass
class BargeInDetector:
    """Detects the user talking over the assistant's spoken reply.

    The threshold is higher than for normal listening because the speakers
    themselves reach the microphone; a headset makes this most reliable.
    """

    noise: float = 0.01
    factor: float = 6.0
    min_level: float = 0.03
    hold_ms: int = 250
    _loud_frames: int = 0

    def feed(self, frame) -> bool:
        level = frame_level(frame)
        loud = level >= max(self.min_level, self.noise * self.factor)
        self._loud_frames = self._loud_frames + 1 if loud else 0
        return self._loud_frames * FRAME_MS >= self.hold_ms

    def reset(self) -> None:
        self._loud_frames = 0


def is_stop_phrase(text: str) -> bool:
    words = re.sub(r'[^\w\s]', ' ', str(text or '').casefold()).split()
    return ' '.join(words) in STOP_PHRASES


def speakable_text(text: str, limit: int = SPOKEN_LIMIT) -> str:
    """Turn a chat reply into something pleasant to hear.

    Links, markdown marks and code are dropped; long answers are cut at a
    sentence boundary with a pointer to the full text in the chat.
    """
    text = str(text or '')
    text = re.sub(r'```.*?```', ' ', text, flags=re.S)
    text = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', text)
    text = re.sub(r'https?://\S+', ' ', text)
    text = re.sub(r'<[^>]+>', ' ', text)
    text = re.sub(r'[*_`#>|]+', ' ', text)
    text = re.sub(r'^\s*[-•]\s*', '', text, flags=re.M)
    text = re.sub(r'\s+([,.;:!?])', r'\1', re.sub(r'\s+', ' ', text)).strip()
    text = re.sub(r'[:;,]\s*$', '.', text)
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind('. '), cut.rfind('! '), cut.rfind('? '))
    if end > limit // 3:
        cut = cut[:end + 1]
    return cut.rstrip() + ' Полный ответ — в чате.'


# --------------------------------------------------------------------------
# Speech recognition
# --------------------------------------------------------------------------

CPU_SLOW_MODELS = ('medium', 'large-v3', 'large-v3-turbo', 'large-v2')
CPU_MODEL = 'small'


class Transcriber:
    """faster-whisper wrapper that follows the hardware profile (Q27)."""

    def __init__(self, profile=None, *, factory: Callable | None = None):
        # ``profile`` may be a callable: hardware detection then runs on the
        # first recognition (in a worker thread), not at program start.
        self._profile = profile
        self.model_name = None
        self.device = None
        self._factory = factory
        self._model = None
        self._lock = threading.Lock()   # warm-up and the first phrase may load at once
        self.last_seconds = None
        if not callable(profile):
            self._resolve()

    def where(self) -> str:
        return 'видеокарта' if self.device == 'cuda' else 'процессор'

    def _resolve(self):
        if self.model_name is None:
            profile = self._profile() if callable(self._profile) else self._profile
            profile = profile or {}
            self.model_name = profile.get('whisper_model') or 'small'
            self.device = profile.get('whisper_device') or 'cpu'

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def _create(self, device: str):
        factory = self._factory
        if factory is None:
            try:
                from faster_whisper import WhisperModel
            except ImportError as exc:
                raise VoiceUnavailable(
                    'Распознавание речи не установлено: нужен пакет faster-whisper. '
                    'Перезапустите программу через RUN_AI_SMM_MANAGER.cmd, '
                    'чтобы зависимости установились.') from exc
            factory = WhisperModel
        compute = 'float16' if device == 'cuda' else 'int8'
        if device == 'cuda':
            import cuda_runtime
            cuda_runtime.activate()
        return factory(self.model_name, device=device, compute_type=compute)

    def cached(self) -> bool:
        """The speech model is already on disk, so loading it downloads nothing.
        Used by the background warm-up (CI run of 1.1.1-rc4: a warm-up started a
        Hugging Face download at program start)."""
        if self._factory is not None:
            return True
        try:
            from faster_whisper.utils import download_model
            self._resolve()
            download_model(self.model_name, local_files_only=True)
            return True
        except Exception:
            return False

    def load(self):
        with self._lock:
            if self._model is None:
                self._resolve()
                try:
                    self._model = self._create(self.device)
                except VoiceUnavailable:
                    raise
                except Exception:
                    if self.device == 'cpu':
                        raise
                    # No CUDA runtime or not enough free video memory: recognition still works on CPU.
                    self._to_cpu()
                    self._model = self._create('cpu')
            return self._model

    def _to_cpu(self):
        # On the processor «medium» needs 15+ s for a phrase (owner 1.1 run): use the
        # faster «small» there; the graphics card keeps the profile's model.
        self.device = 'cpu'
        if self.model_name in CPU_SLOW_MODELS:
            self.model_name = CPU_MODEL

    def transcribe(self, audio) -> str:
        np = _numpy()
        audio = np.asarray(audio, dtype='float32').reshape(-1)
        if audio.size < SAMPLE_RATE // 4:
            return ''
        started = time.monotonic()
        try:
            text = self._run(self.load(), audio)
        except VoiceUnavailable:
            raise
        except Exception:
            if self.device == 'cpu':
                raise
            # The CUDA runtime can be missing only at use time (for example
            # cublas64_12.dll on Windows): segments are decoded lazily, so the
            # model loads fine and fails on the first encode. Retry on CPU.
            with self._lock:
                self._to_cpu()
                self._model = self._create('cpu')
            text = self._run(self._model, audio)
        self.last_seconds = round(time.monotonic() - started, 1)
        return text

    @staticmethod
    def _run(model, audio) -> str:
        segments, _info = model.transcribe(
            audio, language='ru', vad_filter=True, beam_size=5,
            condition_on_previous_text=False)
        return ' '.join(seg.text.strip() for seg in segments if seg.text.strip()).strip()

    def unload(self) -> None:
        self._model = None


# --------------------------------------------------------------------------
# Speech synthesis
# --------------------------------------------------------------------------

def voice_files(directory: Path, name: str = DEFAULT_VOICE) -> tuple[Path, Path]:
    directory = Path(directory)
    return directory / f'{name}.onnx', directory / f'{name}.onnx.json'


def voice_installed(directory: Path, name: str = DEFAULT_VOICE) -> bool:
    model, config = voice_files(directory, name)
    return model.is_file() and config.is_file() and model.stat().st_size > 0


def voice_urls(name: str = DEFAULT_VOICE) -> tuple[str, str]:
    match = re.fullmatch(r'(?P<family>[^_]+)_(?P<region>[^-]+)-(?P<name>[^-]+)-(?P<quality>.+)', name)
    if not match:
        raise ValueError(f'Неизвестное имя голоса: {name}')
    parts = dict(family=match['family'], code=f"{match['family']}_{match['region']}",
                 name=match['name'], quality=match['quality'])
    return (VOICE_URL.format(ext='.onnx', **parts), VOICE_URL.format(ext='.onnx.json', **parts))


def download_voice(directory: Path, name: str = DEFAULT_VOICE, *,
                   urlopen: Callable = urllib.request.urlopen, timeout: float = 120) -> Path:
    """Download a Piper voice (about 60 MB) into ``directory``.

    Files are written to a temporary name first, so a broken download never
    leaves a half-written model that would later fail to load.
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    model_path, config_path = voice_files(directory, name)
    if voice_installed(directory, name):
        return model_path
    model_url, config_url = voice_urls(name)
    for url, target in ((config_url, config_path), (model_url, model_path)):
        handle, temp_name = tempfile.mkstemp(dir=directory, suffix='.part')
        temp = Path(temp_name)
        try:
            with open(handle, 'wb') as out, urlopen(url, timeout=timeout) as response:
                shutil.copyfileobj(response, out, 1 << 20)
            if target.suffix == '.json':
                json.loads(temp.read_text(encoding='utf-8'))
            elif temp.stat().st_size == 0:
                raise VoiceUnavailable('Файл голоса скачался пустым')
            temp.replace(target)
        finally:
            if temp.exists():
                temp.unlink()
    return model_path


class Synthesizer:
    """Piper text-to-speech with a lazily loaded voice."""

    def __init__(self, directory: Path, name: str = DEFAULT_VOICE, *, loader: Callable | None = None):
        self.directory = Path(directory)
        self.name = name
        self._loader = loader
        self._voice = None

    def available(self) -> bool:
        return voice_installed(self.directory, self.name)

    def load(self):
        if self._voice is None:
            model, config = voice_files(self.directory, self.name)
            if not self.available():
                raise VoiceUnavailable('Голос для озвучки ещё не скачан')
            loader = self._loader
            if loader is None:
                try:
                    from piper_tts import PiperVoice
                except ImportError:
                    try:
                        from piper import PiperVoice
                    except ImportError as exc:
                        raise VoiceUnavailable(
                            'Озвучка не установлена: нужен пакет piper-tts') from exc
                loader = PiperVoice.load
            self._voice = loader(str(model), config_path=str(config))
        return self._voice

    def synthesize(self, text: str):
        """Return ``(int16 samples, sample_rate)`` for ``text``."""
        np = _numpy()
        voice = self.load()
        chunks = list(voice.synthesize(text))
        if not chunks:
            return np.zeros(0, dtype='int16'), SAMPLE_RATE
        rate = int(chunks[0].sample_rate)
        audio = np.concatenate([np.asarray(c.audio_float_array, dtype='float32') for c in chunks])
        return (np.clip(audio, -1.0, 1.0) * 32767).astype('int16'), rate


# --------------------------------------------------------------------------
# Audio devices
# --------------------------------------------------------------------------

def sound_module():
    try:
        import sounddevice
    except (ImportError, OSError) as exc:
        raise VoiceUnavailable(
            'Нет доступа к микрофону: нужен пакет sounddevice') from exc
    return sounddevice


def frames(chunks: Iterable, size: int = FRAME_SAMPLES):
    """Split arbitrary sized float32 blocks into fixed ``FRAME_MS`` frames."""
    np = _numpy()
    pending = np.zeros(0, dtype='float32')
    for chunk in chunks:
        pending = np.concatenate([pending, np.asarray(chunk, dtype='float32').reshape(-1)])
        while pending.size >= size:
            yield pending[:size]
            pending = pending[size:]


def voice_status(directory: Path) -> dict:
    """What works right now, for the settings dialog and diagnostics."""
    status = {}
    for key, module in (('recognition', 'faster_whisper'), ('speech', 'piper_tts'),
                        ('microphone', 'sounddevice')):
        try:
            __import__(module)
            status[key] = True
        except Exception:
            status[key] = False
    if not status['speech']:
        try:
            __import__('piper')
            status['speech'] = True
        except Exception:
            pass
    status['voice_model'] = voice_installed(directory)
    return status
