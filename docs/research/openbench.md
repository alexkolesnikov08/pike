# OpenBench: обзор и применимость в Pike

**Дата:** 2026-12-18. **Статус:** исследование к issue #8, интеграция не внедрялась.
**Что изучено:** репозиторий `AndyGrant/OpenBench`, commit `176bffcb79e3bbfff2602cf88eb66700866fb74a`
(2026-12-17), и его wiki, commit `52cb0ee156fa8af88a15cd4bf29dda1fda6b4380` (2026-08-31). Данные
могли измениться после даты просмотра; ниже всё, что сказано о коде, относится к этим ревизиям.

## 1. Что такое OpenBench

OpenBench — открытая (GPL-3.0) платформа для тестирования UCI-движков: веб-интерфейс на Django,
база данных, пул клиентов-воркеров и fastchess как матч-раннер. Используется для Ethereal,
Berserk, Weiss и других движков; есть публичный инстанс `chess.grantnet.us` и приватные
инсталляции (README, wiki Overview). Идеологически — упрощённый Fishtest.

**Архитектура:**
- **Сервер (Django 4.2.1, SQLite или MySQL).** Модели в `OpenBench/models.py`: `Test` (настройки
  и агрегаты теста), `Result` (счётчики по машинам), `EngineConfig` (как собирать движок),
  `Book`, `Network` (веса), `Machine`, `LogEvent`, `PGN`, `SPSAParameter`/`SPSARun`. UI: список
  тестов, поиск, профили, управление книгами/движками/сетями, API для воркеров и скачивания.
- **Клиент-воркер (`Client/client.py`, `Client/worker.py`).** Авторизуется логином/паролем,
  скачивает и при необходимости обновляет код клиента с GitHub по `client_repo_ref`, собирает
  fastchess из `AndyGrant/fastchess` (в `Config/config.json`: `fastchess_min_version` 1.8.1,
  ref `master`), сообщает серверу ОС, ISA, CPU flags, компиляторы, число потоков/сокетов.
  Каждый воркер проверяет наличие `make` и `g++`/`clang++` (`check_requirements()`).
- **Матч-раннер.** Воркер запускает собранный fastchess с `-recover -variant ... -testEnv`,
  `-concurrency/-rounds/-games`, `-openings`, `-srand`, `-pgnout`, опциями движков и
  adjudication (`-resign`, `-draw`, `-tb`). Результаты пар читаются из stdout fastchess
  (`MatchRunner.update_results()`), пары считаются пентаномиально, счётчики уходят на сервер
  каждые 30 с; PGN — опционально.

**Типы workload (`test_mode`):**
- `SPRT` — эло-границы `[elo0, elo1]`, alpha/beta; LLR считается на сервере в `OpenBench/stats.py`
  (`PentanomialSPRT`, триномиально/пентаномиально, как в Fishtest/fastchess); остановка при выходе
  LLR за границы.
- `GAMES` — fixed-N по `max_games`; «прошёл/не прошёл» определяется как `wins >= losses`
  (`views.py:update_test`), без доверительного интервала; Elo±CI считается только для отображения.
- `SPSA` — тюнинг параметров через UCI-опции: сервер ведёт `SPSAParameter`, воркер играет пары
  с двумя точками (`BULK`/`BATCHED`, `SINGLE`/`MULTIPLE`).
- `DATAGEN` — генерация партий через встроенный в движок интерфейс
  `./engine "genfens N seed S book ..."`; на выходе PGN/EPD, не binpack.

**Форматы и возможности:** UCI-движки; книги PGN и EPD в `.zip` с SHA256 (загружаются с GitHub,
имя книги с `FRC`/`960`/`FISCHER` включает вариант `fischerandom`); опции движка задаются строкой
(`Threads=`, `Hash=` обязательны при создании теста); контроль времени — Fischer, циклический,
`N=`, `D=`, `MT=`; adjudication по `-resign`/`-draw`/Syzygy; сети NNUE хранятся на сервере
(сжатие zstd, проверка по первым 8 hex SHA256); несколько воркеров делят тест по priority и
throughput (`get_workload.py`), TC масштабируется по NPS машины через `bench` движка
(`Client/worker.py:scale_time_control`).

