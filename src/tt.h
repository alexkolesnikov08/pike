#pragma once

#include "types.h"

#include <cstddef>
#include <cstdint>
#include <vector>

namespace pike {

enum TTFlag : int {
    TT_EXACT = 0,
    TT_LOWER = 1,
    TT_UPPER = 2,
};

struct TTEntry {
    Key key = 0;
    // Хэш множества ключей обратимых позиций текущего контекста.
    // Консервативно: транспозиция с другим множеством промежуточных позиций
    // не использует cutoff, зато исключены ложные оценки из чужой истории.
    Key history = 0;
    int score = 0;
    int depth = -1;
    Move best = MOVE_NONE;
    std::uint8_t flag = TT_EXACT;
    std::uint8_t rule50 = 0;
};

// Размер таблицы — наибольшая степень двойки, не превышающая запрошенный
// объём в мегабайтах: индекс считается как key & mask. Фактический объём
// поэтому не больше запрошенного (для некратных размеров может быть меньше
// почти вдвое; для 1/2/4/8/16/32/64/128/256/512 МБ при sizeof(TTEntry)=32
// выделяется ровно запрошенное).
class TranspositionTable {
  public:
    explicit TranspositionTable(std::size_t megabytes = 16);
    void resize(std::size_t megabytes);
    void clear();

    const TTEntry* probe(Key key) const;
    void store(Key key, Key history, int depth, int score, int flag, Move best, int rule50);

  private:
    std::vector<TTEntry> entries_;
    std::size_t mask_ = 0;
};

} // namespace pike
