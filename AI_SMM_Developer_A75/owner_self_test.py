# -*- coding: utf-8 -*-
"""Автономный тестер версии 1.0 на ПК владельца (rc4).

Запуск: RUN_SELF_TEST.cmd.  Тестер сам проходит чек-лист 1.0 в настоящем окне
программы: с реальным Claude, Kie, LaMa, FFmpeg, Whisper и Piper на этом ПК.

* Ваши проекты не трогаются: программа работает в отдельной папке
  «Документы\\AI SMM Studio\\self_test\\<время>\\root».
* Ключи берутся из диспетчера учётных данных Windows; в отчёт они не попадают.
* Перед стартом показывается примерная стоимость, без «Д» ничего не запускается.
* Итог: report.html (открывается сам) и self_test_report.zip для разработчика.

Устройство: этот процесс (без Qt) делает предпроверку, спрашивает согласие и
запускает две сессии окна отдельными процессами — так падение окна не теряет
уже записанные шаги, а вторая сессия проверяет перезапуск на тех же данных.
Каждый шаг пишется строкой в results.jsonl сразу по завершении.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import io
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent

# ---------------------------------------------------------------- общие данные

PROJECT_NAME = 'Аптека «Здоровье рядом» (автотест)'
PROJECT_DESCRIPTION = (
    'Сетевая аптека из 3 точек в спальных районах города. Аудитория — семьи с детьми 25–45 лет и '
    'пенсионеры. Отличия: бесплатная консультация фармацевта, доставка за 2 часа, накопительная '
    'карта со скидкой до 7%. Цель в Instagram — узнаваемость в районе, доверие к фармацевтам и '
    'заказы с доставкой. Тон — заботливый и спокойный.')
WISHES = ('Без обещаний вылечить и без рекомендаций по дозировкам. Упор на доставку и консультации '
          'фармацевта. Фирменные хэштеги: #здоровьерядом #аптеканарайоне')
BRAND_TAGS = ('#здоровьерядом', '#аптеканарайоне')
CLARIFY_ANSWER = ('Запуск с ближайшего понедельника, публикации 5 раз в неделю, бюджета на рекламу '
                  'пока нет. Остальное реши сам и продолжай.')
EDIT_MARK = 'Проверка правки владельца.'
VIDEO_REQUEST = 'Сделай это видео 9:16, обрежь первую секунду и добавь субтитры'
VOICE_PHRASE = 'Добавь в задачи: снять Reels про витамины зимой, без медицинских обещаний'
VOICE_KEYWORDS = ('витамин', 'reels', 'рилс')
KIE_PROMPT = 'Поставь на стол рядом с коробкой зелёное яблоко, остальное не меняй'
LOCAL_REQUEST = 'Сделай короткую стратегию продвижения в Instagram для этого проекта на месяц'

LAUNCH_TIMEOUT = 50 * 60
TURN_TIMEOUT = 15 * 60
VIDEO_KIE_REQUEST = 'Сделай первые 3 секунды этого видео в стиле акварельного рисунка'
VIDEO_KIE_TIMEOUT = 30 * 60  # Kling P90 is about 10 minutes; with the Wan fallback up to 25
VIDEO_KIE_MIN_CREDITS = 80   # 3 s at 720p is 68 credits
VIDEO_TIMEOUT = 12 * 60  # subtitles stop after 10 min, then one FFmpeg pass
MUSIC_TIMEOUT = 3 * 60   # 1.5: one search or one track download from the open libraries
IDLE_FAIL_SECONDS = 20
# 1.3: a month of work — two tasks the assistant does itself (one document, one answer) and one for the owner.
MONTH_TASKS = ({'title': 'Продли контент-план на 2 недели', 'section': 'calendar'},
               {'title': 'Подбери 10 хэштегов для поста про доставку лекарств', 'section': 'other'},
               {'title': 'Снять сторис про доставку в субботу', 'section': 'tasks'})
MONTH_ANSWER = 'Начни с завтрашнего дня, 3 поста в неделю, рубрики те же.'
MONTH_TIMEOUT = 2 * TURN_TIMEOUT + 10 * 60
MODAL_GUARD_MS = 3000
# A step that blocks the window longer than this is recorded as hung.
STEP_HANG_LIMIT = 20 * 60
LOCAL_TIMEOUT = 25 * 60
HANG_MARGIN = 5 * 60
# Each limit is the step's own longest wait plus a margin, never shorter (owner run 1.2-rc8: the
# limit was 20 min while the Kling step waits up to 30 min; the watchdog ended the session while Kie
# was still working, and the six steps after it never ran).
STEP_HANG_LIMITS = {'launch': 70 * 60, 'local': LOCAL_TIMEOUT + 10 * 60,
                    'video': TURN_TIMEOUT + VIDEO_TIMEOUT + HANG_MARGIN,
                    'video_kie': TURN_TIMEOUT + VIDEO_KIE_TIMEOUT + HANG_MARGIN,
                    'advice': LOCAL_TIMEOUT + HANG_MARGIN,
                    'chat_actions': 7 * TURN_TIMEOUT + HANG_MARGIN,
                    'month': MONTH_TIMEOUT + HANG_MARGIN,
                    'media_chain': 2 * TURN_TIMEOUT + HANG_MARGIN,
                    'chat_editors': 2 * TURN_TIMEOUT + VIDEO_TIMEOUT + 60 + HANG_MARGIN,
                    'music': 2 * MUSIC_TIMEOUT + HANG_MARGIN,
                    'chat_models': 6 * 3600}

# Выборочный прогон (по умолчанию): только то, что новое в этой версии, чтобы не платить повторно
# за уже проверенное. Полный прогон — ключ --full.
FOCUS_VERSION = '1.5'
FOCUS_STEPS = ('photo_grading', 'video_effects', 'chat_editors', 'music')
FOCUS_COST_USD = 0.0    # 1.5: кривые, маски, эффекты видео, ритм, чат (Gemma на ПК) и поиск музыки — бесплатно
CHAT_PHOTO_15 = 'Сделай небо темнее и примени пресет плёнка'
CHAT_VIDEO_15 = 'Сделай видео чёрно-белым с плавным наездом, а голос как у робота'
MEDIA_TASK = 'Сделай фото витрины теплее и ярче'
SCAN_TEXT = ('ПРАЙС-ЛИСТ АПТЕКИ', 'Витамин С 500 мг — 320 руб.', 'Термометр электронный — 450 руб.',
             'Доставка по району за 2 часа')

# Шаги отчёта: (id, № чек-листа, название).  Порядок = порядок в отчёте.
STEPS = (
    ('preflight', '0', 'Оборудование, ключи и модели'),
    ('mode', '0', 'Режим ассистента (кнопка в шапке чата)'),
    ('launch', '1', 'Новый проект и «Запуск проекта» (4 документа)'),
    ('strategy', '2', 'Стратегия: виды, правка владельца, пометка «устарел»'),
    ('plan', '3', 'План запуска: блок-схема, этапы, Гант'),
    ('content_plan', '4', 'Контент-план: посты, подписи, хэштеги'),
    ('tasks_doc', '4', 'Задачи на съёмки: доска и раскадровка'),
    ('photo_color', '5', 'Фото: цвет по эталону'),
    ('photo_remove', '5', 'Фото: удаление объекта (LaMa)'),
    ('photo_kie', '5', 'Фото: ИИ-правка через Kie'),
    ('photo_manual', '5', 'Фото: ручная правка (кадр 4:5, свет, надпись)'),
    ('photo_grading', '5', 'Фото 1.5: пресет, кривая, HSL, градиент, небо, человек — полный размер'),
    ('video', '5', 'Видео из чата: 9:16, обрезка, субтитры'),
    ('video_kie', '5', 'Видео: ИИ-правка отрезка через Kie (Kling)'),
    ('video_editor', '5', 'Видеоредактор: шкала, разрез, надпись, экспорт 1080p'),
    ('video_effects', '5', 'Видео 1.5: эффекты, голос, стабилизация, хромакей, GIF, ритм, автокадр'),
    ('chat_editors', '5', 'Чат 1.5: «небо темнее + пресет», «ч/б + наезд + робот» — модель чата составляет шаги'),
    ('music', '5', 'Музыка 1.5: поиск в открытых библиотеках, скачивание, дорожка «Музыка» (без генерации)'),
    ('publications', '6–7', 'Публикации: медиа к постам, пакет, отметка, цифры'),
    ('chat_actions', 'все', 'Действия из чата: задача, правило, открыть, переименовать, удалить'),
    ('document_buttons', 'все', 'Кнопки документов: создать, сохранить правку, переименовать, в раздел, удалить'),
    ('voice', '9', 'Голос: озвучка → распознавание → задание из речи'),
    ('intake', '10', '«Принять проект»: файлы, архив Instagram, рассказ'),
    ('advice', '10', '«Что дальше» и уведомление Windows'),
    ('month', 'все', 'Месяц работы: задачи цепочкой, напоминания через 1–4 недели'),
    ('media_chain', 'все', 'Фото-задача цепочкой: файл подобран сам, обработан и сохранён без кликов'),
    ('restart', '8', 'Перезапуск: всё на месте'),
    ('local', 'доп.', 'Запасной режим без облака (qwen3:8b)'),
    ('chat_models', 'доп.', 'Замер локальных моделей для чата'),
)
TITLES = {key: (num, title) for key, num, title in STEPS}

MANUAL = (
    'Нажмите F9 и скажите фразу в настоящий микрофон: распознаётся ли она?',
    'Появилось ли во время теста уведомление Windows от AI SMM Studio?',
    'Откройте документы проекта «Аптека» в отчёте ниже: устраивает ли вас качество текстов?',
    'Посмотрите фото и видео в папке media/results: устраивает ли качество обработки?',
)


def real_home() -> Path:
    """Папка данных программы, как у обычного запуска (модели и голоса берём оттуда)."""
    override = os.environ.get('AI_SMM_SELF_TEST_HOME')
    return Path(override).expanduser() if override else Path.home() / 'Documents' / 'AI SMM Studio'


def sha(text: str) -> str:
    return hashlib.sha256((text or '').encode('utf-8')).hexdigest()


# ------------------------------------------------------------------ результаты

class Results:
    """results.jsonl: одна строка на шаг, пишется сразу."""

    def __init__(self, path: Path):
        self.path = path

    def write(self, key, status, *, details=None, error='', seconds=0.0, shots=()):
        row = {'id': key, 'status': status, 'details': details or {}, 'error': error,
               'seconds': round(seconds, 1), 'shots': list(shots), 'at': datetime.now().isoformat(timespec='seconds')}
        with self.path.open('a', encoding='utf-8') as fh:
            fh.write(json.dumps(row, ensure_ascii=False, default=str) + '\n')
        num, title = TITLES.get(key, ('', key))
        mark = {'pass': 'OK  ', 'fail': 'FAIL', 'skip': 'SKIP', 'warn': 'WARN'}.get(status, status)
        print(f'[{mark}] {num} {title} ({row["seconds"]} с)' + (f' — {error}' if error else ''), flush=True)
        return row

    def read(self) -> dict:
        rows = {}
        if self.path.exists():
            for line in self.path.read_text(encoding='utf-8').splitlines():
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                rows[row['id']] = row
        return rows


class StepFailed(Exception):
    pass


def empty_views(details, views):
    """Пустая вкладка вида — замечание (документ есть, но вид ничего не показывает)."""
    empty = [name for name, ok in views.items() if not ok]
    if empty:
        details['_status'] = 'warn'
        note = 'пустые виды: ' + ', '.join(empty)
        details['_note'] = (details.get('_note', '') + '; ' + note).strip('; ')
    return details


def require(condition, message):
    if not condition:
        raise StepFailed(message)


# ------------------------------------------------------------------ предпроверка

def _ollama_models(host='http://127.0.0.1:11434'):
    import urllib.request
    try:
        with urllib.request.urlopen(host.rstrip('/') + '/api/tags', timeout=3) as resp:
            return sorted(m.get('name', '') for m in json.loads(resp.read().decode('utf-8')).get('models', []))
    except Exception:
        return None


def _importable(name):
    import importlib.util
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


MIN_WEEK_POSTS = 3


def preflight(home: Path) -> dict:
    from cloud_credentials import get_api_key
    info = {'python': sys.version.split()[0], 'platform': sys.platform}
    try:
        from version_info import APP_VERSION
        info['version'] = APP_VERSION
    except Exception:
        info['version'] = '?'
    from claude_route import claude_route
    info['claude_route'] = claude_route() or ''
    info['claude_key'] = bool(info['claude_route'])   # Claude через Kie или напрямую
    info['kie_key'] = bool(get_api_key('kie'))
    info.update(deepinfra_preflight())
    try:
        from hardware_profile import describe_profile, detect_hardware, select_profile
        hw = detect_hardware()
        info['hardware'] = {k: hw.get(k) for k in ('gpu', 'vram_mb', 'vram_free_mb', 'cuda_driver', 'ram_mb',
                                                   'cpu_cores')}
        profile = select_profile(hw)
        info['profile'] = ' · '.join(describe_profile(profile))
        info['whisper'] = f"{profile.get('whisper_model')} / {profile.get('whisper_device')}"
    except Exception as exc:  # детали железа не должны останавливать тест
        info['hardware_error'] = str(exc)
    info['ffmpeg'] = shutil.which('ffmpeg') is not None
    info['ollama_models'] = _ollama_models()
    import photo_tools as pt
    import voice_engine as ve
    info['lama'] = pt.lama_installed(home / 'models')
    info['voice'] = ve.voice_installed(home / 'voices')
    info['faster_whisper'] = _importable('faster_whisper')
    info['piper'] = _importable('piper') or _importable('piper_tts')
    try:
        info['kie_price'] = pt.kie_edit_price()
    except Exception:
        info['kie_price'] = None
    return info


def deepinfra_preflight(call=None) -> dict:
    """1.1: is the DeepInfra key visible, and does DeepInfra answer?"""
    from cloud_credentials import get_api_key, key_source
    from assistant_cloud import DEEPINFRA_MODEL, review_pool
    out = {'deepinfra_key': bool(get_api_key('deepinfra')),
           'deepinfra_source': {'keyring': 'диспетчер учётных данных Windows',
                                'environment': 'переменная среды',
                                'session': 'текущая сессия'}.get(key_source('deepinfra'), 'нет')}
    try:
        out['second_reviewer'] = review_pool()[1]
    except Exception as exc:
        out['second_reviewer'] = f'ошибка: {type(exc).__name__}'
    try:
        from local_chat import chat_model
        out['chat_model'] = chat_model()
    except Exception as exc:
        out['chat_model'] = f'ошибка: {type(exc).__name__}'
    if not out['deepinfra_key']:
        out['deepinfra_check'] = 'не проверялся: ключа нет'
        return out
    if call is None:
        from text_providers import _call_text as call
    started = time.monotonic()
    try:
        reply = call(DEEPINFRA_MODEL, [{'role': 'user', 'content': 'Ответь одним словом: да'}], timeout=30)
        text = str(((reply or {}).get('message') or {}).get('content') or '').strip()
        out['deepinfra_check'] = f'отвечает ({time.monotonic() - started:.1f} с): {text[:20]}'
    except Exception as exc:
        out['deepinfra_check'] = f'ошибка: {type(exc).__name__}: {str(exc)[:160]}'
    return out


def cost_estimate(info) -> str:
    route = info.get('claude_route')
    claude = {'kie': '$0,2–0,5 (Claude через Kie)', 'direct': '$0,8–1,5 (Claude напрямую)'}.get(
        route, '$0,8–1,5' if info.get('claude_key') else '$0 (ключа Claude нет)')
    if info.get('kie_key'):
        price = info.get('kie_price')
        kie = f'≈ ${price:.2f}' if isinstance(price, (int, float)) else 'по тарифу Kie (≈ $0,1)'
    else:
        kie = '$0 (ключа Kie нет — шаг будет пропущен)'
    return f'Claude: {claude}; Kie: {kie}'


def fetch_assets(home: Path, info: dict) -> list[str]:
    """LaMa и голос Piper — те же файлы, что программа скачала бы сама."""
    notes = []
    import photo_tools as pt
    import voice_engine as ve
    if not info.get('lama'):
        print('Скачиваю LaMa (~200 МБ) для удаления объектов…', flush=True)
        try:
            pt.download_lama(home / 'models')
            info['lama'] = True
            notes.append('LaMa скачана в ' + str(home / 'models'))
        except Exception as exc:
            notes.append('LaMa не скачалась: ' + str(exc))
    if not info.get('voice') and info.get('piper'):
        print('Скачиваю русский голос Piper (~60 МБ)…', flush=True)
        try:
            ve.download_voice(home / 'voices')
            info['voice'] = True
            notes.append('Голос Piper скачан в ' + str(home / 'voices'))
        except Exception as exc:
            notes.append('Голос не скачался: ' + str(exc))
    return notes


# ------------------------------------------------------------------ материалы

def make_media(folder: Path) -> dict:
    """Фото со «столом», эталон в тёплых тонах, видео с русской речью (если есть FFmpeg)."""
    from PIL import Image, ImageDraw
    folder.mkdir(parents=True, exist_ok=True)
    photo = folder / 'витрина.jpg'
    img = Image.new('RGB', (960, 720), (190, 200, 215))
    d = ImageDraw.Draw(img)
    d.rectangle((0, 470, 960, 720), fill=(120, 90, 60))              # стол
    d.rectangle((360, 300, 600, 500), fill=(235, 235, 240))          # коробка
    d.rectangle((380, 330, 580, 360), fill=(40, 140, 90))            # полоса на коробке
    d.line((80, 520, 880, 690), fill=(20, 20, 20), width=9)          # «провод»
    img.save(photo, quality=92)
    reference = folder / 'эталон.jpg'
    ref = Image.new('RGB', (640, 480), (230, 170, 110))
    ImageDraw.Draw(ref).ellipse((180, 120, 460, 360), fill=(250, 210, 150))
    ref.save(reference, quality=92)
    return {'photo': photo, 'reference': reference, 'wire_box': (60, 500, 900, 710)}


def make_video(folder: Path, speech_wav: Path | None, name: str = 'ролик.mp4') -> Path | None:
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        return None
    clip = folder / name
    cmd = [ffmpeg, '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i',
           'testsrc2=size=1280x720:rate=25:duration=7']
    if speech_wav and speech_wav.exists():
        cmd += ['-i', str(speech_wav), '-af', 'apad', '-shortest']
    else:
        cmd += ['-f', 'lavfi', '-i', 'sine=duration=7', '-shortest']
    cmd += ['-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(clip)]
    subprocess.run(cmd, check=True, timeout=180)
    return clip


def write_wav(path: Path, samples, rate: int):
    import wave
    import numpy as np
    data = np.asarray(samples, dtype='int16')
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(rate))
        w.writeframes(data.tobytes())


def to_16k(samples, rate):
    import numpy as np
    audio = np.asarray(samples, dtype='float32') / 32768.0
    if rate == 16000 or audio.size == 0:
        return audio
    n = int(round(audio.size * 16000 / rate))
    return np.interp(np.linspace(0, audio.size - 1, n), np.arange(audio.size), audio).astype('float32')


def docx_bytes(paragraphs):
    body = ''.join(f'<w:p><w:r><w:t>{html.escape(p)}</w:t></w:r></w:p>' for p in paragraphs)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        z.writestr('[Content_Types].xml', '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/'
                   'package/2006/content-types"/>')
        z.writestr('word/document.xml', '<w:document xmlns:w="http://schemas.openxmlformats.org/'
                   f'wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>')
    return buf.getvalue()


def scan_image(path: Path) -> bool:
    """A photo of a price list with Russian text, drawn with a Windows font (Arial)."""
    from PIL import Image, ImageDraw, ImageFont
    image = Image.new('RGB', (1400, 700), 'white')
    draw = ImageDraw.Draw(image)
    font = None
    for name in ('arial.ttf', 'Arial.ttf', 'DejaVuSans.ttf'):
        for folder in (Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts', Path('/usr/share/fonts/truetype/dejavu')):
            try:
                font = ImageFont.truetype(str(folder / name), 48)
                break
            except OSError:
                continue
        if font is not None:
            break
    if font is None:
        font = ImageFont.load_default()
    for i, line in enumerate(SCAN_TEXT):
        draw.text((60, 60 + i * 140), line, fill='black', font=font)
    image.save(path)
    return font is not None


# Where each sample of «Принять проект» must land (titles as the program shows them).
INTAKE_SECTIONS = {'Бриф аптеки': 'strategy', 'Бриф 2024': 'strategy', 'контент-план ноябрь': 'calendar',
                   'отчёт октябрь': 'analytics', 'отчёт сентябрь': 'analytics', 'скан прайса': 'library',
                   'прайс таблица': 'library', 'IMG 20261203 101512': 'library'}

TABLE_ROWS = (('Товар', 'Упаковка', 'Цена'), ('Витамин С', '30 таблеток', '320'),
              ('Термометр', '1 шт.', '450'), ('Бинт', '5 м', '90'))
PAGE_TEXT = ('Договор поставки № 14', 'Поставщик обязуется поставлять витамины и средства',
             'гигиены в аптеки сети «Здоровье рядом» ежемесячно.', 'Срок действия договора — 12 месяцев.')


def _font(size):
    from PIL import ImageFont
    for name in ('arial.ttf', 'Arial.ttf', 'DejaVuSans.ttf'):
        for folder in (Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts', Path('/usr/share/fonts/truetype/dejavu')):
            try:
                return ImageFont.truetype(str(folder / name), size)
            except OSError:
                continue
    return ImageFont.load_default()


def table_scan(path: Path):
    """A price list with three columns (1.4: the table must come back as a table)."""
    from PIL import Image, ImageDraw
    image = Image.new('RGB', (1500, 700), 'white')
    draw, font = ImageDraw.Draw(image), _font(44)
    for i, row in enumerate(TABLE_ROWS):
        for j, cell in enumerate(row):
            draw.text((60 + j * 500, 60 + i * 150), cell, fill='black', font=font)
    image.save(path)


def page_photo(path: Path):
    """A phone photo of a page: greyish paper, no telling file name (1.4: found by its look)."""
    from PIL import Image, ImageDraw
    image = Image.new('RGB', (1200, 1600), (232, 229, 222))
    draw, font = ImageDraw.Draw(image), _font(40)
    for i, line in enumerate(PAGE_TEXT):
        draw.text((80, 120 + i * 90), line, fill=(25, 25, 25), font=font)
    image.save(path, quality=90)


def make_intake_folder(root: Path) -> tuple[Path, Path]:
    from PIL import Image
    folder = root / 'Аптека — старые материалы'
    (folder / 'Документы').mkdir(parents=True, exist_ok=True)
    (folder / 'Документы' / 'Бриф аптеки.docx').write_bytes(docx_bytes([
        'Бриф: сеть аптек «Здоровье рядом», 3 точки.', 'Аудитория: семьи с детьми, пенсионеры.',
        'Сильные стороны: консультация фармацевта, доставка за 2 часа.']))
    (folder / 'Документы' / 'контент-план ноябрь.csv').write_text(
        'Дата;Формат;Тема\n03.11.2026;Reels;Витамины осенью\n10.11.2026;Пост;Акция на термометры\n',
        encoding='utf-8')
    (folder / 'Документы' / 'отчёт октябрь.md').write_text('# Отчёт за октябрь\nОхват 9 800, ER 2,7%\n',
                                                           encoding='utf-8')
    import self_test_fixtures as fx
    (folder / 'Документы' / 'Бриф 2024.doc').write_bytes(fx.sample(fx.BRIEF_DOC))
    (folder / 'Документы' / 'отчёт сентябрь.xls').write_bytes(fx.sample(fx.REPORT_XLS))
    scan_image(folder / 'Документы' / 'скан прайса.png')
    table_scan(folder / 'Документы' / 'прайс таблица.png')
    page_photo(folder / 'IMG_20261203_101512.jpg')
    (folder / 'Фото').mkdir(exist_ok=True)
    Image.new('RGB', (320, 240), (60, 140, 90)).save(folder / 'Фото' / 'витрина.jpg')
    shutil.copyfile(folder / 'Фото' / 'витрина.jpg', folder / 'Фото' / 'витрина (копия).jpg')
    archive = root / 'instagram_export.zip'
    posts = [(datetime.now() - timedelta(days=40), 'Как выбрать витамины для ребёнка — спросите фармацевта'),
             (datetime.now() - timedelta(days=33), 'Доставка за 2 часа по району')]
    with zipfile.ZipFile(archive, 'w') as z:
        z.writestr('your_instagram_activity/content/posts_1.json', json.dumps(
            [{'media': [{'uri': f'media/posts/{i}.jpg', 'creation_timestamp': int(ts.timestamp()),
                         'title': cap.encode('utf-8').decode('latin-1')}]} for i, (ts, cap) in enumerate(posts)]))
    return folder, archive


# ------------------------------------------------------------------ сессия окна

class Session:
    """Одна сессия настоящего окна программы с подменой только модальных вопросов."""

    def __init__(self, args):
        self.args = args
        self.run_dir = Path(args.run_dir)
        self.results = Results(self.run_dir / 'results.jsonl')
        self.state_path = self.run_dir / 'state.json'
        self.state = json.loads(self.state_path.read_text(encoding='utf-8')) if self.state_path.exists() else {}
        self.shots_dir = self.run_dir / 'screens'
        self.shots_dir.mkdir(parents=True, exist_ok=True)
        self.home = Path(args.home)
        self.messages = []   # всплывающие предупреждения программы
        self.chat = []       # строки чата
        self.card_choice = 'run'
        self.launch_cost = ''
        self.speech = None
        self._media = None
        self.cloud_ok = True
        self.launch_boxes = None

    @property
    def media(self):
        if self._media is None:
            self._media = make_media(self.run_dir / 'media')
        return self._media

    # --- Qt и окно
    def boot(self):
        import faulthandler
        self._fault = open(self.run_dir / f'faulthandler_{self.args.session}.log', 'w', encoding='utf-8')
        faulthandler.enable(self._fault)
        import crash_diagnostics as cd
        self._diag = cd.DiagnosticLog(self.run_dir / f'diagnostics_{self.args.session}.log')
        cd.install_error_hooks(self._diag, who='программа')
        guarded = cd.install_console_guard(self._diag, who='программа')
        self._heartbeat = cd.Heartbeat(
            self.run_dir / f'heartbeat_{self.args.session}.json', who='программа',
            extra=lambda: {'chat_lines': len(self.chat), 'last_chat': self.chat[-1][:200] if self.chat else ''}).start()
        self._diag.write(f'сессия {self.args.session} запущена, pid {os.getpid()}; защита от сигналов: {guarded}')
        from PySide6.QtWidgets import QApplication, QDialog, QMessageBox
        session = self
        QMessageBox.warning = staticmethod(lambda *a, **k: session._note('warning', a))
        QMessageBox.critical = staticmethod(lambda *a, **k: session._note('critical', a))
        QMessageBox.information = staticmethod(lambda *a, **k: session._note('information', a))
        QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
        import assistant_ui
        assistant_ui.ask_cloud_consent = lambda parent, name: True

        def card_exec(dialog):
            dialog.choice = getattr(assistant_ui, session.card_choice.upper(), session.card_choice)
            return QDialog.DialogCode.Accepted
        assistant_ui.TaskCardDialog.exec = card_exec
        self.qapp = QApplication.instance() or QApplication(sys.argv[:1])
        cd.install_qt_message_log(self._diag)
        import app as appmod
        import project_launch as L
        self.appmod, self.L = appmod, L

        def launcher_exec(launcher, dialog):
            dialog.wishes.setText(WISHES)
            from PySide6.QtWidgets import QLabel
            session.launch_cost = ' '.join(w.text() for w in dialog.findChildren(QLabel)
                                           if 'Оценка стоимости' in w.text() or 'Claude' in w.text()
                                           or 'Локальн' in w.text() or '⚠' in w.text())
            session.launch_boxes = [b.text() for b, _ in dialog.boxes]
            dialog.choice = L.RUN if getattr(session, 'cloud_ok', True) else L.CANCEL
        L.ProjectLauncher._exec = launcher_exec

        def project_dialog_exec(dialog):
            dialog.name.setText(PROJECT_NAME)
            dialog.description.setPlainText(PROJECT_DESCRIPTION)
            return QDialog.DialogCode.Accepted
        appmod.ProjectDialog.exec = project_dialog_exec
        self.studio = appmod.Studio()
        self.studio.setWindowTitle(self.studio.windowTitle() + ' — АВТОТЕСТ')
        self._arm_modal_guard()
        original = self.studio.append_chat

        def record(who, text, *a, **k):
            if getattr(session.studio, '_result_effects', None) is not None:
                # Deferred until the result commits; Studio calls append_chat again then
                # (rc5 report showed every such message twice).
                return original(who, text, *a, **k)
            line = f'{who}: {text}'
            session.chat.append(line)
            print('   ЧАТ ' + line.replace('\n', ' ')[:220], flush=True)
            return original(who, text, *a, **k)
        self.studio.append_chat = record
        self.studio.resize(1500, 950)
        self.studio.show()
        self.pump(20)

    def _arm_modal_guard(self):
        # Any other modal window (file dialog, input dialog, a panel's own
        # QDialog) would block the test inside its exec() for ever. A timer
        # still fires in that nested event loop: record the window and close it.
        from PySide6.QtCore import QTimer
        self._modal_timer = QTimer()
        self._modal_timer.setInterval(MODAL_GUARD_MS)
        self._modal_timer.timeout.connect(self._close_stray_modal)
        self._modal_timer.start()

    def _close_stray_modal(self):
        widget = self.qapp.activeModalWidget()
        if widget is None:
            return
        from PySide6.QtWidgets import QLabel
        texts = [w.text() for w in widget.findChildren(QLabel) if w.text().strip()][:3]
        self._note('modal', ('', widget.windowTitle() or type(widget).__name__, ' / '.join(texts)))
        reject = getattr(widget, 'reject', None)
        (reject or widget.close)()

    def _note(self, kind, args):
        text = ' | '.join(str(a) for a in args[1:3])
        self.messages.append(f'{kind}: {text}')
        print('   ОКНО ' + text.replace('\n', ' ')[:220], flush=True)
        return None

    def pump(self, n=6, delay=0.02):
        for _ in range(n):
            self.qapp.processEvents()
            time.sleep(delay)

    def wait(self, condition, timeout, *, step=0.2):
        end = time.time() + timeout
        while time.time() < end:
            self.pump(3, 0.01)
            if condition():
                return True
            time.sleep(step)
        return False

    def shot(self, name, widget=None):
        widget = widget or self.studio
        path = self.shots_dir / f'{self.args.session}_{name}.png'
        try:
            self.pump(4)
            widget.grab().save(str(path))
            return path.name
        except Exception:
            return None

    def save_state(self):
        self.state_path.write_text(json.dumps(self.state, ensure_ascii=False, indent=2), encoding='utf-8')

    # --- шаг
    def step(self, key, fn, *, needs=()):
        only = getattr(self.args, 'only', None)
        if only and key not in only:
            return None  # developer run of chosen steps only (--only)
        missing = [n for n in needs if not self.state.get('ok', {}).get(n)]
        if missing:
            return self.results.write(key, 'skip', error='не выполнен шаг: ' + ', '.join(
                TITLES[m][1] for m in missing))
        started = time.time()
        self.messages.clear()
        shots = []
        if getattr(self, '_heartbeat', None) is not None:
            self._heartbeat.step = key
            self._diag.write(f'шаг «{key}» начат')
        watchdog = self._arm_watchdog(key)
        try:
            details = fn(shots) or {}
            status = details.pop('_status', 'pass')
            error = details.pop('_note', '')
        except StepFailed as exc:
            status, error, details = 'fail', str(exc), getattr(exc, 'details', {})
        except Exception as exc:
            status, error = 'fail', f'{type(exc).__name__}: {exc}'
            details = {'traceback': traceback.format_exc()[-3000:]}
        finally:
            watchdog.cancel()
        if self.messages:
            details['окна программы'] = list(self.messages)
        if status in ('fail', 'warn'):
            shot = self.shot(key + '_error')
            if shot:
                shots.append(shot)
        self.state.setdefault('ok', {})[key] = status in ('pass', 'warn')
        self.save_state()
        return self.results.write(key, status, details=details, error=error,
                                  seconds=time.time() - started, shots=shots)

    def _arm_watchdog(self, key):
        """A hung step (a blocked window) is recorded with all thread stacks and the
        session ends, so the run still produces a report instead of hanging forever."""
        import threading
        limit = STEP_HANG_LIMITS.get(key, STEP_HANG_LIMIT)

        def fire():
            try:
                import faulthandler
                self._fault.write(f'\n=== Шаг «{key}» завис дольше {limit // 60} мин: стеки потоков ===\n')
                self._fault.flush()
                faulthandler.dump_traceback(self._fault, all_threads=True)
                self._fault.flush()
            except Exception:
                pass
            try:
                self.state.setdefault('ok', {})[key] = False
                self.save_state()
                self.results.write(key, 'fail', error=f'шаг завис дольше {limit // 60} мин; стеки потоков — '
                                   f'в faulthandler_{self.args.session}.log', seconds=limit)
                print(f'[FAIL] {key}: шаг завис — сессия завершена, отчёт будет собран', flush=True)
            finally:
                os._exit(3)
        timer = threading.Timer(limit, fire)
        timer.daemon = True
        timer.start()
        return timer

    # --- помощники
    @property
    def db(self):
        return self.studio.db

    def docs(self, pid, kind):
        return [(i, t, c) for i, t, c in self.db.execute(
            'SELECT id,title,content FROM manager_documents WHERE project_id=? AND kind=? ORDER BY updated_at',
            (pid, kind))]

    def doc(self, key):
        doc_id = (self.state.get('docs') or {}).get(key)
        require(doc_id, 'документ не создан при запуске проекта')
        return doc_id

    def open_doc(self, kind, doc_id):
        self.studio.show_section(kind)
        self.pump()
        row = self.studio.document_ids.index(doc_id)
        self.studio.document_list.setCurrentRow(row)
        self.pump(10)
        return row

    def view_tabs(self):
        from PySide6.QtWidgets import QLabel
        tabs = self.studio.document_views
        fixed = getattr(self.studio.kind_views, 'fixed', 4)
        out = {}
        for i in range(fixed, tabs.count()):
            tabs.setCurrentIndex(i)
            self.pump(6)
            out[tabs.tabText(i)] = not isinstance(tabs.currentWidget(), QLabel)
        tabs.setCurrentIndex(0)
        self.pump()
        return out

    def send(self, text):
        self.studio.message.setPlainText(text)
        self.studio.send_message()
        self.pump(10)
        return getattr(self.studio, 'task_dialogue_turn_id', None)

    def busy(self):
        from project_operation_guard import project_operation_busy
        try:
            return bool(project_operation_busy(self.studio))
        except Exception:
            return False

    def wait_turn(self, pid, turn, timeout):
        # Same rule as the project launcher: when the window is idle for a
        # while and the turn is still "received/resolving", the execution
        # ended with an error (the error is in the chat) — do not wait more.
        idle = {'since': None}

        def settled():
            state = self.L.turn_state(self.db, pid, turn) if turn else None
            if self.busy():
                idle['since'] = None
                return False
            if state in ('resolved', 'failed'):
                return True
            if idle['since'] is None:
                idle['since'] = time.time()
            return time.time() - idle['since'] >= IDLE_FAIL_SECONDS
        ok = self.wait(settled, timeout, step=0.5)
        state = self.L.turn_state(self.db, pid, turn) if turn else None
        if ok and state not in ('resolved', 'failed'):
            state = 'failed'
        return ok, state

    # ------------------------------------------------------------ сессия 1
    def run_main(self):
        s = self
        s.state.setdefault('ok', {})
        s.state['ok']['preflight'] = True
        if s.args.chat_models_only:
            s.step('chat_models', s.chat_models)
            self.close()
            return

        only = getattr(s.args, 'only', None)
        if only and 'launch' not in only and s.needs_project(only):
            s.seed_project()   # a project with documents, made without the paid «Запуск проекта»
        s.step('launch', s.launch, needs=('preflight',))
        s.step('mode', s.mode)
        s.step('strategy', s.strategy, needs=('project',))
        s.step('plan', s.plan, needs=('project',))
        s.step('content_plan', s.content_plan, needs=('project',))
        s.step('tasks_doc', s.tasks_doc, needs=('project',))
        s.step('photo_color', s.photo_color, needs=('project',))
        s.step('photo_remove', s.photo_remove, needs=('project',))
        s.step('photo_kie', s.photo_kie, needs=('project',))
        s.step('photo_manual', s.photo_manual, needs=('project',))
        s.step('photo_grading', s.photo_grading, needs=('project',))
        s.step('voice', s.voice, needs=('project',))
        s.step('video', s.video, needs=('project',))
        s.step('video_kie', s.video_kie, needs=('project',))
        s.step('video_editor', s.video_editor, needs=('project',))
        s.step('video_effects', s.video_effects, needs=('project',))
        s.step('chat_editors', s.chat_editors, needs=('project',))
        s.step('music', s.music, needs=('project',))
        s.step('publications', s.publications, needs=('project',))
        s.step('chat_actions', s.chat_actions, needs=('project',))
        s.step('document_buttons', s.document_buttons, needs=('project',))
        s.step('intake', self.intake)
        s.step('advice', self.advice, needs=('project',))
        s.step('month', self.month, needs=('project',))
        s.step('media_chain', self.media_chain, needs=('project',))
        self.close()


    def needs_project(self, only):
        return bool(set(only) - {'intake', 'chat_models', 'preflight', 'mode'})

    def seed_project(self):
        """Free: the project and its strategy and content plan are written here, not by a model."""
        s, appmod = self, self.appmod
        pid = s.studio.core.projects.create(appmod.storage_base(), PROJECT_NAME, PROJECT_DESCRIPTION[:60],
                                            PROJECT_DESCRIPTION, appmod.now())
        from assistant_cloud import set_cloud_consent
        set_cloud_consent(s.db, pid, True)
        start = date.today() + timedelta(days=1)
        rows = '\n'.join(f'| {(start + timedelta(days=d)).strftime("%d.%m.%Y")} | {topic} | {fmt} | {cap} |'
                         for d, topic, fmt, cap in ((0, 'Советы фармацевта', 'Reels', 'Как выбрать витамины зимой'),
                                                    (2, 'Доставка', 'Пост', 'Привезём лекарства за 2 часа'),
                                                    (4, 'Акции', 'Карусель', 'Скидки недели #здоровьерядом')))
        docs = {'strategy': ('Стратегия — ' + PROJECT_NAME,
                             '# Стратегия на 3 месяца\n\nЦель: узнаваемость в районе, доверие к фармацевтам и '
                             'заказы с доставкой.\n\nРубрики: советы фармацевта, доставка, акции.\n'
                             'Частота: 3 поста в неделю, сторис ежедневно.\n\n' + WISHES),
                'calendar': ('Контент-план — ' + PROJECT_NAME,
                             '# Контент-план на неделю\n\n| Дата | Рубрика | Формат | Подпись |\n|---|---|---|---|\n'
                             + rows + '\n')}
        made = {}
        for kind, (title, content) in docs.items():
            from uuid import uuid4
            doc_id = uuid4().hex
            s.studio.core.create_document(s.studio._export_document_files, project_id=pid, document_id=doc_id,
                                          kind=kind, title=title, content=content, created_at=appmod.now())
            made[kind] = doc_id
        s.studio.refresh_projects(pid)
        s.pump(10)
        s.state['pid'] = pid
        s.state['docs'] = made
        s.state.setdefault('ok', {})['project'] = True
        s.save_state()

    def launch(self, shots):
        s = self
        launcher = s.studio.launcher
        from assistant_cloud import anthropic_key_present
        s.cloud_ok = anthropic_key_present()
        s.launch_boxes = None
        s.studio.add_project()
        s.wait(lambda: s.launch_boxes is not None, 30)
        pid = s.studio.current_project
        require(pid, 'проект не создался')
        s.state['pid'] = pid
        s.state.setdefault('ok', {})['project'] = True
        s.save_state()
        require(s.launch_boxes, 'после создания проекта не появилась карточка «Запуск проекта»')
        require(s.cloud_ok, 'ключ Claude не найден — запуск не выполнялся (на локальной модели он занял бы часы)')
        require(s.wait(lambda: launcher.active, 60), 'запуск проекта не стартовал после «Выполнить всё»')
        shots.append(s.shot('launch_start'))
        answered = {}
        started = time.time()
        timings = {}
        last = 0
        while launcher.active and time.time() - started < LAUNCH_TIMEOUT:
            s.pump(5, 0.02)
            if launcher.index != last:
                timings[s.L.STEPS[last][0]] = round(time.time() - started)
                last = launcher.index
            if launcher.waiting and answered.get(launcher.index, 0) < 2 and not s.busy():
                answered[launcher.index] = answered.get(launcher.index, 0) + 1
                s.send(CLARIFY_ANSWER)
            time.sleep(0.2)
        if not launcher.active and last < len(s.L.STEPS):
            timings.setdefault(s.L.STEPS[min(last, len(s.L.STEPS) - 1)][0], round(time.time() - started))
        shots.append(s.shot('launch_done'))
        produced = {}
        for key, _title, kind, _msg in s.L.STEPS:
            docs = s.docs(pid, kind)
            if kind == 'tasks':
                docs = [d for d in docs if d[1] != s.L.TASKS_DOCUMENT_TITLE]
            if docs:
                produced[key] = docs[-1][0]
        s.state['docs'] = produced
        s.save_state()
        details = {'документы': {k: s.db.execute('SELECT title,length(content) FROM manager_documents WHERE id=?',
                                                  (v,)).fetchone() for k, v in produced.items()},
                   'время шагов, с': timings, 'всего, мин': round((time.time() - started) / 60, 1),
                   'уточнения ассистента': sum(answered.values()), 'стоимость в карточке': s.launch_cost,
                   'последние строки чата': s.chat[-12:]}
        require(not launcher.active, f'запуск не закончился за {LAUNCH_TIMEOUT // 60} мин')
        missing = [t for k, t, _kind, _m in s.L.STEPS if k not in produced]
        if missing:
            err = StepFailed('не созданы: ' + ', '.join(missing))
            err.details = details
            raise err
        return details

    def mode(self, shots):
        s = self
        from ai_mode_panel import current_mode
        pid = s.state.get('pid')
        text = s.studio.ai_mode.text()
        code = current_mode(s.db, pid).code if pid else None
        details = {'кнопка': text, 'режим': code, 'стоимость в карточке': s.launch_cost}
        if code != 'cloud':
            details['_status'] = 'fail'
            details['_note'] = ('ассистент работал не на Claude: ' + text +
                                ('. Ключ Claude не найден — сохраните его через кнопку режима.'
                                 if code == 'no_key' else ''))
        return details

    def strategy(self, shots):
        s = self
        doc = s.doc('strategy')
        s.open_doc('strategy', doc)
        views = s.view_tabs()
        content = s.studio.document_editor.toPlainText()
        shots.append(s.shot('strategy'))
        s.studio.save_manager_document(doc_id_override=doc, title_override=None,
                                       content_override=content.rstrip() + '\n\n' + EDIT_MARK + '\n')
        s.pump(10)
        saved = s.db.execute('SELECT content FROM manager_documents WHERE id=?', (doc,)).fetchone()[0]
        s.state['strategy_sha'] = sha(saved)
        s.save_state()
        plan_doc = s.state['docs'].get('plans')
        stale = None
        if plan_doc:
            s.open_doc('plans', plan_doc)
            stale = not s.studio.linked_docs.bar.isHidden()
            shots.append(s.shot('plan_stale'))
        details = {'символов': len(content), 'виды': views, 'правка сохранена': EDIT_MARK in saved,
                   'план помечен «устарел»': stale}
        empty_views(details, views)
        require(EDIT_MARK in saved, 'правка владельца не сохранилась')
        require(any(views.values()), 'все виды документа пустые')
        require(stale, 'после правки стратегии план не помечен как устаревший')
        return details

    def plan(self, shots):
        s = self
        doc = s.doc('plans')
        s.open_doc('plans', doc)
        s.studio.document_views.setCurrentIndex(s.studio.document_views.indexOf(s.studio.diagram_view))
        s.pump(10)
        scene = s.studio.diagram_view.scene()
        nodes = len(scene.items()) if scene else 0
        shots.append(s.shot('plan_flowchart'))
        views = s.view_tabs()
        require(nodes > 3, 'блок-схема пустая')
        require(any(views.values()), 'все виды документа пустые')
        return empty_views({'элементов блок-схемы': nodes, 'виды': views}, views)

    def content_plan(self, shots):
        s = self
        from publication_posts import plan_posts
        pid, doc = s.state['pid'], s.doc('calendar')
        s.open_doc('calendar', doc)
        views = s.view_tabs()
        shots.append(s.shot('content_plan'))
        posts = plan_posts(s.db, pid, doc)
        with_caption = sum(1 for p in posts if len(p.caption.strip()) > 20)
        with_tags = sum(1 for p in posts if p.hashtags)
        brand = sum(1 for p in posts if all(t in ' '.join(p.hashtags).lower() for t in BRAND_TAGS))
        details = {'постов': len(posts), 'с подписью': with_caption, 'с хэштегами': with_tags,
                   'с фирменными хэштегами': brand, 'форматы': sorted({p.format for p in posts}), 'виды': views,
                   'пример': (posts[0].topic, posts[0].caption[:300], posts[0].hashtags) if posts else None}
        # The week's plan follows the cadence of the launch plan: 3 posts a week
        # is a valid plan (owner run 1.1-rc4), so three posts are the minimum.
        require(len(posts) >= MIN_WEEK_POSTS,
                f'в контент-плане {len(posts)} постов, ожидалось не меньше {MIN_WEEK_POSTS}')
        require(with_caption == len(posts), 'не у всех постов есть подпись')
        require(any(views.values()), 'все виды документа пустые')
        if with_tags < len(posts) or brand < len(posts):
            details['_status'] = 'warn'
            details['_note'] = 'хэштеги или фирменный набор есть не у всех постов'
        return empty_views(details, views)

    def tasks_doc(self, shots):
        s = self
        doc = s.doc('tasks')
        s.open_doc('tasks', doc)
        views = s.view_tabs()
        shots.append(s.shot('tasks'))
        require(views.get('Доска задач'), 'доска задач пустая')
        details = {'виды': views}
        if 'Раскадровка' not in views:
            details['_status'] = 'warn'
            details['_note'] = 'в документе нет раскадровки кадров'
        return details

    # --- фото

    def open_photo_tools(self, tab, prompt=''):
        s = self
        from photo_panel import open_tools
        s.studio.show_section('content')
        s.pump()
        s.studio.source.show_file(str(s.media['photo']))
        s.studio.reference.show_file(str(s.media['reference']))
        s.pump()
        dialog = open_tools(s.studio, models_dir=s.home / 'models', tab=tab, prompt=prompt)
        s.pump(10)
        return dialog

    def photo_manual(self, shots):
        """1.2: manual tab — 4:5 frame, light, a caption; one new version, the source untouched."""
        from PIL import Image
        s = self
        before = s.results_count()
        source = s.media['photo'].read_bytes()
        d = s.open_photo_tools('manual')
        tab = d.manual
        tab.aspect.setCurrentText('4:5 (лента)')
        tab.sliders['exposure'].setValue(20)
        tab.sliders['vignette'].setValue(40)
        tab.add_text('Доставка за 2 часа')
        s.pump(10)
        shots.append(s.shot('photo_manual', d))
        d.save_version()
        s.pump(10)
        d.reject()
        s.pump()
        require(s.results_count() > before, 'версия с ручной правкой не сохранилась')
        path = Path(s.db.execute("SELECT path FROM project_files WHERE project_id=? AND kind='result' "
                                 "ORDER BY rowid DESC LIMIT 1", (s.state['pid'],)).fetchone()[0])
        with Image.open(path) as im:
            size = im.size
        ratio = round(size[0] / size[1], 2)
        require(abs(ratio - 0.8) < 0.02, f'кадр не 4:5: {size}')
        require(s.media['photo'].read_bytes() == source, 'исходное фото изменилось')
        return {'размер': f'{size[0]}×{size[1]}', 'пропорции': ratio, 'файл': path.name}

    def video_editor(self, shots):
        """1.2: the montage editor with real FFmpeg on this PC (NVENC when the card has it)."""
        from video_tools import has_nvenc
        s = self
        pid = s.state['pid']
        first = make_video(s.run_dir / 'media', s.speech, name='монтаж 1.mp4')
        second = make_video(s.run_dir / 'media', None, name='монтаж 2.mp4')
        if first is None or second is None:
            return {'_status': 'skip', '_note': 'FFmpeg не найден'}
        s.studio.show_section('content')
        s.studio.media_mode.setCurrentIndex(1)
        s.pump(10)
        ed = s.studio.video_editor
        ed.set_project(pid, s.studio.core.workspace(pid))
        ed.project.clips.clear()
        ed.add_files([str(first), str(second)])
        ed.timeline.set_playhead(min(1.0, ed.project.clips[0].duration / 2))
        ed.split_at(ed.timeline.playhead)
        ed.project.clips[1].transition = 'fade'
        ed.add_text(text='Доставка за 2 часа')
        s.pump(10)
        shots.append(s.shot('video_editor'))
        expected = ed.project.duration()
        started = time.time()
        job = ed.export()
        require(job is not None, 'экспорт не запустился')
        s.wait(lambda: ed.job is None, VIDEO_TIMEOUT)
        seconds = round(time.time() - started, 1)
        out = getattr(ed, 'last_export', None)
        require(out is not None and Path(out).is_file(), 'ролик не собран: ' + ed.message.text())
        meta = {}
        probe = shutil.which('ffprobe')
        if probe:
            res = subprocess.run([probe, '-v', 'error', '-show_entries', 'stream=codec_type,width,height:format=duration',
                                  '-of', 'json', str(out)], capture_output=True, text=True, encoding='utf-8',
                                 errors='replace', timeout=60)
            meta = json.loads(res.stdout or '{}')
        video = next((x for x in meta.get('streams', []) if x.get('codec_type') == 'video'), {})
        duration = float(meta.get('format', {}).get('duration') or 0)
        details = {'секунд сборки': seconds, 'размер': f"{video.get('width')}×{video.get('height')}",
                   'длительность': round(duration, 2), 'ожидалось': round(expected, 2),
                   'видеокарта (NVENC)': 'есть' if has_nvenc() else 'нет, обычное кодирование',
                   'клипов на шкале': len(ed.project.clips),
                   'в результатах проекта': str(Path(out).resolve()) in [str(Path(p).resolve())
                                                                       for p in s.studio.result_versions]}
        require((video.get('width'), video.get('height')) == (1080, 1920), 'размер не 1080×1920')
        require(abs(duration - expected) < 0.5, f'длительность {duration:.2f} вместо {expected:.2f}')
        return details

    def photo_grading(self, shots):
        """1.5: пресет, кривая, HSL, градиент, небо и человек на большом фото; версия — в полный размер."""
        import numpy as np
        from PIL import Image
        s = self
        before = s.results_count()
        source = s.media['photo'].read_bytes()
        with Image.open(s.media['photo']) as im:
            src_size = im.size
            src = np.asarray(im.convert('RGB'), dtype=np.float32)
        d = s.open_photo_tools('grading')
        g = d.grading
        started = time.time()
        g.apply_preset('Тёплый вечер')
        g.balance['contrast'].setValue(20)
        g.hsl_range.setCurrentIndex(list(__import__('photo_grading').HSL_RANGES).index('blue'))
        g.hsl['sat'].setValue(40)
        s.pump(5)
        d.tabs.setCurrentIndex(5)
        s.pump(5)
        lp = d.local
        lin = lp.add('linear')
        lin.params = {'x0': 0.5, 'y0': 0.0, 'x1': 0.5, 'y1': 0.6}
        lin.exposure = -40
        sky = lp.add('sky')
        person_note = 'найден'
        try:
            person = lp.add('person')
            if person is None:
                person_note = 'не найден на снимке'
            else:
                person.exposure = 25
        except Exception as exc:  # нет rembg и OpenCV — записываем, шаг не валим
            person_note = 'ошибка: ' + str(exc)[:120]
        d.manual._schedule()
        s.pump(10)
        preview_seconds = round(time.time() - started, 1)
        shots.append(s.shot('photo_grading', d))
        started = time.time()
        d.save_version()
        s.pump(15)
        save_seconds = round(time.time() - started, 1)
        d.reject()
        s.pump()
        require(s.results_count() > before, 'версия 1.5 не сохранилась')
        path = Path(s.db.execute("SELECT path FROM project_files WHERE project_id=? AND kind='result' "
                                 "ORDER BY rowid DESC LIMIT 1", (s.state['pid'],)).fetchone()[0])
        with Image.open(path) as im:
            size = im.size
            out = np.asarray(im.convert('RGB').resize(src_size), dtype=np.float32)
        top = (out[: src.shape[0] // 5].mean() - src[: src.shape[0] // 5].mean())
        require(size == src_size, f'версия не в полный размер: {size} вместо {src_size}')
        require(np.abs(out - src).mean() > 3, 'правки не попали в сохранённое фото')
        require(top < 0, 'градиент «темнее сверху» не применился')
        require(s.media['photo'].read_bytes() == source, 'исходное фото изменилось')
        return {'размер': f'{size[0]}×{size[1]}', 'превью, с': preview_seconds, 'сохранение, с': save_seconds,
                'небо': 'найдено' if sky is not None else 'не найдено', 'человек': person_note,
                'верх темнее на': round(float(-top), 1), 'файл': path.name}

    def video_effects(self, shots):
        """1.5: эффекты, движение кадра, голос, стабилизация, хромакей, GIF, ритм и автокадр — FFmpeg этого ПК."""
        import video_effects as fx
        from video_tools import has_nvenc
        s = self
        ffmpeg = shutil.which('ffmpeg')
        if not ffmpeg:
            return {'_status': 'skip', '_note': 'FFmpeg не найден'}
        media = s.run_dir / 'media'
        wide = make_video(media, s.speech, name='эффекты.mp4')

        def ff(*args):
            subprocess.run([ffmpeg, '-hide_banner', '-loglevel', 'error', '-y', *args], check=True, timeout=180,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        green, gif, clicks, moving = (media / 'хромакей.mp4', media / 'наклейка.gif', media / 'ритм.wav',
                                      media / 'движение.mp4')
        ff('-f', 'lavfi', '-i', 'color=c=0x00ff00:s=400x400:d=3', '-vf',
           'drawbox=x=150:y=100:w=100:h=200:color=red:t=fill', '-pix_fmt', 'yuv420p', str(green))
        ff('-f', 'lavfi', '-i', 'testsrc2=s=120x120:d=1:r=10', str(gif))
        ff('-f', 'lavfi', '-i', "aevalsrc='if(lt(mod(t-0.25,0.5),0.03),sin(2*PI*900*t)*0.9,0)':s=44100:d=12",
           str(clicks))
        ff('-f', 'lavfi', '-i', 'color=c=black:s=1280x720:d=4:r=25', '-f', 'lavfi', '-i',
           'color=c=white:s=160x200:d=4:r=25', '-filter_complex', "[0][1]overlay=x='100+t*250':y=260",
           '-pix_fmt', 'yuv420p', str(moving))
        filters = {name: fx.has_filter(name) for name in ('vidstabdetect', 'colorkey', 'despill', 'zoompan',
                                                           'rgbashift', 'afftfilt', 'vignette', 'curves')}
        s.studio.show_section('content')
        s.studio.media_mode.setCurrentIndex(1)
        s.pump(10)
        ed = s.studio.video_editor
        ed.set_project(s.state['pid'], s.studio.core.workspace(s.state['pid']))
        ed.project.clips.clear()
        ed.project.overlays.clear()
        ed.project.texts.clear()
        ed.project.music.clear()
        ed.add_files([str(wide), str(moving)])
        first, second = ed.project.clips
        first.src_out = min(first.src_out, 4.0)
        first.effects = [['vintage', 60], ['zoom_in', 40], ['vignette', 50], ['fade_in', 100]]
        first.voice = 'low'
        first.stabilize = 15
        ed.project.set_clip_keyframe(first.id, 0, x=0.0)
        ed.project.set_clip_keyframe(first.id, first.duration, x=1.0)
        ed.timeline.select(second)
        started = time.time()
        import video_effects_ui
        video_effects_ui.auto_reframe(ed, second)
        s.wait(lambda: ed.job is None, 5 * 60)
        reframe_seconds = round(time.time() - started, 1)
        reframe = [round(k.x, 2) for k in second.keyframes]
        ov = ed.add_files([str(green)], row='overlays', at=0.5)[0]
        ov.chroma = video_effects_ui.guess_key_color(ed, ov)
        ed.add_files([str(gif)], row='overlays', at=0.0)
        music = ed.add_files([str(clicks)], row='music', at=0.0)[0]
        video_effects_ui.find_beats(ed, music)
        s.wait(lambda: ed.job is None, 3 * 60)
        tempo, beats = ed.project.tempo, len(ed.project.beats)
        fitted = ed.project.fit_to_beats(ed.project.beats, 2)
        ed.after_change()
        s.pump(10)
        shots.append(s.shot('video_effects'))
        expected = ed.project.duration()
        started = time.time()
        job = ed.export()
        require(job is not None, 'экспорт не запустился')
        s.wait(lambda: ed.job is None, VIDEO_TIMEOUT)
        seconds = round(time.time() - started, 1)
        out = getattr(ed, 'last_export', None)
        require(out is not None and Path(out).is_file(), 'ролик с эффектами не собран: ' + ed.message.text())
        res = subprocess.run([shutil.which('ffprobe') or 'ffprobe', '-v', 'error', '-show_entries',
                              'stream=codec_type,width,height:format=duration', '-of', 'json', str(out)],
                             capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
        meta = json.loads(res.stdout or '{}')
        video = next((x for x in meta.get('streams', []) if x.get('codec_type') == 'video'), {})
        duration = float(meta.get('format', {}).get('duration') or 0)
        details = {'секунд сборки': seconds, 'размер': f"{video.get('width')}×{video.get('height')}",
                   'длительность': round(duration, 2), 'ожидалось': round(expected, 2),
                   'видеокарта (NVENC)': 'есть' if has_nvenc() else 'нет, обычное кодирование',
                   'фильтры FFmpeg': ', '.join(k + (' ✓' if v else ' ✗') for k, v in filters.items()),
                   'стабилизация': 'vidstab' if filters['vidstabdetect'] else 'deshake (запасная)',
                   'темп, уд/мин': tempo, 'ударов': beats, 'клипов под ритм': fitted,
                   'автокадр (сдвиг X)': reframe[:2] + ['…'] + reframe[-2:], 'автокадр, с': reframe_seconds,
                   'цвет хромакея': ov.chroma}
        require((video.get('width'), video.get('height')) == (1080, 1920), 'размер не 1080×1920')
        require(abs(duration - expected) < 0.5, f'длительность {duration:.2f} вместо {expected:.2f}')
        require(110 < tempo < 130, f'ритм найден неверно: {tempo}')
        require(len(reframe) > 3 and reframe[-1] > reframe[0] + 0.4, f'автокадр не следит за объектом: {reframe}')
        return details

    def chat_editors(self, shots):
        """1.5: новые инструменты из чата — модель чата (Gemma на ПК) составляет шаги, программа выполняет."""
        s = self
        pid = s.state['pid']
        if not (_ollama_models() or []):
            return {'_status': 'skip', '_note': 'Ollama не запущена — чат на Gemma не проверить'}
        details = {}
        # фото
        s.studio.show_section('content')
        s.studio.source.show_file(str(s.media['photo']))
        s.pump()
        s.card_choice = 'run'
        before = s.results_count()
        turn = s.send(CHAT_PHOTO_15)
        ok, state = s.wait_turn(pid, turn, TURN_TIMEOUT)
        s.wait(lambda: getattr(s.studio, 'photo_tools_dialog', None) is not None, 60)
        d = getattr(s.studio, 'photo_tools_dialog', None)
        plan = d.plan_label.text() if d is not None else ''
        details['фото: план'] = plan
        details['фото: ход'] = state
        if d is not None:
            shots.append(s.shot('chat_photo15', d))
            d.save_version()
            s.pump(10)
            d.reject()
            s.pump()
        require(d is not None, 'окно фото не открылось по команде из чата')
        require('Пресет' in plan, 'в плане нет пресета: ' + plan[:200])
        require('небо' in plan, 'в плане нет правки неба: ' + plan[:200])
        require(s.results_count() > before, 'версия фото не сохранилась')
        # видео
        clip = make_video(s.run_dir / 'media', s.speech, name='чат 1.5.mp4')
        if clip is None:
            details['_status'] = 'warn'
            details['_note'] = 'FFmpeg не найден: видео-часть не проверена'
            return details
        before = s.db.execute("SELECT COUNT(*) FROM project_files WHERE project_id=? AND kind='video'",
                              (pid,)).fetchone()[0]
        s.studio.source.show_file(str(clip))
        s.pump()
        started = time.time()
        turn = s.send(CHAT_VIDEO_15)
        ok, state = s.wait_turn(pid, turn, TURN_TIMEOUT)
        s.wait(lambda: getattr(s.studio, 'video_worker', None) is None, VIDEO_TIMEOUT)
        after = s.db.execute("SELECT COUNT(*) FROM project_files WHERE project_id=? AND kind='video'",
                             (pid,)).fetchone()[0]
        lines = [line for line in s.chat[-12:] if 'Эффект' in str(line) or 'Голос' in str(line)
                 or 'План обработки видео' in str(line)]
        details.update({'видео: ход': state, 'видео: план в чате': lines[-3:],
                        'видео: секунд': round(time.time() - started, 1), 'чат': s.chat[-8:]})
        shots.append(s.shot('chat_video15'))
        joined = ' '.join(str(x) for x in s.chat[-12:])
        require('Эффект: чёрно-белое' in joined, 'модель не поставила эффект ч/б')
        require(after > before, 'видео с эффектами не собрано')
        if 'Голос: робот' not in joined or 'наезд' not in joined:
            details['_status'] = 'warn'
            details['_note'] = 'модель чата поставила не все шаги (наезд или голос) — см. план в чате'
        return details

    def music(self, shots):
        """1.5: настоящий поиск в Openverse (и Jamendo, если есть ключ), скачивание и дорожка «Музыка».

        Генерация в Kie здесь не запускается: она платная, её проверяет робот с подставным Kie."""
        from video_extras import audio_duration
        s = self
        s.studio.show_section('content')
        s.studio.media_mode.setCurrentIndex(1)
        s.pump(2)
        editor = s.studio.video_editor
        started = time.time()
        d = editor.open_music_search('спокойная пианино')
        s.wait(lambda: editor.job is None, MUSIC_TIMEOUT)
        s.pump(1)
        shots.append(s.shot('music_search', d))
        details = {'поиск, с': round(time.time() - started, 1), 'найдено': len(d.tracks),
                   'сообщение': d.message.text()[:300]}
        require(d.tracks, 'поиск не нашёл ни одного трека: ' + d.message.text()[:200])
        details['источники'] = sorted({t.source for t in d.tracks})
        details['лицензии'] = sorted({t.license for t in d.tracks})
        require(all(t.license in ('cc0', 'pdm', 'by') for t in d.tracks), 'в выдаче есть неподходящая лицензия')
        before = len(editor.project.music)
        d.results.setCurrentRow(0)
        details['трек'] = d.tracks[0].label()
        started = time.time()
        d.add_selected()
        s.wait(lambda: editor.job is None, MUSIC_TIMEOUT)
        s.pump(1)
        details['скачивание, с'] = round(time.time() - started, 1)
        require(len(editor.project.music) == before + 1, 'трек не встал на дорожку: ' + d.message.text()[:200])
        path = Path(editor.project.music[-1].path)
        length = audio_duration(path)
        details['файл'] = path.name
        details['длина, с'] = round(length or 0, 1)
        require(path.exists() and length, 'скачанный файл не читается как звук')
        if d.tracks[0].license == 'by':
            details['подпись'] = editor.project.music[-1].credit[:200]
            require(editor.project.music[-1].credit, 'для CC BY не подготовлена подпись автора')
        shots.append(s.shot('music_added', editor))
        d.close()
        return details

    def wait_job(self, dialog, timeout):
        s = self
        return s.wait(lambda: dialog.job is None or not dialog.job.isRunning(), timeout)

    def results_count(self):
        s = self
        return s.db.execute("SELECT COUNT(*) FROM project_files WHERE project_id=? AND kind='result'",
                            (s.state['pid'],)).fetchone()[0]

    def photo_color(self, shots):
        s = self
        before = s.results_count()
        d = s.open_photo_tools('color')
        require(d.reference_path, 'эталон не подхватился в фото-инструментах')
        d.use_reference.setChecked(True)
        d.strength.setValue(80)
        s.pump(10)
        shots.append(s.shot('photo_color', d))
        d.save_version()
        s.pump(10)
        d.reject()
        s.pump()
        after = s.results_count()
        require(after > before, 'версия с цветом по эталону не сохранилась')
        return {'версий в проекте': after}

    def photo_remove(self, shots):
        s = self
        from PIL import Image, ImageDraw
        from PySide6.QtGui import QImage
        before = s.results_count()
        d = s.open_photo_tools('remove')
        engine = d.inpainter.engine()
        w, h = d.canvas.photo.width(), d.canvas.photo.height()
        box = [int(v * (w if i % 2 == 0 else h) / (960 if i % 2 == 0 else 720))
               for i, v in enumerate(s.media['wire_box'])]
        mask = Image.new('L', (w, h))
        ImageDraw.Draw(mask).line((box[0] + 20, box[1] + 20, box[2] - 20, box[3] - 20), fill=255,
                                  width=max(12, w // 40))
        rgba = Image.new('RGBA', (w, h), (235, 40, 40, 0))
        rgba.putalpha(mask)
        buf = io.BytesIO()
        rgba.save(buf, 'PNG')
        d.canvas.mask = QImage.fromData(buf.getvalue(), 'PNG').convertToFormat(QImage.Format.Format_ARGB32)
        started = time.time()
        d.remove_object()
        require(s.wait_job(d, 300), 'удаление объекта не закончилось за 5 минут')
        seconds = round(time.time() - started, 1)
        shots.append(s.shot('photo_remove', d))
        removed = len(d.undo) > 0
        status = d.status.text()
        d.save_version()
        s.pump(10)
        d.reject()
        s.pump()
        require(removed, 'объект не удалён: ' + status)
        require(s.results_count() > before, 'версия без объекта не сохранилась')
        details = {'движок': engine, 'секунд': seconds}
        if engine != 'lama':
            details['_status'] = 'warn'
            details['_note'] = 'LaMa нет, использован запасной OpenCV'
        return details

    def photo_kie(self, shots):
        s = self
        from cloud_credentials import get_api_key
        if not get_api_key('kie'):
            return {'_status': 'skip', '_note': 'ключ Kie не сохранён'}
        before = s.results_count()
        d = s.open_photo_tools('generative', KIE_PROMPT)
        d.kie_prompt.setPlainText(KIE_PROMPT)
        started = time.time()
        d.run_kie()
        require(s.wait_job(d, 600), 'Kie не ответил за 10 минут')
        seconds = round(time.time() - started, 1)
        shots.append(s.shot('photo_kie', d))
        edited = len(d.undo) > 0
        status = d.status.text()
        d.save_version()
        s.pump(10)
        d.reject()
        s.pump()
        require(edited, 'Kie не вернул результат: ' + status)
        require(s.results_count() > before, 'версия от Kie не сохранилась')
        return {'секунд': seconds, 'запрос': KIE_PROMPT}

    def video(self, shots):
        s = self
        pid = s.state['pid']
        clip = make_video(s.run_dir / 'media', s.speech)
        if clip is None:
            return {'_status': 'skip', '_note': 'FFmpeg не найден. Установите: winget install --id Gyan.FFmpeg -e, затем запустите автотест снова'}
        before = s.db.execute("SELECT COUNT(*) FROM project_files WHERE project_id=? AND kind='video'",
                              (pid,)).fetchone()[0]
        s.studio.show_section('content')
        s.studio.source.show_file(str(clip))
        s.pump()
        s.card_choice = 'run'
        started = time.time()
        turn = s.send(VIDEO_REQUEST)
        ok, state = s.wait_turn(pid, turn, TURN_TIMEOUT)
        s.wait(lambda: getattr(s.studio, 'video_worker', None) is None, VIDEO_TIMEOUT)
        seconds = round(time.time() - started, 1)
        shots.append(s.shot('video'))
        rows = [r[0] for r in s.db.execute(
            "SELECT path FROM project_files WHERE project_id=? AND kind='video' ORDER BY rowid", (pid,))]
        new = rows[before:]
        details = {'секунд': seconds, 'состояние хода': state, 'новые файлы': [Path(p).name for p in new],
                   'чат': s.chat[-10:]}
        require(new, 'обработанное видео не появилось')
        out = Path(new[-1])
        probe = shutil.which('ffprobe')
        if probe and out.exists():
            res = subprocess.run([probe, '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                                  'stream=width,height:format=duration', '-of', 'json', str(out)],
                                 capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
            meta = json.loads(res.stdout or '{}')
            stream = (meta.get('streams') or [{}])[0]
            width, height = stream.get('width'), stream.get('height')
            duration = float((meta.get('format') or {}).get('duration') or 0)
            details.update({'размер': f'{width}x{height}', 'длительность': round(duration, 1)})
            require(width and height and abs(width / height - 9 / 16) < 0.02,
                    f'кадр не 9:16, а {width}x{height}')
            require(duration < 6.8, f'начало не обрезано: длительность {duration:.1f} с из 7')
        srt = sorted(out.parent.glob('*.srt'))
        details['субтитры'] = [p.name for p in srt]
        if not srt:
            details['_status'] = 'warn'
            details['_note'] = 'файл субтитров .srt не найден рядом с видео'
        s.state['video'] = str(out)
        return details

    def video_kie(self, shots):
        """Version 1.1: a 3-second AI edit of a fragment in the chat (about $0.34 on Kie)."""
        s = self
        pid = s.state['pid']
        from cloud_credentials import get_api_key
        if not get_api_key('kie'):
            return {'_status': 'skip', '_note': 'ключ Kie не сохранён'}
        try:
            from kie_client import KieClient
            balance = KieClient().credits()
        except Exception as exc:  # the step reports it instead of failing the run
            return {'_status': 'skip', '_note': 'баланс Kie не прочитан: ' + str(exc)[:200]}
        if isinstance(balance, (int, float)) and balance < VIDEO_KIE_MIN_CREDITS:
            return {'_status': 'skip', '_note': f'на счёте Kie {balance:g} кредитов, нужно не меньше '
                                                f'{VIDEO_KIE_MIN_CREDITS} (≈ $0,40). Пополните баланс Kie'}
        clip = make_video(s.run_dir / 'media', None, 'ролик_для_ИИ.mp4')
        if clip is None:
            return {'_status': 'skip', '_note': 'FFmpeg не найден'}
        before = s.db.execute("SELECT COUNT(*) FROM project_files WHERE project_id=? AND kind='video'",
                              (pid,)).fetchone()[0]
        s.studio.show_section('content')
        s.studio.source.show_file(str(clip))
        s.pump()
        s.card_choice = 'run'
        started = time.time()
        turn = s.send(VIDEO_KIE_REQUEST)
        ok, state = s.wait_turn(pid, turn, TURN_TIMEOUT)
        s.wait(lambda: getattr(s.studio, 'video_worker', None) is None, VIDEO_KIE_TIMEOUT)
        shots.append(s.shot('video_kie'))
        rows = [r[0] for r in s.db.execute(
            "SELECT path FROM project_files WHERE project_id=? AND kind='video' ORDER BY rowid", (pid,))]
        new = rows[before:]
        details = {'секунд': round(time.time() - started, 1), 'состояние хода': state,
                   'баланс Kie до, кредитов': balance, 'новые файлы': [Path(p).name for p in new],
                   'чат': s.chat[-10:]}
        require(new, 'видео с ИИ-правкой не появилось')
        import video_ai as va
        info = va.probe(new[-1])
        details.update({'размер': f'{info.width}x{info.height}', 'длительность': round(info.duration, 1),
                        'звук': info.audio})
        require(abs(info.duration - 7) < 0.6, f'длительность изменилась: {info.duration:.1f} с из 7')
        s.state['video_kie'] = str(new[-1])
        return details

    def publications(self, shots):
        s = self
        s.studio.show_section('publishing')
        s.pump(10)
        panel = s.studio.pub_plan_panel
        panel.load_plan()
        s.pump(6)
        linked = 0
        for row in range(panel.table.rowCount()):
            if linked >= 2:
                break
            panel.table.setCurrentCell(row, 0)
            s.pump(6)
            if panel.candidates.count():
                panel.candidates.setCurrentRow(0)
                panel.candidates.item(0).setSelected(True)
                if panel.link_media():
                    linked += 1
        receipt = panel.build_package()
        s.pump(6)
        shots.append(s.shot('publications'))
        require(receipt and Path(receipt.get('index', '')).is_file(), 'index.html пакета не создан')
        folders = sorted(p for p in Path(receipt['folder']).iterdir() if p.is_dir())
        caption = (folders[0] / 'caption.txt').read_text(encoding='utf-8') if folders else ''
        panel.table.setCurrentCell(0, 0)
        s.pump()
        marked = panel.mark_published(date.today() - timedelta(days=4))
        metrics = panel.enter_metrics({'reach': '820', 'likes': '64', 'saves': '12', 'comments': '5'})
        s.state['package'] = receipt['folder']
        details = {'привязано медиа': linked, 'постов в пакете': receipt.get('posts'),
                   'без медиа': len(receipt.get('without_media') or []), 'папок': len(folders),
                   'хэштеги в caption.txt': any(t in caption for t in BRAND_TAGS) or '#' in caption,
                   'отметка «Опубликовано»': bool(marked), 'цифры сохранены': bool(metrics),
                   'строк статистики': panel.stats.rowCount()}
        require(linked >= 1, 'не удалось привязать медиа ни к одному посту')
        require(folders and caption.strip(), 'в пакете нет папок постов с caption.txt')
        require(marked and metrics, 'отметка «Опубликовано» или ввод цифр не сработали')
        return details

    def voice(self, shots):
        s = self
        import voice_engine as ve
        from hardware_profile import select_profile
        synth = ve.Synthesizer(s.home / 'voices')
        if not synth.available():
            return {'_status': 'skip', '_note': 'голос Piper не установлен'}
        started = time.time()
        samples, rate = synth.synthesize(VOICE_PHRASE)
        tts_seconds = round(time.time() - started, 1)
        s.speech = s.run_dir / 'media' / 'фраза.wav'
        write_wav(s.speech, samples, rate)
        transcriber = ve.Transcriber(select_profile)
        started = time.time()
        text = transcriber.transcribe(to_16k(samples, rate))
        stt_seconds = round(time.time() - started, 1)
        device = f'{transcriber.model_name} / {transcriber.device}'
        transcriber.unload()
        pid = s.state['pid']
        before = s.db.execute('SELECT COUNT(*) FROM assistant_tasks WHERE project_id=?', (pid,)).fetchone()[0]
        s.card_choice = 'save'
        turn = s.send(text)
        ok, state = s.wait_turn(pid, turn, TURN_TIMEOUT)
        s.card_choice = 'run'
        tasks = [r[0] for r in s.db.execute(
            'SELECT title FROM assistant_tasks WHERE project_id=? ORDER BY id', (pid,))][before:]
        from project_rules import list_rules
        rules = [r['text'] for r in list_rules(s.db, pid)]
        shots.append(s.shot('voice'))
        details = {'озвучка, с': tts_seconds, 'распознавание, с': stt_seconds, 'Whisper': device,
                   'распознано': text, 'новые задачи': tasks, 'правила проекта': rules[-3:],
                   'состояние хода': state}
        require(any(k in text.lower() for k in VOICE_KEYWORDS), 'речь распознана неверно: ' + text)
        require(tasks, 'из распознанной фразы не появилось задание в «Задачах»')
        return details


    def chat_actions(self, shots):
        """Every chat action must change what it says it changed (owner 1.1 / 1.1.1-rc1:
        «Задача добавлена» with an empty «Задачи», deletion always refused)."""
        s = self
        appmod = s.appmod
        main = s.state['pid']
        checks, failed = {}, []

        def check(name, ok, info=''):
            checks[name] = ('да' if ok else 'НЕТ') + (f' — {info}' if info else '')
            if not ok:
                failed.append(name)

        def turn(text, pid):
            t = s.send(text)
            ok, state = s.wait_turn(pid, t, TURN_TIMEOUT)
            return state

        from assistant_tasks import list_tasks
        from project_rules import list_rules
        s.studio.refresh_projects(main)
        s.pump(10)
        s.card_choice = 'run'
        before = {t['title'] for t in list_tasks(s.db, main)}
        state = turn('Добавь задачу снять сторис про доставку в субботу', main)
        new = [t['title'] for t in list_tasks(s.db, main) if t['title'] not in before]
        check('добавить задачу', any('сторис' in t.casefold() for t in new), f'{state}; {new[:2]}')

        rules_before = {r['text'] for r in list_rules(s.db, main)}
        state = turn('Запомни правило для проекта: не использовать слово «дёшево» в текстах', main)
        new_rules = [r['text'] for r in list_rules(s.db, main) if r['text'] not in rules_before]
        check('правило проекта', any('дёшев' in r.casefold() or 'дешев' in r.casefold() for r in new_rules),
              f'{state}; {new_rules[:2]}')

        state = turn('Открой стратегию', main)
        doc = s.db.execute('SELECT kind FROM manager_documents WHERE id=?',
                           (getattr(s.studio, 'active_document_id', None),)).fetchone()
        check('открыть документ', s.studio.active_section == 'strategy' and bool(doc) and doc[0] == 'strategy',
              f'{state}; раздел {s.studio.active_section}')
        shots.append(s.shot('chat_actions_open'))

        # Rename and delete run in a separate project: later steps need the launch documents.
        pid = s.studio.core.projects.create(appmod.storage_base(), 'Проверка действий (автотест)', 'Аптека',
                                            '', appmod.now())
        from assistant_cloud import set_cloud_consent
        set_cloud_consent(s.db, pid, True)
        doc_id = 'selftest' + hashlib.sha256(pid.encode()).hexdigest()[:12]
        s.studio.core.create_document(s.studio._export_document_files, project_id=pid, document_id=doc_id,
                                      kind='plans', title='Черновик плана', content='# Черновик плана\n\n1. Пункт',
                                      created_at=appmod.now())
        s.studio.refresh_projects(pid)
        s.pump(10)
        state = turn('Переименуй документ «Черновик плана» в «План акций на январь»', pid)
        title = s.db.execute('SELECT title FROM manager_documents WHERE id=?', (doc_id,)).fetchone()
        check('переименовать документ', bool(title) and title[0] == 'План акций на январь',
              f'{state}; {title[0] if title else "нет документа"}')

        mark = len(s.chat)
        state = turn('Удали этот проект', pid)
        s.pump(20)
        gone = s.db.execute('SELECT 1 FROM projects WHERE id=?', (pid,)).fetchone() is None
        after = s.chat[mark:]
        answered = any('Проект удалён' in line for line in after)
        noise = [line for line in after if 'registered workspace' in line or 'завершилось ошибкой' in line]
        check('удалить проект', gone and answered and not noise,
              f'удалён: {gone}; ответ: {answered}; лишние ошибки: {noise[:1]}')
        if not gone:
            try:
                s.studio.core.controls.backup_and_delete(pid, 'project')
            except Exception:
                pass
        s.studio.refresh_projects(main)
        s.pump(10)
        details = {'проверки': checks, 'чат': s.chat[-8:]}
        require(not failed, 'не выполнено: ' + ', '.join(failed))
        return details

    def document_buttons(self, shots):
        """The document toolbar must do what each button says, checked in the database
        (owner 26.12.2026: «все действия внутри оболочки проходят правильно?»)."""
        from unittest import mock
        from PySide6.QtWidgets import QInputDialog
        from document_links import versions
        s = self
        appmod = s.appmod
        main = s.state['pid']
        checks, failed = {}, []

        def check(name, ok, info=''):
            checks[name] = ('да' if ok else 'НЕТ') + (f' — {info}' if info else '')
            if not ok:
                failed.append(name)

        def doc_row(doc_id):
            return s.db.execute('SELECT title, kind, content FROM manager_documents WHERE id=?', (doc_id,)).fetchone()

        pid = s.studio.core.projects.create(appmod.storage_base(), 'Проверка кнопок (автотест)', 'Аптека',
                                            '', appmod.now())
        try:
            s.studio.refresh_projects(pid)
            s.pump(10)
            s.studio.show_section('plans')
            s.pump(5)
            with mock.patch.object(QInputDialog, 'getText', staticmethod(lambda *a, **k: ('Кнопки: черновик', True))):
                s.studio.create_manager_document()
            s.pump(5)
            row = s.db.execute("SELECT id FROM manager_documents WHERE project_id=? AND title='Кнопки: черновик'",
                               (pid,)).fetchone()
            doc_id = row[0] if row else None
            check('создать', bool(doc_id) and doc_row(doc_id)[1] == 'plans', 'раздел «Планы и схемы»')
            if doc_id:
                if s.studio.active_document_id != doc_id and doc_id in s.studio.document_ids:
                    s.studio.document_list.setCurrentRow(s.studio.document_ids.index(doc_id))
                    s.pump(5)
                mark = 'Правка из автотеста: акция на доставку по субботам.'
                s.studio.document_editor.setPlainText('# Кнопки: черновик\n\n' + mark)
                before = len(versions(s.db, doc_id))
                s.studio.save_manager_document()
                s.pump(5)
                saved = doc_row(doc_id)
                check('сохранить правку', bool(saved) and mark in (saved[2] or ''),
                      f'версий: {before} → {len(versions(s.db, doc_id))}')
                with mock.patch.object(QInputDialog, 'getText',
                                       staticmethod(lambda *a, **k: ('Кнопки: переименован', True))):
                    s.studio.rename_manager_document()
                s.pump(5)
                check('переименовать', (doc_row(doc_id) or ('',))[0] == 'Кнопки: переименован')
                with mock.patch.object(QInputDialog, 'getItem', staticmethod(lambda *a, **k: ('Задачи', True))):
                    s.studio.move_manager_document()
                s.pump(5)
                check('в раздел', (doc_row(doc_id) or ('', ''))[1] == 'tasks', 'перенос в «Задачи»')
                shots.append(s.shot('document_buttons'))
                if s.studio.active_document_id != doc_id:
                    s.studio.show_section('tasks')
                    s.pump(5)
                    if doc_id in s.studio.document_ids:
                        s.studio.document_list.setCurrentRow(s.studio.document_ids.index(doc_id))
                        s.pump(5)
                s.studio.delete_manager_document()
                s.pump(5)
                check('удалить', doc_row(doc_id) is None)
        finally:
            try:
                s.studio.core.controls.backup_and_delete(pid, 'project')
            except Exception:
                pass
            s.studio.refresh_projects(main)
            s.pump(10)
        require(not failed, 'не выполнено: ' + ', '.join(failed))
        return {'проверки': checks}

    def intake(self, shots):
        s = self
        appmod = s.appmod
        pid = s.studio.core.projects.create(appmod.storage_base(), 'Аптека — приём (автотест)', 'Аптека',
                                            '', appmod.now())
        from assistant_cloud import set_cloud_consent
        set_cloud_consent(s.db, pid, True)
        s.studio.refresh_projects(pid)
        s.pump(10)
        s.state['intake_pid'] = pid
        folder, archive = make_intake_folder(s.run_dir / 'media')
        # The text recognition model lives with the program's own models (downloaded once, not per run).
        s.studio.data_root = s.home
        s.studio.show_section('overview')
        s.pump()
        dlg = s.studio.management.open_intake()
        s.pump()
        dlg._add([str(folder), str(archive)])
        dlg.links_edit.setPlainText('https://apteka.example')
        dlg.story_edit.setPlainText('Сеть из трёх аптек. Раньше вели сами, посты выходили редко, '
                                    'лучше всего заходили советы фармацевта.')
        started = time.time()
        dlg.start_scan()
        require(s.wait(lambda: dlg.pages.currentIndex() == 1, TURN_TIMEOUT), 'разбор материалов не закончился')
        scan_seconds = round(time.time() - started, 1)
        # 1.3: the scan is read on this PC; the model is downloaded once (the question is answered «Да»).
        s.wait(lambda: 'Распознаю' not in dlg.review_status.text(), TURN_TIMEOUT, step=0.5)
        ocr_status = dlg.review_status.text()
        by_name = {i.name: i for i in dlg.items}
        scan = by_name.get('скан прайса.png')
        scan_text = (scan.text if scan else '') or ''
        legacy = {n: bool(by_name.get(n) and by_name[n].text.strip()) for n in ('Бриф 2024.doc', 'отчёт сентябрь.xls')}
        table = by_name.get('прайс таблица.png')
        table_text = (table.text if table else '') or ''
        page = by_name.get('IMG_20261203_101512.jpg')
        rows = dlg.table.rowCount()
        gaps = dlg.gaps_view.toPlainText()
        shots.append(s.shot('intake_review', dlg))
        result = dlg.apply()
        s.pump(10)
        docs = s.db.execute('SELECT kind,title FROM manager_documents WHERE project_id=? ORDER BY kind,title',
                            (pid,)).fetchall()
        report = [t for k, t in docs if t == 'Отчёт о приёме проекта']
        originals = sorted(p.name for p in folder.rglob('*') if p.is_file())
        details = {'итог': {k: (len(v) if isinstance(v, list) else v) for k, v in (result or {}).items()
                         if k != 'report'},
                   'разбор, с': scan_seconds, 'строк в таблице': rows, 'пробелы': gaps[:600],
                   'документы': docs, 'оригиналы не тронуты': len(originals) == 10,
                   'таблица со скана': table_text[:400],
                   'фото страницы': {'раздел': getattr(page, 'kind', None),
                                     'текст': ((page.text if page else '') or '')[:200]},
                   '.doc и .xls прочитаны': legacy, 'распознавание': ocr_status,
                   'скан': {'раздел': getattr(scan, 'kind', None), 'текст': scan_text[:300],
                            'плохо': getattr(scan, 'ocr_poor', None)}}
        require(rows >= 10, f'в таблице разбора {rows} строк из 11 материалов')
        require(report, 'нет «Отчёта о приёме проекта»')
        require(len(originals) == 10, 'оригиналы изменены')
        require(all(legacy.values()), 'не прочитан файл: ' + ', '.join(n for n, ok in legacy.items() if not ok))
        # 1.4: each document lands in its own section (a contract is no content plan).
        placed = {t: k for k, t in docs}
        wrong = [f'«{title}» в «{placed[title]}», нужно «{want}»' for title, want in INTAKE_SECTIONS.items()
                 if title in placed and placed[title] != want]
        details['разделы'] = placed
        require(not wrong, 'документ не в своём разделе: ' + '; '.join(wrong))
        found = [w for w in ('ПРАЙС', 'Витамин', 'Термометр', 'Доставка') if w.lower() in scan_text.lower()]
        details['скан: найдены слова'] = found
        notes = []
        if not scan or scan.kind != 'document' or len(found) < 2:
            notes.append('скан не распознан как документ: ' + (ocr_status or 'нет ответа распознавания'))
        if '| Витамин' not in table_text or '320' not in table_text:
            notes.append('таблица со скана не собрана в таблицу')
        if not page or page.kind != 'document' or 'Договор' not in (page.text or ''):
            notes.append('фото страницы без говорящего имени не распознано как документ')
        if notes:
            details['_status'] = 'warn'
            details['_note'] = '; '.join(notes)
        return details

    def advice(self, shots):
        s = self
        pid = s.state['pid']
        s.studio.refresh_projects(pid)
        s.pump(10)
        s.studio.show_section('overview')
        s.pump(10)
        m = s.studio.management
        items = m.refresh()
        sent = m.check_reminders()
        shots.append(s.shot('advice'))
        details = {'советы': [f'{a.level}: {a.text}' for a in items][:6], 'уведомлений отправлено': len(sent)}
        require(items, 'панель «Что дальше» пустая')
        if not sent:
            details['_note'] = 'срочных пунктов нет — уведомление Windows не требовалось'
        return details

    def month(self, shots):
        """1.3: tasks run as one chain (one price), then the advice a week, two and four weeks later."""
        s = self
        pid = s.state['pid']
        s.studio.refresh_projects(pid)
        s.pump(10)
        import project_advisor as adv
        import task_chain as tc
        from assistant_tasks import add_tasks, list_tasks
        add_tasks(s.db, pid, [dict(t) for t in MONTH_TASKS], source_turn='self_test_month')
        s.studio.assistant.sync_tasks_document(pid)
        calendars = {i for i, _t, _c in s.docs(pid, 'calendar')}
        chain = s.studio.task_chain
        card = {}

        def chain_exec(dialog):
            from PySide6.QtWidgets import QLabel
            card['text'] = ' '.join(w.text() for w in dialog.findChildren(QLabel))
            card['tasks'] = [t.title for t in dialog.selected()]
            dialog.choice = tc.RUN
        chain._exec = chain_exec
        started = time.time()
        chain.offer(pid)
        s.pump(10)
        require(card, 'карточка «Выполнить задачи» не открылась')
        answered = []

        def finished():
            if chain.waiting is not None and not answered and not s.busy():
                answered.append(s.send(MONTH_ANSWER))   # the assistant asked once: answer like the owner
            return not chain.active
        ok = s.wait(finished, MONTH_TIMEOUT, step=0.5)
        status = {t['title']: t['status'] for t in list_tasks(s.db, pid, status=None)
                  if t['title'] in {m['title'] for m in MONTH_TASKS}}
        new_calendars = [t for i, t, _c in s.docs(pid, 'calendar') if i not in calendars]
        today = date.today()
        future = {}
        for days in (7, 14, 28):
            items = adv.advice(s.db, pid, today=today + timedelta(days=days))
            future[f'через {days} дн.'] = [f'{a.level}: {a.text[:120]}' for a in items][:6]
        s.studio.show_section('tasks')
        s.pump(10)
        shots.append(s.shot('month'))
        details = {'карточка': card.get('text', '')[:600], 'задачи в карточке': card.get('tasks'),
                   'статусы': status, 'новый контент-план': new_calendars,
                   'ассистент переспросил': bool(answered), 'минут': round((time.time() - started) / 60, 1),
                   'советы': future, 'чат': s.chat[-8:]}
        require(ok, f'цепочка задач не закончилась за {MONTH_TIMEOUT // 60} мин')
        require('Снять сторис' not in ' '.join(card.get('tasks') or []), 'съёмку ассистент взял себе')
        require(status.get('Продли контент-план на 2 недели') == 'done' and new_calendars,
                'контент-план не продлён цепочкой')
        require(status.get('Подбери 10 хэштегов для поста про доставку лекарств') == 'done',
                'задача «хэштеги» не выполнена')
        require(status.get('Снять сторис про доставку в субботу') == 'todo', 'задача владельца изменила статус')
        # The content plan covers two weeks: four weeks later «Что дальше» must ask for the next posts.
        require(future['через 28 дн.'], 'через 4 недели «Что дальше» ничего не советует')
        # The plan was extended by two weeks: a week later it still has posts ahead.
        require(not any('нет публикаций на будущее' in a for a in future['через 7 дн.']),
                'через неделю «Что дальше» не видит продлённых недель контент-плана')
        return details

    def media_chain(self, shots):
        """1.4: a photo task finds its photo among the project's files and is done without a click."""
        s = self
        pid = s.state['pid']
        s.studio.refresh_projects(pid)
        s.pump(10)
        from PIL import Image, ImageDraw
        folder = s.run_dir / 'media' / 'chain'
        folder.mkdir(parents=True, exist_ok=True)
        shop = folder / 'витрина_аптеки.jpg'
        image = Image.new('RGB', (960, 720), (150, 160, 175))
        ImageDraw.Draw(image).rectangle((200, 200, 760, 600), fill=(90, 110, 140))
        image.save(shop, quality=92)
        team = folder / 'команда.jpg'
        Image.new('RGB', (960, 720), (120, 140, 110)).save(team, quality=92)
        s.studio.show_section('content')
        s.pump(6)
        s.studio.import_asset_paths([str(shop), str(team)])
        require(s.wait(lambda: len(s.studio.asset_paths) >= 2, 60), 'фото не импортировались в проект')
        before = s.results_count()
        from assistant_tasks import add_tasks, list_tasks
        import task_chain as tc
        add_tasks(s.db, pid, [{'title': MEDIA_TASK, 'section': 'media'}], source_turn='self_test_media')
        chain = s.studio.task_chain
        card = {}

        def chain_exec(dialog):
            from PySide6.QtWidgets import QLabel
            card['text'] = ' '.join(w.text() for w in dialog.findChildren(QLabel))
            chosen = dialog.selected()
            card['tasks'] = [t.title for t in chosen]
            card['file'] = next((t.media_name or Path(t.media).name for t in chosen if t.media), '')
            dialog.choice = tc.RUN
        chain._exec = chain_exec
        started = time.time()
        chain.offer(pid)
        s.pump(10)
        require(card, 'карточка «Выполнить задачи» не открылась')
        ok = s.wait(lambda: not chain.active, TURN_TIMEOUT, step=0.5)
        status = {t['title']: t['status'] for t in list_tasks(s.db, pid, status=None) if t['title'] == MEDIA_TASK}
        after = s.results_count()
        shots.append(s.shot('media_chain'))
        details = {'карточка': card.get('text', '')[:500], 'выбран файл': card.get('file'),
                   'статус': status.get(MEDIA_TASK), 'новых версий': after - before,
                   'окна программы': list(s.messages), 'минут': round((time.time() - started) / 60, 1),
                   'чат': s.chat[-6:]}
        require(card.get('file') == shop.name, f'выбран не тот файл: {card.get("file") or "никакой"}')
        require(ok, 'цепочка не закончилась')
        require(status.get(MEDIA_TASK) == 'done', 'фото-задача не выполнена')
        require(after > before, 'новая версия фото не сохранилась')
        return details

    def close(self):
        try:
            self.studio.close()
        except Exception:
            pass
        self.pump(10)
        # Owner rc12 run: a worker still running at exit ended the session with a
        # Qt fatal error (0xC0000409). Let every QThread finish first.
        from qt_worker_lifecycle import wait_all_qthreads
        for _ in range(12):
            if not wait_all_qthreads(5.0):
                break
            self.pump(5)
        left = wait_all_qthreads(0.0)
        if left and getattr(self, '_diag', None) is not None:
            self._diag.write(f'при закрытии ещё работают потоки Qt: {left}')
        closed = not self.studio.isVisible()
        if getattr(self, '_diag', None) is not None:
            self._diag.write(f'закрытие: окно закрыто — {"да" if closed else "НЕТ"}; потоков Qt осталось: {left or 0}')
        # Owner 1.1.1-rc2 / rc12 runs: every step done, the window closed, and the process
        # still ended with 0xC0000409 while native libraries (CUDA speech model) were torn
        # down. After a clean close the session ends here, without those finalizers.
        self.clean_exit = closed and not left

    # ------------------------------------------------------------ сессия 2
    def run_restart(self):
        s = self

        def restart(shots):
            pid = s.state.get('pid')
            require(pid, 'проект первой сессии не создан')
            projects = [r[0] for r in s.db.execute('SELECT id FROM projects')]
            require(pid in projects, 'после перезапуска проекта нет в списке')
            s.studio.refresh_projects(pid)
            s.pump(10)
            docs = {k: s.db.execute('SELECT content FROM manager_documents WHERE id=?', (v,)).fetchone()
                    for k, v in (s.state.get('docs') or {}).items()}
            missing = [k for k, v in docs.items() if not v]
            strategy_ok = (s.state.get('strategy_sha') is None or
                           sha((docs.get('strategy') or [''])[0]) == s.state['strategy_sha'])
            files = s.db.execute('SELECT COUNT(*) FROM project_files WHERE project_id=?', (pid,)).fetchone()[0]
            package = s.state.get('package')
            shots.append(s.shot('restart'))
            details = {'документов': len(docs) - len(missing), 'файлов проекта': files,
                       'правка стратегии на месте': strategy_ok,
                       'пакет на месте': bool(package and Path(package).is_dir())}
            require(not missing, 'после перезапуска нет документов: ' + ', '.join(missing))
            require(strategy_ok, 'правка стратегии потерялась после перезапуска')
            if not docs:
                details['_status'] = 'warn'
                details['_note'] = 'документов запуска нет — проверен только проект и его файлы'
            return details

        def local(shots):
            models = _ollama_models() or []
            if not models:
                return {'_status': 'skip', '_note': 'Ollama не запущена — запасной режим не проверить'}
            appmod = s.appmod
            pid = s.studio.core.projects.create(appmod.storage_base(), 'Аптека — локально (автотест)', 'Аптека',
                                                PROJECT_DESCRIPTION, appmod.now())
            from assistant_cloud import set_cloud_consent
            set_cloud_consent(s.db, pid, False)
            s.studio.refresh_projects(pid)
            s.pump(10)
            label = s.studio.ai_mode.text()
            started = time.time()
            turn = s.send(LOCAL_REQUEST)
            ok, state = s.wait_turn(pid, turn, LOCAL_TIMEOUT)
            seconds = round(time.time() - started)
            docs = s.docs(pid, 'strategy')
            shots.append(s.shot('local'))
            details = {'кнопка': label, 'модели Ollama': models, 'секунд': seconds, 'состояние хода': state,
                       'документ': (docs[-1][1], len(docs[-1][2])) if docs else None, 'чат': s.chat[-6:]}
            require(ok, f'локальный ход не закончился за {LOCAL_TIMEOUT // 60} мин')
            if not docs and any(('модель-редактор' in str(m) or 'модель-рецензент' in str(m)) for m in s.chat[-6:]):
                details['_status'] = 'warn'
                details['_note'] = ('для проверки текста без облака нужна вторая локальная модель другого '
                                    'семейства: выполните  ollama pull gemma3:4b  и запустите автотест снова')
                return details
            require(docs, 'стратегия на локальной модели не создана')
            return details

        s.step('restart', restart)
        if not s.args.skip_local:
            s.step('local', local)
        if s.args.chat_models:
            s.step('chat_models', s.chat_models)
        self.close()

    def chat_models(self, shots):
        """Q34: compare local chat models on the same phrases (decisions only, nothing is executed)."""
        import threading
        import chat_benchmark as cb
        from local_chat import CANDIDATES, chat_model
        s = self
        names = cb.installed()
        if names is None:
            return {'_status': 'skip', '_note': 'Ollama не запущена — модели не сравнить'}
        pid = s.state.get('pid')
        if not pid or not s.docs(pid, 'strategy'):
            appmod = s.appmod
            pid = s.studio.core.projects.create(appmod.storage_base(), 'Аптека — замер чата (автотест)', 'Аптека',
                                                PROJECT_DESCRIPTION, appmod.now())
            for kind, title, text in (('strategy', 'Стратегия аптеки', '# Стратегия\n\nЦели, аудитории, рубрики.'),
                                      ('plans', 'План запуска', '# План запуска\n\n| Этап | Срок |\n|---|---|\n| Старт | Дни 1–3 |')):
                s.studio.core.create_document(s.studio._export_document_files, project_id=pid,
                                              document_id=__import__('uuid').uuid4().hex, kind=kind, title=title,
                                              content=text, created_at=appmod.now())
            s.studio.refresh_projects(pid)
            s.pump(10)
        snaps = {}
        for case in cb.CASES:
            ui = {'section': 'chat', 'source_path': cb.UI_PATHS.get(case.get('ui')), 'reference_path': None,
                  'capabilities': dict(cb.CAPABILITIES)}
            snaps[case['text']] = s.studio.core.conversations.snapshot(pid, ui_context=ui)
        project = dict(next(iter(snaps.values())).get('project') or {})
        box = {'results': [], 'done': False, 'now': ''}

        def work():
            try:
                for cand in CANDIDATES:
                    model = cand['model']
                    if not cb.is_installed(model, names):
                        box['now'] = f'скачиваю {cand["title"]} (~{cand["size_gb"]} ГБ)'
                        print('  ' + box['now'], flush=True)
                        ok, secs, err = cb.pull(model)
                        if not ok:
                            box['results'].append({'model': model, 'title': cand['title'], 'error': 'не скачалась: ' + err})
                            continue
                    box['now'] = f'проверяю {cand["title"]}'
                    print('  ' + box['now'], flush=True)
                    try:
                        result = cb.run_model(model, lambda case: snaps[case['text']], project)
                    except Exception as exc:
                        result = {'model': model, 'error': f'{type(exc).__name__}: {exc}'[:300]}
                    result['title'] = cand['title']
                    box['results'].append(result)
                    cb.unload(model)
                    # Each model is written at once: a cut run still keeps what was measured.
                    (s.run_dir / 'chat_models.json').write_text(json.dumps(box['results'], ensure_ascii=False,
                                                                           indent=2), encoding='utf-8')
            finally:
                box['done'] = True
        thread = threading.Thread(target=work, daemon=True, name='chat-benchmark')
        thread.start()
        s.wait(lambda: box['done'], 6 * 3600, step=1.0)
        results = box['results']
        (s.run_dir / 'chat_models.json').write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')
        lines = []
        for r in cb.ranked([r for r in results if r.get('rows')]):
            vram = f"{round(r['vram_mb'] / 1024, 1)} ГБ видео" if r.get('vram_mb') is not None else 'память ?'
            lines.append(f"{r['title']}: действия {r['actions_ok']}/{r['actions_total']}, "
                         f"переспросы {r['clarify_ok']}/{r['clarify_total']}, задачи и правила "
                         f"{r['extract_ok']}/{r['extract_total']}, ответ ~{r['median_s']} с (макс. {r['max_s']} с), "
                         f"{vram}, ошибок {r['errors']}, оценка {cb.score(r)}")
        lines += [f"{r.get('title', r['model'])}: {r['error']}" for r in results if r.get('error')]
        misses = {}
        for r in results:
            for row in r.get('rows') or []:
                if not row.get('ok') or row.get('extract_ok') is False:
                    misses.setdefault(r.get('title', r['model']), []).append(
                        f"«{row['text'][:60]}» → {row.get('operation') or row.get('error', '')}"
                        + ('' if row.get('extract_ok') is not False else f"; задачи {row.get('tasks_found')}"))
        best = cb.ranked([r for r in results if r.get('rows')])
        details = {'итог по моделям': lines, 'сейчас в чате': chat_model(),
                   'лучшая по замеру': best[0]['title'] if best else None,
                   'промахи': {k: v[:8] for k, v in misses.items()}}
        require(best, 'ни одна модель не прошла замер: ' + '; '.join(lines)[:400])
        return details


