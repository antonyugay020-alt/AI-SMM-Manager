"""CUDA libraries for speech recognition on the graphics card (version 1.1).

faster-whisper runs on CTranslate2, which needs cuBLAS 12 and cuDNN 9 on the
GPU.  They are not part of the NVIDIA driver, so on the owner's PC Whisper
fell back to the processor (owner runs 1.0-rc5…1.1-rc5: «cublas64_12.dll is
not found», 15–16 s for one short phrase).

The libraries (about 1 GB) are installed once into a shared folder outside the
program folder, so a new version unpacked into a new folder does not download
them again: ``python cuda_runtime.py --ensure`` (the launchers call it).  The
program then adds that folder to the DLL search path before Whisper loads.
Without an NVIDIA card nothing is downloaded.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

PACKAGES = ('nvidia-cublas-cu12>=12.4,<13', 'nvidia-cudnn-cu12>=9.1,<10')
MARKER = 'cublas64_12.dll'
_activated = []


def runtime_dir() -> Path:
    override = os.environ.get('AI_SMM_CUDA_DIR')
    if override:
        return Path(override).expanduser()
    return Path.home() / 'Documents' / 'AI SMM Studio' / 'runtime' / 'cuda12'


def dll_dirs(root: Path | None = None) -> list:
    """The ``bin`` folders of the installed NVIDIA wheels (``nvidia/<lib>/bin``)."""
    base = Path(root or runtime_dir()) / 'nvidia'
    if not base.is_dir():
        return []
    return sorted(p for p in base.glob('*/bin') if p.is_dir())


def installed(root: Path | None = None) -> bool:
    return any((d / MARKER).is_file() for d in dll_dirs(root))


def activate(root: Path | None = None) -> bool:
    """Make the libraries findable for CTranslate2. True when cuBLAS is there."""
    dirs = dll_dirs(root)
    if not dirs:
        return False
    for folder in dirs:
        text = str(folder)
        if text in _activated:
            continue
        if hasattr(os, 'add_dll_directory'):
            try:
                os.add_dll_directory(text)
            except OSError:
                continue
        # CTranslate2 loads cuBLAS by name at first use; PATH covers that lookup too.
        os.environ['PATH'] = text + os.pathsep + os.environ.get('PATH', '')
        _activated.append(text)
    return installed(root)


def has_nvidia(which=shutil.which, run=subprocess.run) -> bool:
    smi = which('nvidia-smi')
    if not smi:
        return False
    try:
        proc = run([smi, '-L'], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=20)
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0 and 'GPU' in (proc.stdout or '')


def install_command(root: Path | None = None) -> list:
    return [sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check', '--upgrade',
            '--target', str(Path(root or runtime_dir())), *PACKAGES]


def ensure(root: Path | None = None, *, which=shutil.which, run=subprocess.run, out=print) -> str:
    """Install once when an NVIDIA card is present. Returns what happened."""
    root = Path(root or runtime_dir())
    if installed(root):
        return 'ready'
    if not has_nvidia(which, run):
        return 'no-gpu'
    out('Один раз скачиваю библиотеки CUDA для распознавания речи на видеокарте (около 1 ГБ). '
        'В следующих версиях это не повторится.')
    root.mkdir(parents=True, exist_ok=True)
    proc = run(install_command(root))
    if getattr(proc, 'returncode', 1) or not installed(root):
        out('Библиотеки CUDA не установились: распознавание речи будет работать на процессоре.')
        return 'failed'
    return 'installed'


if __name__ == '__main__':
    if '--ensure' in sys.argv:
        ensure()
    sys.exit(0)
