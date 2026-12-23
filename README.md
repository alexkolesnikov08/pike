# Pike — блиц-движок на C++20

[![CI](https://github.com/alexkolesnikov08/pike/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/alexkolesnikov08/pike/actions/workflows/ci.yml)

UCI-движок без внешних зависимостей. Упор на блиц, без привязки к одному контролю времени. Цель: 2300+ Elo в один поток — хорошо, 2550±50 — отлично.

Статус: P0–P3.1 закрыты (этапы разработки, не релизы; версия движка 0.1.0, теги этапов `p3` и `p3.1`); финальный гейт P3.1 пройден — **+193,2 Elo** к P3 (95% CI +155,6…+235,4), STS v6 **582/1188** (+3,11 п.п. к P3); внешний preview P3.1 — **2424,9 ± 47,5** (4 CCRL-якоря, 320 партий); следующий этап — P4 (сеть). P3 — таблица транспозиций (`Hash` 1..512 МБ), PVS, killers/history, NMP, futility, LMR, aspiration, check extension, time management soft/hard; PeSTO-оценка и quiescence. В ветке `networks` добавлена экспериментальная оценка сетью B1 (`EvalFile`, по умолчанию выключена, fallback на PeSTO); реранкера пока нет.

## Результаты

P3 (`7904cf1`, после ревью и фикса tie-break) — поиск и PeSTO-оценка, один поток, без сети:

| Проверка | Результат |
|---|---:|
| Внешний preview, 1+0.05, 4 CCRL-якоря, 320 партий | **~2235 Elo** (95% CI ±48) |
| `ladder-v1`, 10+0.1, фиксированный пул | **2513,0 ± 178,9** |
| P3 против P2, A/B 10+0.1, 50 пар / 100 партий | **+798,3** (95% CI +647…∞) |
| P3 против P2, screen 1+0.05, 100 пар / 200 партий | **+576,2** (95% CI +495…+723) |
| STS v6, 1 с на позицию | **543/1188** (45,7%) |

Внешний preview — оценка Ordo по CCRL-якорям (single-CPU), не официальный рейтинг CCRL; все 320 партий завершились штатно. `ladder-v1` — внутренняя шкала, с CCRL не сравнивается. Прямой A/B `10+0.1` фикса против pre-review (`362bb12`, 100 пар) дал +20,9 Elo (95% CI −12,3…+54,4), тогда как сборка с багом tie-break была на −54,3 Elo (CI −91,5…−18,3): регрессия устранена, а заявленные ранее +65 Elo на `screen-1+0.05` на каноническом контроле не подтвердились.

P3.1 (`9c6ac5c`, после финального гейта против P3 `637f1bf`) — гарантированные механики поиска, один поток, без сети:

| Проверка | Результат |
|---|---:|
| P3.1 против P3, A/B `ab-10+0.1`, 100 пар / 200 партий | **+193,2 Elo** (95% CI +155,6…+235,4) |
| W/D/L и терминации | 114/73/13, 0 фоллов/падений |
| STS v6, 1 с на позицию | **582/1188** (49,0%), +3,11 п.п. к P3 (CI +0,63…+5,59, McNemar p=0,0167) |
| Внешний preview, 1+0.05, 4 CCRL-якоря, 320 партий | **2424,9 ± 47,5 Elo** (GreKo 15,0%, Blunder 23,8%, CT800 41,2%, Sungorus 65,0%) |

Внешний preview — оценка Ordo по CCRL-якорям (single-CPU), не официальный рейтинг CCRL; против P3-preview (`2234,8 ± 48,1`) это +190,1 Elo, согласуется с прямым A/B. Дрейф-референс отключён (`--no-reference`, exit 3), как и в предыдущем внешнем preview.

## Сборка

```sh
cmake -B build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build build
```

То же через пресеты (`CMakePresets.json`):

```sh
cmake --preset release
cmake --build --preset release
ctest --preset release-fast      # быстрые тесты; release-slow — медленные perft
cmake --preset asan && cmake --build --preset asan && ctest --preset asan-fast
cmake --preset engine-only && cmake --build --preset engine-only
```

Дефолтная конфигурация (`BUILD_TESTING=ON`) требует Python 3: smoke-тесты на нём. Сам движок Python не требует — только движок собирается так:

```sh
cmake -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF
cmake --build build
```

Санитайзеры и проверка инвариантов после каждого хода:

```sh
cmake -B build-asan -G Ninja -DCMAKE_BUILD_TYPE=Debug -DPIKE_SANITIZE=ON -DPIKE_VERIFY=ON
cmake --build build-asan
ASAN_OPTIONS=detect_leaks=0 ctest --test-dir build-asan --output-on-failure -LE slow
```

## Тесты

```sh
ctest --test-dir build --output-on-failure -LE slow   # unit, perft quick, UCI smoke, measure smoke
ctest --test-dir build --output-on-failure -L slow    # startpos d6, Kiwipete d5
```

Необязательный локальный clang-tidy по ядру (не в CI; нужен `compile_commands.json`, он
генерируется CMake):

```sh
clang-tidy -p build src/*.cpp
```

Случайные партии с судьёй на python-chess:

```sh
uv run tools/referee.py --engine ./build/pike --games 20 --jobs 4
```

`uv` сам поднимает окружение с `python-chess`: зависимость и версия Python закреплены
PEP 723-метаданными в начале `tools/referee.py`.

Измерения силы и тактики (локальный `bench/`):

```sh
python3 tools/measure.py ab --a-cmd ./build/pike --a-name PikeNew \
  --a-opt option.Hash=32 --b-cmd ./bench/engines/pike-p2/pike --b-name PikeP2 \
  --b-opt option.Hash=32 --profile ab-10+0.1 --pairs 100
python3 tools/tactics.py run --engine-cmd ./build/pike --engine-name PikeNew \
  --engine-opt option.Hash=32 --movetime-ms 1000 --jobs 8
```

## UCI

```sh
printf 'uci\nisready\nposition startpos\ngo movetime 100\nquit\n' | ./build/pike
```

Команды: `uci`, `isready`, `position [startpos|fen ...] [moves ...]`, `go`, `stop`, `ponderhit`, `quit`, `perft N` (глубина 1..6), `d`, `bench`, `setoption name Hash value N` (1..512 МБ, по умолчанию 32), `setoption name Move Overhead`, `setoption name EvalFile value <path>` (сеть B1 в PKBN v1; пусто — классический PeSTO), `Ponder`, `SyzygyPath`, `SyzygyProbeDepth`, `Syzygy50MoveRule`, `SyzygyProbeLimit`, `ucinewgame`. Полная спецификация — [`docs/UCI.md`](docs/UCI.md); семантика поиска и времени — [`CONCEPT.md`](CONCEPT.md) §6.

## Структура

- `src/` — ядро и UCI.
- `tests/` — unit/perft, дымовой UCI-тест, тесты измерительного протокола, маленькие Syzygy-фикстуры (`tests/fixtures/syzygy/`) и golden-сеть PKBN (`tests/fixtures/network/`); `network_eval.cpp` — helper для парити Python↔C.
- `docs/` — UCI-спецификация (`docs/UCI.md`), история ревью (`docs/review-log.md`) и research-записки (`docs/research/`).
- `training/` — правила и спецификация ML-экспериментов (P4+), отдельный Python-проект: `pike_train/` (данные, B1, обучение, манифест, экспорт PKBN), `scripts/` (Kaggle, разбор глубины, парити сети, фикстуры).
- `tools/referee.py` — судья случайных партий.
- `tools/measure.py`, `tools/validate_bench.py`, `tools/ladder.py`, `tools/tactics.py` — A/B, SPRT, калибровка стенда, `ladder-v1` и STS v6 guardrail.
- `.github/workflows/ci.yml` — сборка, тесты, ASan/UBSan, clang-format, ruff; `.github/dependabot.yml` — ежемесячные обновления GitHub Actions.

## Документы

- [AGENTS.md](AGENTS.md) — краткая памятка по командам, границам и правилам.
- [CONCEPT.md](CONCEPT.md) — концепция.
- [ROADMAP.md](ROADMAP.md) — фазы P0–P6 и гейты.
- [METRICS.md](METRICS.md) — метрики и протоколы.
- [COOKBOOKS.md](COOKBOOKS.md) — отложенные кукбуки.
- [docs/UCI.md](docs/UCI.md) — спецификация UCI-команд и семантики поиска.
- [docs/review-log.md](docs/review-log.md) — история циклов ревью; [docs/test-audit.md](docs/test-audit.md) — аудит smoke-тестов; [docs/fuzzing.md](docs/fuzzing.md) — опциональные libFuzzer-цели FEN/UCI.
- [docs/research/openbench.md](docs/research/openbench.md) — оценка применимости OpenBench; [docs/research/kaggle-cpu.md](docs/research/kaggle-cpu.md) — CPU Kaggle против локального Mac; [docs/research/incremental-cnn.md](docs/research/incremental-cnn.md) — идея инкрементального CNN-оценщика для P4.
- [training/README.md](training/README.md) — правила ML-экспериментов; [training/SPEC.md](training/SPEC.md) — форматы манифеста, реестра артефактов и контракта сети.
- [CHANGELOG.md](CHANGELOG.md) — изменения и bench-подписи.

Лицензия: GPL-3.0-or-later (GNU GPL v3 или любая более поздняя версия), см. [LICENSE](LICENSE).
