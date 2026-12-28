# AI SMM Manager — стратегия продукта (обязательный ориентир)

Статус: утверждено пользователем, 17 октября 2026. Этот документ — источник требований для последующих изменений. Не заменять его узкими планами по отдельным функциям.

## Решения декабря 2026 (действующие, главнее записей ниже)

Утверждены владельцем 17 декабря 2026 года после интервью Grill Me по графу кода Graphify.
Если записи ниже (Stage 37–75, A52–A75, R38–R42) противоречат этому разделу, действует
этот раздел. Неизменяемые правила 0–10 выше остаются в силе.

### Продукт

AI SMM Manager — полноценный AI-помощник, собеседник и исполнитель полного цикла SMM:
от стратегии нового проекта или приёма проекта, который уже ведётся, до готовых
к публикации материалов для Instagram и дальнейшего ведения.

### Версии

| Версия | Содержание |
|---|---|
| **1.0 «Ассистент полного цикла»** | Текстовый и голосовой диалог; выделение заданий и пожеланий из разговора; поиск в сети и советы; связанные документы и несколько видов каждого документа; советы и напоминания по проекту; приём проекта, который уже ведётся; стратегия → планы и схемы → контент-план → обработка фото и видео → пакет для публикации |
| **1.1 «Продвинутое видео»** | Удаление и добавление объектов в видео, смена стилистики видео нейросетями (модели выбираются после сравнения на реальных материалах) |
| **1.2 «Instagram API»** | Автоматическое отслеживание постов и статистики плюс автопубликация через Instagram Graph API (одна настройка Meta на оба) |

### Критерий готовности 1.0 (заменяет 10/10 Windows E2E)

1. Зелёная автоматическая регрессия на Linux и Windows (`.github/workflows/ci.yml`).
2. Владелец на своём ПК (RTX 2080 SUPER 8 ГБ) без ошибок проходит чек-лист:
   создать проект → стратегия (открыть, изменить, сохранить) → план с блок-схемой →
   контент-план на неделю с подписями и хэштегами → обработка фото и видео →
   привязка медиа к постам → сборка пакета и открытие `index.html` →
   перезапуск программы, всё на месте.
3. «Задачи» и «Аналитика» работают как есть, но 1.0 не блокируют.

### Решения по пунктам (Q1–Q27)

