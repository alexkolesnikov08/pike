# Pike — блиц-движок на C++20

UCI-движок без внешних зависимостей. Упор на блиц, без привязки к одному контролю времени. Цель: 2300+ Elo в один поток — хорошо, 2550±50 — отлично.

Статус: P0–P3 закрыты; следующий этап — P4 (сеть). P3 — таблица транспозиций (`Hash` 1..512 МБ), PVS, killers/history, NMP, futility, LMR, aspiration, check extension, time management soft/hard; PeSTO-оценка и quiescence. Сети и реранкера пока нет.

## Результаты

P3 — поиск и PeSTO-оценка, один поток, без сети:

| Проверка | Результат |
|---|---:|
| Внешний preview, 1+0.05, 4 CCRL-якоря, 320 партий | **~2250 Elo** (95% CI 2200–2310) |
| `ladder-v1`, 10+0.1, фиксированный пул | **2314,5 ± 166,9** |
| P3 против P2, A/B 10+0.1, 50 пар / 100 партий | **+576,2** (95% CI +460…+959) |
| P3 против P2, screen 1+0.05, 100 пар / 200 партий | **+478,0** (95% CI +398…+615) |
| STS v6, 1 с на позицию | **519/1188** (43,7%) |

Внешний preview — оценка Ordo по CCRL-якорям (single-CPU), не официальный рейтинг CCRL; все 320 партий завершились штатно. `ladder-v1` — внутренняя шкала, с CCRL не сравнивается.

## Сборка

```sh
cmake -B build -G Ninja -DCMAKE_BUILD_TYPE=Release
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

Команды: `uci`, `isready`, `position [startpos|fen ...] [moves ...]`, `go`, `stop`, `quit`, `perft N` (глубина 1..6), `d`, `bench`, `setoption name Hash value N` (1..512 МБ, по умолчанию 32), `ucinewgame` (очищает TT). `setoption`/`ucinewgame` во время поиска сначала останавливают поток поиска.

`go` понимает `wtime`, `btime`, `winc`, `binc`, `movetime`, `movestogo`, `depth`, `nodes`, `infinite`. Time management: `soft` проверяется между итерациями (новая итерация не стартует после 50% soft), `hard` — внутри поиска каждые 1024 узла, `hard ≤ min(3·soft, 0.81·usable)`; явный `movetime` идёт до своего дедлайна. Ponder не рекламируется и не поддерживается (отклоняется без запуска поиска).

Соглашение о ничьих: 50-ходовое правило трактуется как автоматическая ничья при `rule50 >= 100` (ход пешкой или взятие на 100-м полуходе игру не переоткрывают), но мат имеет приоритет. FIDE-вариант «ничья по заявлению» не моделируется.

`bench` в P0 считает perft-набор. Подпись: `Nodes searched : 4900724`.

## Структура

- `src/` — ядро и UCI.
- `tests/` — unit/perft, дымовой UCI-тест и тесты измерительного протокола.
- `tools/referee.py` — судья случайных партий.
- `tools/measure.py`, `tools/validate_bench.py`, `tools/ladder.py`, `tools/tactics.py` — A/B, SPRT, калибровка стенда, `ladder-v1` и STS v6 guardrail.
- `.github/workflows/ci.yml` — сборка, тесты, ASan/UBSan, clang-format.

## Документы

- [CONCEPT.md](CONCEPT.md) — концепция.
- [ROADMAP.md](ROADMAP.md) — фазы P0–P6 и гейты.
- [METRICS.md](METRICS.md) — метрики и протоколы.
- [COOKBOOKS.md](COOKBOOKS.md) — отложенные кукбуки.
- [CHANGELOG.md](CHANGELOG.md) — изменения и bench-подписи.

Лицензия: GPLv3, см. [LICENSE](LICENSE).
