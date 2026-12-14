# Changelog

Все изменения — в этом файле. Формат: Keep-a-Changelog.

## [Unreleased]

### Добавлено
- P2 baseline: PeSTO-оценка (материал, PST, tapered mg/eg, tempo, пара слонов), negamax/alpha-beta, quiescence, MVV-LVA, iterative deepening, UCI `info` с depth/score/nodes/time/pv.
- Простейший бюджет времени для `go wtime/btime`; `go depth/nodes/movetime/infinite` работают.

## [0.1.0] - 2026-12-14

### Документы
- CONCEPT 1.0, ROADMAP 1.0, METRICS 1.0. Шкала: 2300+ — хорошо, 2550+-50 — отлично.
- База: SF11 классика. Учитель: SF19 d12.
- Стратегия: beam-5, оценщик + реранкер, practicality внутренний флаг.
- Ресурсы: CPU — игра, Mac GPU — опыты, Kaggle 2xT4 — учёба сети.
- Версии документов не являются версией движка: движок пока 0.1.0.

### Добавлено
- P0.1: CMake (C++20, Ninja, `PIKE_SANITIZE`, `PIKE_VERIFY`), CI (Ubuntu/macOS, ASan/UBSan, clang-format), `.clang-format`.
- P0.2: битборды и магия, FEN, Zobrist, make/unmake, права рокировки, en passant, промоушены.
- P0.3: генерация псевдолегальных ходов, perft. Гейт: startpos d6 = 119060324, Kiwipete d5 = 193690690; quick-набор 6 позиций.
- P0.4: UCI-скелет, поиск в отдельном потоке, случайный выбор хода, `stop` за миллисекунды, `perft` (глубина 1..6), `d`, `bench`.
- `tools/referee.py`: 1000 случайных партий с судьёй python-chess, параллельно, без нелегальных ходов.
- `tests/uci_smoke.py`: `uci`, `isready`, `position`, `go`, `stop`, `quit`, `perft`, `d`, отказ на нелегальный ход, `0000` в терминальной позиции, EOF во время поиска.

### Исправлено
- Нелегальные FEN с королём соперника под боем и соседними королями отклоняются; генерация не берёт вражеского короля, `king_square`/`lsb_square` защищены.
- FEN с невозможным материалом (>8 пешек или >16 фигур на сторону) отклоняется; `MoveList` расширен до 512 и при переполнении аварийно завершается, а не пишет за границу.
- En passant хэшируется только при наличии легального взятия (связанная пешка не меняет ключ). FEN с занятой клеткой старта двойного хода отклоняется.
- `Position` сам инициализирует таблицы атак; инициализация битбордов и Zobrist потокобезопасна.
- `go movetime` уважает запрошенное время; `quit`/EOF не печатают лишний `bestmove`; SIGPIPE игнорируется.
- `perft` в UCI ограничен глубиной 6; полный набор — `pike_tests --full`, который теперь гоняет и unit-тесты.

### Подписи
- `bench` (P0, perft-набор): `Nodes searched : 4900724` (1 поток, Release, Apple M1 Pro).
