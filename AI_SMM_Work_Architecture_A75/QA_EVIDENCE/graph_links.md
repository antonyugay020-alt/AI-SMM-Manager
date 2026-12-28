# Проверка связей по графу Graphify

## 1.3 (28.12.2026)

`graphify cycles`: циклов импорта нет. Вызывающие изменённых символов проверены:
`intake.scan`, `ocr_items` (project_panel), `urgent_items` и `_posts` (project_advisor),
`confirm_cloud` (video_edit_worker), `card_gate` (app.py), `read_posts`/`plan_posts`
(publication_panel, document_views, project_panel, owner_self_test), `set_hashtags`
(publication_panel), `content_posts` (document_views). Новые модули task_chain.py,
legacy_formats.py, ocr_reader.py и self_test_fixtures.py есть в REQUIRED_FILES release_guard.py.


Выпуск 1.2. Дата: 28.12.2026. Граф собран локально (`graphify update .`, только AST).

- `graphify cycles`: «No circular import dependencies detected» — циклов импорта нет.
- Перед каждым кандидатом 1.2-rc1…rc12 для изменённых символов проверены вызывающие
  (`graphify callers`), включая `understand_dialogue`, `worker_budget`, `video_done`,
  `add_music`, `render`, `names_one_document`, `save_task_without_model`.
- Полная проверка кода 28.12.2026 (весь код, изменённый после 1.1.1): 9 найденных ошибок
  исправлены в 1.2-rc12, к каждой есть воспроизводящий тест (test_v12_rc12_review_fixes.py).
- Известных дефектов во взаимодействиях нет: автотест владельца 1.2-rc12 — 22/22.

Выпуск 1.1.1 (26.12.2026): та же проверка на кандидатах 1.1.1-rc1…rc4, циклов нет.