def session_plan(args):
    """(session, time limit in seconds). The chat model comparison runs at the end of session 2
    (owner run 1.2-rc1: it was cut at one hour), so that session gets its time."""
    if args.chat_models_only:
        return ((1, 7 * 3600),)
    only = getattr(args, 'only', None)
    if only and not set(only) & {'restart', 'local', 'chat_models'}:
        return ((1, 3 * 3600),)   # selective run: the restart session checks nothing new
    return ((1, 3 * 3600), (2, (7 if args.chat_models else 1) * 3600))


def run_session(args):
    session = Session(args)
    session.boot()
    if args.session == 1:
        session.run_main()
    else:
        session.run_restart()
    if getattr(session, 'clean_exit', False):
        session.save_state()
        session._diag.write('сессия завершена после чистого закрытия окна')
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(0)
    return 0


# ------------------------------------------------------------------ отчёт

STATUS_RU = {'pass': ('✅', 'пройдено'), 'fail': ('❌', 'ошибка'), 'warn': ('⚠️', 'с замечанием'),
             'skip': ('⏭', 'пропущено'), 'missing': ('❔', 'не выполнялось')}


def _fmt(value):
    if isinstance(value, dict):
        return '<ul>' + ''.join(f'<li><b>{html.escape(str(k))}:</b> {_fmt(v)}</li>' for k, v in value.items()) + '</ul>'
    if isinstance(value, (list, tuple)):
        if value and all(not isinstance(v, (dict, list, tuple)) for v in value) and len(value) <= 8 \
                and sum(len(str(v)) for v in value) < 200:
            return html.escape(', '.join(str(v) for v in value))
        return '<ul>' + ''.join(f'<li>{_fmt(v)}</li>' for v in value) + '</ul>'
    if isinstance(value, bool):
        return 'да' if value else 'нет'
    text = html.escape(str(value))
    return f'<pre>{text}</pre>' if '\n' in text or len(text) > 160 else text


