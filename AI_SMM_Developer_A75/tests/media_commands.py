"""Stage 8: typed photo and video edit plans (decisions Q18, Q20, Q26).

The dialogue model reads the owner's whole request and returns ``media_steps``:
an ordered list of typed steps such as «remove the wire», «warmer by 20»,
«crop to 9:16».  The host validates the steps and never re-reads the wording
to change them, so a mixed request («убери провод и сделай потеплее») keeps
every part instead of opening one tool and losing the rest.

``fallback_photo_plan`` and ``fallback_video_plan`` exist only for the paths
that have no model plan (the chat button without a dialogue turn, or a model
outage).  Their result is marked ``source='keywords'`` and lists the parts of
the request it did not understand, so nothing is silently dropped.

This module is pure Python: no Qt, no NumPy, no FFmpeg calls.
"""
from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass, field

PHOTO_TOOLS = ('photo_color', 'photo_remove', 'photo_generative', 'photo_preset', 'photo_local', 'photo_hsl')
VIDEO_TOOLS = ('video_trim', 'video_crop', 'video_color', 'video_speed', 'video_subtitles', 'video_join',
               'video_generative', 'video_upscale', 'video_effect', 'video_voice', 'video_stabilize', 'video_reframe')
# 1.5: инструменты редакторов, бесплатно и на ПК. Ключи совпадают с video_effects.EFFECTS / VOICES и
# photo_grading.HSL_RANGES (проверяет тест); здесь без импорта, модуль остаётся без NumPy.
EFFECTS = ('bw', 'sepia', 'vintage', 'cinema', 'blur', 'sharpen', 'vignette', 'grain', 'glitch', 'mirror',
           'zoom_in', 'zoom_out', 'shake', 'flash_in', 'fade_in', 'fade_out')
EFFECT_NAMES = {'bw': 'чёрно-белое', 'sepia': 'сепия', 'vintage': 'винтаж', 'cinema': 'кино-полосы',
                'blur': 'размытие', 'sharpen': 'резкость', 'vignette': 'виньетка', 'grain': 'зерно',
                'glitch': 'глитч', 'mirror': 'зеркально', 'zoom_in': 'плавный наезд', 'zoom_out': 'плавный отъезд',
                'shake': 'тряска камеры', 'flash_in': 'вспышка в начале', 'fade_in': 'из чёрного',
                'fade_out': 'в чёрное в конце'}
VOICES = ('normalize', 'denoise', 'low', 'high', 'robot', 'echo', 'radio')
VOICE_NAMES = {'normalize': 'выровнять громкость', 'denoise': 'убрать шум', 'low': 'низкий голос',
               'high': 'высокий голос', 'robot': 'робот', 'echo': 'эхо', 'radio': 'телефон / рация'}
AREAS = ('sky', 'person')
AREA_NAMES = {'sky': 'небо', 'person': 'человек'}
COLOR_RANGES = ('red', 'orange', 'yellow', 'green', 'aqua', 'blue', 'purple', 'magenta')
COLOR_RANGE_NAMES = {'red': 'красные', 'orange': 'оранжевые', 'yellow': 'жёлтые', 'green': 'зелёные',
                     'aqua': 'бирюзовые', 'blue': 'синие', 'purple': 'фиолетовые', 'magenta': 'пурпурные'}
PRESETS = ('Тёплый вечер', 'Холодное утро', 'Яркая еда', 'Чистый продукт', 'Плёнка', 'Матовый', 'Пастель',
           'Тил и оранж', 'Драма', 'Винтаж', 'Ч/б контраст', 'Ч/б мягкий')
# Version 1.1 (decision Q32): paid steps on Kie.ai; the owner confirms the price first.
CLOUD_VIDEO_TOOLS = ('video_generative', 'video_upscale')
TOOLS = PHOTO_TOOLS + VIDEO_TOOLS
ASPECTS = ('9:16', '1:1', '4:5', '16:9')
ADJUSTMENTS = ('brightness', 'contrast', 'saturation', 'warmth')
RESOLUTIONS = ('1080p', '2k', '4k')
MAX_STEPS = 8

STEP_FIELDS = ('tool', 'target', 'prompt', 'brightness', 'contrast', 'saturation', 'warmth',
               'use_reference', 'start', 'end', 'aspect', 'speed', 'resolution',
               'preset', 'area', 'color_range', 'hue', 'effect', 'amount', 'voice')


@dataclass
class MediaStep:
    tool: str
    target: str = ''
    prompt: str = ''
    brightness: int = 0
    contrast: int = 0
    saturation: int = 0
    warmth: int = 0
    use_reference: bool = False
    start: float | None = None
    end: float | None = None
    aspect: str = ''
    speed: float | None = None
    resolution: str = ''
    preset: str = ''        # photo_preset: название пресета
    area: str = ''          # photo_local: sky | person
    color_range: str = ''   # photo_hsl: какие цвета (red … magenta)
    hue: int = 0            # photo_hsl: сдвиг оттенка −30…30
    effect: str = ''        # video_effect: ключ эффекта
    amount: int = 0         # video_effect / photo_preset: сила 0…100 (0 — по умолчанию); video_stabilize: 5…40
    voice: str = ''         # video_voice: ключ голосового эффекта

    @property
    def kind(self) -> str:
        return 'photo' if self.tool in PHOTO_TOOLS else 'video'

    def adjustments(self) -> dict:
        return {name: getattr(self, name) for name in ADJUSTMENTS}

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class MediaPlan:
    steps: list = field(default_factory=list)
    source: str = 'model'          # 'model' or 'keywords'
    unparsed: list = field(default_factory=list)

    def tools(self) -> list:
        return [step.tool for step in self.steps]


# --------------------------------------------------------------- schema

