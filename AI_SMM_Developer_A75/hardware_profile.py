"""Read-only hardware inventory and conservative execution guidance.
Never installs drivers, loads models, or silently changes image quality.
"""
import os
import shutil
import subprocess


def _run(command):
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0
    try:
        p = subprocess.run(command, capture_output=True, text=True, timeout=7,
                           creationflags=flags, encoding='utf-8', errors='replace')
        return p.stdout.strip() if p.returncode == 0 else ''
    except (OSError, subprocess.TimeoutExpired):
        return ''


def _ram_mb():
    if os.name == 'nt':
        try:
            import ctypes
            class Mem(ctypes.Structure):
                _fields_ = [('length', ctypes.c_ulong), ('load', ctypes.c_ulong),
                            ('total', ctypes.c_ulonglong), ('available', ctypes.c_ulonglong),
                            ('page_total', ctypes.c_ulonglong), ('page_available', ctypes.c_ulonglong),
                            ('virtual_total', ctypes.c_ulonglong), ('virtual_available', ctypes.c_ulonglong),
                            ('extended', ctypes.c_ulonglong)]
            mem = Mem()
            mem.length = ctypes.sizeof(mem)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
                return mem.total // 1048576, mem.available // 1048576
        except (OSError, AttributeError, ValueError):
            pass
    try:
        pages = os.sysconf('SC_PHYS_PAGES')
        free = os.sysconf('SC_AVPHYS_PAGES')
        size = os.sysconf('SC_PAGE_SIZE')
        return pages * size // 1048576, free * size // 1048576
    except (OSError, AttributeError, ValueError):
        return None, None


def detect_hardware():
    total_ram, free_ram = _ram_mb()
    result = {
        'gpu': None, 'vram_mb': None, 'vram_free_mb': None, 'cuda_driver': None,
        'gpus': [], 'ram_mb': total_ram, 'ram_free_mb': free_ram,
        'cpu_cores': os.cpu_count(), 'gpu_detected': False,
        'local_large_image_model_recommended': False,
        'cuda_available_in_app': None, 'guidance': []
    }
    smi = shutil.which('nvidia-smi')
    if smi:
        output = _run([smi, '--query-gpu=name,memory.total,memory.free,driver_version',
                       '--format=csv,noheader,nounits'])
        for line in output.splitlines():
            parts = [x.strip() for x in line.split(',')]
            if len(parts) != 4:
                continue
            try:
                name, total, free, driver = parts
                result['gpus'].append({'name': name, 'vram_mb': int(total),
                                       'vram_free_mb': int(free), 'driver': driver})
            except ValueError:
                continue
    if result['gpus']:
        # Pick the device with most *currently free* memory, not merely largest total.
        best = max(result['gpus'], key=lambda gpu: gpu['vram_free_mb'])
        result.update(gpu=best['name'], vram_mb=best['vram_mb'],
                      vram_free_mb=best['vram_free_mb'], cuda_driver=best['driver'],
                      gpu_detected=True)
    # Do not import torch: this probe must remain cheap and safe on machines without it.
    free = result['vram_free_mb']
    if free is None:
        result['guidance'].append('NVIDIA GPU не обнаружен. Локальные CUDA-задачи недоступны; проверьте CPU/облачные варианты.')
    elif free < 4500:
        result['guidance'].append('Мало свободной VRAM: избегайте загрузки тяжёлых моделей; освободите GPU-память.')
    elif free < 10000:
        result['guidance'].append('8–11 ГБ класс: квантованные языковые модели; тяжёлая графика только с выгрузкой в RAM или другим движком.')
    else:
        result['guidance'].append('Более 10 ГБ свободной VRAM: можно тестировать дополнительные локальные режимы с контролем памяти.')
    if free_ram is not None and free_ram < 10000:
        result['guidance'].append('Свободной RAM менее 10 ГБ: тяжёлая CPU-offload обработка может быть нестабильной.')
    result['guidance'].append('Качество изображения автоматически не снижается. Режим обработки выбирает пользователь.')
    result['local_large_image_model_recommended'] = bool(free and free >= 24000)
    return result


