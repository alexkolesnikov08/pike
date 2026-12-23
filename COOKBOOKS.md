# Pike — отложенные кукбуки (ждут своего часа)

**Статус:** собрано из 10 подборок 2026-12-14. Гиперы не подбираем сейчас. Открывать только когда фаза началась.
**Пины:** SF11 tag `sf_11` (`c3483fa`, 2020-01-18). Учитель — официальный Stockfish n5000 binpack (CC0 на Kaggle; ≈d12 по глубине, SF16/17; см. [`docs/research/teacher-nodes-5000.md`](docs/research/teacher-nodes-5000.md)) — pin commit + sha256 и net в журнал датасета. Книги — pin commit + SHA256.

Оглавление: P0 → P1 → P2 → P2-P3 → P3 → P4.

---

## P0 — с чего начать писать

- [CPW Getting Started](https://www.chessprogramming.org/Getting_Started) — карта board→perft→UCI→search/eval (зеркало recovery, read-only).
- [Billy Levin](https://billylevin.dev/posts/chess-engine-programming) — человеческое оглавление.
- [BBC Bitboard in C](https://github.com/maksimKorzh/bbc) — главный кандидат: bitboards + magic + perft + UCI + negamax→PVS/LMR/NMP/TT, ~1950–2090 Elo. Минус: copy/make вместо make/unmake.
- [Vice / Bluefever](https://github.com/bluefeversoft/vice) — медленно, mailbox-доска, брать идеи поиска. Код MIT.
- TSCP — только чтение, форкать нельзя. У нас это якорь P1 (~1700).
- Форк проще SF11 если надо: Ethereal ≤12.75, Berserk ≤5 (оба C, до-NNUE; pin commit SHA в журнал).

---

## P1 — стенд

Книги и якоря не дублируем — см. `ROADMAP.md` (8moves_v3 + UHO, TSCP/SF@nodes/Senpai). Здесь только команды.

- [fastchess man](https://github.com/Disservin/fastchess/blob/master/man.md) — ветка `master`, не `main`. Пин: `fastchess --version` в журнал.
- [Stockfish Running Fastchess](https://official-stockfish.github.io/docs/fishtest-wiki/Running-Fastchess.html) — fishtest-эквивалент adjudication.
- [Hammer SPRT](https://dannyhammer.github.io/engine-testing-guide/sprt.html) — ввод: `[0,10]` для слабых, `[0,5]` для сильных, границы ±2.944.
- [CPW SPRT канонический](https://www.chessprogramming.org/Sequential_Probability_Ratio_Test) — формулы LLR, почему pentanomial.
- [vdBergh pentanomial](https://github.com/vdBergh/pentanomial) — симулятор, penta быстрее триномиальной на ~20%.
- [Ordo](https://github.com/michiguel/Ordo) — `-y` loose anchors, `-s` симуляции. Имя в CSV равно имени в PGN побуквенно.
- [official-stockfish/books](https://github.com/official-stockfish/books) — источник книг, pin по commit + SHA256.

Чеклист: SHA256/seed/bounds до старта, везде `-repeat`, без `-recover`, no-op тест, повтор в ±2σ, SPRT решает GO/NO-GO, цифру берём из fixed-N.

---

## P2 — оценка

- SF11: [evaluate.cpp](https://github.com/official-stockfish/Stockfish/blob/sf_11/src/evaluate.cpp) (`Evaluation<T>::value()` наружу `Eval::evaluate()`), [psqt.cpp](https://github.com/official-stockfish/Stockfish/blob/sf_11/src/psqt.cpp), [pawns.cpp](https://github.com/official-stockfish/Stockfish/blob/sf_11/src/pawns.cpp), [material.cpp](https://github.com/official-stockfish/Stockfish/blob/sf_11/src/material.cpp).
- Порядок: `Material::probe` → `psq_score` → `Pawns::probe` → `value()`: pieces → mobility → king/threats/passed/space → initiative. Endgame — отдельно.
- [CPW Tapered Eval](https://www.chessprogramming.org/Tapered_Eval) — формула, фаза 0..24 у SF/PeSTO (у Fruit /256, не перепутать).
- [CPW PeSTO](https://www.chessprogramming.org/PeSTO%27s_Evaluation_Function) — минимальный tapered eval, старт P2.
- [CPW Pawn Structure](https://www.chessprogramming.org/Pawn_Structure) — Isolated/Doubled/Backward + Connected/WeakLever, кеш hit >95%.
- King safety: только shelter/storm из pawns.cpp (`ShelterStrength`, `UnblockedStorm`). Tropism — другой термин, не мешать.
- Passed: флаг в pawns.cpp, очки в `evaluate.cpp::passed()` (PassedRank + proximity).
- Trace строго по Trace::Term: MATERIAL, IMBALANCE, MOBILITY, THREAT, PASSED, SPACE, TOTAL.

---

## P2-P3 — ordering

1. `pick_next` + MVV-LVA + промоушены (P2).
2. Killers 2/ply + history (самый выигрыш на тихих).
3. [CPW SEE Swap](https://www.chessprogramming.org/SEE_-_The_Swap_Algorithm) — делит взятия, те же пороги в qsearch.
4. TT-move первой стадией (как TT готова).
5. Staged + countermove последним.
- [CPW Move Ordering](https://www.chessprogramming.org/Move_Ordering) — канонический порядок.
- [SF movepick.cpp](https://github.com/official-stockfish/Stockfish/blob/master/src/movepick.cpp) — эталон стадий, не копировать (GPL).
- Не совать взятия в killers/history, не класть PST в SEE.

---

## P2-P3 — резалки

Порядок: TT → PVS + killers → aspiration root d≥5 → check ext +1 → NMP R=2 d≥3 → futility d1 300cp → LMR → razoring/IID.

- [CPW PVS](https://www.chessprogramming.org/Principal_Visual_Search) / [Aspiration](https://www.chessprogramming.org/Aspiration_Windows) / [Null Move](https://www.chessprogramming.org/Null_Move_Pruning) / [LMR](https://www.chessprogramming.org/Late_Move_Reductions) / [Futility](https://www.chessprogramming.org/Futility_Pruning) / [Razoring](https://www.chessprogramming.org/Razoring)
- Ловушки: NMP/LMR/futility на PV и в шахе, двойной null, забытый hash-swap, LMR по взятиям.
- Взрослые Berserk (ASP 9cp, NMP 4+0.38*d) — только ориентир под NNUE.

---

## P3 — код и тюнинг

Код (переносим как знание):
- Magic + `pop_lsb`, пешечные атаки branchless.
- Кольцо StateInfo[512], ход 16 бит, movelist на стеке, ноль аллокаций.
- TT: prefetch из do_move, кластер 32 байта, индекс Lemire.
- Pawn/material кеш по готовым ключам.
- Score mg+eg в int32.
- arm64: только magic, cache line 128, Hash 32–64 МБ.

Тюнинг (после калибровки P1, bulk на 10+0.1):
- [OpenBench SPSA](https://github.com/AndyGrant/OpenBench/wiki/SPSA-Tuning-Workloads) — `C_end = диапазон/20`.
- [fairy-stockfish/spsa](https://github.com/fairy-stockfish/spsa) — готовый тюнер.
- [Fishtest first test](https://official-stockfish.github.io/docs/fishtest-wiki/Creating-my-first-test.html) — диагностика «не двигается → ck мал».
- Первые 10: LMR base/coeff, NMP base, futility d1, SEE-threshold, qsearch delta, aspiration, move-count, ProbCut, singular margin. Eval-веса — в NNUE, не в SPSA.
- Рецепт 10ч: smoke 200 → SPSA 8–12k → валидация SPRT кап 20k → блиц-санити + tactics.

---

## P3 — время

- [CPW Time Management](https://www.chessprogramming.org/Time_Management) — ориентир: soft между итерациями, hard внутри поиска.
- [SF timeman.cpp](https://github.com/official-stockfish/Stockfish/blob/master/src/timeman.cpp) — ориентир optimum/maximum (формулу Pike не повторяет).
- Фактическая формула Pike — `compute_time_budget` в `src/search.cpp`, подробно CONCEPT §6: часы насыщаются на 24 ч (`remaining = min(raw_remaining, 24 ч)`, `increment = clamp(raw_increment, 0, 24 ч)`); `usable = max(0, remaining − 30 мс)`; `div = movestogo > 0 ? movestogo : 20`; `base = min(usable/div + increment/2, 24 ч)`; `hard_cap = floor(0.81 * usable)`; `hard = min(max(3*base, 20 мс), hard_cap)`; `soft = base`, если `hard < soft` → `soft = hard`; при `usable <= 2 мс` → `soft = hard = 0`, иначе если `soft < 20 мс` → `soft = min(hard, 20 мс)`.
- Проверка: soft только между итерациями, hard каждые 1024 узла. Новую итерацию не начинать при `elapsed > 50% soft` — кроме нестабильной прошлой итерации (`unstable_last_`: fail-low на корне/смена лучшего хода), когда следующая стартует и при `elapsed > soft/2`, вплоть до hard (CONCEPT §6).
- Panic: резать soft, fail-low доводить до hard. Pressure: держать напряжение.
- Мерить: парные без `-recover`, `timeleft/latency`, цель 0 на ~3000 блиц-партиях без инкремента. Overhead ≥ p99 latency. Minimum 20 мс.

---

## P4 — дистилляция

- [DogeyStamp 6](https://www.dogeystamp.com/chess6) — вход с нуля: PST → NNUE 768, аккумулятор, WDL.
- [CPW NNUE](https://www.chessprogramming.org/NNUE) — справочник с C-кодом базы 768.
- [SF NNUE docs](https://official-stockfish.github.io/docs/nnue-pytorch-wiki/docs/nnue.html) — §Accumulator, §Quantization.
- [nnue-pytorch (official, не glinscott)](https://github.com/official-stockfish/nnue-pytorch) — тренер, smoke на 1M.
- [binpack spec](https://github.com/official-stockfish/Stockfish/blob/tools/docs/binpack.md) — stem 32 байта: score/ply/result/move.
- [Kai Chung zero-bootstrap](https://kaichung.dev/blog/posts/zero-bootstrap-nnue) — дисциплина SPRT.
- Пайплайн: метки — официальный Stockfish n5000 binpack (CC0 на Kaggle; ≈d12 по глубине — медиана 11, IQR 9–13, знак 95,9%; учитель старее SF19, SF16/17; [`docs/research/teacher-nodes-5000.md`](docs/research/teacher-nodes-5000.md)), smoke 10–50M, рабочий 200M–1B, epoch ~100M. Источники UHO/DFRC + self-play, затем retrain на Lc0-mix. Фильтры skipping, TB-rescore. Val отдельный. Порядок: плоский MLP по доске (baseline) → HalfKA `768x2→256x2→32→1` (вторая сеть/reference) → свёртки → свёртки + channel attention (SE/CBAM). Loss WDL с lambda. QA255/QB64/SCALE400. C-инференс scalar, сверка на 100 FEN. NEON после accept.
- Внешний guardrail: ChessBench test + puzzles.csv. Масштаб: test80 binpacks как референс.
- Не тратить время: HalfKP/buckets сразу, свой парсер с нуля, миллиарды на старте, NEON сразу, policy/time-aware в первой сети.

---
*Открывать только когда фаза реально началась.*
