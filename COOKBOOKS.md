# Pike — отложенные кукбуки (ждут своего часа)

**Статус:** собрано из 10 фоновых подборок 2026-12-14. Конкретные гиперы НЕ подбираем сейчас — только обзор и ссылки. Открывать по фазам.
**База:** SF11 классика как старт, свои гиперы позже, цель 2550+-50, блиц 3+2.

---

## P0 — с чего начать писать (когда будешь готов к коду)
- CPW Getting Started — карта board→perft→UCI→search/eval
- Billy Levin — человеческое оглавление
- BBC Bitboard in C (maksimKorzh) — главный кандидат: bitboards+magic+perft+UCI+negamax→PVS/LMR/NMP/TT, ~1950-2090 Elo. Минус: copy/make вместо make/unmake
- Vice/Bluefever 107 видео — медленно, mailbox-доска, брать идеи поиска
- TSCP 2248 строк — только чтение, форкать нельзя, у нас это якорь P1
- Форк проще SF11 если надо: Ethereal ≤12.75, Berserk ≤5 (оба C, до-NNUE)
- Правило: учиться по BBC/Vice и писать своё; форкать ради рейтинга — Ethereal/Berserk, но без P4 до 2550 не дотянут

## P0-P3 — кодовые оптимизации (переносим как знание, не цифры)
- Fancy magic bitboards + `pop_lsb`, пешечные атаки branchless
- Кольцо StateInfo[512], ход 16 бит, movelist на стеке 256, ноль аллокаций в поиске
- Инкремент: key/pawnKey/materialKey/psq в make/unmake
- TT: prefetch из do_move, кластер 32 байта, индекс Lemire `mul_hi`, не `%`
- Pawn/material кеш по уже готовым ключам
- Упакованный Score mg+eg в int32, одна интерполяция по фазе
- arm64: нет PEXT — только magic; `popcount/ctz` из builtin; cache line 128; Hash 32-64 МБ (больше — своп и просадка NPS)
- Сборка: dev `-O3 -flto -march=native`, релиз macOS `-march=armv8.2-a+dotprod`, Linux `x86-64-v3` + AVX2 TU с dispatch. Universal binary не нужен. Мерить NPS медианой 5-20 + чередование A/B, поток high QoS

## P2 — оценка (упрощаем на старте)
- Начать с PeSTO-only (mg/eg PST, фаза 0..24), + tempo + пара слонов. Без хешей/imbalance/threats/space
- King safety только shield + tropism, формулу kingDanger с квадратом не трогать до P3
- Дальше вырезать из SF11 только doubled/isolated/backward/passed (`psqt.cpp`, `pawns.cpp`, `evaluate.cpp::value` как порядок пайплайна)
- Сразу trace по терминам + тест симметрии (перевёрнутая = минус тот же счёт)
- Ссылки: SF11 evaluate/psqt/pawns/material, CPW Tapered/PST/Pawn Structure/King Safety, Rustic tapering, Simplified Evaluation (значения не мешать с другими терминами)

## P2-P3 — ordering (порядок внедрения)
1. pick_next + MVV-LVA + промоушены (P2)
2. Killers 2/ply + history [side][from][to] (самый выигрыш на тихих)
3. SEE swap (делит взятия, те же пороги в qsearch)
4. TT-move первой стадией (как TT готова)
5. Staged (тихие не генерим пока ранние не исчерпаны) + countermove
- Не совать взятия в killers/history, не класть PST в SEE
- Проверка: unit CPW трейсы, bench узлы/time-to-depth/EBF, счётчики cutoff на 1-м ходе >70-90%, каждый шаг отдельным SPRT + tactics guardrail

## P2-P3 — резалки (порядок внедрения)
0. P2: negamax fail-soft + ID + qsearch
1. TT → 2. PVS + killers/history → 3. Aspiration root d≥5 → 4. Check ext +1 до pruning → 5. Null-move → 6. Futility d1 только тихие → 7. LMR → 8. Razoring/IID в конце
- Ловушки: NMP/LMR/futility на PV и в шахе, двойной null, забытый hash-swap, LMR по взятиям
- Стартовые учебные (не тюненые, ждут P3): PVS null-window, Asp ±25cp, ext +1, NMP R=2 d≥3, Fut d1 300cp, Razor 300cp d≤3, LMR `1+ln(d)*ln(i)/2`. Взрослые Berserk (ASP 9cp, NMP 4+0.38*d) — только ориентир под NNUE

## P1 — стенд (когда будешь готов мерить)
- fastchess man, Stockfish Running Fastchess, Hammer SPRT guide, Dogeystamp Elo/SPRT, CPW SPRT, vdBergh pentanomial, Ordo, official-stockfish/books
- Формула CI `681/sqrt(n)`: 1000→±22, 2000→±15, 4000→±11. SPRT [0,5] эффект 14 Elo за ~4k, эффект 5 — десятки тысяч
- Команды smoke/SPRT/gauntlet/ordo — лежат в исходном отчёте субагента testing, брать оттуда целиком
- Чеклист: SHA256/seed/bounds до старта, везде -repeat, лестница прямыми матчами соседей, no-op тест, без -recover, имена PGN=anchors.csv, SPRT решает GO/NO-GO, цифру брать из fixed-N

## P3 — тюнинг (только после калибровки P1, bulk на 10+0.1)
- Гайды: OpenBench SPSA, fairy-stockfish/spsa, Fishtest first test, CPW SPSA, chess-tuning-tools FAQ
- Рецепт 10ч: smoke 200 игр → SPSA 10 парам. ~8-12k игр → валидация SPRT кап 20k → санити 3+2 + tactics
- Первые 10 (только search): LMR base/coeff, NMP base, futility d1, SEE-threshold, qsearch delta, aspiration window, move-count, ProbCut, singular margin. Eval-веса — в Texel/NNUE, не в SPSA
- Не перетюнить: не >15 парам. сразу, poisoned чинить скейлом x10, не подглядывать, валидация на другом seed+UHO+внешний гаунтлет, bulk на 10+0.1

## P3 — время (после стабильного поиска)
- База CPW `base/20+inc/2`, soft между итерациями, hard внутри каждые 1024 узла
- Структура из SF timeman.cpp (optimum/maximum `0.81*rem-ov`), instability из search.cpp, замеры Psion (итерация ~15x, после 40% soft не начинать, fail-low до hard)
- Стартовая формула soft/hard + panic rem<1с — в отчёте time-management, брать оттуда
- Practicality только после стабильного TM, кандидаты best-20cp (до -40cp), мерить forfeits без -recover timeleft/latency, цель <0.1%, приёмка 3+0 ~3000 с нулём

## P4 — дистилляция (после выжатой классики)
- Читать: Dogeystamp 6 → CPW NNUE → SF NNUE docs (§Accumulator/Quantization) → nnue-pytorch wiki → binpack спека → Kai Chung zero-bootstrap
- Пайплайн: SF19 depth12 1-5M от своей книги, метка только cp, split по партиям; признаки 768 без HalfKP `768→256x2→32→1` CReLU; loss в WDL; MAE<150; smoke 1M на CPU, серьёзное на внешней GPU; экспорт свой int16 QA255/QB64/SCALE400; C-инференс аккумулятор int32 add/sub 2-4 фичи, сверка Python↔C на 100 FEN; NEON только после accept скаляра
- Не тратить время: HalfKP/buckets/threats, свой парсер с нуля, миллиарды позиций, NEON сразу, policy/time-aware в первой сети

---
*Открывать этот файл только когда фаза реально началась. До тех пор — обзор сверху, не цифры.*
