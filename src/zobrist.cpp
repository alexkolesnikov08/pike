#include "zobrist.h"

#include <cstdint>

namespace pike::Zobrist {

Key psq[PIECE_NB][SQUARE_NB];
Key en_passant[8];
Key castling[16];
Key side;

namespace {

struct PRNG {
    std::uint64_t state;

    std::uint64_t next() {
        state += 0x9E3779B97F4A7C15ULL;
        std::uint64_t z = state;
        z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
        z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
        return z ^ (z >> 31);
    }

    Key nonzero() {
        Key k = next();
        return k != 0 ? k : 1;
    }
};

void init_once() {
    static bool initialized = false;
    if (initialized) {
        return;
    }

    PRNG rng(0x50494B45ULL); // "PIKE"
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
    initialized = true;
}

} // namespace

void init() {
    init_once();
}

} // namespace pike::Zobrist
