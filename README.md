# AI SMM Manager

AI-ассистент SMM полного цикла для Windows (Python / PySide6): стратегии, планы и схемы,
контент-планы, обработка фото и видео, пакеты публикаций для Instagram, голосовой и
текстовый диалог, советы по ведению проекта.

**Статус: в разработке, цель — версия 1.0.** Решения, план из 11 этапов и критерий
готовности описаны в
[`AI_SMM_Work_Architecture_A75/PROJECT_VISION.md`](AI_SMM_Work_Architecture_A75/PROJECT_VISION.md)
(раздел «Решения декабря 2026»).

| Документ | Назначение |
|---|---|
| `AI_SMM_Work_Architecture_A75/PROJECT_VISION.md` | Продукт, решения, версии, этапы |
| `AI_SMM_Work_Architecture_A75/AGENTS.md` | Правила работы и проверки перед выдачей |
| `AI_SMM_Work_Architecture_A75/RELEASE_POLICY.md` | Критерий выпуска и доставка |
| `CLAUDE.md` | Инструкции для Claude Code и работа с графом Graphify |

## Структура

- `AI_SMM_Work_Architecture_A75/` — код приложения (точка входа `app.py`).
- `AI_SMM_Developer_A75/` — побайтные копии модулей и набор тестов.
- `ci/` — проверка дерева, регрессия по шардам, служебные скрипты CI.
- `.github/workflows/ci.yml` — обязательная регрессия на Linux и Windows.

## Разработка

```bash
pip install -r AI_SMM_Work_Architecture_A75/requirements.txt pytest
python ci/verify_tree.py
QT_QPA_PLATFORM=offscreen python ci/run_regression.py --shards 4 --index 0
```

Граф кода: `pip install graphifyy && graphify update .`, затем `graphify-out/GRAPH_REPORT.md`
или `graphify-out/graph.html`.

**Безопасность:** не коммитить API-ключи, учётные данные, персональные данные, локальные
базы SQLite и журналы с секретами.