| № | Тема | Решение |
|---|---|---|
| Q1 | Готовность | Критерий выше; требование 10 чистых Windows E2E подряд снято |
| Q2 | Публикация | В 1.0 готовый пакет и ручная публикация; API в 1.2 |
| Q3 | Процесс | Ветки и PR; обязательна регрессия Linux + Windows; внешние ИИ-ревьюеры необязательны |
| Q4 | Проверка | Чек-лист владельца на его ПК после каждой промежуточной сборки |
| Q5 | Модели | Облачный автор по желанию, локальная Ollama — запасной и офлайн-режим |
| Q6 | Пакет | Папка `ГГГГ-ММ-ДД_формат_тема/` на пост: медиа и `caption.txt` (подпись, CTA, хэштеги); общий `index.html` с превью и копированием текста |
| Q7 | Пост ↔ медиа | Привязывает человек; программа подсказывает файлы по посту, формату и дате; посты без медиа показываются явно |
| Q8 | Хэштеги | Отдельное поле `hashtags`; фирменный набор в настройках проекта плюс 5–10 подобранных ИИ; не больше 30, без повторов |
| Q9 | Проверка 1.0 | Основной путь плюс «Планы и схемы» (план с блок-схемой) |
| Q10 | Автор | Claude Sonnet 5.5 (`claude-sonnet-5-5`); согласие на отправку данных проекта в облако спрашивается по каждому проекту; без ключа или сети — локальная модель с пометкой |
| Q11 | Проверка текстов | Claude Haiku 5.5 (`claude-haiku-5-5`) и второй независимый проверяющий: через Kie — GPT 6.2 Sol (`kie/gpt-6-2-sol`, Q29), напрямую — Claude Opus 5.5 (`claude-opus-5-5`) (решение владельца 17.12.2026: шлюз приёмки требует двух семейств моделей) в отдельном контексте плюс детерминированные проверки; не больше 2 кругов правок, остаток замечаний показывается человеку: документ сохраняется с плашкой «⚠ Замечания проверки» и кнопкой «Доработать», «Запуск проекта» продолжается (уточнение владельца 21.12.2026, rc6); локальная панель только офлайн, тоже 2 круга |
| Q12 | Правила | `AGENTS.md`, `RELEASE_POLICY.md`, `CURRENT_VERIFICATION_STATUS.json` переписаны под эти решения; история в git |
| Q13 | Доставка | ZIP в GitHub Releases после зелёных тестов; каждая версия ставится в отдельную папку; данные в `Документы\AI SMM Studio` не затрагиваются |
| Q14 | Ключи | Диспетчер учётных данных Windows (`keyring`); ввод один раз, кнопка «Удалить ключ» |
| Q15 | `app.py` | Новый код пишется в отдельных модулях; `app.py` меняется только по задаче; большой рефакторинг после 1.0 |
| Q16 | Порядок (первая версия) | Заменён решением Q26 |
| Q17 | Версии | 1.0 / 1.1 / 1.2, как в таблице выше |
| Q18 | Набор моделей | Таблица «Модели по ролям» ниже |
| Q19 | Голос | Кнопка или F9 (нажал — говоришь — отпустил) и режим «Разговор» с ответами голосом и возможностью перебить; речь распознаётся локально, аудио не отправляется; все реплики сохраняются текстом |
| Q20 | Задания из речи | Карточка «нашёл N заданий и M требований» → [Выполнить всё] [Изменить] [Только в Задачи]; требования сохраняются в правилах проекта; без подтверждения ничего платного не запускается; простые бесплатные действия без подтверждения |
| Q21 | Связанные документы | Цепочка стратегия → план → контент-план → посты → медиа и пакет; изменение источника помечает зависимые документы устаревшими; ассистент предлагает правки «было → стало», человек принимает выборочно; принятое и опубликованное молча не меняется; версии и откат |
| Q22 | Советы | Панель «Что дальше» на главной (3–5 советов, [Сделать] [Позже] [Не напоминать]); срочное — уведомлением Windows из трея; краткая сводка при запуске; сроки считаются локально, советы по содержанию — Claude раз в день или по кнопке |
| Q23 | Приём проекта | Мастер «Принять проект»: папки и файлы, архив Instagram («Скачать информацию»), ссылки (через поиск в сети), рассказ голосом или текстом → отчёт с раскладкой, пробелами и планом; оригиналы не меняются, ничего не удаляется |
| Q24 | Результаты публикаций | Кнопка «Опубликовано» в пакете и в разделе; через 3–7 дней напоминание внести цифры (форма или скриншот, распознаёт Claude); повторная загрузка архива Instagram сопоставляет посты |
| Q24б | Автоотслеживание | По желанию, вместе с автопубликацией в 1.2 |
| Q25 | Виды документов | Таблица «Виды документов» ниже; все виды — одни данные, правка видна везде; экспорт в PDF, таблиц ещё и в Excel |
| Q26 | Порядок работ | Таблица «Этапы 1.0» ниже |
| Q27 | Оборудование | Профиль по объёму VRAM определяется при запуске (8 / 12–16 / 24+ ГБ), есть ручной выбор и выбор «локально/облако» по каждой задаче; при смене видеокарты код не переписывается; разработка на RTX 3080 Ti с режимом «ограничить 8 ГБ», финальная проверка на RTX 2080 SUPER |
| Q28 | Запуск проекта (rc2, по замечанию владельца 20.12.2026) | Ассистент сам предлагает стартовый комплект: сразу после создания проекта, по фразе «запусти ведение проекта» или из «Что дальше». Карточка: стратегия → план запуска с блок-схемой → контент-план на неделю → задачи на съёмки с раскадровкой, общие пожелания, оценка стоимости. После «Выполнить всё» документы делаются по очереди обычным путём чата (та же проверка качества, связи Q21); при уточняющем вопросе запуск ждёт ответа, при ошибке останавливается и сохраняет оставшиеся шаги в «Задачи»; «останови запуск» прерывает |
| Q29 | Claude через Kie (rc5, решение владельца 21.12.2026) | При сохранённом ключе Kie Claude вызывается через Kie.ai (`https://api.kie.ai/claude`, тот же формат Anthropic Messages, ~2,5× дешевле); ключ Anthropic — запасной путь (`AI_SMM_CLAUDE_ROUTE=direct` выбирает его явно). Все вызовы Claude идут потоком: без него Kie обрывает ответ дольше ~60 с (HTTP 500). Второй проверяющий и короткие задачи (хэштеги) — GPT 6.2 Sol через Kie. Gemini 3.8 Flash (503), Grok 4.7 (медленно) и Kimi K3 (дорого) по замерам 21.12.2026 не используются |
| Q30 | Поставщики моделей для 1.1 (решение владельца 21.12.2026) | Kie остаётся основным: Claude, второй проверяющий текстов, правка фото моделями (~$0,02 за картинку). В 1.1 в «Ключах API и расходах» появляется выбор поставщика по каждой задаче, с оценкой цены перед запуском, как сейчас. Подключаются: **fal.ai** — правка готового видео моделями (Kling O3 Edit, ~$0,13–0,17 за секунду; стиль, удаление и добавление объектов) и запасная правка фото (Qwen Image Edit, FLUX Kontext); **DeepInfra** — дешёвый второй проверяющий текстов другого семейства (DeepSeek / Qwen, от ~$0,1 за 1 млн токенов), простые задачи (хэштеги, черновики подписей, разбор файлов) и облачная замена локальной qwen3:8b; **Runware** — увеличение видео до 1080p (Topaz, ~$0,04 за секунду) и запасной поставщик. Цены взяты из поиска 21.12.2026 и сверяются перед подключением; выбор моделей для видео — после сравнения на реальных материалах владельца. Ключи вводятся только в программе (диспетчер учётных данных Windows) |
| Q31 | Локальный режим без второго рецензента (решение владельца, 21.12.2026) | Если на ПК нет второй квалифицированной локальной модели другого семейства, черновик локальной модели сохраняется с плашкой «⚠ Не проверено независимым редактором» и кнопкой «Доработать по замечаниям». Документ не считается проверенным. Облачные авторы по-прежнему требуют двух проверяющих. |
| Q32 | План 1.1: сначала экономия (решение владельца 25.12.2026) | Порядок 1.1: экономия и скорость, затем видео (fal.ai, Runware). DeepInfra: второй проверяющий текстов вместо GPT 6.2 Sol и короткие задачи — DeepSeek V4.1 Flash (`deepinfra/deepseek-ai/DeepSeek-V4.1-Flash`), выбран по замерам 25.12.2026 (квалификация проверяющего 3/3, все подложенные нарушения в реальном контент-плане найдены, ~1 с, $0,14 / $0,42 за 1 млн токенов); запасной путь — GPT 6.2 Sol через Kie. Claude Haiku 5.5 остаётся первым проверяющим. «Запуск проекта» ускоряется параллельной проверкой: облачные проверяющие обрабатывают до 4 пакетов утверждений и независимые критерии одновременно, локальные — по одному запросу |
| Q33 | Видео в 1.1 целиком на Kie (решение владельца 25.12.2026) | fal.ai и Runware не подключаются: всё нужное есть на Kie, где уже есть ключ и счёт, и там дешевле. ИИ-правка видео (убрать или добавить предмет, сменить стиль) — Kling 3.0 Omni Transformation (`kling-3.0-omni/transformation`, 22,7 кредита/с при 720p, 30,2 при 1080p); запасная — Wan 2.7 Video Edit (`wan/2-7-videoedit`, 16/24 кредита/с) для отрезка до 10 с. Повышение разрешения — Kie Video Upscale (`video/upscale`, 1,5/3/6 кредита/с для 1080p/2K/4K). Нейросеть меняет отрезок не длиннее 15 с: у видео длиннее владелец называет отрезок («с 5-й по 12-ю секунду»), программа вырезает его, правит и вставляет обратно с исходным звуком; без отрезка программа просит его указать. Перед запуском программа показывает цену и ждёт подтверждения. Сравнение 25.12.2026 на ролике из примеров Kie (6 с, 720p, задания «убрать кепку», «добавить стакан кофе», «акварель»): обе модели справились со всеми тремя. Kling сохраняет исходный вид кадра (цвет, зерно, одежду людей), Wan меняет тон и при смене стиля перекрашивает одежду, зато быстрее (6 мин против 9) и дешевле (96 против 137 кредитов). Kling остаётся основной: программа в основном обрабатывает готовый материал, и верность исходнику важнее. |
| Q34 | Чат и распределение поручений — на локальной модели (решение владельца 26.12.2026) | Разговор в чате и выделение задач и правил всегда идут на локальной модели Ollama, даже когда облако для проекта разрешено. От неё нужны разговор, выбор исполнителя для поручения и уточняющий вопрос при неясности; безупречный русский язык не нужен. Документы по-прежнему пишет и проверяет облако. Если локальная модель не уверена, она переспрашивает и в облако не обращается (вариант «а»). Модель выбирается в меню кнопки режима («Модель чата…») по замеру на ПК владельца: RUN_CHAT_MODEL_TEST.cmd сравнивает qwen3:8b, Gemma 4 E4B, MiniCPM5 15B-A2.5B, gpt-oss 20B и GigaChat 3.1 10B-A1.8B на 24 одинаковых репликах (верное действие, переспрос, задачи и правила, время ответа, видеопамять). Замер 27.12.2026 (1.2-rc2) — по умолчанию Gemma 4 E4B: ответ ~9 с против ~57 с у qwen3:8b, оценка 0,79 против 0,76 (решение владельца); пока она не скачана, чат идёт на qwen3:8b. Если модель дважды не дала полного плана, программа задаёт вопрос сама. |
| Q35 | Задачи цепочкой (решение владельца 28.12.2026) | «Выполнить задачи» (из «Что дальше» или фразой в чате) делит отложенные задачи на «сделаю сам» (документы, ответы, обработка уже загруженных фото и видео) и «для вас» (съёмка, звонки, публикация, покупки). Одна карточка со списком и общей оценкой стоимости, подтверждение один раз. Платный шаг дороже своей оценки больше чем в 1,5 раза (или оценённый как бесплатный) спрашивается как обычно; отказ или ошибка останавливают цепочку, невыполненные задачи остаются в «Задачи». Уточняющий вопрос ассистента ждёт ответа владельца. |
| Q36 | Старые файлы и сканы в «Принять проект» (решение владельца 28.12.2026) | .doc и .xls читаются локально (olefile, xlrd). Сканы (PDF без текстового слоя, фото документов по имени файла) распознаются на ПК: RapidOCR с моделью PP-OCRv5 для кириллицы, скачивается один раз с согласия владельца. Плохо распознанное можно прочитать через Claude на Kie — с ценой и согласием. Фото с «документным» именем остаётся фото, пока текст на нём не распознан хорошо. |
| Q37 | Состав версии 1.3 (решение владельца 28.12.2026) | В 1.3: задачи цепочкой, старые файлы и сканы, шаг автотеста «месяц работы» (цепочка задач, советы через 1–4 недели). Instagram API (статистика и автопубликация) в 1.3 не входит. Порядок работы: код и архитектура проверяются без ПК владельца; то, что проверяется только на ПК, копится и проверяется одним автотестом. |
| Q38 | Медиа-задачи цепочкой без кликов (решение владельца 28.12.2026) | Цепочка сама подбирает файл задачи среди медиа проекта: привязка к посту, названному в задаче, дата и тема поста, слова задачи в имени файла, единственный файл нужного вида. Без явного лидера файл не выбирается: владелец выбирает его в карточке «Выполнить задачи», а задача без файла не запускается. Фото-задача применяется и сохраняется без окна: цвет сразу, ИИ-правка в пределах одобренной цены. Удаление объекта требует кисти и остаётся владельцу. |
| Q39 | Сканы по виду и с таблицами (решение владельца 28.12.2026) | Фото страницы находится по виду (светлая бесцветная страница с тёмными знаками), а не только по имени. Документом оно становится, только если на нём хорошо прочитано не меньше 40 букв, иначе остаётся фото. Распознанные фрагменты складываются в строки, ряды с одинаковыми колонками становятся Markdown-таблицей. Рукописный текст по-прежнему читается через облако с ценой. |
| Q40 | Раздел «Справочные материалы» (решение владельца 29.12.2026) | Договоры, прайсы, реквизиты, сертификаты и прочие бумаги, которые не являются SMM-документом, лежат в отдельном разделе. «Принять проект» кладёт их туда по словам договора и прайса; ИИ-уточнение не может переложить такой документ в SMM-раздел. Раздел не участвует в цепочке связанных документов и не читается как контент-план. Слова при сортировке считаются только с начала слова. |

