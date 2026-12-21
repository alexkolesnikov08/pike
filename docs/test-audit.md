# Аудит smoke-тестов стенда (issue #7)

**Дата:** 2026-12-21. **Статус:** выполнено вместе с разбиением монолита (#6).

Цель — убрать дубли и исторические имена, не ослабив независимые оракулы и
fail-closed проверки. Полная история циклов ревью остаётся в
[`CHANGELOG.md`](../CHANGELOG.md) и [`review-log.md`](review-log.md).

## Инвентаризация до/после

| Файл | Было | Стало |
|---|---:|---:|
| `tests/measure_smoke.py` | ~11 900 строк, 58 функций, включая `test_r20…r28_regressions` | 51 функция, ~4 300 строк |
| `tests/ladder_smoke.py` | — | 21 функция |
| `tests/tactics_smoke.py` | — | 25 функций |
| `tests/referee_smoke.py` | — | 9 функций |
| `tests/validate_bench_smoke.py` | — | 4 функции |
| `tests/common_smoke.py` | — | 9 кросс-инструментных тестов |
| `tests/smoke_common.py` | helpers внутри монолита | общие фикстуры и помощники |

Гигантские `test_r20…r28_regressions` разбиты по блокам-подсистемам; все
`test_rNN_*` переименованы в имена по проверяемому поведению (например,
`test_llr_signed_zero_percent`, `test_tactics_timeout_strict`,
`test_referee_parse_bestmove_strict`).

## Удалено/объединено

| Что | Действие | Обоснование |
|---|---|---|
| `test_r25_measure_1` + `test_r26_measure_2` | объединены в `test_llr_signed_zero_percent` | Оба проверяли знаковый ноль LLR по сырому токену; наборы кейсов почти совпадали. Оставлен union: `-0.00/+0.00` с `±0.0/±0.1%`, границы интервалов и `run_measurement` с подменой токена. |
| `test_r24_tactics_2` + `test_r25_tactics_2` | объединены в `test_tactics_timeout_strict` | Оба проверяли строгий `timeout`/`movetime`; второй добавлял `10**400` и защиту от `OverflowError`/`TypeError`. Union сохранён. |
| `test_r22_tactics_1` | удалён | Строгое подмножество `test_r21_tactics_1` (шестипольный FEN и счётчики); уникальных проверок не было. |

## Оставлено осознанно

- **Регрессии из CHANGELOG** — все ключевые баги (PGN/BOM/склейки, forged
  summary/nonfinite-токены, SPRT overflow, PathLike/bytes, неисполняемые тулы,
  `engine_name`/`opts`/`args` адаптеры, referee EOF/UTF-8/ponder/bestmove,
  tactics EPD/таймауты/сравнение, validate_bench fail-closed) сохранены хотя
  бы одним тестом; счётчик `assert` до и после совпадает (1405).
- **Огромные `int`/`10**400`, экзотические `PathLike`, BOM-склейки** —
  оставлены: это дешёвые проверки fail-closed контракта (никаких
  `OverflowError`/`TypeError`/трейсбеков наружу), а не дублирование.
- **Тайминговые тесты referee/uci** — оставлены с широкими допусками: они
  проверяют реальные EOF/ожидания/`stop` и не дублируются; ужесточать окна
  значило бы вернуть флейкость.
- **`tests/uci_smoke.py` и `tests/test_main.cpp`** — не сокращались:
  содержат независимые оракулы (легальность ходов/PV, PGN/fastchess/Ordo,
  perft, ASan/UBSan-инварианты), которые нельзя ослаблять ради размера.
- **`ruff check --select F,E9`** — чисто; неиспользуемых импортов и f-string
  без плейсхолдеров в тестах нет.

## Проверка

`ctest --preset release-fast`: 9/9 зелёные (unit, perft_quick, uci_smoke,
measure_smoke, ladder_smoke, tactics_smoke, referee_smoke,
validate_bench_smoke, common_smoke). Суммарное время на локальном прогоне
~96 с — не выросло относительно ~88–96 с до разбиения/чистки (в пределах
шума машины); отдельные модули теперь запускаются независимо.
