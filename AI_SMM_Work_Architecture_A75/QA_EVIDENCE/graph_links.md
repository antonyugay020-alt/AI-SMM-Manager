# Проверка связей по графу Graphify

Выпуск 1.2. Дата: 28.12.2026. Граф собран локально (`graphify update .`, только AST).

- `graphify cycles`: «No circular import dependencies detected» — циклов импорта нет.
- Перед каждым кандидатом 1.2-rc1…rc12 для изменённых символов проверены вызывающие
  (`graphify callers`), включая `understand_dialogue`, `worker_budget`, `video_done`,
  `add_music`, `render`, `names_one_document`, `save_task_without_model`.
- Полная проверка кода 28.12.2026 (весь код, изменённый после 1.1.1): 9 найденных ошибок
  исправлены в 1.2-rc12, к каждой есть воспроизводящий тест (test_v12_rc12_review_fixes.py).
- Известных дефектов во взаимодействиях нет: автотест владельца 1.2-rc12 — 22/22.

Выпуск 1.1.1 (26.12.2026): та же проверка на кандидатах 1.1.1-rc1…rc4, циклов нет.