### Модели по ролям (Q18)

Одновременно загружается одна тяжёлая локальная модель. Перед платной операцией
(Kie, Opus) показывается ориентировочная стоимость.

| Роль | Основная | Без сети или ключа |
|---|---|---|
| Ассистент: диалог, задания, планы, советы | Claude Sonnet 5.5 | qwen3:8b (Ollama) |
| Стратегии, сложный анализ (по выбору) | Claude Opus 5.5 | qwen3:8b |
| Проверка текстов | Claude Haiku 5.5 | локальная панель |
| Поиск в сети | серверный web search Claude (с источниками) | недоступен, с предупреждением |
| Анализ фото и видео, раскадровка | Claude Sonnet 5.5 (vision) | локальная VL-модель, если помещается |
| Речь → текст | локально faster-whisper | — |
| Текст → речь | локально Piper (русский голос) | — |
| Фото: цвет и стиль по эталону, фон | локально (перенос цвета, LUT, rembg) | — |
| Фото: удаление объектов | локально LaMa | — |
| Фото: генеративные правки, подгонка под эталон | Kie (Nano Banana, Flux Kontext) | fal.ai (Qwen Image Edit, FLUX Kontext; 1.1, Q30), локальный Qwen Image Edit (медленно, по желанию) |
| Видео: монтаж, кадрирование 9:16, цвет и LUT по эталону, субтитры | локально FFmpeg (NVENC при наличии) | — |
| Видео: объекты и стиль (1.1) | Kie: Kling 3.0 Omni Transformation (Q33) | Kie: Wan 2.7 Video Edit |
| Видео: увеличение до 1080p (1.1) | Kie Video Upscale (Q33) | Kie: Topaz Video Upscale |
| Второй проверяющий и простые тексты (1.1) | DeepInfra (DeepSeek V4.1 Flash, Q32) | Kie (GPT 6.2 Sol) |

