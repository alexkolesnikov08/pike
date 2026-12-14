# Changelog

Все изменения — в этом файле. Формат: Keep-a-Changelog.

## [Unreleased]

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

### Подписи
- `bench` (P0, perft-набор): `Nodes searched : 4900724` (1 поток, Release, Apple M1 Pro).
