# Проверка связей по графу Graphify

## 1.5 (31.12.2026)

`graphify cycles`: циклов импорта нет (цикл video_tools ↔ video_render устранён переносом
piecewise в video_effects). Вызывающие изменённых символов проверены: `apply_locals` и
`local_mask` (photo_manual.grade, photo_grading_ui), `geometry` и `build_job` (video_tools.run_plan,
video_edit_worker), `plan_for` и `fallback_video_plan` (media_commands, video_edit_worker),
`save_version` (photo_panel, owner_self_test; кнопка подключена явно), `task_status` (KieClient.wait,
music_search.generate), `send_message` (маршрут музыки до AI-диалога, ход закрывается в базе).
Новые модули photo_grading.py, photo_grading_ui.py, video_effects.py, video_effects_ui.py,
music_search.py, music_search_ui.py есть в REQUIRED_FILES release_guard.py.

## 1.4 (29.12.2026)

`graphify cycles`: циклов импорта нет. Вызывающие изменённых символов проверены:
`route_instruction` (app.route_photo_tools), `run_kie` и `save_version` (photo_panel,
owner_self_test; кнопки подключены явно), `scan` и `ocr_items` (project_panel),
`classify_document` и `classify_with_model` (project_intake, project_panel), `suggest` и
`file_date` (media_pick, publication_panel), `document_folder` (app.export_document_files),
`save_project_result` (photo_panel). Новые модули media_pick.py и document_kinds.py есть в
REQUIRED_FILES release_guard.py. Список разделов собран в document_kinds.py и используется
всеми местами, где раньше был вписан вручную.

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