**Движки и сборка:** OpenBench не принимает произвольный бинарник. Публичный движок воркер
скачивает zipball с GitHub по branch/SHA и собирает через **Makefile** (`make -j EXE=... CXX=...`,
опционально `EVALFILE=`), затем запускает `./engine bench` и парсит из stdout и `nodes`, и `nps`
(`Client/utils.py:prepare_engine`, `Client/bench.py:parse_stream_output`). Приватный движок
берётся из GitHub Actions-артефактов workflow `openbench.yml` по токену; сервер и воркеры хранят
`credentials.<engine>` (GitHub PAT).

**Хранение результатов:** SQLite/MySQL — настройки теста, ветки/коммиты, счётчики, LLR;
загруженные PGN (`upload_pgns`: FALSE/COMPACT/VERBOSE) принимаются как `.pgn.bz2` и фоновым
`PGNWatcher` упаковываются в `Media/PGNs/<test_id>.pgn.tar`; логи ошибок — `Media/event<id>.log`.
Скачивание PGN-архива доступно после завершения теста (`views.py:api_pgns`).

## 2. Сравнение с текущим стендом Pike

| Возможность | Стенд Pike (`tools/`, `METRICS.md`) | OpenBench (ревизия выше) |
|---|---|---|
| Fixed-N A/B | `measure.py ab`: заранее объявленный `--pairs`, Elo, 95% CI (пента), LOS, W/D/L, `Ptnml`, вердикт | `GAMES`: `max_games`; остановка по числу партий, исход `wins>=losses`; CI только в отображении |
| SPRT | `measure.py ab --mode sprt`: logistic pentanomial, LLR сверяется с fastchess и независимым расчётом из PGN | `PentanomialSPRT` на сервере по счётчикам из stdout fastchess; независимого аудита PGN нет |
| Книги | `8moves_v3.pgn`, SHA256 до старта, `order=random`, фиксированный `srand` профиля | PGN/EPD из `.zip` по GitHub, SHA256 декодированного файла; `order=random`, `start=book_index`, `srand=test.id` |
| Профили/TC | 5 закреплённых профилей, фиксированные TC/concurrency/timemargin/maxmoves, `ab-blitz`, `ab-10+0.1` | Пресеты движка + свободные поля формы; TC масштабируется по NPS машины, `timemargin=250`, adjudication настраивается |
| `-recover` | Запрещён (`METRICS.md`, анти-паттерн №5) | Всегда включён (`MatchRunner.basic_settings`) |
| Манифест/воспроизводимость | `manifest.json` до старта: SHA256 книги/fastchess/команд/опций, git-состояние; fail-closed `VOID` | Запись полей `Test` в БД (ветка/коммит, книга, опции, TC), SHA256 книги; манифеста и хеша собранного бинаря/fastchess нет |
| Калибровка стенда | `validate_bench.py`: известные Elo (p65/p35/p50), SPRT H0/H1, no-op, повтор seed ±2σ, selfcheck | Нет аналога; есть только проверка `bench` движка при сборке |
| Абсолютная шкала | `ladder.py`: `ladder-v1`, якоря TSCP/Senpai/PikeP2, Ordo loose anchors, проверка дрейфа | Нет; Elo только внутри одного теста Dev vs Base |
| STS/tactics | `tactics.py`: STS v6 (1188 позиций), 1/5 с, McNemar | Нет |
| PGN-аудит/легальность | `analyze_pgn`, сверка LLR/Elo с fastchess, `referee.py` (python-chess, 1000 random-партий) | PGN опционально; легальность обеспечивает fastchess, отдельного арбитра и аудита нет |
| GitHub/CI | GitHub Actions: сборка, ctest, ASan/UBSan, format, ruff; замеры локально | Создание теста по ветке/коммиту GitHub, bench из сообщения коммита; статус-чеков PR/Webhook в CI нет |
| Воркеры/масштаб | Одна машина (macOS arm64), fastchess локально | Пул воркеров (Linux/Windows/Darwin), распределение по priority/throughput, Docker-воркеры |
| Доп. возможности | — | SPSA, DATAGEN (`genfens`), сети NNUE, Chess960 (движок Pike его не поддерживает), веб-UI |
| Сложность/стоимость | Python stdlib, fastchess/Ordo локально, нулевой хостинг | Django 4.2.1 + scipy/zstandard + БД/SQLite/MySQL, сервер (gunicorn/nginx), GitHub-токены, поддержка форка |

