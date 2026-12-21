// SPDX-License-Identifier: GPL-3.0-or-later
// Fuzz-цель FEN-парсера: Position::set + FEN round-trip.
#include "position.h"

#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <string>
#include <string_view>

extern "C" int LLVMFuzzerTestOneInput(const std::uint8_t* data, std::size_t size) {
    const std::string_view fen(reinterpret_cast<const char*>(data), size);
    pike::Position pos;
    if (!pos.set(fen)) {
        return 0;
    }
    const std::string canonical = pos.fen();
    pike::Position again;
    if (!again.set(canonical)) {
        std::abort();
    }
    if (again.fen() != canonical) {
        std::abort();
    }
    if (again.key() != pos.key()) {
        std::abort();
    }
    return 0;
}