def summary(rows: dict, only=None) -> dict:
    required = list(only) if only else [key for key, num, _ in STEPS if num not in ('доп.', '0')]
    counts = {}
    for key, *_ in STEPS:
        status = rows.get(key, {}).get('status', 'missing')
        counts[status] = counts.get(status, 0) + 1
    failed = [key for key in required if rows.get(key, {}).get('status') in ('fail', 'missing', None)]
    return {'counts': counts, 'failed_required': failed, 'ready': not failed}


def documents_html(run_dir: Path, state: dict) -> str:
    import sqlite3
    db_path = run_dir / 'root' / 'studio.sqlite3'
    if not db_path.exists() or not state.get('docs'):
        return ''
    try:
        con = sqlite3.connect(str(db_path))
        parts = []
        for key, doc in state['docs'].items():
            row = con.execute('SELECT title,content FROM manager_documents WHERE id=?', (doc,)).fetchone()
            if row:
                parts.append(f'<details><summary>{html.escape(row[0])} ({len(row[1])} симв.)</summary>'
                             f'<pre>{html.escape(row[1])}</pre></details>')
        con.close()
        return '<h2>Документы проекта</h2>' + ''.join(parts)
    except Exception as exc:
        return f'<p>Документы не прочитаны: {html.escape(str(exc))}</p>'


