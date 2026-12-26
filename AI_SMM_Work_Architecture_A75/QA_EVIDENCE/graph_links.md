# Проверка связей по графу Graphify

Выпуск 1.1.1. Дата: 26.12.2026. Граф собран локально (`graphify update .`, только AST).

- `graphify cycles`: «No circular import dependencies detected» — циклов импорта нет.
- Перед каждым кандидатом 1.1.1-rc1…rc4 для изменённых символов проверены вызывающие
  (`graphify callers`), включая `execute_project_control`, `card_gate`, `claude_credentials`,
  `cloud_generate`, `honest_reply`, `store_ai`, `append_chat`.
- Проверены все 16 операций диалога и их обработка в `_apply_dialogue_finished`: каждая либо
  выполняет действие, либо отвечает владельцу. Шаги автотеста `chat_actions` и
  `document_buttons` проверяют действия по базе данных.
- Известных дефектов во взаимодействиях нет: автотест владельца 1.1.1-rc4 — 20/20.

Выпуск 1.1 (25.12.2026): та же проверка на кандидатах 1.1-rc1…rc6, циклов нет.
