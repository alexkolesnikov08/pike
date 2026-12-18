# Pike — блиц-движок на C++20

UCI-движок без внешних зависимостей. Упор на блиц, без привязки к одному контролю времени. Цель: 2300+ Elo в один поток — хорошо, 2550±50 — отлично.

Статус: P0–P3 закрыты; следующий этап — P4 (сеть). P3 — таблица транспозиций (`Hash` 1..512 МБ), PVS, killers/history, NMP, futility, LMR, aspiration, check extension, time management soft/hard; PeSTO-оценка и quiescence. Сети и реранкера пока нет.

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

## Сборка

```sh
cmake -B build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build build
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

Случайные партии с судьёй на python-chess:

```sh
uv run tools/referee.py --engine ./build/pike --games 20 --jobs 4
```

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

Команды: `uci`, `isready`, `position [startpos|fen ...] [moves ...]`, `go`, `stop`, `ponderhit`, `quit`, `perft N` (глубина 1..6), `d`, `bench`, `setoption name Hash value N` (1..512 МБ, по умолчанию 32), `ucinewgame` (очищает TT). `ucinewgame` во время поиска сначала останавливает поток поиска; `setoption name Hash value N` — только для валидной опции `Hash` (имя и значение 1..512): невалидная/чужая опция (например, `setoption name Hash value 999` или неизвестное имя) отклоняется без остановки поиска, и продолжающийся поиск не глушится.

`go` понимает `wtime`, `btime`, `winc`, `binc`, `movetime`, `movestogo`, `depth`, `nodes`, `infinite`, `searchmoves <ходы...>` и `mate`. Эффективная глубина итераций ограничена 128 (`kMaxSearchDepth`, MAX_PLY). `searchmoves` реально ограничивает корневые ходы перечисленными легальными ходами; невалидный или пустой список — ошибка без запуска поиска, активный `infinite` при этом не останавливается. `mate` не поддерживается: предупреждение и обычный поиск без ограничения mate (fallback). Предупреждение `mate not supported` печатается только после успешной валидации `go` (невалидный `go mate ...` его не печатает и поиск не запускает). Единственный легальный корневой ход (с учётом `searchmoves`; в том числе ровно один ход на известном ничейном корне — терминальные корни с 0 ходов идут прежним путём одной итерации, но при истёкшем дедлайне (`go movetime 0` и т.п.) `check_limits()` прерывает цикл до negamax: info нет, может быть только `bestmove 0000`) играется сразу без поиска. Info-строка `depth 1 score cp 0 nodes 0` с pv из этого хода эмитится, только если к моменту shortcut не сработал внешний `stop` и не истёк дедлайн (`!check_limits()`); при истёкшем/нулевом лимите (`go movetime 0`, нулевой TM-бюджет) движок сразу отдаёт `bestmove` без info — как обычный поиск на истёкшем дедлайне. Time management: остаток и инкремент перед расчётом насыщаются 24 ч; `soft` проверяется между итерациями (новая итерация не стартует после 50% soft, кроме нестабильной прошлой итерации — `unstable_last_`, fail-low на корне или смена лучшего хода: тогда следующая стартует и при `elapsed > soft/2`, вплоть до hard; CONCEPT §6), `hard` — внутри поиска каждые 1024 узла, при `usable <= 2 мс` — `soft = hard = 0`; иначе `hard = min(max(3·base, 20 мс), floor(0.81·usable))` (подъём `soft` к 20 мс, но не выше hard, — CONCEPT §6); явный `movetime` идёт до своего дедлайна. Внутренний поиск учитывает явные временные лимиты и при `infinite` (например, `go ponder infinite ...` с лимитом после `ponderhit` завершается по лимиту и печатает `bestmove`), но plain `go infinite` (без `ponder`) по-прежнему печатает `bestmove` только после `stop` — обёртка ждёт `stop` даже после завершения внутреннего поиска по лимиту. Ponder не рекламируется опцией, но поддерживается минимально: `go ponder ...` открывает ponder-сессию и не запускает поиск до `ponderhit`/`stop`; после `ponderhit` идёт обычный поиск с лимитами (бюджет времени считается от `ponderhit`) и печатается `bestmove`; `go ponder infinite depth 1` после `ponderhit` завершается и печатает `bestmove`; `stop` до `ponderhit` отдаёт `bestmove`; `position`/`ucinewgame`/`quit`/новый `go` подавляют или заменяют ponder как раньше.

Соглашение о ничьих: 50-ходовое правило трактуется как автоматическая ничья при `rule50 >= 100` (ход пешкой или взятие на 100-м полуходе игру не переоткрывают), но мат имеет приоритет. FIDE-вариант «ничья по заявлению» не моделируется.

`bench` в P0 считает perft-набор. Подпись: `Nodes searched : 4900724`.

## Структура

- `src/` — ядро и UCI.
- `tests/` — unit/perft, дымовой UCI-тест и тесты измерительного протокола.
- `training/` — правила и спецификация ML-экспериментов (P4+), отдельный Python-проект; сейчас только документы.
- `tools/referee.py` — судья случайных партий.
- `tools/measure.py`, `tools/validate_bench.py`, `tools/ladder.py`, `tools/tactics.py` — A/B, SPRT, калибровка стенда, `ladder-v1` и STS v6 guardrail.
- `.github/workflows/ci.yml` — сборка, тесты, ASan/UBSan, clang-format.

## Документы

- [CONCEPT.md](CONCEPT.md) — концепция.
- [ROADMAP.md](ROADMAP.md) — фазы P0–P6 и гейты.
- [METRICS.md](METRICS.md) — метрики и протоколы.
- [COOKBOOKS.md](COOKBOOKS.md) — отложенные кукбуки.
- [training/README.md](training/README.md) — правила ML-экспериментов; [training/SPEC.md](training/SPEC.md) — форматы манифеста, реестра артефактов и контракта сети.
- [CHANGELOG.md](CHANGELOG.md) — изменения и bench-подписи.

Лицензия: GPLv3, см. [LICENSE](LICENSE).