def write_report(run_dir: Path) -> Path:
    rows = Results(run_dir / 'results.jsonl').read()
    state = json.loads((run_dir / 'state.json').read_text(encoding='utf-8')) if (run_dir / 'state.json').exists() else {}
    info = state.get('preflight', {})
    total = summary(rows, state.get('only'))
    verdict = ('Все обязательные пункты пройдены — можно выпускать 1.0 после ручных пунктов ниже.'
               if total['ready'] else
               'Есть непройденные пункты: ' + ', '.join(TITLES[k][1] for k in total['failed_required']))
    out = ['<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>Автотест AI SMM Manager</title>',
           '<style>body{font:14px/1.45 Segoe UI,Arial,sans-serif;max-width:1100px;margin:24px auto;color:#1d2733}'
           'table{border-collapse:collapse;width:100%}td,th{border:1px solid #d5dbe3;padding:6px 8px;vertical-align:top}'
           'th{background:#f1f4f8;text-align:left}.pass{background:#effaf1}.fail{background:#fdeeee}'
           '.warn{background:#fff8e6}.skip,.missing{background:#f5f5f5}pre{white-space:pre-wrap;max-height:420px;'
           'overflow:auto;background:#f7f9fb;padding:8px}img{max-width:520px;border:1px solid #ccd;margin:4px}'
           '.v{font-size:18px;padding:12px;border-radius:8px}</style></head><body>',
           f'<h1>Автотест AI SMM Manager {html.escape(str(info.get("version", "")))}</h1>',
           f'<p>{datetime.now():%d.%m.%Y %H:%M} · папка: {html.escape(str(run_dir))}</p>',
           f'<p class="v {"pass" if total["ready"] else "fail"}">{html.escape(verdict)}</p>',
           '<table><tr><th>№</th><th>Пункт</th><th>Итог</th><th>Время</th><th>Подробности</th></tr>']
    for key, num, title in STEPS:
        row = rows.get(key, {'status': 'missing'})
        icon, word = STATUS_RU.get(row['status'], ('?', row['status']))
        extra = (f'<b>{html.escape(row.get("error", ""))}</b>' if row.get('error') else '') + _fmt(row.get('details') or {})
        shots = ''.join(f'<a href="screens/{html.escape(n)}"><img src="screens/{html.escape(n)}"></a>'
                        for n in row.get('shots') or [] if n)
        out.append(f'<tr class="{row["status"]}"><td>{num}</td><td>{html.escape(title)}</td>'
                   f'<td>{icon} {word}</td><td>{row.get("seconds", "")} с</td><td>{extra}{shots}</td></tr>')
    out.append('</table><h2>Проверьте сами (2 минуты)</h2><ol>')
    out.extend(f'<li>{html.escape(m)}</li>' for m in MANUAL)
    out.append('</ol>')
    out.append(documents_html(run_dir, state))
    if state.get('session_exits'):
        out.append('<h2>Завершение сессий</h2>' + _fmt(state['session_exits']))
    out.append('<h2>Предпроверка</h2>' + _fmt(info))
    out.append('<p>Отправка разработчику: файл <b>self_test_report.zip</b> в этой папке.</p></body></html>')
    path = run_dir / 'report.html'
    path.write_text('\n'.join(out), encoding='utf-8')
    (run_dir / 'summary.json').write_text(json.dumps({'summary': total, 'rows': rows}, ensure_ascii=False,
                                                     indent=2, default=str), encoding='utf-8')
    return path


