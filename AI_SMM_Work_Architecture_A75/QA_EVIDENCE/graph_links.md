# Проверка связей по графу Graphify

Выпуск 1.1. Дата: 25.12.2026. Граф собран локально (`graphify update .`, только AST).

- `graphify cycles`: «No circular import dependencies detected» — циклов импорта нет.
- Перед каждым кандидатом 1.1-rc1…rc6 для изменённых символов проверены вызывающие
  (`graphify callers`), включая `call_text`, `run_plan`, `generative_edit`, `upscale`,
  `tables`, `Transcriber.load`, `_decode_response_contract`.
- Известных дефектов во взаимодействиях нет: автотест владельца 1.1-rc6 прошёл все шаги
  сквозного сценария (документы → фото и видео → публикации → голос → перезапуск).

Выпуск 1.0 (24.12.2026): та же проверка на кандидатах rc13–rc18, циклов нет.