def step_schema() -> dict:
    """JSON schema of one step for the dialogue model."""
    adj = {'type': 'integer', 'minimum': -100, 'maximum': 100}
    return {'type': 'object', 'additionalProperties': False, 'required': ['tool'], 'properties': {
        'tool': {'type': 'string', 'enum': list(TOOLS)},
        'target': {'type': 'string', 'description': 'photo_remove: что убрать; video_join: что склеить.'},
        'prompt': {'type': 'string', 'description': 'photo_generative и video_generative: описание правки для '
                   'генеративной модели (что убрать, добавить или какой стиль), без времени.'},
        'brightness': adj, 'contrast': adj, 'saturation': adj, 'warmth': adj,
        'use_reference': {'type': 'boolean', 'description': 'Подогнать цвет под выбранный эталон.'},
        'start': {'type': ['number', 'null'], 'minimum': 0}, 'end': {'type': ['number', 'null'], 'minimum': 0},
        'aspect': {'type': 'string', 'enum': [''] + list(ASPECTS)},
        'speed': {'type': ['number', 'null'], 'minimum': 0.25, 'maximum': 4},
        'resolution': {'type': 'string', 'enum': [''] + list(RESOLUTIONS),
                       'description': 'video_upscale: итоговое разрешение, обычно 1080p.'},
        'preset': {'type': 'string', 'description': 'photo_preset: один из пресетов: ' + ', '.join(PRESETS) + '.'},
        'area': {'type': 'string', 'enum': [''] + list(AREAS),
                 'description': 'photo_local: где правка — небо или человек; сила — brightness, contrast, '
                                'saturation, warmth.'},
        'color_range': {'type': 'string', 'enum': [''] + list(COLOR_RANGES),
                        'description': 'photo_hsl: какие цвета менять; saturation, brightness (яркость цвета), hue.'},
        'hue': {'type': 'integer', 'minimum': -30, 'maximum': 30},
        'effect': {'type': 'string', 'enum': [''] + list(EFFECTS),
                   'description': 'video_effect: ' + ', '.join(k + ' — ' + v for k, v in EFFECT_NAMES.items()) + '.'},
        'amount': {'type': 'integer', 'minimum': 0, 'maximum': 100,
                   'description': 'Сила: video_effect и photo_preset 0–100 (0 — обычная), video_stabilize 5–40.'},
        'voice': {'type': 'string', 'enum': [''] + list(VOICES),
                  'description': 'video_voice: ' + ', '.join(k + ' — ' + v for k, v in VOICE_NAMES.items()) + '.'}}}


def steps_schema() -> dict:
    return {'type': 'array', 'maxItems': MAX_STEPS, 'items': step_schema(),
            'description': ('Только для image_edit и video_edit: упорядоченные шаги обработки по ВСЕЙ просьбе, '
                            'ни одной части не терять. Ползунки -100..100: «чуть» ≈10, обычно ≈20, «сильно» ≈40. '
                            'Время видео — только явно названные секунды. Для остальных действий — пустой список.')}


PROMPT_RULE = ('Для image_edit и video_edit заполни media_steps: каждая часть просьбы — отдельный шаг в порядке '
               'выполнения (например, «убери провод и сделай потеплее» — photo_remove с target «провод» и '
               'photo_color с warmth≈20). Не своди смешанную просьбу к одному инструменту. Убрать или добавить '
               'предмет в видео, сменить стиль видео — video_generative (prompt — что сделать; start и end — '
               'только явно названный отрезок, например «с 5-й по 12-ю секунду»; это не обрезка video_trim). '
               'Повысить разрешение или качество видео — video_upscale (resolution 1080p, 2k или 4k). '
               'Бесплатно на ПК (не Kie): пресет фото — photo_preset; правка только неба или человека — '
               'photo_local с area; отдельные цвета («синие насыщеннее») — photo_hsl; эффект видео (ч/б, винтаж, '
               'наезд, тряска, виньетка и т. п.) — video_effect, по шагу на эффект; голос (низкий, робот, эхо, '
               'убрать шум) — video_voice; убрать дрожание камеры — video_stabilize; вести вертикальный кадр за '
               'человеком или объектом — video_reframe (aspect 9:16). '
               'Для остальных действий media_steps — пустой список.')


# ----------------------------------------------------------- validation

def _number(value, name):
    if value is None:
        return None
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError('Некорректное значение ' + name + ' в шаге обработки')
    return float(value)


