# Регрессия Linux + Windows

Выпуск 1.1.1 = кандидат 1.1.1-rc4, коммит 39c6ea4f3822e38af254910b716917ab2f6e41d4.

Сборка «AI SMM / Release build» #34, запуск 51958078690:
https://github.com/antonyugay020-alt/AI-SMM-Manager/actions/runs/51958078690

| Проверка | Итог |
|---|---|
| ubuntu-latest / shard 0–3 | success |
| windows-latest / shard 0–3 | success |
| Regression gate / both operating systems | success |
| Independent reviewer / offline protocol contract | success |

Выпуск 1.1.1 собирается тем же workflow: перед упаковкой полная регрессия (ci.yml)
проходит заново на коммите выпуска.

Выпуск 1.1: кандидат 1.1-rc6, сборка #29, запуск 51788266426 — все проверки success.