### Виды документов (Q25)

| Документ | Виды |
|---|---|
| Стратегия | Текст · ментальная карта · таблица целей и KPI |
| План / схема | Текст · блок-схема · таблица этапов · диаграмма Ганта |
| Контент-план | Календарь · таблица · сетка-превью как в Instagram |
| Задачи | Доска · список · календарь сроков |
| Раскадровка | Карточки кадров с описанием и референсом · таблица для оператора |
| Анализ, отчёты | Текст · графики |

### Этапы 1.0 (Q26)

Каждый этап — отдельный PR с зелёной регрессией на Linux и Windows. 📦 — промежуточная
сборка для проверки владельцем.

| № | Этап |
|---|---|
| 1 | Правила проекта, этот раздел, упрощённый CI, Graphify в репозитории |
| 2 | Ключи в keyring; провайдеры Claude и Kie; учёт стоимости; профиль оборудования |
| 3 📦 | Ассистент: диалог на Claude, карточки заданий, правила проекта, поиск в сети |
| 4 📦 | Голос: кнопка, F9, режим «Разговор», локальные распознавание и озвучка |
| 5 | Связанные документы и версии |
| 6 | Виды документов |
| 7 📦 | Фото: цвет и стиль по эталону, удаление объектов, генеративные правки через Kie |
| 8 📦 | Видео: монтаж, склейка, кадрирование, цвет и LUT, субтитры |
| 9 | Публикации: хэштеги, пост ↔ медиа, пакет, отметки и статистика |
| 10 📦 | Ведение: «Принять проект», «Что дальше», уведомления |
| 11 | Выпуск 1.0-rc1: ZIP в Releases, полный чек-лист, проверка всех связей по графу Graphify |

### Обязательства исполнителя

- Перед каждой выдачей проверять все взаимодействия системы, а не только изменённое место:
  граф Graphify (`graphify callers`, `graphify affected`, `graphify cycles`) плюс
  сквозные тесты. Правило №1 из `AGENTS.md` остаётся в силе.
- Не выдавать непроверенное за готовое: реализовано, проверено автоматически и проверено
  владельцем на Windows/GPU — разные статусы.

---

## Правило №1 — контроль перед каждой выдачей

Перед каждой выдачей файлов обязательно проверить код, структуру, архитектуру и все взаимодействия компонентов. Это относится и к NOT_RELEASE-кандидатам. Известный дефект блокирует выдачу; компиляция и unit-тесты не заменяют проверку связей, отказов, восстановления, интерфейса, хранения и распакованного комплекта. Полные обязательные направления и границы подтверждения закреплены в AGENTS.md и RELEASE_POLICY.md. Общие архитектурные решения обязательны, подгонка под отдельный сценарий запрещена.

