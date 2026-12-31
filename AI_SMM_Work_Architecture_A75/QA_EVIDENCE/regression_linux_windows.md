# Регрессия Linux + Windows

## Выпуск 1.5

Выпуск 1.5 = кандидат 1.5-rc2 (коммит 5fe8317) + номер версии, описание выпуска и QA_EVIDENCE.
CI на PR 76 и 77: ubuntu и windows по 4 шарда, gate и independent reviewer — success.
Сборка 1.5-rc2: «AI SMM / Release build» #59, запуск 52987529542, success.
Выпуск 1.5 собирается тем же workflow: перед упаковкой полная регрессия проходит заново на
коммите выпуска.

## Выпуск 1.4

Выпуск 1.4 = кандидат 1.4-rc4 (коммит 6eaf1d1) + номер версии, описание выпуска и QA_EVIDENCE.
CI на PR 70–73: ubuntu и windows по 4 шарда, gate и independent reviewer — success.
Сборка 1.4-rc4: «AI SMM / Release build» #55, запуск 52376561911, success.
Выпуск 1.4 собирается тем же workflow: перед упаковкой полная регрессия проходит заново на
коммите выпуска.

## Выпуск 1.3


Выпуск 1.3 = кандидат 1.3-rc3 (коммит 105c0d4) + номер версии, описание выпуска и QA_EVIDENCE.
CI на PR 66, 67 и 68: ubuntu и windows по 4 шарда, gate и independent reviewer — success.
Сборка 1.3-rc2: «AI SMM / Release build» #50, запуск 52344214778, success.
Выпуск 1.3 собирается тем же workflow: перед упаковкой полная регрессия проходит заново на
коммите выпуска.

## Выпуск 1.2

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