def validate_step(raw) -> MediaStep:
    if not isinstance(raw, dict) or not isinstance(raw.get('tool'), str) or raw['tool'] not in TOOLS:
        raise ValueError('Неизвестный инструмент обработки')
    extra = set(raw) - set(STEP_FIELDS)
    if extra:
        raise ValueError('Лишние поля в шаге обработки: ' + ', '.join(sorted(extra)))
    step = MediaStep(tool=raw['tool'])
    for name in ('target', 'prompt', 'aspect', 'resolution', 'preset', 'area', 'color_range', 'effect', 'voice'):
        if name in raw:
            if not isinstance(raw[name], str):
                raise ValueError('Поле ' + name + ' должно быть текстом')
            setattr(step, name, raw[name].strip())
    for name in ADJUSTMENTS:
        if name in raw:
            value = raw[name]
            if type(value) is not int or not -100 <= value <= 100:
                raise ValueError('Ползунок ' + name + ' должен быть целым от -100 до 100')
            setattr(step, name, value)
    for name, low, high in (('hue', -30, 30), ('amount', 0, 100)):
        if name in raw:
            value = raw[name]
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f'Поле {name} должно быть целым от {low} до {high}')
            setattr(step, name, value)
    if 'use_reference' in raw:
        if type(raw['use_reference']) is not bool:
            raise ValueError('use_reference должен быть true или false')
        step.use_reference = raw['use_reference']
    step.start = _number(raw.get('start'), 'start')
    step.end = _number(raw.get('end'), 'end')
    if raw.get('speed') is not None:
        speed = _number(raw['speed'], 'speed')
        if not 0.25 <= speed <= 4:
            raise ValueError('Скорость видео должна быть от 0.25 до 4')
        step.speed = speed
    step.resolution = step.resolution.casefold()
    if step.resolution and step.resolution not in RESOLUTIONS:
        raise ValueError('Неизвестное разрешение видео: ' + step.resolution)
    if step.aspect and step.aspect not in ASPECTS:
        raise ValueError('Неизвестный формат кадра: ' + step.aspect)
    tool = step.tool
    adjusted = any(step.adjustments().values())
    if tool in ('photo_color', 'video_color') and not (adjusted or step.use_reference):
        raise ValueError('Шаг цвета без изменений')
    if tool == 'photo_remove' and not step.target:
        raise ValueError('Не указано, что убрать с фото')
    if tool == 'photo_generative' and not step.prompt:
        raise ValueError('Нет описания генеративной правки')
    if tool == 'video_generative':
        if not step.prompt:
            raise ValueError('Нет описания ИИ-правки видео')
        if step.start is not None and step.end is not None and step.start >= step.end:
            raise ValueError('Начало отрезка для ИИ-правки должно быть раньше конца')
    if tool == 'video_upscale' and not step.resolution:
        step.resolution = '1080p'
    if tool == 'video_trim':
        if step.start is None and step.end is None:
            raise ValueError('Для обрезки видео не указано время')
        if step.start is not None and step.end is not None and step.start >= step.end:
            raise ValueError('Начало фрагмента должно быть раньше конца')
    if tool == 'video_crop' and not step.aspect:
        raise ValueError('Не указан формат кадра')
    if tool == 'video_speed' and step.speed is None:
        raise ValueError('Не указана скорость видео')
    if tool == 'video_join' and not step.target:
        raise ValueError('Не указано, что склеить')
    if tool == 'photo_preset':
        name = next((p for p in PRESETS if p.casefold() == step.preset.casefold().lstrip('★ ')), None)
        if not step.preset:
            raise ValueError('Не указан пресет')
        step.preset = name or step.preset     # свой пресет владельца ищет окно фото
    if tool == 'photo_local':
        if step.area not in AREAS:
            raise ValueError('Не указано, где правка: небо или человек')
        if not any(step.adjustments().values()):
            raise ValueError('Локальная правка без изменений')
    if tool == 'photo_hsl':
        if step.color_range not in COLOR_RANGES:
            raise ValueError('Не указано, какие цвета менять')
        if not (step.hue or step.saturation or step.brightness):
            raise ValueError('Правка цветов без изменений')
    if tool == 'video_effect' and step.effect not in EFFECTS:
        raise ValueError('Неизвестный эффект видео: ' + (step.effect or 'не указан'))
    if tool == 'video_voice' and step.voice not in VOICES:
        raise ValueError('Неизвестный эффект голоса: ' + (step.voice or 'не указан'))
    if tool == 'video_stabilize':
        step.amount = min(40, max(5, step.amount or 15))
    if tool == 'video_reframe' and not step.aspect:
        step.aspect = '9:16'
    return step


def validate_steps(raw, kind) -> list:
    """Validate the model's steps for ``kind`` ('photo' or 'video')."""
    if kind not in ('photo', 'video'):
        raise ValueError('Неизвестный вид медиа')
    if not isinstance(raw, list):
        raise ValueError('media_steps должен быть списком')
    if len(raw) > MAX_STEPS:
        raise ValueError('Слишком много шагов обработки')
    steps = [validate_step(item) for item in raw]
    allowed = PHOTO_TOOLS if kind == 'photo' else VIDEO_TOOLS
    wrong = [s.tool for s in steps if s.tool not in allowed]
    if wrong:
        raise ValueError('Шаги не подходят к выбранному файлу: ' + ', '.join(wrong))
    for single in ('video_trim', 'video_crop', 'video_speed', 'video_upscale', 'video_voice', 'video_stabilize',
                   'video_reframe', 'photo_preset'):
        if [s.tool for s in steps].count(single) > 1:
            raise ValueError('Шаг ' + single + ' указан дважды')
    return steps


def from_dicts(items) -> list:
    """Rebuild steps stored in a validated plan (already checked)."""
    return [validate_step(item) for item in (items or [])]


# ----------------------------------------------------------- description

def _signed(value):
    return ('+' if value > 0 else '') + str(value)


def _seconds(value):
    if value is None:
        return ''
    return (str(int(value)) if float(value).is_integer() else ('%.1f' % value).replace('.', ',')) + ' с'