SKIP_IN_ZIP = ('.onnx', '.mp4', '.mov', '.wav', '.bin', '.safetensors')


def pack(run_dir: Path) -> Path:
    """Отчёт, логи и база тестового проекта.  Ключей там нет: они только в диспетчере Windows."""
    target = run_dir / 'self_test_report.zip'
    with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as z:
        for path in sorted(run_dir.rglob('*')):
            if not path.is_file() or path == target or path.suffix.lower() in SKIP_IN_ZIP:
                continue
            if path.stat().st_size > 15 * 1024 * 1024:
                continue
            z.write(path, path.relative_to(run_dir).as_posix())
    return target


# ------------------------------------------------------------------ оркестратор

def _session_cmd(args, run_dir, session):
    cmd = [sys.executable, str(Path(__file__).resolve()), '--session', str(session), '--run-dir', str(run_dir),
           '--home', str(args.home)]
    if args.skip_local:
        cmd.append('--skip-local')
    if args.chat_models:
        cmd.append('--chat-models')
    if args.chat_models_only:
        cmd.append('--chat-models-only')
    if getattr(args, 'only', None):
        cmd += ['--only', ','.join(sorted(args.only))]
    return cmd


def _save_exits(run_dir: Path, exits: list) -> None:
    path = run_dir / 'state.json'
    try:
        state = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        state = {}
    state['session_exits'] = exits
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding='utf-8')


