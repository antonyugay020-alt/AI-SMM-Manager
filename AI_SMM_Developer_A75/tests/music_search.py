"""Поиск музыки с открытой лицензией и генерация трека в Kie (версия 1.5).

Qt-free. Источники:
- Openverse (api.openverse.org) — открытые библиотеки Freesound, Jamendo,
  Wikimedia и др.; ключ не нужен;
- Jamendo (api.jamendo.com) — полноценные треки; нужен бесплатный client_id
  владельца («Ключи API»);
- Kie (Suno) — платная генерация инструментального трека по описанию, только
  с подтверждённой владельцем ценой.

Для Instagram бизнеса годятся только лицензии, разрешающие коммерческое
использование и наложение на видео: CC0, общественное достояние и CC BY.
CC BY-SA (видео пришлось бы выпускать под той же лицензией), NC и ND
отсеиваются. Для CC BY программа готовит подпись автора для текста поста.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path

OPENVERSE_URL = 'https://api.openverse.org/v1/audio/'
JAMENDO_URL = 'https://api.jamendo.com/v3.0/tracks/'
USER_AGENT = 'AI-SMM-Manager/1.5 (music search)'
KIE_MUSIC_MODEL = 'ai-music-api/generate'
KIE_MUSIC_VERSION = 'V6'
MAX_DOWNLOAD = 80 * 1024 * 1024
ALLOWED = ('cc0', 'pdm', 'by')
LICENSE_TITLES = {'cc0': 'CC0 (без условий)', 'pdm': 'Общественное достояние', 'by': 'CC BY (нужна подпись автора)',
                  'kie': 'сгенерирован для вас'}
AUDIO_EXT = ('.mp3', '.ogg', '.wav', '.flac', '.m4a', '.aac', '.opus')


class MusicError(RuntimeError):
    pass


@dataclass
class Track:
    source: str
    title: str
    artist: str
    duration: float | None
    license: str
    audio_url: str
    page_url: str = ''
    license_url: str = ''
    tags: list = field(default_factory=list)
    local_path: str = ''

    @property
    def credit(self) -> str:
        """Подпись для текста поста (пусто, если лицензия её не требует)."""
        if self.license != 'by':
            return ''
        parts = [f'Музыка: «{self.title}» — {self.artist or "автор не указан"}',
                 'лицензия CC BY' + (f' ({self.license_url})' if self.license_url else '')]
        if self.page_url:
            parts.append(self.page_url)
        return ', '.join(parts)

    def label(self) -> str:
        length = '' if not self.duration else f'{int(self.duration) // 60}:{int(self.duration) % 60:02d}'
        source = {'openverse': 'Openverse', 'jamendo': 'Jamendo', 'kie': 'Kie (сгенерирован)'}.get(self.source, self.source)
        bits = [b for b in (length, LICENSE_TITLES.get(self.license, self.license), source) if b]
        return f'{self.title} — {self.artist}' + (' · ' + ' · '.join(bits) if bits else '')


# ---------------------------------------------------------------- лицензии

def license_code(value: str = '', url: str = '') -> str | None:
    """Нормализует лицензию к 'cc0' / 'pdm' / 'by' или None, если она не подходит."""
    text = str(value or '').strip().casefold().replace('_', '-')
    if not text and url:
        path = urllib.parse.urlparse(str(url)).path.casefold()
        if 'publicdomain/zero' in path:
            text = 'cc0'
        elif 'publicdomain/mark' in path:
            text = 'pdm'
        else:
            match = re.search(r'/licenses/([a-z-]+)/', path)
            text = match.group(1) if match else ''
    if text in ('cc0', 'zero', 'publicdomain'):
        return 'cc0'
    if text in ('pdm', 'mark', 'public-domain'):
        return 'pdm'
    if text == 'by':
        return 'by'
    return None   # by-sa, by-nc, by-nd, by-nc-sa, by-nc-nd и неизвестное


# ---------------------------------------------------------------- запрос

_MOODS = (
    (r'спокойн|умиротвор|расслаб', 'calm'), (r'бодр|энергич|драйв', 'upbeat energetic'),
    (r'весёл|весел|радост|позитив', 'happy'), (r'грустн|печал|меланхол', 'sad'),
    (r'романт|нежн|лиричн', 'romantic soft'), (r'вдохнов|мотивац', 'inspiring'),
    (r'эпич|кинематограф|торжеств', 'epic cinematic'), (r'тревож|напряж|саспенс', 'tense'),
    (r'пианино|фортепиан|рояль', 'piano'), (r'гитар', 'guitar'), (r'акустич', 'acoustic'),
    (r'электрон', 'electronic'), (r'эмбиент|амбиент|фонов', 'ambient'), (r'джаз', 'jazz'),
    (r'\bрок', 'rock'), (r'\bпоп\b', 'pop'), (r'хип-?хоп|рэп', 'hip hop'), (r'лоу-?фай|lo-?fi', 'lofi'),
    (r'танц|диско', 'dance'), (r'классич|оркестр|струнн', 'classical orchestral'),
    (r'корпорат|делов|бизнес', 'corporate'), (r'лаунж|чилл|чил\b', 'lounge chill'),
    (r'детск', 'kids'), (r'новогод|рождеств|праздн', 'christmas festive'), (r'летн|лето', 'summer'),
    (r'медитац|йог', 'meditation'), (r'природ|лес|мор', 'nature'), (r'реклам', 'advertising'),
    (r'медицин|аптек|здоров', 'calm corporate'), (r'кафе|кофе', 'cafe acoustic'),
    (r'спорт|фитнес|трениров', 'workout energetic'), (r'мод|fashion|стильн', 'fashion'),
)


def english_query(text: str) -> str:
    """Русские слова настроения и жанра → английские теги библиотек."""
    raw = str(text or '').strip()
    words = []
    for pattern, english in _MOODS:
        if re.search(pattern, raw, re.I):
            words.extend(w for w in english.split() if w not in words)
    if words:
        return ' '.join(words)
    latin = ' '.join(re.findall(r'[A-Za-z][A-Za-z0-9-]*', raw))
    return latin or 'background music'


_NOUN = r'(?:музык\w*|саундтрек\w*|трек\w*|мелоди\w*|фонов\w*\s+звук\w*|подложк\w*)'
_FIND = r'(?:найд|найт|подбер|подобра|поищ|подыщ|ищ|нужн|добав|постав|подлож|выбер)'
_MAKE = r'(?:сгенер|генер|созда|сочин|напиш)'
_EDIT_MUSIC = re.compile(r'тише|громче|приглуш|убер|удал|обреж|выключ|отключ|громкост|затуха|сдвин|перенес', re.I)
_CLAUSES = re.compile(r'[,.;!?]|\s(?:и|а также|потом|затем|после этого)\s', re.I)
_NOT_ABOUT = re.compile(r'\b(?:про|о|об)\s+' + _NOUN, re.I)
_DOC_WORDS = re.compile(r'контент-план|стратег|пост[аеуы]?\b|публикац|документ|план\b', re.I)
_FILLER = re.compile(r'\b(?:пожалуйста|мне|нам|для|к|под|на|в|во|с|и|а|какую-?нибудь|какую-?то|какой-?нибудь|'
                     r'подходящ\w*|хорош\w*|ролик\w*|видео|рилс\w*|reels|клип\w*|этот|этому|эту|это|'
                     r'стил\w*|жанр\w*|настроени\w*|типа|вроде|'
                     r'секунд\w*|сек|минут\w*|мин|\d+)\b', re.I)


def music_request(text: str):
    """('search' | 'generate', запрос, длительность или None) для фразы владельца, иначе None."""
    raw = ' '.join(str(text or '').split())
    if not re.search(_NOUN, raw, re.I) or _NOT_ABOUT.search(raw) or _DOC_WORDS.search(raw):
        return None
    if _EDIT_MUSIC.search(raw):
        return None   # правка уже стоящей музыки — это монтаж, а не поиск
    others = [c for c in _CLAUSES.split(raw) if c.strip() and not re.search(_NOUN, c, re.I)]
    if any(len(_FILLER.sub(' ', c).split()) >= 2 for c in others):
        return None   # во фразе есть и другие поручения: её разбирает общий помощник
    make = re.search(_MAKE + r'\w*', raw, re.I)
    find = re.search(_FIND + r'\w*', raw, re.I)
    if not make and not find:
        return None
    mode = 'generate' if make and (not find or make.start() < find.start()) else 'search'
    seconds = None
    match = re.search(r'(\d+(?:[.,]\d+)?)\s*(сек|с\b|мин)', raw, re.I)
    if match:
        value = float(match.group(1).replace(',', '.'))
        seconds = value * 60 if match.group(2).lower().startswith('мин') else value
    query = re.sub(_NOUN, ' ', raw, flags=re.I)
    query = re.sub(r'\b(?:' + _FIND + '|' + _MAKE + r')\w*', ' ', query, flags=re.I)
    query = _FILLER.sub(' ', query)
    query = ' '.join(re.sub(r'[^\w\s-]', ' ', query).split())
    return mode, query, seconds


# ---------------------------------------------------------------- сеть

def _get_json(url, *, urlopen=None, timeout=25, service='Сервис'):
    request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT, 'Accept': 'application/json'})
    try:
        with (urlopen or urllib.request.urlopen)(request, timeout=timeout) as response:
            return json.loads(response.read().decode('utf-8', 'replace') or '{}')
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise MusicError(f'{service} временно ограничил число запросов: попробуйте позже') from None
        if exc.code in (401, 403):
            raise MusicError(f'{service} отклонил ключ доступа') from None
        raise MusicError(f'{service} ответил ошибкой {exc.code}') from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise MusicError(f'{service} недоступен: {getattr(exc, "reason", exc)}') from None
    except ValueError:
        raise MusicError(f'{service} вернул неразборчивый ответ') from None


def search_openverse(query, *, urlopen=None, page_size=20):
    params = {'q': english_query(query), 'license_type': 'commercial,modification',
              'category': 'music', 'page_size': str(int(page_size)), 'mature': 'false'}
    data = _get_json(OPENVERSE_URL + '?' + urllib.parse.urlencode(params), urlopen=urlopen, service='Openverse')
    tracks = []
    for item in (data.get('results') or []) if isinstance(data, dict) else []:
        if not isinstance(item, dict):
            continue
        code = license_code(item.get('license'), item.get('license_url'))
        url = str(item.get('url') or '')
        if code is None or not url.startswith('http'):
            continue
        duration = item.get('duration')
        seconds = float(duration) / 1000 if isinstance(duration, (int, float)) and duration > 0 else None
        tags = [str(t.get('name')) for t in item.get('tags') or [] if isinstance(t, dict) and t.get('name')]
        tracks.append(Track('openverse', str(item.get('title') or 'Без названия'), str(item.get('creator') or ''),
                            seconds, code, url, str(item.get('foreign_landing_url') or ''),
                            str(item.get('license_url') or ''), tags[:8]))
    return tracks


def search_jamendo(query, client_id, *, urlopen=None, limit=20):
    if not str(client_id or '').strip():
        raise MusicError('Jamendo: не задан ключ (client_id) в «Ключи API»')
    params = {'client_id': str(client_id).strip(), 'format': 'json', 'limit': str(int(limit)),
              'search': english_query(query), 'include': 'licenses musicinfo', 'audioformat': 'mp32',
              'audiodlformat': 'mp32', 'order': 'relevance'}
    data = _get_json(JAMENDO_URL + '?' + urllib.parse.urlencode(params), urlopen=urlopen, service='Jamendo')
    headers = data.get('headers') if isinstance(data, dict) else None
    if isinstance(headers, dict) and str(headers.get('status') or 'success') != 'success':
        raise MusicError('Jamendo: ' + str(headers.get('error_message') or 'ошибка запроса'))
    tracks = []
    for item in (data.get('results') or []) if isinstance(data, dict) else []:
        if not isinstance(item, dict):
            continue
        code = license_code(url=item.get('license_ccurl'))
        url = str(item.get('audiodownload') or '')
        if code is None or not item.get('audiodownload_allowed', True) or not url.startswith('http'):
            continue
        try:
            seconds = float(item.get('duration')) or None
        except (TypeError, ValueError):
            seconds = None
        tags = ((item.get('musicinfo') or {}).get('tags') or {}) if isinstance(item.get('musicinfo'), dict) else {}
        names = [str(t) for key in ('genres', 'vartags', 'instruments') for t in (tags.get(key) or [])]
        tracks.append(Track('jamendo', str(item.get('name') or 'Без названия'), str(item.get('artist_name') or ''),
                            seconds, code, url, str(item.get('shareurl') or ''), str(item.get('license_ccurl') or ''),
                            names[:8]))
    return tracks


def search(query, *, length=None, jamendo_key=None, urlopen=None):
    """Треки из всех доступных источников и заметки о сбоях источников.

    Сначала идут треки не короче ролика (length), затем остальные."""
    tracks, notes = [], []
    sources = [('Openverse', lambda: search_openverse(query, urlopen=urlopen))]
    if jamendo_key:
        sources.insert(0, ('Jamendo', lambda: search_jamendo(query, jamendo_key, urlopen=urlopen)))
    for name, run in sources:
        try:
            tracks.extend(run())
        except MusicError as exc:
            notes.append(str(exc))
    seen, unique = set(), []
    for track in tracks:
        key = (track.title.casefold(), track.artist.casefold())
        if key not in seen:
            seen.add(key)
            unique.append(track)
    if length:
        unique.sort(key=lambda t: 0 if (t.duration or 0) >= float(length) - 0.5 else 1)
    if not unique and not notes:
        notes.append('Ничего не нашлось с подходящей лицензией. Попробуйте другие слова '
                     '(жанр, настроение, инструмент) или сгенерируйте трек в Kie.')
    return unique, notes


def _safe_name(text):
    name = re.sub(r'[^\w-]+', '_', str(text or ''), flags=re.UNICODE).strip('_')[:40]
    return name or 'track'


def download(track: Track, folder, *, urlopen=None, timeout=60) -> Path:
    """Скачивает трек в папку проекта (music/) и возвращает путь."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    suffix = Path(urllib.parse.urlparse(track.audio_url).path).suffix.casefold()
    if suffix not in AUDIO_EXT:
        suffix = '.mp3'
    target = folder / f'{_safe_name(track.title)}_{uuid.uuid4().hex[:6]}{suffix}'
    request = urllib.request.Request(track.audio_url, headers={'User-Agent': USER_AGENT})
    part = target.with_suffix(suffix + '.part')
    try:
        with (urlopen or urllib.request.urlopen)(request, timeout=timeout) as response, open(part, 'wb') as out:
            size = 0
            while True:
                chunk = response.read(1 << 16)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_DOWNLOAD:
                    raise MusicError('Файл трека слишком большой (больше 80 МБ)')
                out.write(chunk)
    except MusicError:
        part.unlink(missing_ok=True)
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        part.unlink(missing_ok=True)
        raise MusicError(f'Трек не скачался: {getattr(exc, "reason", exc)}') from None
    if size < 1024:
        part.unlink(missing_ok=True)
        raise MusicError('Источник вернул пустой файл вместо трека')
    part.replace(target)
    return target