## Цель
Создать цельное, универсальное, производительное Windows-приложение AI SMM Manager: управление проектами, стратегии, планы и блок-схемы, контент-календари, задачи, аналитика, создание и обработка фото и видео, единый AI-менеджер. Продукт, а не демонстрация отдельных функций.

## Неизменяемые правила
0. **Архитектура важнее прохождения теста.** Исправлять причину повторяющихся сбоев в общем контракте, границе ответственности, управлении состоянием или конвейере качества. Тесты служат доказательством поведения продукта, а не целью сами по себе. Запрещено подгонять приложение под один acceptance-сценарий, ослаблять критерии качества или добавлять частные исключения вместо общего решения. Для каждого исправления указывать первопричину и проверять соседние сценарии, включая отрицательные контрольные случаи.
1. Каждая работа оценивается по влиянию на приложение в целом: архитектура, производительность, качество, UX, надёжность, совместимость и отсутствие регрессий.
2. Универсальные решения предпочтительнее частных патчей. Не подменять задачу ускорения всей системы ускорением одной операции (например, замены фона).
3. Выбранный проект задаёт контекст ВСЕЙ программы: стратегии, планы, календарь, задачи, медиа, аналитика, история и AI-диалог. Данные проектов не смешиваются.
4. Постоянная левая навигация и максимальный центральный рабочий стол. Каждый раздел открывает собственную полноценную рабочую среду. AI-панель справа, сворачиваемая. Не использовать маленькое универсальное текстовое поле для всех видов материалов.
5. AI создаёт структурированные результаты с содержательными заголовками, сохраняет в верный раздел, открывает результат на рабочем столе. Существующие материалы можно открыть, изменить, переименовать и удалить с подтверждением.
6. Стратегии и планы имеют текстовое и визуальное представление; контент-планы — календарь/таблицу; задачи — доску/список; фото/видео — соответствующие инструменты.
7. Редактировать только выбранный исходник. Эталон никогда не изменять, не отправлять модели и даже не учитывать без явного упоминания пользователем. Исходники не перезаписывать; результаты версионировать.
8. Ускорять ВСЮ программу, включая запуск, навигацию, AI-менеджер, фото- и видеопроцессы. Актуальная конфигурация пользователя: RTX 2080 SUPER 8 ГБ, Windows, Python/PySide6, Ollama qwen3:8b. Оптимизировать под доступные ресурсы без неоправданной потери качества; обрабатывать OOM и сохранять состояние.
9. Не выдавать непроверенную функцию за готовую. Разделять: реализовано, проверено статически, проверено на Windows/GPU, ещё не готово.
10. Новая сборка должна сохранять работающие функции и пользовательские данные; миграции и удаление — безопасные, с резервными копиями и подтверждением.

## Обязательная проверка перед каждой сборкой
- Как изменение приближает целостный продукт, а не одну частную функцию?
- Не нарушает ли проектную изоляцию и правильное размещение документов?
- Не нарушает ли правило исходник/эталон и сохранность данных?
- Ускоряет ли систему или хотя бы не создаёт новых блокировок интерфейса?
- Сохранены ли прежние функции? Что реально протестировано?
- Понятно ли пользователю, что изменилось, что осталось и что делать дальше?

Если изменение не проходит проверку — переработать его до выпуска, а не объявлять завершённым.


## Файловая архитектура (Stage 37)
Единое проектное хранение исходников, редактируемых документов, экспортов PDF и медиа. Выбор базовой папки для новых проектов. Экспорты не подменяют редактируемые оригиналы. Встраивание графиков и схем в PDF и перенос существующих проектов — незавершённые требования.

## Stage 38: измерение производительности
Никаких заявлений об ускорении без измерений. Локальная телеметрия не включает содержимое проектов.

## Stage 69: критерий готовности — ВСЁ содержание задания (18 октября 2026)
Критерий результата — не число 39/39 и не успешное выполнение одного генератора. Приложение должно выполнять полный перечень созданий и изменений, явно запрошенных пользователем, с контролем профессионального качества, соответствия контексту проекта и безопасным сохранением **каждого вида материала**. Стратегии, документы, тексты, сценарии, фактические изображения, видео, исходники, рабочие файлы и задачи — разные результаты; сценарий медиа не равен созданному медиафайлу. Любое неподтверждённое содержание и неполная работа должны явно отражаться в отчёте. Число публикаций и период берутся из задания; примеры на 39 публикаций не становятся системными нормами.


## Эволюция Stage 75 — контроль архитектурного подхода (19 октября 2026)
Качество **всей системы** оценивается до выпуска каждого изменения. Исправление единичного тестового слота/отрасли не считается релизом само по себе. План, исполнение, контроль, восстановление и сохранение должны иметь программные контракты и проверяемые инварианты. Полноценный автономный диалог — стратегическая цель, а не замена сегодняшнему приоритету целостного производственного конвейера. Если разрозненный баг открывает дефект уровня управления заданием, сперва исправляется общий механизм. В документации честно перечислять, что реально проверено и что не проверено.


## Уточнение владельца: полный цикл и вход на любом этапе (19 октября 2026)
Менеджер принимает новый или существующий проект на любом этапе: идея, стратегия,
производство и обработка контента, подготовка и размещение публикаций, последующее ведение.
Разовые задания (отдельный план, текст, обработка медиа и другие работы) равноправны
полному ведению и не должны запускать ненужный полный цикл. Контекст проекта и принятые
материалы используются без повторного запроса к пользователю. Просмотр завершённого
проекта не запускает выполнение. Новое поручение имеет отдельный жизненный цикл.

