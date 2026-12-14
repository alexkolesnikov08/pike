#pragma once

#include "position.h"

#include <cassert>

namespace pike {

struct MoveList {
    static constexpr int kMaxMoves = 256;

    Move moves[kMaxMoves];
    int size = 0;

    void add(Move m) {
        assert(size < kMaxMoves);
        moves[size++] = m;
    }

    const Move* begin() const { return moves; }
    const Move* end() const { return moves + size; }
};

// Генерирует псевдолегальные ходы: без проверки, что свой король не под боем.
// Рокировка проверяется здесь на пустоту пути, отсутствие шаха и атаки на
// клетки прохода; окончательная проверка — make + is_attacked.
void generate_pseudo_legal(const Position& pos, MoveList& list);

} // namespace pike
