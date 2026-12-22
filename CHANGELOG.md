# Changelog

Все изменения — в этом файле. Формат: Keep-a-Changelog.

История циклов ревью P2–P3 вынесена в [`docs/review-log.md`](docs/review-log.md) (содержимое и даты
сохранены).

Промежуточные этапы P0–P5 — этапы разработки, а не релизы: теги и GitHub Releases не
создавались. Версия движка в CMake и `uci` — `0.1.0`; состояния различаются этапами P* и
SHA коммитов. Релиз `v1.0.0` запланирован на P6.

## [Unreleased]

### Добавлено
- P3.1: база блока — P3 (`main@637f1bf`, бинарник `pike-p3-637f1bf`, SHA256 `91b490449b2471e97b835e099f9b0b2047f57df092295e83eaf5046adf3ff85e`, bench: `Nodes searched : 4900724`); промежуточные состояния идентифицируются SHA, итог — P3.1.
- P3.1 (#28): SEE (`see`/`see_ge` в `src/see.{h,cpp}`) на битбордах и атаках: размены, связки, взятие на проходе, превращения (включая прирост материала и перевзятие пешкой с превращением), король как перевзватывающий атакующий, тихие ходы как оценка подбоя фигуры на клетке назначения. Сортировка ходов делит взятия на хорошие и плохие по SEE (MVV-LVA внутри полос, плохие — после тихих; плохие взятия с превращением — вниз, тихие превращения — вверх). В negamax SEE-отсечения на малых глубинах только для не-PV/не-корня/не шаха, не для ходов с шахом и не для первого легального хода (SEE считается до `do_move`): плохие реальные взятия при `depth <= 6` с SEE < 0 и тихие ходы при `depth <= 4` с SEE < `-100 * depth`; тихие превращения не отсекаются. В qsearch — отсечение только реальных взятий (обычные и e.p.) с SEE < 0 вне шаха и не дающих шах; тихие превращения не отсекаются. Unit-тесты SEE (включая перевзятие с превращением и короля) и дискриминирующие поисковые регрессии добавлены (в т.ч. на реальное срабатывание negamax-отсечений); bench-подпись не меняется (`Nodes searched : 4900724`), perft не затронут.
- Запланирован P3.1 (issues #28–#38): SEE, staged movegen, RFP, razoring, LMP, IIR, history gravity/countermove/continuation с переносом между ходами, TT static eval/aging/кластеры, time management, настоящий pondering, Syzygy. Correction history отложена (#39).
- В `training/README.md` добавлен бэклог идей P4 (threats-входы, pawn-pair features, layer stacks, QAT), чтобы не потерять.
- Опциональные libFuzzer-цели (`PIKE_FUZZ=ON`, вне CI): `pike_fuzz_fen` (FEN round-trip) и `pike_fuzz_uci` (`position`/`go`/`setoption` без запуска поиска и тяжёлых команд), seed-корпус в `fuzz/corpus/`, инструкция — `docs/fuzzing.md`.
- Локальный `.clang-tidy` с набором `bugprone-*` (шумные для шахматного кода проверки отключены с обоснованием); команда `clang-tidy -p build src/*.cpp` добавлена в README/AGENTS, в CI не подключена. Реальных багов при первом прогоне не найдено.
- Research-заметка `docs/research/incremental-cnn.md`: идея инкрементального CNN-оценщика для P4 — dirty-регион после хода, рост рецептивного поля на 8×8, архитектура с неглубоким trunk и тяжестью в pointwise/голове, внимание в голове vs внутри trunk, стоимость MAC, контракт паритета и план проверок.
- Правила и спецификация ML-экспериментов (P4+): `training/README.md` — рабочий цикл, границы с ядром и `tools/`, что кладётся в git, хранение весов/датасетов в Kaggle/HF, MLflow-ready запись; `training/SPEC.md` — форматы ID, конфига, манифеста (`schema: 1`), реестра артефактов `training/artifacts.jsonl` и контракта сети Python↔C. `training/runs/` gitignored, `training/results/` участвует в git.
- P2 baseline: PeSTO-оценка (материал, PST, tapered mg/eg, tempo, пара слонов), negamax/alpha-beta, quiescence, MVV-LVA, iterative deepening, UCI `info` с depth/score/nodes/time/pv.
- Простейший бюджет времени для `go wtime/btime`; `go depth/nodes/movetime/infinite` работают.
- Протокол измерений 1.1 (`METRICS.md`): A/B fixed-N, SPRT `model=logistic`, пул `ladder-v1`, парные pentanomial 95% CI, манифест до старта с SHA256 книги/движков, запрет `-recover`, калибровка стенда.
- `tools/measure.py`: PGN-анализ, W/D/L, пары, Elo/CI/LOS/SPRT LLR, запуск A/B и SPRT с проверкой условий и сверкой с логом fastchess; `tools/validate_bench.py` и `tools/fake_scripted_uci.py` — калибровка известными Elo (+107.54/-107.54/0), SPRT H1/H0, no-op и повтор seed.
- `tools/ladder.py` — пул `ladder-v1` (`anchors.csv`, калибровка якорей, гаунтлет Ordo, проверка дрейфа референса); `tools/tactics.py` — сюита STS v6 (1188 позиций, guardrail).
- `tests/measure_smoke.py` и CTest `measure_smoke`.
- P3: таблица транспозиций (по умолчанию 32 МБ, UCI `Hash` 1..512), запись хранит `key`, хэш контекста повторений `history` и `rule50`; глубинный приоритет замены и освобождение памяти при resize. PVS, killers/history, TT-move ordering, check extension +1, NMP R=2 при d≥3 (с гардами на материал, пат и 50-ходовое правило), futility d1 300 cp (только не-PV и без обратимого контекста), LMR `1 + ln(d)·ln(i)/2`, aspiration ±25 cp при d≥5.
- P3: time management soft/hard (`compute_time_budget`): часы насыщаются на 24 ч (`remaining = min(raw_remaining, 24 ч)`, `increment = clamp(raw_increment, 0, 24 ч)`), `usable = max(0, remaining − 30 мс)`, `div = movestogo > 0 ? movestogo : 20`, `base = min(usable/div + increment/2, 24 ч)`, `hard_cap = floor(0.81·usable)`, `hard = min(max(3·base, 20 мс), hard_cap)`, `soft = base`; если `hard < soft` → `soft = hard`; при `usable ≤ 2 мс` `soft = hard = 0`, иначе если `soft < 20 мс` → `soft = min(hard, 20 мс)`), проверка hard каждые 1024 узла, запрет новой итерации после 50% soft, ужесточение до hard после fail-low/смены лучшего хода; явный `movetime` не режется soft-гейтом. `setoption`/`ucinewgame` останавливают поиск перед изменением TT; строгий разбор `Hash`.
- P3: `Position::make_null/unmake_null` для null move; PV не обрывается TT-cutoff на PV-узлах; оценки, зависящие от повторений, не сохраняются в TT.
- P3: минимальный ponder, `searchmoves`, shortcut единственного легального корневого хода и строгая валидация `go` (подробно — [`docs/UCI.md`](docs/UCI.md)).

### Изменено
- Документы: убраны отдельные версии документов (`ROADMAP`, `CONCEPT`, `METRICS`, `training/`) и упоминания `v0.2–v0.4`; идентификация — этапы `P*` и SHA коммитов. Зафиксирована база `P3` для блока `P3.1`.
- CI: изменения только в `docs/**` или `**/*.md` больше не запускают workflow (paths-ignore для push и pull_request); изменения кода/конфигов запускают как раньше.
- Аудит smoke-тестов стенда (`docs/test-audit.md`): убраны дубли LLR signed-zero, tactics timeout и лишний дубль шестипольного EPD, все `test_rNN_*` переименованы по проверяемому поведению; независимые оракулы, fail-closed проверки и регрессии из CHANGELOG сохранены.
- Тесты стенда разбиты из монолита `tests/measure_smoke.py` (~12k строк) на модули по подсистемам: `measure_smoke.py`, `ladder_smoke.py`, `tactics_smoke.py`, `referee_smoke.py`, `validate_bench_smoke.py` и `common_smoke.py` (кросс-инструментные адаптеры); общие фикстуры и помощники вынесены в `tests/smoke_common.py`, большие `test_r20…r28_regressions` разбиты на отдельные тесты по блокам, CTest получил отдельную запись на каждый модуль.
- UCI: ожидание `ponderhit`/`stop` для `go ponder` и `go infinite` переведено с polling `sleep_for(1ms)` на `condition_variable` с изменением флагов под мьютексом; поведение ponder/infinite и подавление bestmove сохранены.
- `SearchResult` очищен от тестовой диагностики (`blocked_double_nulls`, `aspiration_fail_low`, `aspiration_fail_high`); регрессии NMP и aspiration по-прежнему ловятся поведением (`nodes`/`score`/`depth`/`best`).
- Документы: план P4 уточнён — baseline плоский MLP по доске, HalfKA — вторая сеть/reference, затем свёртки (несколько вариантов) и свёртки + channel attention (SE/CBAM); P4 (оценщик) и P5 (реранкер) — отдельные сети и этапы, общий backbone не требуется.
- `.gitignore`: корневое `results/` ограничено `/results/`, добавлен `training/runs/` — чтобы `training/results/` можно было коммитить, а сырьё запусков оставалось локальным.
- Документы: убрана привязка к 3+2 из названия и описания проекта — Pike позиционируется как блиц-движок без фиксации одного контроля времени. Профиль `ab-3+2` переименован в `ab-blitz` (`METRICS` 1.2, условия замера те же).
- `README.md`: добавлен блок результатов P3 (внешний preview ~2250 Elo, `ladder-v1` 2314,5 ± 166,9, A/B против P2, STS v6) и актуальный статус P0–P3.
- CMake: при включённом `BUILD_TESTING` Python 3 для smoke-тестов теперь `REQUIRED`; только движок без Python собирается с `-DBUILD_TESTING=OFF` (см. `README.md`). Обновлены тесты и документация.

### Исправлено
- `src/eval.cpp`: добавлен явный `#include <cstdlib>` для `std::abs` — сборка Homebrew Clang 23 без транзитивного include (обнаружено при сборке fuzz-целей).
- UCI `setoption Hash`: новый буфер TT выделяется до остановки поиска; при ошибке аллокации печатается `Hash resize failed`, активный поиск продолжается со старой таблицей, после успешной аллокации поиск останавливается и таблица подменяется атомарно (`TranspositionTable::swap`).
- Поиск: при единственном легальном корневом ходе (включая `searchmoves`) вместо выдуманного `score cp 0` выполняется одна честная итерация `depth 1` с quiescence и детекцией мата/терминала; `nodes > 0`, `bestmove` по-прежнему быстрый, истёкший дедлайн (`movetime 0`) отдаёт ход без info.
- UCI `go mate N`: аргумент разбирается строго (целое положительное в пределах `int`); `go mate` без числа, мусор, ноль, отрицательное или переполненное значение отклоняются без запуска поиска и без остановки активного `infinite`. Валидный `go mate N` по-прежнему печатает одно предупреждение и ищет обычным образом.
- `tools/measure.py`: знак NaN в nonfinite-токенах fastchess (`-nan`/`+nan`) нормализуется к `nan`, поэтому вырожденный `WL/DD Ratio` 0/0 больше не даёт ложный `VOID`; различение `nan`/`±inf` сохранено, регрессия добавлена в `tests/measure_smoke.py`.
- Тесты и стенд: расширены быстрые тесты `measure_smoke` (argv fastchess, негативные PGN-фикстуры, guard-ветки, поля LOS/nElo); `validate_bench.py` пересчитывает ожидаемые 95% CI от `--fake-pairs`. `Threads::Threads` подключён к `pike_core` как `PUBLIC`.
- PeSTO PST перевёрнуты: белые используют `sq ^ 56`, чёрные — `sq`. До этого движок играл с инвертированной доской.
- Поиск видит повторения, 50-ходовое правило и недостаточный материал; добавлена конверсия KQK/KRK/KBNK.
- `go infinite` не печатает `bestmove` до `stop`; лимит `go nodes` проверяется на каждом узле; счётчики узлов не дублируются.
- Бюджет времени учитывает `movestogo`, оставляет запас на GUI и не тратит 10 мс при почти нулевом остатке; проверка дедлайна чаще. Атомики `stop`/`suppress_bestmove` упорядочены.
- UCI `go` (второе ревью): невалидный `go` не останавливает активный `go infinite` и не печатает лишний `bestmove`; `go mate` не подвешивает GUI — предупреждение и обычный поиск без ограничения mate (`searchmoves` с тех пор реально ограничивает корневые ходы, см. четвёртый цикл ревью ниже); явные `depth`/`nodes` при `go infinite` теперь действуют, при этом `bestmove` до `stop` по-прежнему не печатается.
- `tools/measure.py`: шкала LOS приведена к 0..1 (в отчёте 100.00% вместо 10000%); бессходовые партии в PGN не теряются и не склеиваются, а считаются ошибкой, короткие дебютные пары проверяются корректно; параметры SPRT с насыщением Elo отвергаются до запуска; `--pairs`/`--max-pairs`, несовместимые с режимом, CLI молча не отбрасывает.
- `tools/ladder.py`: проверка дрейфа референса fail-closed — без Ordo/CI/`declared_elo`/референса/якоря успешного кода 0 нет; без референса и без `--no-reference` — ошибка до замера, явный `--no-reference` формирует отчёт с пометкой об отключённой проверке дрейфа, но возвращает 3; `declared_elo` должен быть конечным, reference распознаётся регистронезависимо.
- `tools/tactics.py`: строгие c9/UCI и bm-LAN, отказ на SAN без c9; строгая валидация опций, timeout и movetime; ошибки движка и битый `bestmove` считаются ошибками, сбои воркеров не теряют результаты.
- P3-ревью (поиск/UCI): строгая валидация `go`, реальное ограничение корня `searchmoves`, минимальный ponder, shortcut единственного хода; мат приоритетнее 50-ходовой, пат в qsearch, повторения на корне, гарды NMP/futility/aspiration/LMR, лимит `nodes` на всех узлах, история в 64 битах, детерминированный tie-break и Q16 LMR; подробности — [`docs/review-log.md`](docs/review-log.md).
- P3-ревью (позиция/TT): защита от переполнений и дублей прав рокировки в FEN, пустые записи TT, контекст повторений/`rule50`, обработка `bad_alloc` при `setoption Hash`.
- P3-ревью (стенд/тесты): fail-closed проверки и герметичные smoke-тесты `measure`/`ladder`/`tactics`/`referee`/`validate_bench`; подробности — [`docs/review-log.md`](docs/review-log.md).
- После ревью (замер силы): tie-break `order_moves` по значению `Move` (`a < b`) ставил равные по оценке ходы по младшим полям и стоил ~54 Elo; заменён на tie-break по индексу генерации (равные оценки сохраняют порядок генерации ходов, детерминизм node-counts сохранён). Внешний preview 1+0.05 по 4 CCRL-якорям (GreKo 2759, Blunder 2662, CT800 2520, Sungorus 2240): post-review до фикса 49,0/320 (2168,7 ± 49,6), pre-review 66,5/320 (2251,1 ± 50,3; исторический 2250,6 ± 47,3), с фиксом 63,0/320 (2234,8 ± 48,1). Прямой A/B `screen-1+0.05` с фиксом против pre-review: 75/87/38, +65,0 Elo (95% CI +29,7…+101,7). Канонический A/B `10+0.1` (100 пар) с фиксом против pre-review: 60/92/48, +20,9 Elo (95% CI −12,3…+54,4, LOS 89,1%, INCONCLUSIVE); при этом post-review до фикса был −54,3 Elo (CI −91,5…−18,3), то есть багрегрессия устранена, а +65 Elo со скрина на медленном контроле не подтвердился. После фикса пересняты ориентиры P3: `ladder-v1` 2513,0 ± 178,9 (дрейф PikeP2 OK), STS v6 543/1188 (+2,02 п.п. к pre-review, McNemar p=0,0618), A/B против P2 `ab-10+0.1` 98/2/0, +798,3 Elo (CI +646,8…unbounded), `screen-1+0.05` 188/10/2, +576,2 Elo (CI +495,3…+722,6); README обновлён.

## [0.1.0] - 2026-12-14

### Документы
- CONCEPT 1.0, ROADMAP 1.0, METRICS 1.0. Шкала: 2300+ — хорошо, 2550+-50 — отлично.
- База: SF11 классика. Учитель: SF19 d12.
- Стратегия: beam-5, оценщик + реранкер, practicality внутренний флаг.
- Ресурсы: CPU — игра, Mac GPU — опыты, Kaggle 2xT4 — учёба сети.
- Версия движка — 0.1.0.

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
