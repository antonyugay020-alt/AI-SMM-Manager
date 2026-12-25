"""Speech recognition for video subtitles in a separate process (owner run rc9).

The owner's self-test ended abruptly as soon as the video step began: no
report, an empty log. A native crash of the recogniser (CUDA libraries on a
PC without the full runtime) kills the whole process instead of raising an
error. Running faster-whisper in a child process keeps the program alive:
if the child dies on the graphics card, it is started again on the CPU, and
if that fails too, the video is finished without subtitles.
"""
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

PARAMS = dict(vad_filter=True, word_timestamps=True, beam_size=5, condition_on_previous_text=False)


def _flags():
    return getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def recognise(wav, model_name, device, *, limit, run=subprocess.run):
    """Segments as objects with start/end/text/words; raises RuntimeError on failure."""
    errors = []
    for dev in ([device, 'cpu'] if device and device != 'cpu' else ['cpu']):
        try:
            proc = run([sys.executable, str(Path(__file__).resolve()), str(wav), str(model_name), dev],
                       capture_output=True, text=True, encoding='utf-8', errors='replace',
                       timeout=limit, creationflags=_flags())
        except subprocess.TimeoutExpired:
            raise RuntimeError(f'распознавание речи не уложилось в {int(limit // 60)} мин')
        lines = [line for line in (proc.stdout or '').splitlines() if line.startswith('{')]
        if proc.returncode == 0 and lines:
            data = json.loads(lines[-1])
            return [SimpleNamespace(start=s['start'], end=s['end'], text=s['text'],
                                    words=[SimpleNamespace(**w) for w in s.get('words') or []])
                    for s in data.get('segments') or []]
        errors.append(f'{dev}: код {proc.returncode} {(proc.stderr or "")[-300:].strip()}')
    raise RuntimeError('распознавание речи не удалось (' + '; '.join(errors) + ')')


def _main(argv):
    wav, model_name, device = argv[1], argv[2], argv[3]
    if device == 'cuda':
        import cuda_runtime
        cuda_runtime.activate()
    from faster_whisper import WhisperModel
    from video_extras import read_wav_16k
    model = WhisperModel(model_name, device=device, compute_type='float16' if device == 'cuda' else 'int8')
    segments, _info = model.transcribe(read_wav_16k(wav), **PARAMS)
    out = []
    for seg in segments:
        out.append({'start': float(seg.start), 'end': float(seg.end), 'text': str(seg.text),
                    'words': [{'word': str(w.word), 'start': float(w.start), 'end': float(w.end)}
                              for w in (seg.words or [])]})
    print(json.dumps({'segments': out}, ensure_ascii=False), flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(_main(sys.argv))