## 3. Что дублирует текущие инструменты и что оставлять

- **Дублирует:** `measure.py` (SPRT/fixed-N, подсчёт W/D/L, `Ptnml`, Elo/LLR, запуск fastchess,
  PGN-архив), частично CI-обвязку веток/коммитов; UI-отчётность.
- **Не заменяет и стоит оставить:**
  - `measure.py` — единственный fail-closed протокол с манифестом до старта, SHA256 книги и
    fastchess, перекрёстной проверкой fastchess↔PGN и вердиктом `VOID`; OpenBench не даёт
    таких гарантий и принципиально использует `-recover`.
  - `validate_bench.py` — калибровка стенда (известные Elo, SPRT-границы, no-op, повтор seed).
  - `ladder.py` — `ladder-v1` и Ordo с якорями/дрейфом; в OpenBench абсолютной шкалы нет.
  - `tactics.py` — STS v6 guardrail; аналога в OpenBench нет.
  - `referee.py` — независимая проверка легальности на python-chess; OpenBench на неё не опирается.
  - `tests/measure_smoke.py` и текущий CI — быстрые герметичные тесты, их OpenBench не покрывает.
- **Что OpenBench даёт сверх текущего стенда:** распределённые воркеры, веб-UI, SPSA-оркестрацию,
  DATAGEN и хранение сетей. Из этого Pike сейчас не использует SPSA (отложен в `COOKBOOKS.md`),
  Chess960 не поддерживает, а DATAGEN-интерфейс `genfens` не совпадает с binpack-пайплайном P4.

## 4. Варианты использования

1. **Публичный инстанс `chess.grantnet.us`** — не подходит: нужно попасть в список движков,
   соблюсти compliance (Makefile, `Threads=`, `bench`, GitHub-репозиторий), а протокол тестов всё
   равно не совпадает с `METRICS.md` (нет манифеста/калибровки/ladder/STS, `-recover`). Чужие
   воркеры и чужие патчи для проверки приватных идей Pike — лишняя зависимость.
2. **Приватная/локальная инсталляция** — реалистична только как отдельный инструмент (например,
   для SPSA или нескольких машин), не как замена стенду. Требует форка OpenBench, Django/БД,
   сервер и хотя бы один совместимый воркер; на одной машине дублирует уже работающий стенд.
3. **Гибрид** — наиболее разумная форма, если OpenBench вообще нужен: OpenBench ведёт очередь
   SPSA/датагена/распределённых прогонов, а результаты (PGN) проходят через `measure.py analyze`
   и/или `validate_bench.py`; решения о гейтах по-прежнему принимаются по Pike-протоколу.
4. **Свои воркеры и экономика:**
   - **Mac/Apple Silicon** — не «из коробки». `systems: ["Darwin"]` для публичных движков есть,
     ISA-детектор понимает `armv8`, но uarch на Darwin = `Unknown`, а приватные артефакты не
     различают x86 и ARM (wiki прямо не рекомендует ARM для приватных движков). Docker-воркеры
     ориентированы на Ubuntu 26.04 x86; для Mac понадобится ставить клиент напрямую и собирать
     fastchess через `make`. Pike всё равно нужен Makefile-шим (сейчас только CMake) и совместимый
     `bench`/`Threads=`; локальный `bench/fastchess/fastchess-mac-arm64` OpenBench не использует.
   - **GitHub Actions-раннеры** — для десятков тысяч партий медленно и рискованно: лимит 6 ч
     на job, нет кэша бинарей, есть потолок параллельности (для публичного репозитория
     стандартные минуты бесплатны, но это не отменяет лимитов). Для коротких smoke/SPRT на PR
     годятся, но OpenBench не имеет готового PR-статус-чека; нужен отдельный скрипт/API и
     секреты, что усложняет CI.
   - **Серверы** — аренда 4–8 ядер даёт ускорение, но против текущей цели одного потока и
     локального Mac выгода появляется лишь при большом объёме SPSA/SPRT; появляется постоянная
     стоимость и обслуживание.
   - **Безопасность** — воркер исполняет код, который ему выдал сервер; на публичном/чужом
     инстансе это чужой код на вашем железе. Приватный движок требует GitHub PAT на сервере
     (доступ к actions) и воркерах; в `OpenSite/settings.py` в репозитории `DEBUG=True`,
     захардкоженный `SECRET_KEY`, `ALLOWED_HOSTS=['*']` — для любого сетевого запуска требуется
     отдельная конфигурация. Пины `requirements.txt` старые (Django==4.2.1, ветка LTS 4.2
     завершила поддержку в апреле 2026), их придётся пересматривать при эксплуатации.

