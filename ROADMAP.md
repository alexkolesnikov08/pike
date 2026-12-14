# Pike — план работ

**Версия:** 1.0 (зафиксирован)
**Дата:** 2026-12-14
**Цель:** UCI-движок на C++20, 2300+ на 3+2 — хорошо, 2550+-50 — отлично, один поток.
**База:** SF11 как старт классики. SF19 — только учитель.
**Ресурсы:** CPU — игра, Mac GPU — опыты, Kaggle 2xT4 через kaggle-cli — учёба сети.
**Лицензия:** GPLv3. **Время:** без лимита.

---

## 1. Принципы

1. Сначала корректность. Perft и легальность важнее силы.
2. Силу меряем партиями. Каждый патч — через SPRT или гаунтлет.
3. Сначала baseline, потом сеть. Сеть не чинит плохой поиск.
4. Форсирующие ходы ищем всегда. Реранкер режет только тихие.
5. Один эксперимент — одна гипотеза. Риск — за флагом.
6. Ядро без зависимостей. Python — только в `tools/` и `training/`.
7. Знание переносим, число находим. Приёмы кода — из SF. Гиперы — свои партиями.

---

## 2. Железо и платформа

- Игра — CPU. macOS arm64 (dev), Linux x86-64 (релиз).
- Учёба сети — Kaggle 2xT4. Mac GPU — локальные опыты. NPU — отдельный проект.
- C++20, CMake, Ninja. Bitboards, magic, make/unmake, Zobrist.
- Поиск: negamax/PVS, ID, TT, quiescence, null-move, LMR, aspiration, время.
- Оценка: классика → оценщик → реранкер.
- UCI: `uci`, `isready`, `position`, `go`, `stop`, `quit`, `bench`, `perft`. Поиск в отдельном потоке.

---

## 3. Фазы

| Фаза | Выход | Сила |
|---|---|---|
| P0 Фундамент | Perft сходится, random играет партию | — |
| P1 Стенд | Рейтинги повторяются, лестница монотонна | — |
| P2 Baseline | Alpha-beta + классика, 1000 партий без падений | 1500–1800 |
| P3 Сила | TT, ordering, резалки, время, тюнинг | 2000–2300 |
| P4 Сеть | Оценщик-дистиллят SF19 d12 | 2400–2500+ |
| P5 Реранкер | Beam-5, 30→5, флаги, без потери тактики | держит 2500 на 3+2 |
| P6 Релиз | Сборки, доки, внешняя оценка | шкала из цели |

### P0. Фундамент

Делаем: репо, CMake, CI, board, FEN, Zobrist, make/unmake, movegen, perft, UCI-скелет.

Гейт: startpos d6 = 119060324, Kiwipete d5 = 193690690, 1000 random-партий без нелегальных, `stop` не вешает.

### P1. Стенд

Делаем: fastchess (pinned), Ordo, якоря TSCP + SF@nodes + Senpai, книги 8moves_v3 + UHO, скрипты, отчёт.

Гейт: лестница прямыми матчами соседей монотонна, везде `-repeat`, без `-recover`, SHA256/seed/bounds до старта, имена PGN равны anchors.csv, no-op тест проходит, повтор в пределах ±2σ, SPRT решает только GO/NO-GO, цифру берём из fixed-N.

### P2. Baseline

Делаем: negamax, ID, quiescence, MVV-LVA. Оценка: PeSTO-only mg/eg + tempo + пара слонов. King safety только shelter/storm из pawns.cpp. Trace по Trace::Term + тест симметрии.

Порядок из SF11: `Material::probe` → `psq_score` → `Pawns::probe` → `Evaluation::value`: pieces → mobility → king/threats/passed/space → initiative. Endgame — отдельно.

Гейт: >90% против TSCP, 1500–1800 в гаунтлете. Тактика 300–500 позиций держится. Forfeits из P2 убираем — время только в P3.

### P3. Сила

Порядок внедрения: TT → PVS + killers/history → aspiration root d≥5 ±25cp → check ext +1 → NMP R=2 d≥3 → futility d1 300cp → LMR `1+ln(d)*ln(i)/2` → razoring/IID в конце. SEE делит взятия. Staged + countermove последним. TM после стабильного поиска. SPSA после TM, bulk на 10+0.1.

Гейт: +200–400 Elo к P2, тактика без просадки за пределами 95% CI. Бюджеты: SPSA 8–12k + валидация SPRT кап 20k.

### P4. Сеть

Делаем: smoke 10–50M для пайплайна, рабочий 200M–1B в chunk-binpack, epoch ~100M. Источники: UHO/DFRC/noob_3moves + SF self-play, затем retrain на Lc0-mix. Фильтры: early/random/smart skipping, TB-rescore, маты исключить. Val — отдельный binpack. Дедуп + проверка транспозиций.

Архитектура: HalfKA два аккумулятора `768x2 → 256x2 → 32 → 1`, CReLU. Храним score + result + ply + move. Loss — WDL с lambda. Квант QA255/QB64/SCALE400. Scalar-инференс, сверка Python↔C на 100 FEN. NEON только после accept скаляра. Fallback на классику. Smoke 1M — только проверка кода, не гейт силы.

Гейт: val WDL-loss падает, MAE с клипом ≤1500 — только диагностика, прирост только через SPRT/гаунтлет. Внешний guardrail — ChessBench test + puzzles.

### P5. Реранкер

Делаем: метки bestmove SF19 d12, отбор 5 только среди тихих, blending с history, флаги, разбор потерь.

Гейт: top-1 35–40%, top-3 65–70%, тактика n≥1000 без выхода за 95% CI, иначе откат.

### P6. Релиз

Делаем: сборки macOS/Linux, README, LICENSE, bench-подпись в CHANGELOG, 10k партий.

Гейт: 0 падений на 10k, forfeits 0 на ~3000 3+2 и приёмка 3+0 без `-recover` + timeleft/latency, bench-подпись в коммите.

---

## 4. Релизы

| Версия | Состав |
|---|---|
| v0.1 | P0 |
| v0.2 | P1 |
| v0.3 | P2 |
| v0.4 | P3 |
| v0.5 | P4 |
| v0.6 | P5 |
| v1.0 | P6 |

---

## 5. Риски

| Риск | Снижение |
|---|---|
| Баги movegen | Perft, random-партии с арбитром |
| Стенд врёт | P1 калибровка, no-op тест |
| Реранкер слепнет | Guardrail suite, флаги |
| Тюнинг шумит | Фикс. книга/TC/seed, SPRT |
| Лицензия SF | GPLv3, pin версии, хеш датасета |

---

## 6. Дальше

1. Шкала зафиксирована: 2300+ — хорошо, 2550+-50 — отлично.
2. План зафиксирован как 1.0.
3. P0.1: скелет репо, CMake, CI.
4. P0.2: board/FEN/Zobrist.
5. P0.3: movegen + perft.
6. P0.4: UCI + random.

---

## 7. Changelog

- 2026-12-12 — 0.2: фазы, стенд, книги, протоколы.
- 2026-12-14 — 0.3: цель 2550, SF11 база, CPU/GPU/NPU, beam-5, свои гиперы.
- 2026-12-14 — 1.0: зафиксирован. Все 10 правок применены: порядок P3, архитектура x2, P1 гейты, P2 PeSTO-only, P4 объёмы, P6 бюджеты, Kaggle 2xT4.