def describe_step(step: MediaStep) -> str:
    names = {'brightness': 'яркость', 'contrast': 'контраст', 'saturation': 'насыщенность', 'warmth': 'теплота'}
    tool = step.tool
    if tool in ('photo_color', 'video_color'):
        parts = [names[k] + ' ' + _signed(v) for k, v in step.adjustments().items() if v]
        if step.use_reference:
            parts.insert(0, 'по эталону')
        return 'Цвет: ' + ', '.join(parts)
    if tool == 'photo_remove':
        return 'Удалить объект: ' + step.target + ' (закрасьте его кистью)'
    if tool == 'photo_generative':
        return 'ИИ-правка (Kie): ' + step.prompt
    if tool == 'video_trim':
        if step.start and step.end is not None:
            return 'Оставить фрагмент с ' + _seconds(step.start) + ' по ' + _seconds(step.end)
        if step.end is not None:
            return 'Оставить первые ' + _seconds(step.end)
        return 'Обрезать начало: первые ' + _seconds(step.start)
    if tool == 'video_crop':
        return 'Кадрировать в ' + step.aspect
    if tool == 'video_speed':
        return 'Скорость ×' + ('%g' % step.speed).replace('.', ',')
    if tool == 'video_subtitles':
        return 'Субтитры'
    if tool == 'video_join':
        return 'Склеить: ' + step.target
    if tool == 'video_generative':
        where = ''
        if step.start is not None or step.end is not None:
            where = (' (отрезок ' + (_seconds(step.start) if step.start is not None else 'с начала') + ' — '
                     + (_seconds(step.end) if step.end is not None else 'до конца') + ')')
        return 'ИИ-правка видео (Kie): ' + step.prompt + where
    if tool == 'video_upscale':
        return 'Повысить разрешение до ' + (step.resolution or '1080p').upper().replace('P', 'p') + ' (Kie)'
    if tool == 'photo_preset':
        return 'Пресет «' + step.preset + '»' + (f' на {step.amount}%' if step.amount else '')
    if tool in ('photo_local', 'photo_hsl'):
        light = {'brightness': 'яркость' if tool == 'photo_local' else 'яркость цвета', 'contrast': 'контраст',
                 'saturation': 'насыщенность', 'warmth': 'теплота'}
        parts = [light[k] + ' ' + _signed(v) for k, v in step.adjustments().items() if v]
        if tool == 'photo_hsl':
            if step.hue:
                parts.insert(0, 'оттенок ' + _signed(step.hue))
            return 'Только ' + COLOR_RANGE_NAMES.get(step.color_range, step.color_range) + ' цвета: ' + ', '.join(parts)
        return 'Только ' + AREA_NAMES.get(step.area, step.area) + ': ' + ', '.join(parts)
    if tool == 'video_effect':
        return 'Эффект: ' + EFFECT_NAMES.get(step.effect, step.effect) + (f' ({step.amount}%)' if step.amount else '')
    if tool == 'video_voice':
        return 'Голос: ' + VOICE_NAMES.get(step.voice, step.voice)
    if tool == 'video_stabilize':
        return 'Стабилизировать (сила ' + str(step.amount or 15) + ')'
    if tool == 'video_reframe':
        return 'Кадр ' + (step.aspect or '9:16') + ' следит за объектом'
    return tool


def describe_plan(steps) -> str:
    return '\n'.join(str(i) + '. ' + describe_step(s) for i, s in enumerate(steps, 1))


# ------------------------------------------------- keyword fallback (offline)

_CLAUSE = re.compile(r'\s*(?:[,;.]|\bа также\b|\bа ещё\b|\bпотом\b|\bзатем\b|\bи\s+(?=(?:сделай|сделать|убери|убрать|'
                     r'удали|удалить|сотри|добавь|добавить|замени|поменяй|обрежь|обрезать|кадрируй|ускорь|замедли|'
                     r'наложи|добавь|склей|соедини|подгони|поставь|повысь|улучши|примени|стабилизируй|следи)))\s*', re.I)
COLOR_WORDS = re.compile(r'цвет|тон(?!н)|оттен|гамм|эталон|образц|lut|лут|тепл|тёпл|холодн|ярче|светлее|темнее|'
                         r'контраст|насыщ|приглуш|сочн|баланс белого|цветокор|грейд|как на (?:фото|референс)', re.I)
REMOVE_WORDS = re.compile(r'(?<!\w)(?:убери|убрать|удали|удалить|сотри|стереть|сотрите|скрой|скрыть)(?!\w)', re.I)
GENERATIVE_WORDS = re.compile(r'(?<!\w)(?:добавь|добавить|дорисуй|нарисуй|замени|заменить|поменяй|поставь|помести|'
                              r'перенеси|стилизуй|сгенерируй|создай|переодень|преврати)(?!\w)', re.I)
REFERENCE_WORDS = re.compile(r'эталон|образц|референс', re.I)


def clauses(text: str) -> list:
    return [c.strip() for c in _CLAUSE.split(str(text or '')) if c and c.strip()]


def keyword_adjustments(text: str) -> dict:
    s = str(text or '').casefold()
    out = dict.fromkeys(ADJUSTMENTS, 0)
    if re.search(r'ярче|светлее|осветл', s):
        out['brightness'] = 15
    if re.search(r'темнее|затемн', s):
        out['brightness'] = -15
    if re.search(r'контраст', s):
        out['contrast'] = -15 if 'мягч' in s or 'меньше контраст' in s else 15
    if re.search(r'менее насыщ|приглуш', s):
        out['saturation'] = -20
    elif re.search(r'насыщ|сочн', s):
        out['saturation'] = 20
    if re.search(r'тепл|тёпл', s):
        out['warmth'] = 25
    if re.search(r'холодн', s):
        out['warmth'] = -25
    return out


def _merge_color(steps, tool, clause):
    values = keyword_adjustments(clause)
    use_ref = bool(REFERENCE_WORDS.search(clause))
    previous = steps[-1] if steps and steps[-1].tool == tool else None
    if previous is None:
        previous = MediaStep(tool=tool)
        steps.append(previous)
    for name, value in values.items():
        if value:
            setattr(previous, name, value)
    previous.use_reference = previous.use_reference or use_ref
    return bool(any(values.values()) or use_ref)


def _after_verb(clause, pattern):
    match = pattern.search(clause)
    return clause[match.end():].strip(' ,.') if match else clause


# ---- 1.5: инструменты редакторов по словам (запасной путь без модели)

def _norm(text):
    return str(text or '').casefold().replace('ё', 'е')


