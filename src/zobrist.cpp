// SPDX-License-Identifier: GPL-3.0-or-later
#include "zobrist.h"

#include <mutex>

namespace pike::Zobrist {

Key psq[PIECE_NB][SQUARE_NB];
Key en_passant[8];
Key castling[16];
Key side;

namespace {

struct PRNG {
    std::uint64_t state;

    std::uint64_t next() {
        state += std::uint64_t{0x9E3779B97F4A7C15};
        std::uint64_t z = state;
        z = (z ^ (z >> 30)) * std::uint64_t{0xBF58476D1CE4E5B9};
        z = (z ^ (z >> 27)) * std::uint64_t{0x94D049BB133111EB};
        return z ^ (z >> 31);
    }

    Key nonzero() {
        Key k = next();
        return k != 0 ? k : 1;
    }
};

void init_once() {
    PRNG rng(std::uint64_t{0x50494B45}); // "PIKE"
    for (auto& piece : psq) {
        for (Key& k : piece) {
            k = rng.nonzero();
        }
    }
    for (Key& k : en_passant) {
        k = rng.nonzero();
    }
    for (Key& k : castling) {
        k = rng.nonzero();
    }
    side = rng.nonzero();
}

} // namespace

void init() {
    static std::once_flag once;
    std::call_once(once, init_once);
}

} // namespace pike::Zobrist
