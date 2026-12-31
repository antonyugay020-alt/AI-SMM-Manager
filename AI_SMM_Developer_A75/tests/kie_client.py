"""Клиент Kie.ai для генеративных правок фото и видео (решение Q18).

Qt-free, без сторонних зависимостей. Платная задача запускается только с явно
подтверждённой оценкой стоимости (approved_usd), чтобы интерфейс всегда
показывал цену до запуска. Ключ берётся из cloud_credentials и никогда не
попадает в логи или ошибки.

Endpoints follow the public Kie.ai Market API docs (createTask / recordInfo /
file-stream-upload). Field names in responses are read tolerantly, because the
docs differ slightly between models; a live call is verified with the owner's
key at stage 7.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from provider_errors import ProviderHTTPError

API_BASE = 'https://api.kie.ai'
UPLOAD_BASE = 'https://kieai.redpandaai.co'
DONE_STATES = frozenset({'success', 'fail'})
# Estimated credits per run (1 credit ≈ $0.005). None = unknown, ask the owner.
MODEL_CREDITS = {
    'google/nano-banana-edit': 4,
    'google/nano-banana': 4,
    'ai-music-api/generate': 12,   # Suno: два варианта трека за запрос (~$0.06)
}


class KieError(RuntimeError):
    pass


class KieTaskFailed(KieError):
    def __init__(self, task_id, code='', message=''):
        self.task_id, self.code = task_id, str(code or '')
        super().__init__(f'Kie: задача {task_id} завершилась с ошибкой'
                         + (f' ({self.code})' if self.code else ''))


def estimate_credits(model: str):
    return MODEL_CREDITS.get(str(model or '').strip())


def estimate_usd(model: str):
    from usage_ledger import credits_to_usd
    credits = estimate_credits(model)
    return None if credits is None else credits_to_usd(credits)


class KieClient:
    def __init__(self, api_key=None, *, timeout=60, urlopen=None, sleep=time.sleep):
        if api_key is None:
            from cloud_credentials import get_api_key
            api_key = get_api_key('kie')
        self._key = str(api_key or '').strip()
        if not self._key:
            raise KieError('Не задан ключ Kie.ai; облачная обработка недоступна')
        self._timeout = timeout
        self._urlopen = urlopen or urllib.request.urlopen
        self._sleep = sleep

    # --- transport ---
    def _request(self, method, url, *, body=None, headers=None, stage='Kie API'):
        all_headers = {'Authorization': 'Bearer ' + self._key}
        all_headers.update(headers or {})
        req = urllib.request.Request(url, data=body, headers=all_headers, method=method)
        try:
            with self._urlopen(req, timeout=self._timeout) as response:
                payload = json.loads(response.read() or b'{}')
        except urllib.error.HTTPError as exc:
            exc.close()
            raise ProviderHTTPError(stage, exc.code) from None
        except urllib.error.URLError:
            raise ConnectionError('Kie: нет соединения с API') from None
        if not isinstance(payload, dict):
            raise KieError('Kie: неожиданный ответ API')
        code = payload.get('code')
        if code not in (None, 200, '200'):
            try:
                status = int(code)
            except (TypeError, ValueError):
                status = 500
            raise ProviderHTTPError(stage, status)
        return payload.get('data')

    def _json(self, method, path, data=None):
        body = None if data is None else json.dumps(data, ensure_ascii=False).encode('utf-8')
        return self._request(method, API_BASE + path, body=body,
                             headers={'Content-Type': 'application/json'} if body else None)

    # --- API ---
    def credits(self):
        data = self._json('GET', '/api/v1/chat/credit')
        return data if isinstance(data, (int, float)) else None

    def upload(self, path, *, upload_path='ai-smm-manager') -> str:
        """Upload a local file; Kie keeps it temporarily (about 3 days)."""
        source = Path(path)
        boundary = 'aismm' + uuid.uuid4().hex
        parts = []
        for name, value in (('uploadPath', upload_path), ('fileName', source.name)):
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode('utf-8'))
        parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                      f'filename="{source.name}"\r\nContent-Type: application/octet-stream\r\n\r\n').encode('utf-8'))
        parts.append(source.read_bytes())
        parts.append(f'\r\n--{boundary}--\r\n'.encode('utf-8'))
        data = self._request('POST', UPLOAD_BASE + '/api/file-stream-upload', body=b''.join(parts),
                             headers={'Content-Type': f'multipart/form-data; boundary={boundary}'},
                             stage='Kie upload')
        url = ''
        if isinstance(data, dict):
            url = data.get('downloadUrl') or data.get('fileUrl') or data.get('url') or ''
        if not url:
            raise KieError('Kie: загрузка файла не вернула ссылку')
        return str(url)

    def create_task(self, model, task_input, *, approved_usd, callback_url=None) -> str:
        if approved_usd is None:
            raise KieError('Платная задача Kie не запущена: стоимость не подтверждена владельцем')
        body = {'model': model, 'input': dict(task_input)}
        if callback_url:
            body['callBackUrl'] = callback_url
        data = self._json('POST', '/api/v1/jobs/createTask', body)
        task_id = data.get('taskId') if isinstance(data, dict) else None
        if not task_id:
            raise KieError('Kie: задача не создана')
        return str(task_id)

    def task_status(self, task_id) -> dict:
        data = self._json('GET', '/api/v1/jobs/recordInfo?' + urllib.parse.urlencode({'taskId': task_id}))
        if not isinstance(data, dict):
            raise KieError('Kie: нет данных о задаче')
        state = str(data.get('state') or '').casefold()
        result = data.get('resultJson')
        if isinstance(result, str) and result.strip():
            try:
                result = json.loads(result)
            except ValueError:
                result = {}
        if not isinstance(result, (dict, list)) and isinstance(data.get('response'), (dict, list)):
            result = data.get('response')   # Suno: дорожки в data.response.data[]
        urls = result.get('resultUrls') if isinstance(result, dict) else None
        return {'task_id': str(task_id), 'state': state, 'result': result if isinstance(result, (dict, list)) else {},
                'result_urls': [str(u) for u in urls or [] if u],
                'fail_code': str(data.get('failCode') or ''),
                'credits': data.get('creditsConsumed') or data.get('consumeCredits')}

    def wait(self, task_id, *, timeout=900, poll=5.0, on_state=None) -> dict:
        deadline = time.monotonic() + timeout
        while True:
            status = self.task_status(task_id)
            if on_state:
                on_state(status['state'])
            if status['state'] == 'success':
                return status
            if status['state'] == 'fail':
                raise KieTaskFailed(task_id, status['fail_code'])
            if time.monotonic() >= deadline:
                raise TimeoutError(f'Kie: задача {task_id} не завершилась за {timeout} с')
            self._sleep(poll)

    def run(self, model, task_input, *, approved_usd, purpose='', timeout=900) -> dict:
        task_id = self.create_task(model, task_input, approved_usd=approved_usd)
        status = self.wait(task_id, timeout=timeout)
        from usage_ledger import credits_to_usd, record_usage
        credits = status.get('credits')
        cost = credits_to_usd(credits) if isinstance(credits, (int, float)) else approved_usd
        record_usage('kie', model, cost_usd=cost, purpose=purpose)
        return status

    def download(self, url, destination) -> Path:
        """Save a result next to the source; never overwrite an existing file."""
        target = Path(destination)
        if target.exists():
            raise FileExistsError(f'Файл уже существует: {target.name}')
        req = urllib.request.Request(url, method='GET')
        with self._urlopen(req, timeout=self._timeout) as response:
            data = response.read()
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + '.part')
        tmp.write_bytes(data)
        tmp.replace(target)
        return target
