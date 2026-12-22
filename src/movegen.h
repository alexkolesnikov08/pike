// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include "position.h"

#include <cassert>
#include <cstdlib>

namespace pike {

struct MoveList {
    // Даже на позиции с 16 фигурами и 8 пешками псевдолегальных ходов
    // заведомо меньше 512. Переполнение — баг, а не штатная ситуация.
    static constexpr int kMaxMoves = 512;

    Move moves[kMaxMoves];
    int size = 0;

    void add(Move m) {
        if (size >= kMaxMoves) {
            assert(false);
            std::abort();
        }
        moves[size++] = m;
    }

    const Move* begin() const { return moves; }
    const Move* end() const { return moves + size; }
};

// Генерирует псевдолегальные ходы: без проверки, что свой король не под боем.
// Рокировка проверяется здесь на пустоту пути, отсутствие шаха и атаки на
// клетки прохода; окончательная проверка — make + is_attacked.
void generate_pseudo_legal(const Position& pos, MoveList& list);

// Тактические псевдолегальные ходы: все взятия (включая взятие на проходе) и
// все превращения (тихие и со взятием). Относительный порядок внутри категории
// совпадает с порядком полной генерации.
void generate_pseudo_legal_tactical(const Position& pos, MoveList& list);

// Тихие псевдолегальные ходы: всё, что не является взятием или превращением
// (включая рокировку). Относительный порядок совпадает с полной генерацией.
void generate_pseudo_legal_quiet(const Position& pos, MoveList& list);

} // namespace pike
