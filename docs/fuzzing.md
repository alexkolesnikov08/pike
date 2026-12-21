# Фаззинг FEN и UCI-разбора (issue #20)

**Дата:** 2026-12-21. **Статус:** опциональные цели, вне основного CI.

Две libFuzzer-цели с ASan+UBSan:

- `fuzz/fen_fuzz.cpp` — `Position::set(fen)` и FEN round-trip: канонический
  `fen()` обязан снова разбираться, совпадать строка и Zobrist-ключ.
- `fuzz/uci_fuzz.cpp` — разбор строк UCI (`position`, `go`, `setoption`,
  `stop`, `ucinewgame`, `ponderhit`, неизвестные команды) через
  `UCI::fuzz_input`: валидация та же, но поиск не запускается, `Hash` не
  аллоцируется, `perft`/`bench` пропускаются, вывод подавлен.

## Сборка

Нужен Clang с libFuzzer (AppleClang из Xcode не содержит `libclang_rt.fuzzer`).
На macOS используется Homebrew LLVM:

```sh
cmake -B build-fuzz -G Ninja \
  -DCMAKE_BUILD_TYPE=RelWithDebInfo \
  -DBUILD_TESTING=OFF \
  -DPIKE_FUZZ=ON \
  -DCMAKE_CXX_COMPILER=/opt/homebrew/opt/llvm/bin/clang++
cmake --build build-fuzz --target pike_fuzz_fen pike_fuzz_uci
```

`PIKE_FUZZ=ON` включает `-fsanitize=fuzzer-no-link,address,undefined` для
`pike_core` и `-fsanitize=fuzzer,address,undefined` для целей. Основная
сборка и CI опцию не используют (`PIKE_FUZZ=OFF` по умолчанию).

## Запуск

Seed-корпус лежит в `fuzz/corpus/fen/` и `fuzz/corpus/uci/`. Лимиты —
жёсткие, чтобы случайный вход не подвесил прогон:

```sh
./build-fuzz/pike_fuzz_fen fuzz/corpus/fen -max_len=4096 -timeout=5 -runs=10000
./build-fuzz/pike_fuzz_uci fuzz/corpus/uci -max_len=4096 -timeout=5 -runs=10000
```

Для ночного/ручного прогона можно убрать `-runs` и ограничить время
`-max_total_time=600`. Корпус, найденные `crash-*`/`timeout-*`/`leak-*` в git
не коммитить (артефакты в `.gitignore`); при падении — минимальное репро
отдельной issue.

## Первый прогон

- FEN-цель: 500 запусков на seed-корпусе — без падений.
- UCI-цель: 300 запусков — без падений.
- При сборке Homebrew Clang 23 выявился недостающий `#include <cstdlib>` в
  `src/eval.cpp` (использовался `std::abs` без явного include); исправлено.
- Остальные находки — только шумные/структурные clang-tidy-предупреждения
  (см. `.clang-tidy` и issue #19), реальных багов парсеров не найдено.