BW_WORDS = re.compile(r'ч\s*/\s*б|черно-?\s*бел|монохром', re.I)
_PRESET_ALIASES = {'Винтаж': r'винтаж|ретро', 'Плёнка': r'пленк', 'Пастель': r'пастел', 'Матовый': r'матов',
                   'Драма': r'драмат|драма', 'Тил и оранж': r'тил и оранж|teal', 'Яркая еда': r'ярк\w* ед',
                   'Тёплый вечер': r'теплый вечер', 'Холодное утро': r'холодное утро',
                   'Чистый продукт': r'чист\w* продукт'}
SKY_WORDS = re.compile(r'(?<!\w)неб[оаеу]\w*', re.I)
PERSON_WORDS = re.compile(r'человек|(?<!\w)лиц[оаеу](?!\w)|людей|люди|фигур|модел[ьи]|кож[аиу]', re.I)
_RANGE_WORDS = (('red', r'красн'), ('orange', r'оранж'), ('yellow', r'желт'), ('green', r'зелен'),
                ('aqua', r'бирюз'), ('blue', r'(?<!\w)син[иеяюх]\w*|голуб'), ('purple', r'фиолет'),
                ('magenta', r'пурпур|розов'))


def photo_preset_of(clause):
    s = _norm(clause)
    for name in PRESETS:
        if _norm(name) in s:
            return name
    if BW_WORDS.search(s):
        return 'Ч/б мягкий' if 'мягк' in s else 'Ч/б контраст'
    for name, pattern in _PRESET_ALIASES.items():
        if re.search(pattern, s):
            return name
    return None


def _local_photo_step(clause):
    """Небо или лицо отдельно («небо темнее», «лицо светлее») или одни цвета («синие насыщеннее»)."""
    s = _norm(clause)
    values = keyword_adjustments(clause)
    if re.search(r'синее|голубее', s):
        values['saturation'] = values['saturation'] or 20
    if not any(values.values()):
        return None
    area = 'sky' if SKY_WORDS.search(s) else 'person' if PERSON_WORDS.search(s) else ''
    if area:
        return MediaStep(tool='photo_local', area=area, **values)
    for key, pattern in _RANGE_WORDS:
        if re.search(pattern, s):
            return MediaStep(tool='photo_hsl', color_range=key, saturation=values['saturation'],
                             brightness=values['brightness'])
    return None


def _photo_15_steps(clause):
    if REMOVE_WORDS.search(clause) and re.search(r'(?<!\w)фон\w*', clause, re.I):
        return []
    found = []
    preset = photo_preset_of(clause)
    if preset:
        found.append(MediaStep(tool='photo_preset', preset=preset))
        # «лицо светлее и пресет плёнка»: слова пресета не должны стать правкой яркости
        clause = re.sub(r'пресет\w*|' + re.escape(preset), ' ', clause, flags=re.I)
    step = _local_photo_step(clause)
    return found + ([step] if step else [])


def fallback_photo_plan(text: str) -> MediaPlan:
    plan = MediaPlan(source='keywords')
    for clause in clauses(text):
        paid = photo_generative_part(clause)
        local15 = [] if paid and not photo_preset_of(clause) else _photo_15_steps(clause)
        if paid and (GENERATIVE_WORDS.search(paid) or REMOVE_WORDS.search(paid)):
            # «добавь логотип и пресет плёнка»: логотип — в Kie, пресет — на ПК
            plan.steps.append(MediaStep(tool='photo_generative', prompt=paid))
            plan.steps.extend(s for s in local15 if s.tool == 'photo_preset')
        elif local15:
            plan.steps.extend(s for s in local15 if not (s.tool == 'photo_preset'
                                                         and any(x.tool == 'photo_preset' for x in plan.steps)))
        elif paid:
            plan.steps.append(MediaStep(tool='photo_generative', prompt=paid))
        elif REMOVE_WORDS.search(clause):
            target = _after_verb(clause, REMOVE_WORDS)
            if target:
                plan.steps.append(MediaStep(tool='photo_remove', target=target))
            else:
                plan.unparsed.append(clause)
        elif COLOR_WORDS.search(clause) and _merge_color(plan.steps, 'photo_color', clause):
            pass
        else:
            plan.unparsed.append(clause)
    plan.steps = [s for s in plan.steps if s.tool != 'photo_color' or any(s.adjustments().values()) or s.use_reference]
    if not plan.steps:
        # Nothing recognised: the whole request goes to the generative editor,
        # which is where stage 7 sent an unknown photo command.
        plan.steps.append(MediaStep(tool='photo_generative', prompt=str(text or '').strip()))
        plan.unparsed = []
    return plan


_NUM = r'(\d+(?:[.,]\d+)?)'


def _seconds_value(text):
    return float(text.replace(',', '.'))


def _trim_from(clause):
    s = clause.casefold()
    m = re.search(r'(?:с|от)\s*' + _NUM + r'\s*(?:с|сек\w*)?\s*(?:по|до)\s*' + _NUM, s)
    if m:
        return MediaStep(tool='video_trim', start=_seconds_value(m.group(1)), end=_seconds_value(m.group(2)))
    m = re.search(r'(?:оставь|оставить|только)\s+первые\s+' + _NUM, s)
    if m:
        return MediaStep(tool='video_trim', start=0.0, end=_seconds_value(m.group(1)))
    m = re.search(r'(?:обрежь|обрезать|убери|удали|отрежь)\s+(?:первые\s+)?' + _NUM + r'\s*(?:с|сек)', s)
    if m and 'последн' not in s:
        return MediaStep(tool='video_trim', start=_seconds_value(m.group(1)))
    # «обрежь первую секунду», «убери первые две секунды»
    m = re.search(r'(?:обрежь|обрезать|убери|удали|отрежь)\s+перв\w*\s+(?:(' + '|'.join(_WORD_NUMBERS)
                  + r')\s+)?секунд', s)
    if m and 'последн' not in s:
        return MediaStep(tool='video_trim', start=float(_WORD_NUMBERS.get(m.group(1) or '', 1)))
    return None


