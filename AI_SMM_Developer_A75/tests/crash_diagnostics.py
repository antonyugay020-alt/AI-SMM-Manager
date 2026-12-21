"""Diagnostics for an owner self-test run that ends without a report.

The rc9 and rc10 runs on the owner's PC ended abruptly: both Python processes
(the self-test and the program window) vanished with no traceback and nothing in
faulthandler, while the console window kept running.  This module records what
is needed to tell the causes apart next time:

* the exit code of the program process, decoded (killed from outside, Qt fatal
  error, access violation, out of memory ...);
* a heartbeat file with the time and the current step, refreshed every few
  seconds, so the moment of death is known even if nothing else is written;
* uncaught Python errors in any thread and fatal/critical Qt messages;
* console interrupt signals (Ctrl+C / Ctrl+Break), which are logged and ignored.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

HEARTBEAT_INTERVAL_S = 5.0

# Windows NTSTATUS values seen as process exit codes (unsigned).
_WINDOWS_CODES = {
    0xC0000005: 'аварийное завершение: обращение к недопустимой памяти (access violation) в машинном коде',
    0xC00000FD: 'аварийное завершение: переполнение стека',
    0xC0000409: 'аварийное завершение без записи ошибки (__fastfail / фатальная ошибка Qt или библиотеки)',
    0xC000013A: 'процесс остановлен сигналом прерывания консоли (Ctrl+C или закрытие окна)',
    0xC0000017: 'не хватило памяти',
    0xC000001D: 'недопустимая инструкция процессора в машинном коде',
    0xC0000374: 'аварийное завершение: повреждение памяти (heap corruption)',
    0xE06D7363: 'необработанное исключение C++ в библиотеке',
    0x40010004: 'процесс завершён отладчиком или системой',
}


def describe_exit(code) -> str:
    """Human-readable cause for a child process exit code."""
    if code is None:
        return 'процесс ещё не завершён'
    code = int(code)
    if code == 0:
        return 'нормальное завершение'
    if code == 3:
        return 'сессия остановлена сторожем автотеста (шаг завис); стеки — в faulthandler'
    unsigned = code & 0xFFFFFFFF
    if unsigned in _WINDOWS_CODES:
        return _WINDOWS_CODES[unsigned]
    if code == 1:
        return ('процесс закрыт извне (например, taskkill /F или «Завершить задачу») '
                'либо необработанная ошибка Python — смотрите журнал выше')
    if code < 0:
        try:
            name = signal.Signals(-code).name
        except (ValueError, AttributeError):
            name = f'сигнал {-code}'
        return f'процесс остановлен сигналом {name}'
    return f'код {code}'


def format_exit(code) -> str:
    if code is None:
        return describe_exit(code)
    return f'{int(code)} (0x{int(code) & 0xFFFFFFFF:08X}) — {describe_exit(code)}'


class DiagnosticLog:
    """Thread-safe append-only text log, flushed after every record."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def write(self, text: str) -> None:
        stamp = datetime.now().strftime('%H:%M:%S.%f')[:-3]
        with self._lock:
            try:
                with self.path.open('a', encoding='utf-8') as out:
                    out.write(f'[{stamp}] {text.rstrip()}\n')
            except OSError:
                pass


def install_console_guard(log: DiagnosticLog, *, who: str) -> list:
    """Log and ignore console interrupt signals so a stray Ctrl+C/Ctrl+Break
    cannot silently end the run.  Returns the names of the guarded signals."""
    guarded = []

    def handler(signum, _frame):
        try:
            name = signal.Signals(signum).name
        except ValueError:
            name = str(signum)
        log.write(f'{who}: получен сигнал {name} — проигнорирован, автотест продолжает работу')

    names = ['SIGINT', 'SIGBREAK'] if sys.platform == 'win32' else ['SIGINT', 'SIGTERM']
    for name in names:
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        try:
            signal.signal(sig, handler)
            guarded.append(name)
        except (ValueError, OSError):  # not the main thread / unsupported
            pass
    return guarded


def install_error_hooks(log: DiagnosticLog, *, who: str) -> None:
    """Record uncaught Python errors in any thread, then keep the default behaviour."""
    previous = sys.excepthook

    def excepthook(kind, value, tb):
        log.write(f'{who}: необработанная ошибка Python:\n' + ''.join(traceback.format_exception(kind, value, tb)))
        previous(kind, value, tb)
    sys.excepthook = excepthook

    previous_thread = threading.excepthook

    def thread_hook(args):
        if args.exc_type is not SystemExit:
            log.write(f'{who}: необработанная ошибка в потоке {getattr(args.thread, "name", "?")}:\n' + ''.join(
                traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)))
        previous_thread(args)
    threading.excepthook = thread_hook


def install_qt_message_log(log: DiagnosticLog) -> bool:
    """Write Qt warnings, critical and fatal messages to the log before Qt acts on them:
    a fatal Qt error ends the process without a Python traceback."""
    try:
        from PySide6.QtCore import QtMsgType, qInstallMessageHandler
    except Exception:
        return False
    levels = {QtMsgType.QtWarningMsg: 'предупреждение', QtMsgType.QtCriticalMsg: 'ошибка',
              QtMsgType.QtFatalMsg: 'ФАТАЛЬНАЯ ошибка'}

    def handler(kind, context, message):
        level = levels.get(kind)
        if level is None:
            return
        where = ''
        try:
            if context is not None and context.file:
                where = f' ({context.file}:{context.line})'
        except Exception:
            pass
        log.write(f'Qt {level}{where}: {message}')
        try:
            sys.stderr.write(f'Qt {level}: {message}\n')
        except Exception:
            pass
    qInstallMessageHandler(handler)
    return True


class Heartbeat:
    """Rewrites a small JSON file every few seconds: time, pid and the current step."""

    def __init__(self, path: Path, *, who: str, interval: float = HEARTBEAT_INTERVAL_S, extra=None):
        self.path = Path(path)
        self.who = who
        self.interval = interval
        self.extra = extra
        self.step = 'запуск'
        self.started = time.time()
        self._stop = threading.Event()
        self._thread = None

    def snapshot(self) -> dict:
        data = {'who': self.who, 'pid': os.getpid(), 'step': self.step,
                'time': datetime.now().isoformat(timespec='seconds'),
                'uptime_s': round(time.time() - self.started, 1),
                'threads': sorted(t.name for t in threading.enumerate())}
        if self.extra is not None:
            try:
                data.update(self.extra() or {})
            except Exception as exc:  # diagnostics must never break the run
                data['extra_error'] = repr(exc)
        return data

    def beat(self) -> None:
        tmp = self.path.with_suffix(self.path.suffix + '.tmp')
        try:
            tmp.write_text(json.dumps(self.snapshot(), ensure_ascii=False, indent=1), encoding='utf-8')
            os.replace(tmp, self.path)
        except OSError:
            pass

    def _run(self):
        while not self._stop.wait(self.interval):
            self.beat()

    def start(self) -> 'Heartbeat':
        self.beat()
        self._thread = threading.Thread(target=self._run, name='self-test-heartbeat', daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        self.beat()


def read_heartbeat(path: Path) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def child_creationflags() -> int:
    """Run the program in its own console process group, so console interrupts
    sent to the self-test window do not reach it."""
    return getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0) if sys.platform == 'win32' else 0