# --- Профили оборудования (решение Q27) ---------------------------------
# Код не переписывается при смене видеокарты: при запуске выбирается профиль
# по объёму видеопамяти. AI_SMM_VRAM_LIMIT_MB ограничивает видимую VRAM,
# например 8192 на RTX 3080 Ti имитирует RTX 2080 SUPER.

PROFILES = {
    'cpu': {'title': 'Без NVIDIA GPU', 'local_text_model': 'qwen3:4b',
            'whisper_model': 'small', 'whisper_device': 'cpu',
            'local_inpaint': 'cpu', 'local_image_edit': False,
            'video_encoder': 'libx264', 'max_heavy_models': 1},
    'vram8': {'title': '8–11 ГБ VRAM (например RTX 2080 SUPER)', 'local_text_model': 'qwen3:8b',
              'whisper_model': 'medium', 'whisper_device': 'cuda',
              'local_inpaint': 'cuda', 'local_image_edit': False,
              'video_encoder': 'h264_nvenc', 'max_heavy_models': 1},
    'vram12': {'title': '12–23 ГБ VRAM (например RTX 3080 Ti, 4070 Ti)', 'local_text_model': 'qwen3:14b',
               'whisper_model': 'large-v3-turbo', 'whisper_device': 'cuda',
               'local_inpaint': 'cuda', 'local_image_edit': 'offload',
               'video_encoder': 'h264_nvenc', 'max_heavy_models': 1},
    'vram24': {'title': '24 ГБ VRAM и больше (например RTX 4090, 5090)', 'local_text_model': 'qwen3:32b',
               'whisper_model': 'large-v3', 'whisper_device': 'cuda',
               'local_inpaint': 'cuda', 'local_image_edit': True,
               'video_encoder': 'h264_nvenc', 'max_heavy_models': 2},
}


def _int_or_none(value):
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def select_profile(hardware=None, *, vram_limit_mb=None, override=None, environ=None):
    """Return the execution profile for this machine.

    override: a key of PROFILES chosen by the owner in settings.
    vram_limit_mb / AI_SMM_VRAM_LIMIT_MB: cap the visible VRAM (8 GB emulation).
    """
    env = os.environ if environ is None else environ
    hw = detect_hardware() if hardware is None else hardware
    total = _int_or_none(hw.get('vram_mb')) if hw.get('gpu_detected') else None
    limit = _int_or_none(vram_limit_mb) or _int_or_none(env.get('AI_SMM_VRAM_LIMIT_MB'))
    effective = min(total, limit) if total and limit else total
    if override is None:
        override = str(env.get('AI_SMM_HARDWARE_PROFILE', '') or '').strip() or None
    if override is not None and override not in PROFILES:
        raise ValueError('Неизвестный профиль оборудования: ' + str(override))
    if override:
        key = override
    elif not effective:
        key = 'cpu'
    elif effective < 11500:
        key = 'vram8'
    elif effective < 23500:
        key = 'vram12'
    else:
        key = 'vram24'
    profile = dict(PROFILES[key])
    profile.update(key=key, gpu=hw.get('gpu'), vram_mb=total, effective_vram_mb=effective,
                   vram_limited=bool(limit and total and limit < total),
                   manual=bool(override))
    return profile


def describe_profile(profile):
    lines = [f"Профиль оборудования: {profile['title']}"
             + (' (выбран вручную)' if profile.get('manual') else '')]
    if profile.get('vram_limited'):
        lines.append(f"Режим ограничения VRAM: используется {profile['effective_vram_mb']} МБ "
                     f"из {profile['vram_mb']} МБ")
    lines.append(f"Локальная текстовая модель: {profile['local_text_model']}; "
                 f"распознавание речи: Whisper {profile['whisper_model']} ({profile['whisper_device']})")
    edit = profile['local_image_edit']
    lines.append('Локальное генеративное редактирование фото: '
                 + ('да' if edit is True else 'с выгрузкой в RAM' if edit == 'offload' else 'нет, через облако'))
    return lines
