// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include "types.h"

namespace pike {

namespace Zobrist {

extern Key psq[PIECE_NB][SQUARE_NB];
extern Key en_passant[8];
extern Key castling[16];
extern Key side;

void init();

} // namespace Zobrist

} // namespace pike
