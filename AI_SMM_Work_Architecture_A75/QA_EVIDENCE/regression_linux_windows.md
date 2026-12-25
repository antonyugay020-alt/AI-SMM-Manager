# Регрессия Linux + Windows

Выпуск 1.1 = кандидат 1.1-rc6, коммит 2924948a59fe26c1fabdee0a336eaf9df1281a1e.

Сборка «AI SMM / Release build» #29, запуск 51788266426:
https://github.com/antonyugay020-alt/AI-SMM-Manager/actions/runs/51788266426

| Проверка | Итог |
|---|---|
| ubuntu-latest / shard 0–3 | success |
| windows-latest / shard 0–3 | success |
| Regression gate / both operating systems | success |
| Independent reviewer / offline protocol contract | success |

Выпуск 1.1 собирается тем же workflow: перед упаковкой полная регрессия (ci.yml)
проходит заново на коммите выпуска.

Выпуск 1.0: кандидат 1.0-rc18, сборка #22, запуск 51548085814 — все проверки success.