def run_child(cmd, env, log_path, timeout):
    with log_path.open('a', encoding='utf-8') as log:
        import crash_diagnostics as cd
        proc = subprocess.Popen(cmd, env=env, cwd=str(HERE), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding='utf-8', errors='replace',
                                creationflags=cd.child_creationflags())
        # The session may hang without printing anything: kill it on a timer,
        # not only when a new line arrives.
        import threading
        killed = threading.Event()

        def kill():
            killed.set()
            proc.kill()
        timer = threading.Timer(timeout, kill)
        timer.daemon = True
        timer.start()
        try:
            for line in proc.stdout:
                log.write(line)
                log.flush()  # rc9 run: the log stayed empty when the window closed abruptly
                sys.stdout.write(line)
                sys.stdout.flush()
        finally:
            timer.cancel()
        if killed.is_set():
            log.write('\nОСТАНОВЛЕНО ПО ВРЕМЕНИ\n')
        return proc.wait()


def orchestrate(args) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8', errors='replace')
        except Exception:
            pass
    home = Path(args.home)
    run_dir = home / 'self_test' / datetime.now().strftime('%Y-%m-%d_%H-%M-%S')
    (run_dir / 'root').mkdir(parents=True, exist_ok=True)
    print('=' * 70 + '\nАвтотест AI SMM Manager\n' + '=' * 70, flush=True)
    print('Тестовая папка (ваши проекты не трогаются):', run_dir, flush=True)
    focused = not (args.full or args.only or args.chat_models_only or args.chat_models)
    if focused:
        args.only = set(FOCUS_STEPS)
    info = preflight(home)
    print('\nПредпроверка:')
    for key in ('version', 'claude_key', 'claude_route', 'kie_key', 'deepinfra_key', 'deepinfra_source',
                'deepinfra_check', 'second_reviewer', 'hardware', 'profile', 'whisper', 'ffmpeg', 'ollama_models',
                'lama', 'voice', 'faster_whisper', 'piper'):
        print(f'  {key}: {info.get(key)}')
    if not info.get('claude_key'):
        print('\n!!! Ключ Claude не найден (нужен ключ Kie или Anthropic). Сохраните его: программа → кнопка режима в шапке чата → '
              '«Ключи API и расходы…». Без ключа основная часть теста не пройдёт.')
    if not info.get('deepinfra_key'):
        print('\nКлюч DeepInfra не найден: вторым проверяющим будет GPT 6.2 Sol через Kie. '
              'Чтобы проверять DeepSeek, сохраните ключ: «Ключи API и расходы…» → DeepInfra → '
              '«Запомнить в диспетчере учётных данных Windows» → «Сохранить ключ».')
    if focused:
        print(f'\nВыборочный прогон {FOCUS_VERSION}: только новое — ' + ', '.join(TITLES[k][1] for k in FOCUS_STEPS)
              + '. Уже проверенное не повторяется (полный прогон: RUN_SELF_TEST.cmd --full).')
        print((f'Примерная стоимость прогона: ${FOCUS_COST_USD:.2f}'.replace('.', ',') + ' (Kie)'
               if FOCUS_COST_USD else 'Стоимость прогона: бесплатно, всё выполняется на вашем ПК.')
              + ' Распознавание сканов — на вашем ПК.')
        print('Время: 10–30 минут. Компьютер можно не трогать; окно программы будет работать само.')
    else:
        print('\nПримерная стоимость прогона:', cost_estimate(info))
        print('Время: 20–50 минут. Компьютер можно не трогать; окно программы будет работать само.')
    if not args.yes:
        answer = input('\nНачать? Введите Д и нажмите Enter: ').strip().lower()
        if answer not in ('д', 'да', 'y', 'yes', 'l'):
            print('Отменено, ничего не потрачено.')
            return 5
    if args.chat_models_only:
        info['downloads'] = []
    else:
        if not args.chat_models and not args.yes and not focused:
            answer = input('\nСравнить в конце локальные модели для чата? Скачает до ~34 ГБ и добавит 1–2 часа. '
                           'Д — да, Enter — нет: ').strip().lower()
            args.chat_models = answer in ('д', 'да', 'y', 'yes', 'l')
        # A selective run needs neither LaMa nor the voice: nothing big is downloaded for it.
        info['downloads'] = [] if args.no_downloads or focused else fetch_assets(home, info)
    state = {'preflight': info, 'ok': {'preflight': True}}
    if args.chat_models_only:
        state['only'] = ['chat_models']
    elif args.only:
        state['only'] = sorted(args.only)
    (run_dir / 'state.json').write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding='utf-8')
    Results(run_dir / 'results.jsonl').write('preflight', 'pass' if info.get('claude_key') else 'fail',
                                             details=info, error='' if info.get('claude_key') else 'нет ключа Claude')
    env = dict(os.environ, AI_SMM_TEST_ROOT=str(run_dir / 'root'), PYTHONIOENCODING='utf-8',
               AI_SMM_SELF_TEST='1')
    log = run_dir / 'session.log'
    import crash_diagnostics as cd
    diag = cd.DiagnosticLog(run_dir / 'diagnostics_parent.log')
    cd.install_error_hooks(diag, who='автотест')
    cd.install_console_guard(diag, who='автотест')
    beat = cd.Heartbeat(run_dir / 'heartbeat_parent.json', who='автотест').start()
    exits = []
    sessions = session_plan(args)
    for session, timeout in sessions:
        print(f'\n--- Сессия {session} {"(основная)" if session == 1 else "(перезапуск)"} ---', flush=True)
        beat.step = f'сессия {session}'
        diag.write(f'сессия {session} запускается')
        try:
            code = run_child(_session_cmd(args, run_dir, session), env, log, timeout)
        except Exception as exc:  # the report must still be written
            code = -1
            with log.open('a', encoding='utf-8') as out:
                out.write(f'\nОШИБКА ЗАПУСКА СЕССИИ {session}: {type(exc).__name__}: {exc}\n')
        verdict = cd.format_exit(code)
        last = cd.read_heartbeat(run_dir / f'heartbeat_{session}.json')
        exits.append({'session': session, 'code': code, 'verdict': verdict,
                      'last_step': last.get('step'), 'last_heartbeat': last.get('time')})
        diag.write(f'сессия {session} завершилась: {verdict}; последний шаг: {last.get("step")}, '
                   f'последняя отметка: {last.get("time")}')
        with log.open('a', encoding='utf-8') as out:
            out.write(f'\nКОД ЗАВЕРШЕНИЯ СЕССИИ {session}: {verdict}\n')
        if code != 0:
            print(f'Сессия {session} завершилась: {verdict}; подробности в session.log', flush=True)
    _save_exits(run_dir, exits)
    beat.step = 'отчёт'
    for logs in (run_dir / 'root' / 'logs',):
        if logs.is_dir():
            shutil.copytree(logs, run_dir / 'app_logs', dirs_exist_ok=True)
    report = write_report(run_dir)
    archive = pack(run_dir)
    total = summary(Results(run_dir / 'results.jsonl').read(), state.get('only'))
    print('\n' + '=' * 70)
    print('ИТОГ:', 'все обязательные пункты пройдены' if total['ready'] else
          'не пройдено: ' + ', '.join(TITLES[k][1] for k in total['failed_required']))
    print('Отчёт:', report)
    print('Архив для разработчика:', archive)
    if sys.platform == 'win32' and not args.no_open:
        try:
            os.startfile(str(report))  # noqa: S606 — открываем свой отчёт
        except OSError:
            pass
    return 0 if total['ready'] else 3


