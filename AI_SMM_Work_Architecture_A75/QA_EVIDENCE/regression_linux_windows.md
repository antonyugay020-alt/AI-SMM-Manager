# Регрессия Linux + Windows

Выпуск 1.2 = кандидат 1.2-rc12, коммит f09318cf61079971d93ff058d888cfc4a7bed4c1.

Сборка «AI SMM / Release build» #47, запуск 52284740554:
https://github.com/antonyugay020-alt/AI-SMM-Manager/actions/runs/52284740554

| Проверка | Итог |
|---|---|
| ubuntu-latest / shard 0–3 | success |
| windows-latest / shard 0–3 | success |
| Regression gate / both operating systems | success |
| Independent reviewer / offline protocol contract | success |

Выпуск 1.2 собирается тем же workflow: перед упаковкой полная регрессия (ci.yml)
проходит заново на коммите выпуска.

Выпуск 1.1.1: кандидат 1.1.1-rc4, сборка #34, запуск 51958078690 — все проверки success.