Полномочия на внешние публикации задаются явно; необходимы подтверждение результата
размещения и защита от дубликатов после сетевого сбоя. Это требования к разработке,
а не заявление о реализованной публикации.

Модели и специализированные инструменты должны быть заменяемыми по ролям. Автор и
проверяющий получают отдельные контексты, но работают с одной версией требований и фактов.
Та же модель в двух ролях не считается полностью независимым источником суждения.
Другие модели подключаются после сравнительных испытаний; внешняя передача материалов
и платные сервисы требуют явного разрешения. Не загружать все модели в VRAM одновременно
без измерения доступных ресурсов. Stage 76 не создан; эта кодовая линия остаётся на базе V9 / Stage 75. Текущий рабочий пакет — отдельный тестовый кандидат, не релиз.

## Актуальное уточнение происхождения исходников — 23 октября 2026

В нескольких исторических заметках Stage 76 ошибочно назван находящимся в разработке. Пользователь уточнил, что Stage 76 не создан; исходники этой стадии в рабочей линии отсутствуют. Активная линия здесь — Stage 75 / V9 с рабочими кандидатами A69–A75. Старые отчёты сохраняются как история проверок, но не являются кодом Stage 76.


---

# A52 architecture review — 22 October 2026

## Source lineage and latest Windows evidence

A52 continues the Stage 75 / V9 source base. Stage 76 had not been created; earlier references to it as "under development" were inaccurate. A51's Windows result (2026-10-22 17:05:33) matched its source fingerprint and passed package integrity, 454 unit tests, Qt smoke, Ollama protocol/schema checks, and evidence integrity. It failed the live backend content pipeline, independent semantic acceptance, and live GUI full-workflow gate. The three tested briefs all failed at least one content/document acceptance condition; the clothing-alteration GUI workflow persisted drafts/checkpoints but correctly stayed pending. This evidence is not a release approval and the fixed synthetic cases do not establish universal performance.

## Architectural cause

The production path had two different factual-acceptance boundaries. A generated post could be marked `semantic_review_passed` and persisted in the resumable checkpoint after a per-post semantic edit plus deterministic `editorial_risks`. The final `call_editor(require_inventory=True)` then ran its own claim inventory and source adjudication across the whole strategy/calendar. A51 showed this second path finding unsupported operational/process/outcome claims that the per-post path had accepted. The duplicated path allowed a state transition to `accepted` before the source-backed claim contract used at final delivery had examined that artifact.

The report also shows qwen sometimes selecting a topically related source and calling it support, while the host appropriately rejected the weak lexical match. Relaxing that check would weaken factual safety. The unresolved product problem is therefore generation and review reliability: the writer continues to invent process details or an unconfirmed offer despite repeated correction, and a conservative gate blocks completion. The result should remain blocked until content is safe and complete.

## A52 system change

A52 connects publication acceptance to the existing canonical `call_editor` path through `review_publication_evidence`. Before a publication enters the production checkpoint, that same source ledger, full claim inventory, constrained source citation and host adjudication contract examines the publication artifact. The final whole-document review remains in place for cross-document consistency, completeness and task-wide delivery. The production entry injects the reviewer as a dependency; if the production acceptance boundary is enabled but the reviewer is absent or unavailable, the publication is not accepted. Low-level drafting tests remain able to exercise the executor without pretending they completed production acceptance.

This addresses the acceptance-boundary inconsistency. It does not improve qwen's content quality by itself, prove the factual validator is correct for every domain, or make the current Windows workflow pass. It adds at least one additional Ollama review per publication, so latency and memory behavior on the user's RTX 2080 SUPER must be measured. No factual threshold was relaxed.

## Local evidence

- 457 developer unit tests pass on the available Linux/Python environment.
- New regression checks verify that one publication is sent through the same inventory/citation contract and that the production pipeline injects that reviewer before checkpoint acceptance.
- Windows, live PySide6 GUI, Ollama qwen3:8b generation/recovery, and complete GUI behavior have not been run in this environment.
- Candidate package status remains `NOT_RELEASE` until fresh Windows validation, live workflow, and cross-task quality/recovery checks pass.

## Next system work

Work A75's multi-model update gives standalone text four distinct reviewer models, one per review dimension. R38 routes standalone task dispatch through the shared provider transport and extends randomized acceptance to both standalone writing and compound strategy/calendar workflows. When OpenAI comparison is enabled, R39 requires a random local Ollama author alongside the API model. R40 makes the compound planner own platform format and schedule fields, preserves individually valid topics when a batch contains duplicates, asks only for missing slots, normalizes common JSON envelopes, and adds source-language fidelity to independent editorial checks. These are reusable contracts across models and tasks; they do not establish universal content quality. Fresh Windows/Ollama/API validation remains outstanding. R41 fixes contradictory randomized standalone instructions, strengthens the general content usefulness/repair contract, and retries incomplete semantic-inventory coverage by splitting batches. R40 passed integrity, unit tests and GUI smoke on Windows, but its live content acceptance remained blocked; R41 needs fresh Windows/Ollama/API acceptance.

## A75 multi-model editorial panel — 23 October 2026