_WORD_NUMBERS = {'одну': 1, 'две': 2, 'два': 2, 'три': 3, 'четыре': 4, 'пять': 5}

STYLE_WORDS = re.compile(r'стил[ьеия]|стилиз|мульт|аниме|акварел|комикс|нуар|киберпанк|ретро|винтаж', re.I)
UPSCALE_WORDS = re.compile(r'1080|(?<![\w])[24]\s*k(?![\w])|(?<!\w)[24]\s*к(?!\w)|разрешени|апскейл|upscale|'
                           r'(?:повыс|улучш)\w*\s+качеств|чётче|четче|резче', re.I)
_TRIM_TARGET = re.compile(r'^(?:перв|последн|начал|конец|конц|\d|' + '|'.join(_WORD_NUMBERS) + r')', re.I)


_EFFECT_WORDS = (('bw', r'ч\s*/\s*б|черно-?\s*бел|монохром'), ('sepia', r'сепи'),
                 ('vintage', r'винтаж|ретро|старое кино|пленк'), ('cinema', r'кино-?\s*полос|черные полосы|киношн'),
                 ('blur', r'размыт|размой|размыв'), ('sharpen', r'резкост'), ('vignette', r'виньет'),
                 ('grain', r'зерн'), ('glitch', r'глитч|глюк'), ('mirror', r'зеркал|отрази'),
                 ('zoom_in', r'наезд|приближени|(?<!\w)зум'), ('zoom_out', r'отъезд|отдалени'),
                 ('flash_in', r'вспышк'), ('fade_in', r'из черного|появлени\w* из темнот'),
                 ('fade_out', r'в черное|затемнени\w* в конце|затухани\w* в конце|уход\w* в темноту'))
_STABILIZE = re.compile(r'стабилиз|дрож|(?:убер\w*|убрать|без|сгладь\w*|уменьш\w*)\s+тряск|трясет|трясется', re.I)
_SHAKE = re.compile(r'тряск', re.I)
_VOICE_WORDS = (('denoise', r'(?:убер\w*|убрать|без|почист\w*|удали\w*)\s+(?:\w+\s+){0,3}шум|шумоподав'),
                ('normalize', r'выровн\w*\s+(?:звук|громк)|громкост\w* ровн'), ('robot', r'робот'),
                ('echo', r'(?<!\w)эхо'), ('radio', r'рация|как по телефону|телефонн\w* голос'),
                ('low', r'низк\w* голос|голос\w* ниже|басом'),
                ('high', r'высок\w* голос|голос\w* выше|пискляв|бурундук'))
_REFRAME = re.compile(r'(?:след\w*|вед\w*|вести)\s+(?:кадр\w*\s+)?за\s+|автокадр|кадр\w* за\s+'
                      r'(?:лицом|человеком|объектом)', re.I)


def video_15_steps(clause):
    """Шаги 1.5 (эффекты, голос, стабилизация, автокадр), названные в одной части просьбы."""
    s = _norm(clause)
    found = []
    if _STABILIZE.search(s):
        found.append(MediaStep(tool='video_stabilize', amount=15))
    elif _SHAKE.search(s):
        found.append(MediaStep(tool='video_effect', effect='shake'))
    for key, pattern in _EFFECT_WORDS:
        if re.search(pattern, s):
            found.append(MediaStep(tool='video_effect', effect=key))
    for key, pattern in _VOICE_WORDS:
        if re.search(pattern, s):
            found.append(MediaStep(tool='video_voice', voice=key))
            break
    if _REFRAME.search(s):
        found.append(MediaStep(tool='video_reframe', aspect='9:16'))
    return found


_FILLER = re.compile(r'(?<!\w)(?:в\s+стил\w*|стил\w*|эффект\w*|пресет\w*|голос\w*|звук\w*|кадр\w*|'
                     r'сделай|сделать|примени\w*|наложи\w*|добавь\s+эффект\w*|немного|чуть|на|в|и|с|со|'
                     r'как|у|фото|видео|ролик\w*|цвет\w*|камер\w*|в\s+начале|в\s+конце)(?!\w)', re.I)


def _clean_prompt(rest) -> str:
    """Убрать хвост из служебных слов: «добавь собаку в стиле» → «добавь собаку»."""
    words = re.sub(r'\s+', ' ', rest).strip(' ,.').split(' ')
    while words and _FILLER.fullmatch(words[-1]):
        words.pop()
    return ' '.join(words).strip(' ,.')


def _strip_words(clause, patterns) -> str:
    out = _norm(clause)
    for pattern in patterns:
        out = re.sub(r'[\w-]*(?:' + pattern + r')[\w-]*(?:\s+[\w-]+\s+в\s+конце)?', ' ', out, flags=re.I)
    return out


def _generative_rest(rest) -> bool:
    """Остаток просьбы без бесплатных эффектов всё ещё просит нарисовать что-то (есть действие и предмет)."""
    rest = re.sub(r'\s+', ' ', rest).strip(' ,.')
    verb = GENERATIVE_WORDS.search(rest)
    if verb:
        tail = _FILLER.sub(' ', rest[verb.end():]).strip(' ,.')
        if tail:
            return True
    return bool(STYLE_WORDS.search(_FILLER.sub(' ', rest).replace('стил', '')))