## 5. Ограничения и риски

- **Несовместимость с контрактом Pike:** OpenBench всегда передаёт `-recover`; фиксированный seed
  книги задан `test.id`; TC масштабируется по NPS машины; fixed-N — это «>50% побед», а не CI;
  нет манифеста/калибровки/ladder/STS/referee. Использовать OpenBench как источник вердикта по
  `METRICS.md` нельзя без доработки форка или дублирующего аудита.
- **Совместимость движка:** Pike не удовлетворяет требованиям OpenBench: нет Makefile с
  `EXE=`/`CXX=`, нет UCI-опции `Threads=` (а `verify_workload` требует `Threads=` и `Hash=`),
  `bench` работает только как UCI-команда по stdin и печатает `Nodes searched : N`/`time_ms`,
  без `nps`, а запуск `./pike bench` аргументом ничего не делает. Для пилота нужен шим/патч
  (обёртка-UCI, Makefile-цель или форк с минимальными изменениями), это отдельная работа и
  риск задеть ядро/протокол.
- **macOS/arm64 и зависимости:** официально документация и Docker ориентированы на Linux;
  Darwin-путь менее обкатан; для клиента нужны Python 3.6+ (сервер 3.9+, на практике Django
  4.2 и scipy), make, компилятор, интернет к GitHub. Для сервера — долгоживущий процесс,
  обновления схемы БД (`manage.py migrate`), nginx/gunicorn при сети.
- **Внешние сервисы:** GitHub API/zipball/raw (сборка движков, книги, артефакты), PyPI,
  Discord/публичный инстанс — недоступность любого звена ломает прогон; приватные токены
  становятся секретом, который надо ротировать.
- **Миграция и потеря гарантий:** перенос снимет текущие fail-closed проверки, SHA256-манифест,
  калибровку, `ladder-v1` и STS; вернуть их поверх OpenBench — значит поддерживать форк и
  дублировать логику. Выигрыш для одного разработчика с одной машиной сомнителен.

## 6. Реалистичный сценарий пилота (если всё же запускать)

Цель — проверить работоспособность связки, не трогая `main`, `tools/` и CI; всё в отдельном
каталоге/форке OpenBench и отдельной ветке-форке Pike (не в основном репозитории).

1. **Сервер локально:** Python 3.10–3.12 venv, `pip install -r requirements.txt`, `migrate`,
   `createsuperuser`, `runserver`; создать пользователя, включить `Profile.enabled/approver`
   через shell. Оценка: 2–4 часа, включая разбор пинов/ошибок Python.
2. **Конфигурация Pike:** в админке создать `EngineConfig` `Pike` (public, GitHub-репо, `build_path`
   с Makefile-шимом), книгу `8moves_v3.pgn` (zip на GitHub + SHA256). В отдельной ветке-форке
   Pike добавить Makefile-цель (`CXX`/`EXE`, вызов CMake) и минимальный UCI-шим: `option name
   Threads type spin default 1 min 1 max 1` и корректный `bench` (stdin-команда и запуск
   аргументом, вывод `nodes` и `nps`). Оценка: 4–8 часов.
