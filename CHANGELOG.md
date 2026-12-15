# Changelog

Все изменения — в этом файле. Формат: Keep-a-Changelog.

## [Unreleased]

### Добавлено
- P2 baseline: PeSTO-оценка (материал, PST, tapered mg/eg, tempo, пара слонов), negamax/alpha-beta, quiescence, MVV-LVA, iterative deepening, UCI `info` с depth/score/nodes/time/pv.
- Простейший бюджет времени для `go wtime/btime`; `go depth/nodes/movetime/infinite` работают.
- Протокол измерений 1.1 (`METRICS.md`): A/B fixed-N, SPRT `model=logistic`, пул `ladder-v1`, парные pentanomial 95% CI, манифест до старта с SHA256 книги/движков, запрет `-recover`, калибровка стенда.
- `tools/measure.py`: PGN-анализ, W/D/L, пары, Elo/CI/LOS/SPRT LLR, запуск A/B и SPRT с проверкой условий и сверкой с логом fastchess; `tools/validate_bench.py` и `tools/fake_scripted_uci.py` — калибровка известными Elo (+107.54/-107.54/0), SPRT H1/H0, no-op и повтор seed.
- `tools/ladder.py` — пул `ladder-v1` (`anchors.csv`, калибровка якорей, гаунтлет Ordo, проверка дрейфа референса); `tools/tactics.py` — сюита STS v6 (1188 позиций, guardrail).
- `tests/measure_smoke.py` и CTest `measure_smoke`.
- P3: таблица транспозиций (по умолчанию 32 МБ, UCI `Hash` 1..512), запись хранит `key`, хэш контекста повторений `history` и `rule50`; глубинный приоритет замены и освобождение памяти при resize. PVS, killers/history, TT-move ordering, check extension +1, NMP R=2 при d≥3 (с гардами на материал, пат и 50-ходовое правило), futility d1 300 cp (только не-PV и без обратимого контекста), LMR `1 + ln(d)·ln(i)/2`, aspiration ±25 cp при d≥5.
- P3: time management soft/hard (`usable/20 + inc/2`, `hard ≤ min(3·soft, 0.81·usable)`, запас 30 мс, min think 20 мс), проверка hard каждые 1024 узла, запрет новой итерации после 50% soft, ужесточение до hard после fail-low/смены лучшего хода; явный `movetime` не режется soft-гейтом. `setoption`/`ucinewgame` останавливают поиск перед изменением TT; строгий разбор `Hash`.
- P3: `Position::make_null/unmake_null` для null move; PV не обрывается TT-cutoff на PV-узлах; оценки, зависящие от повторений, не сохраняются в TT.

### Исправлено
- P3-ревью: гонка/UAF при `setoption Hash`/`ucinewgame` во время поиска, утечка контекста 50-ходового правила и повторений через TT, превышение лимита узлов на PVS re-search, шкала history выше взятий, неполный PV на прогретом TT, замена глубоких записей TT, null move без инкремента `rule50`, NMP на патовой позиции, futility на PV/повторениях, залипание `force_hard`, двойное продление шаха на горизонте, переполнение времени при огромных часах.
- PeSTO PST перевёрнуты: белые используют `sq ^ 56`, чёрные — `sq`. До этого движок играл с инвертированной доской.
- Поиск видит повторения, 50-ходовое правило и недостаточный материал; добавлена конверсия KQK/KRK/KBNK/KPK.
- `go infinite` не печатает `bestmove` до `stop`; лимит `go nodes` проверяется на каждом узле; счётчики узлов не дублируются.
- Бюджет времени учитывает `movestogo`, оставляет запас на GUI и не тратит 10 мс при почти нулевом остатке; проверка дедлайна чаще. Атомики `stop`/`suppress_bestmove` упорядочены.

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
