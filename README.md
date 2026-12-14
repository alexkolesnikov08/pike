# Pike — блиц-движок 3+2 на C++20

UCI-движок без внешних зависимостей. Цель: 2300+ Elo на 3+2 в один поток — хорошо, 2550±50 — отлично.

Статус: P0 закрыт. P2 baseline в работе: доска, FEN, Zobrist, make/unmake, генерация ходов, perft, UCI, negamax/alpha-beta с quiescence, MVV-LVA, PeSTO-оценка. Сети и реранкера ещё нет.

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
ctest --test-dir build --output-on-failure -LE slow   # unit, perft quick, UCI smoke
ctest --test-dir build --output-on-failure -L slow    # startpos d6, Kiwipete d5
```

Случайные партии с судьёй на python-chess:

```sh
uv run tools/referee.py --engine ./build/pike --games 20 --jobs 4
```

## UCI

```sh
printf 'uci\nisready\nposition startpos\ngo movetime 100\nquit\n' | ./build/pike
```

Команды: `uci`, `isready`, `position [startpos|fen ...] [moves ...]`, `go`, `stop`, `quit`, `perft N` (глубина 1..6), `d`, `bench`.

`go` понимает `wtime`, `btime`, `winc`, `binc`, `movetime`, `movestogo`, `depth`, `nodes`, `infinite`. В P2 бюджет времени грубый, полноценный time management — в P3. Ponder не рекламируется и не поддерживается. `setoption` и `ucinewgame` принимаются как no-op.

`bench` в P0 считает perft-набор. Подпись: `Nodes searched : 4900724`.

## Структура

- `src/` — ядро и UCI.
- `tests/` — unit/perft и дымовой UCI-тест.
- `tools/referee.py` — судья случайных партий.
- `.github/workflows/ci.yml` — сборка, тесты, ASan/UBSan, clang-format.

## Документы

- [CONCEPT.md](CONCEPT.md) — концепция.
- [ROADMAP.md](ROADMAP.md) — фазы P0–P6 и гейты.
- [METRICS.md](METRICS.md) — метрики и протоколы.
- [COOKBOOKS.md](COOKBOOKS.md) — отложенные кукбуки.
- [CHANGELOG.md](CHANGELOG.md) — изменения и bench-подписи.

Лицензия: GPLv3, см. [LICENSE](LICENSE).
