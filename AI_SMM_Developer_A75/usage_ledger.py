"""Учёт стоимости облачных вызовов (решение Q18: стоимость видна до запуска).

Qt-free. Prices are estimates in USD per 1M tokens (text) or per operation
(Kie media, credits converted at KIE_USD_PER_CREDIT). The ledger stays in memory
until the application calls configure_usage_ledger() with a folder inside the
user's data directory; it never stores prompts, results or keys — only
provider, model, token counts, an estimate and a short purpose label.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from threading import RLock

# USD per 1M tokens: (input, output). Source: Anthropic price list, Dec 2026.
TEXT_PRICES = {
    'anthropic/claude-opus-5-5': (4.00, 20.00),
    'anthropic/claude-sonnet-5-5': (2.00, 10.00),
    'anthropic/claude-haiku-5-5': (0.10, 0.50),
    # The same Claude models billed by Kie (kie.ai/pricing, Dec 2026; checked
    # against the credits Kie reported for real calls). A streamed reply carries
    # no credit count, so these rates price it.
    'kie/claude-opus-5-5': (1.60, 8.00),
    'kie/claude-sonnet-5-5': (0.80, 4.00),
    'kie/claude-haiku-5-5': (0.06, 0.30),
    # Backups (rc13): estimated at the closest listed rates until Kie reports credits.
    'kie/claude-sonnet-5': (0.80, 4.00),
    'kie/claude-haiku-4-5': (0.40, 2.00),
    # DeepInfra (1.1, Q30): list prices from its models API, 25.12.2026.
    'deepinfra/deepseek-ai/deepseek-v4.1-flash': (0.14, 0.42),
    'deepinfra/deepseek-ai/deepseek-v3.2': (0.26, 0.38),
    'deepinfra/qwen/qwen3.8-flash': (0.113, 0.382),
    'deepinfra/qwen/qwen4-35b-a3b': (0.06, 0.36),
}
KIE_USD_PER_CREDIT = 0.005

_LOCK = RLock()
_DIRECTORY: Path | None = None
_MEMORY: list[dict] = []


def configure_usage_ledger(directory) -> None:
    global _DIRECTORY
    with _LOCK:
        _DIRECTORY = Path(directory) if directory else None
        if _DIRECTORY is not None:
            _DIRECTORY.mkdir(parents=True, exist_ok=True)


def text_price(provider: str, model_id: str):
    return TEXT_PRICES.get(f'{provider}/{model_id}'.casefold())


def estimate_text_cost(provider, model_id, input_tokens, output_tokens) -> float | None:
    price = text_price(provider, model_id)
    if price is None:
        return None
    return round((max(0, int(input_tokens or 0)) * price[0]
                  + max(0, int(output_tokens or 0)) * price[1]) / 1_000_000, 6)


# One reviewed document (author, up to two revision rounds, ~10 Claude Haiku and ~15 DeepSeek review
# calls), measured on a real «Запуск проекта» through Kie on 27.12.2026: 4 documents, 129.6 Kie credits
# ($0.65) plus DeepInfra. The old formula priced only one author call and showed $0.22 for those four.
MEASURED_DOCUMENT_USD = {'kie': 0.17, 'anthropic': 0.42}


def estimate_document_cost(provider, documents=1) -> float:
    """Expected price of writing and reviewing `documents` texts on the current route."""
    return round(MEASURED_DOCUMENT_USD.get(provider, MEASURED_DOCUMENT_USD['anthropic']) * max(1, int(documents)), 2)


def estimate_prompt_cost(provider, model_id, prompt_chars, expected_output_tokens=2000):
    """Rough pre-call estimate: ~3 characters of Russian text per token."""
    return estimate_text_cost(provider, model_id, int(prompt_chars or 0) // 3 + 1,
                              expected_output_tokens)


def credits_to_usd(credits) -> float:
    return round(max(0.0, float(credits or 0)) * KIE_USD_PER_CREDIT, 6)


def _month_file(month: str) -> Path | None:
    return _DIRECTORY / f'usage_{month}.jsonl' if _DIRECTORY else None


def record_usage(provider, model, *, cost_usd=None, purpose='', **counts) -> dict:
    entry = {'time': time.strftime('%Y-%m-%dT%H:%M:%S'), 'provider': str(provider),
             'model': str(model), 'purpose': str(purpose)[:80],
             'cost_usd': None if cost_usd is None else round(float(cost_usd), 6)}
    for key, value in counts.items():
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            entry[key] = value
    with _LOCK:
        _MEMORY.append(entry)
        path = _month_file(entry['time'][:7])
        if path is not None:
            with path.open('a', encoding='utf-8') as stream:
                stream.write(json.dumps(entry, ensure_ascii=False) + '\n')
    return entry


def record_text_usage(provider, model_id, usage, purpose='') -> dict | None:
    if not isinstance(usage, dict) or provider not in ('anthropic', 'openai', 'kie', 'deepinfra'):
        return None
    inp = int(usage.get('input_tokens') or usage.get('prompt_tokens') or 0)
    out = int(usage.get('output_tokens') or usage.get('completion_tokens') or 0)
    credits = usage.get('credits')
    if isinstance(credits, (int, float)) and not isinstance(credits, bool):
        cost = credits_to_usd(credits)   # Kie's own count, exact
    else:
        cost = estimate_text_cost(provider, model_id, inp, out)
    return record_usage(provider, model_id, purpose=purpose, input_tokens=inp,
                        output_tokens=out, cost_usd=cost)


def entries(month: str | None = None) -> list[dict]:
    month = month or time.strftime('%Y-%m')
    with _LOCK:
        path = _month_file(month)
        if path is not None and path.exists():
            rows = []
            for line in path.read_text(encoding='utf-8').splitlines():
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
            return rows
        return [e for e in _MEMORY if e['time'].startswith(month)]


def month_total(month: str | None = None) -> dict:
    total, by_provider = 0.0, {}
    for entry in entries(month):
        cost = entry.get('cost_usd') or 0.0
        total += cost
        by_provider[entry['provider']] = round(by_provider.get(entry['provider'], 0.0) + cost, 6)
    return {'total_usd': round(total, 6), 'by_provider': by_provider}


def reset_memory_for_tests() -> None:
    with _LOCK:
        _MEMORY.clear()
