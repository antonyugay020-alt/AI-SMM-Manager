# Проверка связей по графу Graphify

Дата: 24.12.2026. Граф собран локально (`graphify update .`, только AST).

- `graphify cycles`: «No circular import dependencies detected» — циклов импорта нет.
- Перед каждым кандидатом rc13–rc18 для изменённых символов проверены вызывающие
  (`graphify callers`), включая `call_text`, `_kie_backup_model`, `default_central_model`,
  `queue_document_completion`, `_decode_response_contract`, `anthropic_max_tokens`.
- Известных дефектов во взаимодействиях нет: автотест владельца rc18 прошёл все шаги
  сквозного сценария (документы → медиа → публикации → перезапуск).
