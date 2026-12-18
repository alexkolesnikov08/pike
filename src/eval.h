// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include "position.h"

namespace pike {

// Оценка в сантипешках с точки зрения стороны, которая ходит.
int evaluate(const Position& pos);

} // namespace pike
