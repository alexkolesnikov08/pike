// SPDX-License-Identifier: GPL-3.0-or-later
// Атаки и битборды. Таблицы магии строятся при старте.
// Подход к магии перенесён из Stockfish 11 (GPLv3): фиксированные сиды по
// рангу, проверка каждого подмножества занятости.

#include "bitboard.h"

#include <array>
#include <cstdlib>
#include <mutex>

namespace pike {

Bitboard PawnAttacks[COLOR_NB][SQUARE_NB];
Bitboard KnightAttacks[SQUARE_NB];
Bitboard KingAttacks[SQUARE_NB];

namespace {

struct Magic {
    Bitboard mask = 0;
    Bitboard magic = 0;
    Bitboard* attacks = nullptr;
    unsigned shift = 0;
};

Magic RookMagics[SQUARE_NB];
Magic BishopMagics[SQUARE_NB];

// Максимум 12 релевантных бит у ладьи и 9 у слона.
alignas(64) Bitboard RookTable[SQUARE_NB][4096];
alignas(64) Bitboard BishopTable[SQUARE_NB][512];

struct PRNG {
    std::uint64_t state;

    explicit PRNG(std::uint64_t seed) : state(seed) {}

    std::uint64_t next() {
        state += std::uint64_t{0x9E3779B97F4A7C15};
        std::uint64_t z = state;
        z = (z ^ (z >> 30)) * std::uint64_t{0xBF58476D1CE4E5B9};
        z = (z ^ (z >> 27)) * std::uint64_t{0x94D049BB133111EB};
        return z ^ (z >> 31);
    }

    std::uint64_t sparse() { return next() & next() & next(); }
};

Bitboard sliding_attack(Square sq, Bitboard occupied, bool rook) {
    static constexpr int rook_dirs[4][2] = {{1, 0}, {-1, 0}, {0, 1}, {0, -1}};
    static constexpr int bishop_dirs[4][2] = {{1, 1}, {1, -1}, {-1, 1}, {-1, -1}};
    const auto& dirs = rook ? rook_dirs : bishop_dirs;

    Bitboard attack = 0;
    const int start_file = file_of(sq);
    const int start_rank = rank_of(sq);

    for (const auto& dir : dirs) {
        int f = start_file + dir[0];
        int r = start_rank + dir[1];
        while (f >= 0 && f < 8 && r >= 0 && r < 8) {
            const Square s = make_square(f, r);
            attack |= square_bb(s);
            if (occupied & square_bb(s)) {
                break;
            }
            f += dir[0];
            r += dir[1];
        }
    }
    return attack;
}

Bitboard relevant_mask(Square sq, bool rook) {
    const Bitboard edges = ((Rank1BB | Rank8BB) & ~rank_bb(rank_of(sq))) |
                           ((FileABB | FileHBB) & ~file_bb(file_of(sq)));
    return sliding_attack(sq, 0, rook) & ~edges;
}

void init_magics(bool rook) {
    // Сиды из Stockfish 11: подобраны по рангу, чтобы магия находилась быстро.
    static constexpr std::uint64_t seeds_rook[8] = {8977, 44560, 54343,  38998,
                                                    5731, 95205, 104912, 17020};
    static constexpr std::uint64_t seeds_bishop[8] = {728,   10316, 55013, 32803,
                                                      12281, 15100, 16645, 255};
    const auto& seeds = rook ? seeds_rook : seeds_bishop;
    Magic* magics = rook ? RookMagics : BishopMagics;
    Bitboard(*table)[4096] = rook ? RookTable : nullptr;

    std::array<Bitboard, 4096> occupancy{};
    std::array<Bitboard, 4096> reference{};
    std::array<int, 4096> epoch{};
    int counter = 0;

    for (Square sq = SQ_A1; sq <= SQ_H8; ++sq) {
        Magic& m = magics[sq];
        m.mask = relevant_mask(sq, rook);
        const int bits = popcount(m.mask);
        m.shift = unsigned(64 - bits);
        m.attacks = rook ? table[sq] : BishopTable[sq];

        // Перебор всех подмножеств маски трюком Carry-Rippler.
        int size = 0;
        Bitboard b = 0;
        do {
            occupancy[unsigned(size)] = b;
            reference[unsigned(size)] = sliding_attack(sq, b, rook);
            ++size;
            b = (b - m.mask) & m.mask;
        } while (b != 0);

        PRNG rng(seeds[rank_of(sq)]);
        bool found = false;
        while (!found) {
            do {
                m.magic = rng.sparse();
            } while (popcount((m.magic * m.mask) >> 56) < 6);

            ++counter;
            found = true;
            for (int i = 0; i < size; ++i) {
                const auto idx = unsigned((occupancy[unsigned(i)] * m.magic) >> m.shift);
                if (epoch[idx] != counter) {
                    epoch[idx] = counter;
                    m.attacks[idx] = reference[unsigned(i)];
                } else if (m.attacks[idx] != reference[unsigned(i)]) {
                    found = false;
                    break;
                }
            }
        }
    }
}

} // namespace

Bitboard bishop_attacks(Square s, Bitboard occupied) {
    const Magic& m = BishopMagics[s];
    return m.attacks[(occupied & m.mask) * m.magic >> m.shift];
}

Bitboard rook_attacks(Square s, Bitboard occupied) {
    const Magic& m = RookMagics[s];
    return m.attacks[(occupied & m.mask) * m.magic >> m.shift];
}

void init_bitboards() {
    static std::once_flag once;
    std::call_once(once, [] {
        for (Square s = SQ_A1; s <= SQ_H8; ++s) {
            const int f = file_of(s);
            const int r = rank_of(s);

            for (const int df : {-1, 1}) {
                const int tf = f + df;
                if (tf >= 0 && tf < 8 && r + 1 < 8) {
                    PawnAttacks[WHITE][s] |= square_bb(make_square(tf, r + 1));
                }
                if (tf >= 0 && tf < 8 && r - 1 >= 0) {
                    PawnAttacks[BLACK][s] |= square_bb(make_square(tf, r - 1));
                }
            }

            static constexpr int knight_steps[8][2] = {{1, 2},   {2, 1},   {2, -1}, {1, -2},
                                                       {-1, -2}, {-2, -1}, {-2, 1}, {-1, 2}};
            for (const auto& step : knight_steps) {
                const int tf = f + step[0];
                const int tr = r + step[1];
                if (tf >= 0 && tf < 8 && tr >= 0 && tr < 8) {
                    KnightAttacks[s] |= square_bb(make_square(tf, tr));
                }
            }

            for (int df = -1; df <= 1; ++df) {
                for (int dr = -1; dr <= 1; ++dr) {
                    if (df == 0 && dr == 0) {
                        continue;
                    }
                    const int tf = f + df;
                    const int tr = r + dr;
                    if (tf >= 0 && tf < 8 && tr >= 0 && tr < 8) {
                        KingAttacks[s] |= square_bb(make_square(tf, tr));
                    }
                }
            }
        }

        init_magics(true);
        init_magics(false);
    });
}

} // namespace pike