3. **Воркер и прогон:** запустить клиент на Mac с `--threads 1` (однопоточный Pike), создать
   fixed-N (например, 20–50 пар на `1+0.05` или `10+0.1`) и/или SPRT `[0, 10]` с малым cap;
   проверить сборку, `bench`, распределение пар, загрузку/скачивание PGN, LLR на сервере.
   Оценка: 2–4 часа. Итого пилот — **~1–2 рабочих дня (8–16 часов)** без учёта доработки
   протокола и без гарантий `METRICS.md`.

## 7. Рекомендация

**Не внедрять OpenBench сейчас; оставить текущий стенд Pike основным и единственным источником
вердиктов.** Допустим только timeboxed локальный пилот в изолированном форке при появлении
конкретной потребности: SPSA-тюнинг из `COOKBOOKS.md`, массовый DATAGEN или несколько машин.
Аргументы: текущий стенд уже закрывает A/B, SPRT, fixed-N, калибровку, ladder-v1, STS, PGN-аудит
и fail-closed протокол; OpenBench дублирует это, но не даёт эквивалентных гарантий и требует
доработки движка (Makefile/`Threads`/`bench`), сервера и форка; цена поддержки выше выгоды для
однопользовательского проекта с одной машиной.

**Конкретные следующие шаги:**
1. Зафиксировать решение в issue #8 (ссылка на эту записку), не добавлять OpenBench в CI/стенд.
2. Продолжать использовать `measure.py`/`ladder.py`/`tactics.py`/`validate_bench.py` по
   `METRICS.md`; при желании перенять у OpenBench только идеи (SPSA-оркестрация, веб-таблица),
   не код и не зависимости.
3. Пересмотреть вопрос после P4/P5, если понадобится параллельный тюнинг/датаген на нескольких
   машинах; тогда сначала оценить перенос SPSA в `tools/` без Django или пилот по §6 в форке.

## 8. Источники

- OpenBench: <https://github.com/AndyGrant/OpenBench> (README; `OpenBench/models.py`,
  `OpenBench/stats.py`, `OpenBench/utils.py`, `OpenBench/views.py`,
  `OpenBench/workloads/{create,get,verify}_workload.py`, `OpenBench/pgn_watcher.py`;
  `Client/{client,worker,bench,utils,isa_detector,uarch_detector}.py`;
  `Config/config.json`, `requirements.txt`, `Client/requirements.txt`,
  `OpenSite/settings.py`, `Docker/{Dockerfile,README.md}`), просмотрено 2026-12-18.
- Wiki OpenBench (commit `52cb0ee156fa8af88a15cd4bf29dda1fda6b4380`):
  [Home](https://github.com/AndyGrant/OpenBench/wiki),
  [Overview](https://github.com/AndyGrant/OpenBench/wiki/Overview),
  [Creating Your Instance](https://github.com/AndyGrant/OpenBench/wiki/Creating-Your-OpenBench-Instance),
  [Configuring Your Instance](https://github.com/AndyGrant/OpenBench/wiki/Configuring-Your-OpenBench-Instance),
  [Running Instance Properly](https://github.com/AndyGrant/OpenBench/wiki/Running-Your-Instance-Properly),
  [Configuring New Engines](https://github.com/AndyGrant/OpenBench/wiki/Configuring-New-Engines),
  [SPRT and Fixed-Game Workloads](https://github.com/AndyGrant/OpenBench/wiki/SPRT-and-Fixed%E2%80%90Game-Workloads),
  [SPSA Tuning](https://github.com/AndyGrant/OpenBench/wiki/SPSA-Tuning-Workloads),
  [Data Generation](https://github.com/AndyGrant/OpenBench/wiki/Data-Generation-Workloads),
  [Workload Assignment](https://github.com/AndyGrant/OpenBench/wiki/Workload-Assignment),
  [Requirements for Public Engines](https://github.com/AndyGrant/OpenBench/wiki/Requirements-For-Public-Engines).
- Pike: `METRICS.md`, `ROADMAP.md`, `COOKBOOKS.md`, `tools/measure.py`, `tools/ladder.py`,
  `tools/tactics.py`, `tools/referee.py`, `tools/validate_bench.py`, `src/uci.cpp` (`cmd_bench`,
  опции `Hash`), `.github/workflows/ci.yml`.
