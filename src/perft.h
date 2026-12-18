// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include "position.h"

#include <cstdint>
#include <iosfwd>

namespace pike {

// Считает листья дерева ходов на глубину depth. Позиция восстанавливается.
std::uint64_t perft(Position& pos, int depth);

// Печатает разбивку по первому ходу: ход, число листьев.
void perft_divide(Position& pos, int depth, std::ostream& out);

} // namespace pike