Standalone generated text is reviewed by four random, distinct model families selected from installed Ollama models for each pass. The qwen3 family (author/repair model) is excluded. A repaired draft receives newly randomized reviewers, with the previous model excluded for each same review dimension. `quality_review_model_pool.json` supports an optional allowlist/exclude list; a pool with fewer than four usable reviewers fails closed. Calls run sequentially with `keep_alive=0` for the user's 8 GB GPU profile. Local model tests cannot verify installed model quality. Compound strategy/calendar artifacts still use their existing review path, so this change does not establish one universal multi-model pipeline or universal content quality. A75 remains NOT RELEASE pending fresh Windows/Ollama and broad workflow validation.


# A52 Windows run review — 22 October 2026

The user-provided report matched A52 fingerprint `3ed10f20109d1df2ac373629077ddc110b4b66583920216eb37fb9a636cde166`. Integrity, Windows, 457 unit tests, Qt smoke, Ollama protocol probes, independent semantic acceptance, and evidence integrity passed. Live backend acceptance timed out after 2,400 seconds; the GUI workflow remained blocked with no documents persisted.

## A53 architecture correction

The A52 production path ran the canonical full claim inventory and source adjudication for each publication and again for the complete strategy/calendar. That repeated whole-artifact work scaled with publication count and contributed unnecessary model calls. A53 removes this duplicate route: each publication remains subject to local structure, content, semantic, and deterministic factual checks and is stored as a recoverable candidate checkpoint. The production boundary performs the complete source-backed inventory once against the assembled strategy and calendar. The result is still blocked unless that independent review passes.

Saved rejected strategies now stop their repair loop when the same validation finding remains after a targeted repair. This is a general no-progress rule; it does not waive validation or replace saved user work.

A53 has only local automated validation so far. The A52 timeout is historical evidence, not proof A53 completes; target Windows/Ollama acceptance remains required.


# A53 Windows validation review — 23 October 2026

The user-provided `VALIDATION_RESULTS(20261023-063335).zip` matched A53 fingerprint `9cb876638d7e8095554b347a8910bef7815c6048dec80a8383e3cb5e04669df3`. Windows, package integrity, 456 unit tests, Qt smoke, Ollama basic/schema calls and evidence integrity passed. One of three complete backend cases passed; the other two, independent semantic acceptance and full GUI workflow failed. The prior 40-minute timeout was eliminated in this run, but acceptance quality was not achieved. The original evidence archive is retained under `history/A53_WINDOWS_20261023_063335/` in the developer kit.

## A54 Windows validation review

The A54 user report matched fingerprint `f7d978f784c4852eddeb7b58ebf462dbec3202b7083f2c69f28b0ace1b526163`. Package integrity, Windows, 458 unit tests, Qt smoke, Ollama protocol/schema checks, and evidence integrity passed. The live backend content pipeline, independent semantic acceptance, and GUI full workflow failed. Three synthetic briefs produced unsupported process, material, quality, safety, or outcome claims; strategy recovery also failed one case. The GUI workflow remained pending and persisted no complete delivery. The report is retained in the developer kit under `history/A54_WINDOWS_20261023_072319/`.

## A55 architecture changes

- Source review routes narrative goals and plan recommendations using their section and field roles, rather than treating them as facts about the business.
- Citation-fit checks distinguish simple fact paraphrases from operational processes, commercial conditions, and promised outcomes. Outcome language still needs direct source support.
- The shared generation policy explicitly separates verified public claims, proposed visuals, and questions requiring owner confirmation.

These changes have local regression coverage. Windows/PySide6/Ollama acceptance has not run for A55; do not treat local tests as release evidence.

## A55 Windows findings and A56 response

A55 Windows testing passed packaging, 461 tests, Qt smoke, and Ollama protocol/schema checks. Its live content pipeline, independent semantic acceptance, and GUI full workflow failed. The report showed that the semantic editor demanded concrete real actions even when process facts were unknown, that publication writers received generated strategy text as prompt input, and that a generic deliverable schema sentence could be treated as a business fact. A56 aligns the quality rubric with verified information, removes generated strategy text from publication writing/repair prompts, recognizes generic deliverable-field lists as planning metadata, and prohibits inferred business categories. It retains strict factual blocking and immutable accepted checkpoints. A56 still requires the Windows/PySide6/Ollama validation before release.

# A58 Windows evidence and A59 review architecture — 23 October 2026

A58's source-matched Windows report passed package integrity, PySide6 GUI smoke, Ollama protocol/schema checks and 472 unit tests, but failed live content acceptance, independent semantic acceptance and full GUI delivery. Workshop output included unsupported quality/professional positioning; language-school output included unsupported efficiency/confidence claims; ceramics output contained unconfirmed commitments about answering questions and operational steps. The GUI kept incomplete work pending. The report and full traces are retained in the developer kit history.

A59 consolidates the final editorial verdict and full business-claim inventory into one host-indexed review transaction. Each segment is reviewed once for editorial issues and inventory coverage; exact host evidence IDs are validated before the separate source adjudicator checks business claims against the current request and verified project materials. Duplicate exact findings are resolved once. This removes the competing claim-inventory classifier without weakening source requirements. The factual generator still needs live Windows/Ollama validation across varied briefs; A59 is not a release.

# A59 Windows validation and A60 acceptance redesign — 23 October 2026

The A59 report matched its fingerprint. Package integrity, Windows detection, 471 unit tests, live Qt smoke, Ollama protocol/schema checks, and evidence integrity passed. Live backend acceptance, independent semantic acceptance, and full GUI workflow failed. The report and traces are preserved in the developer kit. In the workshop trace, a whole-document transaction classified all 86 evidence segments as business claims; editorial planning fields and actual business assertions were therefore mixed before source adjudication. Other cases also had incomplete review coverage. The source authority check appropriately refused weak topical overlap.

