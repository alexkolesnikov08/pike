// SPDX-License-Identifier: GPL-3.0-or-later
// Fuzz-цель UCI-разбора: position/go/setoption и остальные команды без
// запуска поиска, аллокации Hash и тяжёлых perft/bench.
#include "uci.h"

#include <cstddef>
#include <cstdint>
#include <string_view>

extern "C" int LLVMFuzzerTestOneInput(const std::uint8_t* data, std::size_t size) {
    pike::UCI uci(1);
    uci.fuzz_input(std::string_view(reinterpret_cast<const char*>(data), size));
    return 0;
}
