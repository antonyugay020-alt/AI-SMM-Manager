# AI SMM Manager — инструкции для Claude Code

Windows-приложение на Python / PySide6: AI-ассистент SMM полного цикла.

- **Действующие решения:** `AI_SMM_Work_Architecture_A75/PROJECT_VISION.md`, раздел
  «Решения декабря 2026». Он главнее более старых заметок в том же файле.
- **Правила работы и выпуска:** `AI_SMM_Work_Architecture_A75/AGENTS.md` и `RELEASE_POLICY.md`.
- **Код приложения** лежит в `AI_SMM_Work_Architecture_A75/`. Каждый `.py` оттуда должен
  побайтно совпадать с копиями в `AI_SMM_Developer_A75/` и `AI_SMM_Developer_A75/tests/`.
  Это проверяет `python ci/verify_tree.py`. После правки модуля скопируйте его в обе копии.
- **Тесты:** `QT_QPA_PLATFORM=offscreen python ci/run_regression.py --shards 4 --index N`
  для N = 0…3.
- **Новый код** пишите в отдельных модулях, а `app.py` (класс `Studio`) не раздувайте:
  подключайте в нём новые панели и сервисы, а логику держите снаружи.
- Изменения вносятся через ветку и PR. Пушить в `main` напрямую нельзя.

## graphify

Для проекта строится граф знаний в `graphify-out/` (сам граф в git не хранится). Если его
нет, соберите: `pip install graphifyy && graphify update .`. Сборка идёт локально, без
обращения к API. `.graphifyignore` исключает зеркальные копии модулей, поэтому каждый
модуль попадает в граф один раз.

Rules:
- When graphify-out/graph.json exists, use the graph before your first grep, search or source-file read for a codebase question, and put this rule in every subagent prompt that explores code. For a precise structural lookup, run a terse `file:line` command — `graphify def NAME`, `graphify callers NAME` / `graphify callees NAME` (add `--depth 3` for callers of callers), `graphify chain FROM TO`, `graphify importers FILE`, `graphify tests NAME`, or `graphify outline FILE`; `callers` already cross-checks with rg, so do not grep again to confirm. Use `graphify query "<question>"` for a broad question about how a feature spans files. Read raw files only for the lines these commands point to. Use `graphify path "<A>" "<B>"` for relationships and `graphify explain "<concept>"` for focused concepts. When the answer is under a Markdown heading, `graphify section "<heading>"` prints that section's text, so the .md need not be opened. These return a scoped subgraph, usually much smaller than GRAPH_REPORT.md or raw grep output.
- If graphify-out/wiki/index.md exists, use it for broad navigation instead of raw source browsing.
- Read graphify-out/GRAPH_REPORT.md only for broad architecture review or when query/path/explain do not surface enough context.
- After modifying code, run `graphify update .` to keep the graph current (AST-only, no API cost).
- Before each delivery (Rule №1 in AGENTS.md), use `graphify callers` / `graphify affected` on every changed symbol to find the callers and dependents that must be re-checked, and `graphify cycles` to confirm no import cycle was introduced.