def video_generative_part(clause) -> str:
    """Платная часть просьбы о видео без бесплатных эффектов («добавь логотип и зерно» → «добавь логотип»);
    '' — платного в ней нет."""
    if not video_15_steps(clause):
        return clause if _is_generative_video_plain(clause) else ''
    patterns = [p for _k, p in _EFFECT_WORDS] + [p for _k, p in _VOICE_WORDS] + \
        [_STABILIZE.pattern, _SHAKE.pattern, _REFRAME.pattern]
    rest = _strip_words(clause, patterns)
    if not _generative_rest(rest) and not (REMOVE_WORDS.search(rest) and _is_generative_video_plain(rest)):
        return ''
    rest = _clean_prompt(rest)
    return rest if _is_generative_video_plain(rest) else ''


def _is_generative_video_plain(clause) -> bool:
    if GENERATIVE_WORDS.search(clause) or STYLE_WORDS.search(clause):
        return not re.search(r'субтитр|склей|соедини|ускор|замедл', clause, re.I)
    if REMOVE_WORDS.search(clause):
        target = _after_verb(clause, REMOVE_WORDS)
        return bool(target) and not _TRIM_TARGET.search(target)
    return False


def is_generative_video_clause(clause) -> bool:
    """«убери коробку», «добавь логотип», «в стиле аниме»; not «убери первые 2 секунды».

    1.5: эффекты, голос, стабилизация — на ПК; платной считается только та часть, что останется без них."""
    return bool(video_generative_part(clause))


def _generative_range(clause):
    """«с 5-й по 12-ю секунду» → (5, 12); «первые 3 секунды», «первую секунду» → (0, 3), (0, 1)."""
    s = clause.casefold()
    m = re.search(r'(?:с|от)\s*' + _NUM + r'[\w-]*\s*(?:с|сек\w*)?\s*(?:по|до)\s*' + _NUM, s)
    if m and _seconds_value(m.group(1)) < _seconds_value(m.group(2)):
        return _seconds_value(m.group(1)), _seconds_value(m.group(2))
    m = re.search(r'перв\w*\s+' + _NUM + r'\s*(?:с\b|сек)', s)
    if m and _seconds_value(m.group(1)) > 0:
        return 0.0, _seconds_value(m.group(1))
    m = re.search(r'перв\w*\s+(?:(' + '|'.join(_WORD_NUMBERS) + r')\s+)?секунд', s)
    if m:
        return 0.0, float(_WORD_NUMBERS.get(m.group(1) or '', 1))
    return None


def _generative_from(clause):
    s = clause.casefold()
    step = MediaStep(tool='video_generative', prompt=clause.strip(' ,.'))
    first = _generative_range(clause)
    if first is not None and first[0] == 0 and re.search(r'перв', s):
        step.start, step.end = first
        return step
    m = re.search(r'(?:с|от)\s*' + _NUM + r'[\w-]*\s*(?:с|сек\w*)?\s*(?:по|до)\s*' + _NUM, s)
    if m and _seconds_value(m.group(1)) < _seconds_value(m.group(2)):
        step.start, step.end = _seconds_value(m.group(1)), _seconds_value(m.group(2))
        # The model edits only the cut fragment: the time is not part of the prompt.
        cut = re.compile(r'\s*(?:с|от)\s*' + _NUM + r'[\w-]*\s*(?:с|сек\w*)?\s*(?:по|до)\s*' + _NUM
                         + r'[\w-]*\s*(?:секунд\w*|сек\.?|с\b)?', re.I)
        step.prompt = cut.sub('', step.prompt).strip(' ,.') or step.prompt
    return step


def _video_steps(clause):
    """Every video step named in one clause; a clause may name several."""
    s = clause.casefold()
    found = []
    if UPSCALE_WORDS.search(s):
        res = '4k' if re.search(r'4\s*[kк]', s) else '2k' if re.search(r'2\s*[kк]', s) else '1080p'
        found.append(MediaStep(tool='video_upscale', resolution=res))
    paid = video_generative_part(clause)
    if paid:
        # The time range belongs to the edit, it is not a trim (decision Q32).
        found.append(_generative_from(paid))
        found.extend(video_15_steps(clause))     # 1.5: «добавь логотип и зерно» — зерно на ПК
        return found
    trim = _trim_from(clause)
    if trim is not None:
        found.append(trim)
    for pattern, aspect in ((r'9\s*[:x×/]\s*16|вертикал|сторис|рилс|reels', '9:16'), (r'4\s*[:x×/]\s*5', '4:5'),
                            (r'(?<![\d:])1\s*[:x×/]\s*1(?!\d)|квадрат', '1:1'), (r'16\s*[:x×/]\s*9|горизонтал', '16:9')):
        if re.search(pattern, s):
            found.append(MediaStep(tool='video_crop', aspect=aspect))
            break
    if re.search(r'субтитр', s):
        found.append(MediaStep(tool='video_subtitles'))
    if re.search(r'склей|соедини|объедини', s):
        found.append(MediaStep(tool='video_join', target=clause))
    extra = video_15_steps(clause)
    if any(x.tool == 'video_reframe' for x in extra):
        found = [x for x in found if x.tool != 'video_crop']    # кадр 9:16 уже в автокадре
    found.extend(extra)
    times = re.search(r'в\s*' + _NUM + r'\s*раз', s)
    if re.search(r'ускор|быстрее', s):
        found.append(MediaStep(tool='video_speed', speed=min(4.0, _seconds_value(times.group(1))) if times else 2.0))
    elif re.search(r'замедл|медленнее', s):
        found.append(MediaStep(tool='video_speed', speed=max(0.25, 1 / _seconds_value(times.group(1))) if times else 0.5))
    return found