# ---------------------------------------------------------------- Kie (Suno)

def generation_price():
    from kie_client import estimate_usd
    return estimate_usd(KIE_MUSIC_MODEL)


def generation_input(description, seconds=None, title=''):
    style = (english_query(description) + ', instrumental background music for a short social media video').strip(', ')
    if description and english_query(description) != description:
        style = f'{style}. {description}'
    payload = {'custom_mode': True, 'instrumental': True, 'model': KIE_MUSIC_VERSION,
               'style': style[:1000], 'title': (str(title or description or 'Фоновая музыка').strip() or 'Музыка')[:80]}
    if seconds:
        payload['duration'] = int(min(360, max(10, round(float(seconds)))))
    return payload


def _audio_items(result):
    found = []
    if isinstance(result, dict):
        if result.get('audio_url') or result.get('audioUrl'):
            found.append(result)
        for value in result.values():
            found.extend(_audio_items(value))
    elif isinstance(result, list):
        for value in result:
            found.extend(_audio_items(value))
    return found


def generate(description, folder, *, seconds=None, approved_usd, client=None, timeout=300):
    """Платная генерация в Kie: два инструментальных варианта, скачанные в папку проекта."""
    if approved_usd is None:
        raise MusicError('Генерация не запущена: цена не подтверждена')
    from kie_client import KieClient
    client = client or KieClient()
    status = client.run(KIE_MUSIC_MODEL, generation_input(description, seconds), approved_usd=approved_usd,
                        purpose='music', timeout=timeout)
    items = _audio_items(status.get('result'))
    urls = [str(i.get('audio_url') or i.get('audioUrl')) for i in items]
    urls += [u for u in status.get('result_urls') or [] if u not in urls]
    if not urls:
        raise MusicError('Kie не вернул ссылку на трек')
    tracks = []
    title = (description or 'Фоновая музыка').strip()[:60] or 'Фоновая музыка'
    for index, url in enumerate(urls[:2], 1):
        meta = items[index - 1] if index - 1 < len(items) else {}
        try:
            seconds_out = float(meta.get('duration')) or None
        except (TypeError, ValueError):
            seconds_out = None
        track = Track('kie', f'{title} — вариант {index}', 'Kie (Suno)', seconds_out, 'kie', url)
        suffix = Path(urllib.parse.urlparse(url).path).suffix.casefold()
        target = Path(folder) / f'{_safe_name(title)}_kie{index}_{uuid.uuid4().hex[:6]}{suffix if suffix in AUDIO_EXT else ".mp3"}'
        client.download(url, target)
        track.local_path = str(target)
        tracks.append(track)
    return tracks