def parse(argv=None):
    p = argparse.ArgumentParser(description='Автономный тестер AI SMM Manager')
    p.add_argument('--session', type=int, default=0)
    p.add_argument('--run-dir')
    p.add_argument('--home', default=str(real_home()))
    p.add_argument('--yes', action='store_true', help='не спрашивать подтверждение')
    p.add_argument('--skip-local', action='store_true', help='не проверять запасной локальный режим')
    p.add_argument('--full', action='store_true', help='полный прогон всех шагов (по умолчанию — только новое)')
    p.add_argument('--no-open', action='store_true', help='не открывать отчёт')
    p.add_argument('--no-downloads', action='store_true', help='не скачивать LaMa и голос')
    p.add_argument('--chat-models', action='store_true', help='в конце сравнить локальные модели для чата')
    p.add_argument('--chat-models-only', action='store_true', help='только сравнить локальные модели для чата')
    p.add_argument('--only', type=lambda v: set(filter(None, v.split(','))), default=None,
                   help='только эти пункты через запятую (для разработчика), например launch,strategy')
    return p.parse_args(argv)


def open_key_store():
    """Read saved keys the way the program does (1.1-rc3).

    The program opens the Windows Credential Manager in app.main(); the
    self-test builds its window without app.main(), so until rc3 it saw only
    keys from environment variables and missed keys saved in the program.
    """
    from cloud_credentials import enable_keyring_store
    return enable_keyring_store()


def main(argv=None):
    args = parse(argv)
    open_key_store()
    if args.session:
        return run_session(args)
    return orchestrate(args)


if __name__ == '__main__':
    sys.exit(main())