def fallback_video_plan(text: str) -> MediaPlan:
    plan = MediaPlan(source='keywords')
    for clause in clauses(text):
        found = _video_steps(clause)
        plan.steps.extend(found)
        coloured = bool(COLOR_WORDS.search(clause)) and _merge_color(plan.steps, 'video_color', clause)
        if not found and not coloured:
            plan.unparsed.append(clause)
    plan.steps = [s for s in plan.steps if s.tool != 'video_color' or any(s.adjustments().values()) or s.use_reference]
    seen = set()
    unique = []
    for step in plan.steps:  # one trim/crop/speed; later duplicates are reported, not merged
        if step.tool in ('video_trim', 'video_crop', 'video_speed', 'video_upscale', 'video_voice',
                         'video_stabilize', 'video_reframe') and step.tool in seen:
            plan.unparsed.append(describe_step(step))
            continue
        seen.add(step.tool)
        unique.append(step)
    plan.steps = unique
    return _merge_reframe(plan)


def _merge_reframe(plan):
    """«сделай вертикальным, следи за лицом»: автокадр сам обрезает кадр, отдельная обрезка не нужна."""
    reframe = next((s for s in plan.steps if s.tool == 'video_reframe'), None)
    crop = next((s for s in plan.steps if s.tool == 'video_crop'), None)
    if reframe is not None and crop is not None:
        reframe.aspect = crop.aspect or reframe.aspect
        plan.steps.remove(crop)
    return plan


def model_plan(raw, kind) -> MediaPlan | None:
    """A validated model plan, or None when the model left it empty."""
    steps = validate_steps(raw or [], kind)
    return MediaPlan(steps=steps, source='model') if steps else None


def plan_for(text, kind, raw_steps=None) -> MediaPlan:
    """Model steps when present, otherwise the marked keyword fallback."""
    plan = model_plan(raw_steps, kind) if raw_steps else None
    if plan is not None:
        if kind == 'video':
            _correct_trim(plan, text)
            _correct_generative(plan, text)
            _merge_reframe(plan)
            if not plan.steps:
                return fallback_video_plan(text)
        else:
            _correct_photo_generative(plan, text)
            if not plan.steps:
                return fallback_photo_plan(text)
        return plan
    return fallback_photo_plan(text) if kind == 'photo' else fallback_video_plan(text)


def photo_generative_part(clause) -> str:
    """Платная часть просьбы о фото без пресетов (1.5); '' — платного нет."""
    clause = str(clause or '')
    if REMOVE_WORDS.search(clause) and re.search(r'(?<!\w)фон\w*', clause, re.I):
        return clause
    if not photo_preset_of(clause):
        return clause if (GENERATIVE_WORDS.search(clause) or STYLE_WORDS.search(clause)) else ''
    rest = _strip_words(clause, [BW_WORDS.pattern] + list(_PRESET_ALIASES.values())
                        + [re.escape(_norm(p)) for p in PRESETS])
    if not _generative_rest(rest):
        return ''
    return _clean_prompt(rest)


def is_generative_photo_clause(clause) -> bool:
    """Add, replace, restyle, or remove the background: only the paid Kie editor does these."""
    return bool(photo_generative_part(clause))


def _correct_photo_generative(plan, text):
    """The photo twin of _correct_generative (code review after 1.2-rc6).

    The chat model may send «сделай потеплее и ярче» to the paid Kie editor; the owner then sees a price
    for what the free local colour tool does. A paid step stays only when the owner's words ask for it.
    """
    wanted = any(is_generative_photo_clause(c) for c in clauses(text))
    fixed = []
    for step in plan.steps:
        if step.tool != 'photo_generative':
            fixed.append(step)
            continue
        local = [x for x in fallback_photo_plan(step.prompt).steps if x.tool != 'photo_generative']
        if local and (not wanted or not is_generative_photo_clause(step.prompt)):
            for item in local:
                if item.tool == 'photo_color' and any(f.tool == 'photo_color' for f in fixed):
                    continue
                fixed.append(item)
            continue
        fixed.append(step)
    plan.steps = fixed


def _correct_generative(plan, text):
    """The owner's words decide whether a paid Kie step is wanted and on which seconds.

    Owner run 1.2-rc3: the chat model sent «сделай 9:16» to the paid video edit (Kling) instead of the
    local crop, and «первые 3 секунды … в стиле акварели» came back without the 3-second range.
    """
    generative = [c for c in clauses(text) if is_generative_video_clause(c)]
    fixed = []
    for step in plan.steps:
        if step.tool != 'video_generative':
            fixed.append(step)
            continue
        local = [s for s in fallback_video_plan(step.prompt).steps if s.tool != 'video_generative']
        if not generative or (local and not is_generative_video_clause(step.prompt)):
            # Nothing asks to add, remove or restyle (or this step is plainly a local one, like
            # «сделать вертикальным»): do it locally and for free.
            if not local:
                plan.unparsed.append(step.prompt)
            for item in local:
                if item.tool in ('video_trim', 'video_crop', 'video_speed', 'video_upscale') and \
                        any(f.tool == item.tool for f in fixed + plan.steps if f is not step):
                    continue
                fixed.append(item)
            continue
        if step.end is None:
            said = next((r for c in generative for r in [_generative_range(c)] if r is not None), None)
            if said is not None and step.start in (None, said[0]):
                step.start, step.end = said
        fixed.append(step)
    plan.steps = fixed


def _correct_trim(plan, text):
    """An explicit trim phrase in the owner's words wins over the model's trim.

    Owner run rc9: «обрежь первую секунду» came back from the model as
    start 0, end 1 («оставить первые 1 с») — the opposite of the request.
    """
    said = next((step for clause in clauses(text) if not is_generative_video_clause(clause)
                 for step in [_trim_from(clause)] if step is not None), None)
    if said is None:
        return
    for index, step in enumerate(plan.steps):
        if step.tool == 'video_trim':
            if (step.start, step.end) != (said.start, said.end):
                plan.steps[index] = said
            return