A60 gives editorial review, business-assertion classification, and source resolution separate contracts. Assertion classification consumes immutable typed segments in bounded batches and uses a constrained host-keyed object requiring exactly one decision for every evidence ID. It identifies actual-business assertions without deciding whether they are true; the independent source ledger remains responsible for authorization. Failure to cover any segment blocks acceptance. No factual threshold or completion requirement was relaxed.

The source-matched A60 Windows run passed package integrity, its unit suite, Qt smoke, Ollama protocol/schema probes, checkpoint recovery, and evidence integrity. Live pipeline and independent semantic acceptance passed only for ceramics; workshop and language-school outputs were blocked by unsupported business claims. The full GUI task stayed pending with only the strategy delivered because that same final-review rejection was not being handed back to the strategy draft repair path. A60 is not a release.

# A61 final-review recovery handoff — 23 October 2026

The A60 trace exposed a lifecycle boundary defect: the complete-delivery reviewer could reject an unapproved strategy after the strategy-only reviewer had marked its checkpoint valid, but `final_review_repair` did not attach those final-review findings to the persisted strategy draft. Recovery therefore reused the rejected text as a valid candidate and repeated the same final rejection. A61 routes strategy findings from the final verdict into the exact unapproved draft's repair feedback, retaining its bytes and checkpoint until a repaired candidate is independently revalidated. Already-saved strategy documents remain immutable and outside this repair path.

A61 has 473 local developer tests passing on Python 3.12, including a regression that checks the full-review-to-draft handoff and confirms the original checkpoint remains untouched before a repair is accepted. This does not establish live Windows/Ollama or end-to-end quality. A61 remains a test candidate pending another source-matched Windows run across all three briefs and the full GUI lifecycle.

# A61 Windows findings and A62 evidence-preserving repair flow — 23 October 2026

The A61 report matched its fingerprint. Windows, package integrity, its unit suite, Qt smoke, Ollama protocol/schema checks, and checkpoint recovery passed. Workshop and ceramics pipelines passed, but the language-school brief was blocked by an unsupported comfort statement. The live GUI also remained pending: the full review correctly cited unsupported publication claims, yet a final-review slot repair still repeated one of them.

Trace review found a second state-boundary defect. The final reviewer supplied the exact claim, source segment ID, field, and section, and the production pipeline mapped the finding back to its publication slot. `execute_compound` then reduced the structured finding to its reason string before saving the repair checkpoint. The publication writer therefore received no exact rejected wording to target. A62 preserves the full host-validated finding in the draft checkpoint, renders its precise claim and provenance into repair feedback, and uses that same formatter for field edits, full publication repairs, and fallback generation. All repaired output still passes the existing independent gates before acceptance.

A62 adds lifecycle coverage for both persistence of the structured finding and delivery of its exact claim and evidence ID to the writer. A fresh Windows/PySide6/Ollama run is required; this candidate is not a release.


# A62 validation finding and A63 lifecycle correction — 23 October 2026

The A62 Windows report matched fingerprint `1aee3abe6ee2e5d32c643613abd7a0c5d670b7b448908c7d901ab9be42390d36`. It passed 474 unit tests, the Qt smoke test, Ollama protocol/schema checks, and the full GUI workflow. The live backend and independent semantic checks failed on the workshop brief. The trace showed that a calendar-only repair carried the unapproved strategy forward; a later whole-delivery review found a strategy claim, but the executor treated that in-flight draft as immutable and reused it unchanged. A63 makes immutability depend on explicit accepted status (`already_saved: true`); carried-forward unapproved work stays repairable. A regression test covers both accepted and unapproved documents. A63 requires fresh Windows/Ollama validation and is not a release.


# A64 canonical channel contract — 23 October 2026

A63 artifact review showed that a channel explicitly present in the original request was not authoritative across the complete analysis-to-calendar pipeline, despite the reported synthetic acceptance passing. A64 introduces one canonical channel representation, derives explicit channel requirements at the orchestration boundary from the original request, carries explicit/recommendation provenance through strategy and calendar planning, validates checkpoint compatibility, and labels model recommendations in output. A single calendar currently accepts one channel; multi-channel requests stop for clarification instead of silently mixing platform formats. This is a data-contract correction spanning the pipeline, not a per-brief rule. It requires fresh Windows/PySide6/Ollama acceptance and remains a test candidate.


# A65 artifact ownership and completion boundary — 23 October 2026

A64 Windows traces showed that strategy-only review could block a compound task for publication-level fields before its separate calendar was generated. A65 adds a shared deliverable ownership rule: publication-scoped requirements are deferred at the strategy-only stage and checked against the complete strategy/calendar bundle; explicit strategy allocation remains enforced. It also removes unsupported category placeholders from unaccepted drafts and shares grammatical quantity rendering for Russian calendar summaries. A64 still had live content and semantic-quality failures; A65 requires fresh Windows/Ollama verification and remains NOT RELEASE.


R42 keeps the randomized fast acceptance benchmark to one generated attempt, so it reports the selected model's first-pass quality without spending the remaining case budget replaying the same task. Its generic reviewer compares specificity to the facts actually provided; incomplete semantic JSON/schema/timeouts can trigger bounded batch splitting. The R41 Windows fast run passed integrity, GUI smoke and 648 unit tests, but both live cases failed and OpenAI API acceptance was disabled. R42 has 649 local tests passing and still needs fresh Windows/Ollama/API validation.
