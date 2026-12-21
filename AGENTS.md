# AGENTS.md — Pike

Краткая памятка для агентов и участников. Подробности — в документах из раздела «Документы».

## О проекте

Pike — блиц UCI-движок на C++20 без внешних зависимостей. Один поток на игру, цель 2300+ Elo
(2550±50 — отлично). Лицензия — GPL-3.0-or-later (см. `LICENSE`).

## Документы

- [`README.md`](README.md) — вход, сборка, статус и результаты.
- [`CONCEPT.md`](CONCEPT.md) — концепция, поиск, время, архитектура.
- [`ROADMAP.md`](ROADMAP.md) — фазы P0–P6 и гейты.
- [`METRICS.md`](METRICS.md) — протоколы измерений (A/B, SPRT, ladder, STS).
- [`COOKBOOKS.md`](COOKBOOKS.md) — отложенные кукбуки.
- [`CHANGELOG.md`](CHANGELOG.md) — изменения и bench-подписи; история ревью — в
  [`docs/review-log.md`](docs/review-log.md).
- [`docs/UCI.md`](docs/UCI.md) — UCI-спецификация.
- [`training/README.md`](training/README.md), [`training/SPEC.md`](training/SPEC.md) — правила ML-экспериментов
  и форматы (P4+).

## Команды

```sh
# Сборка и быстрые тесты (unit, perft quick, UCI smoke, measure smoke)
cmake --preset release
cmake --build --preset release
ctest --preset release-fast

# Медленные perft (startpos d6, Kiwipete d5)
ctest --preset release-slow

# ASan/UBSan + проверка инвариантов
cmake --preset asan
cmake --build --preset asan
ctest --preset asan-fast

# Только движок, без Python и тестов
cmake --preset engine-only
cmake --build --preset engine-only

# Формат C++ (в CI закреплён clang-format 23.1.5)
find src tests -type f \( -name '*.cpp' -o -name '*.h' \) -print0 \
  | xargs -0 clang-format --dry-run --Werror

# Python-линт (в CI закреплён ruff 0.16.6)
ruff check tools tests

# Необязательный clang-tidy по ядру (локально, не в CI; см. .clang-tidy)
clang-tidy -p build src/*.cpp
```

Ручные команды `cmake -B build ...` эквивалентны пресетам и описаны в `README.md`.

## Раскладка и границы

- `src/` — ядро и UCI; без внешних зависимостей.
- `tests/` — unit/perft (`test_main.cpp`) и герметичные smoke-тесты на Python (только stdlib; `tools/referee.py`
  подтягивает `python-chess` через PEP 723).
- `tools/` — измерительный стенд и утилиты на Python (stdlib, кроме `referee.py`).
- `training/` — отдельный Python-проект для ML-экспериментов (P4+); не импортируется из ядра и `tools/`.
- `bench/`, `build*/`, `datasets/`, `nets/`, `training/runs/`, `config.json`, `weights.txt`, `vendor/` — локальные
  или генерируемые артефакты, в git не коммитить.

## Правила

- Ядро без зависимостей; Python — только в `tools/`, `tests/` и `training/`.
- Код Stockfish и форков — ориентир для приёмов, не для копирования; лицензия проекта GPL-3.0-or-later.
- В замерах запрещён `-recover`; протоколы и манифесты — по `METRICS.md`.
- ML-эксперименты ведутся по `training/README.md`: один запуск — один Kaggle kernel, важные результаты — в git,
  сырьё запусков — только локально.
- Секреты и токены не коммитить.
- Комментарии, документы и сообщения в issue — по-русски; технические термины и имена API не переводить.
- Заголовки коммитов — на английском в стиле Conventional Commits (`feat(search): ...`, `fix(tt): ...`,
  `docs: ...`, `test(tools): ...`, `ci: ...`).
- При изменениях движка обновляй `CHANGELOG.md`; bench-подпись — в раздел «Подписи» при необходимости.
