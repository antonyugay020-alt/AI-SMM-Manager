# Регрессия Linux + Windows

Кандидат 1.0-rc18, коммит 78773a3a11a8473710daeb598e839a99342b71fe.

Сборка «AI SMM / Release build» #22, запуск 51548085814:
https://github.com/antonyugay020-alt/AI-SMM-Manager/actions/runs/51548085814

| Проверка | Итог |
|---|---|
| ubuntu-latest / shard 0–3 | success |
| windows-latest / shard 0–3 | success |
| Regression gate / both operating systems | success |
| Independent reviewer / offline protocol contract | success |

Выпуск 1.0 собирается тем же workflow: перед упаковкой полная регрессия (ci.yml)
проходит заново на коммите выпуска.
