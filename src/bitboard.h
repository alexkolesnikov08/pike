// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include "types.h"

#include <cassert>

namespace pike {

// ---------------------------------------------------------------------------
// Битборды
// ---------------------------------------------------------------------------

constexpr Bitboard FileABB = std::uint64_t{0x0101010101010101};
constexpr Bitboard FileBBB = FileABB << 1;
constexpr Bitboard FileCBB = FileABB << 2;
constexpr Bitboard FileDBB = FileABB << 3;
constexpr Bitboard FileEBB = FileABB << 4;
constexpr Bitboard FileFBB = FileABB << 5;
constexpr Bitboard FileGBB = FileABB << 6;
constexpr Bitboard FileHBB = FileABB << 7;

constexpr Bitboard Rank1BB = std::uint64_t{0xFF};
constexpr Bitboard Rank2BB = Rank1BB << 8;
constexpr Bitboard Rank3BB = Rank1BB << 16;
constexpr Bitboard Rank4BB = Rank1BB << 24;
constexpr Bitboard Rank5BB = Rank1BB << 32;
constexpr Bitboard Rank6BB = Rank1BB << 40;
constexpr Bitboard Rank7BB = Rank1BB << 48;
constexpr Bitboard Rank8BB = Rank1BB << 56;

constexpr Bitboard AllBB = ~Bitboard(0);

constexpr Bitboard square_bb(Square s) {
    return Bitboard(1) << unsigned(s);
}
constexpr Bitboard file_bb(int f) {
    return FileABB << unsigned(f);
}
constexpr Bitboard rank_bb(int r) {
    return Rank1BB << unsigned(8 * r);
}

inline int popcount(Bitboard b) {
    return __builtin_popcountll(b);
}
inline int lsb(Bitboard b) {
    return __builtin_ctzll(b);
}
inline int msb(Bitboard b) {
    return 63 - __builtin_clzll(b);
}
inline bool more_than_one(Bitboard b) {
    return (b & (b - 1)) != 0;
}

inline Square pop_lsb(Bitboard& b) {
    assert(b != 0);
    const Square s = Square(b ? __builtin_ctzll(b) : 0);
    b &= b - 1;
    return s;
}

inline Square lsb_square(Bitboard b) {
    assert(b != 0);
    return Square(b ? __builtin_ctzll(b) : 0);
}
inline Square msb_square(Bitboard b) {
    assert(b != 0);
    return Square(b ? 63 - __builtin_clzll(b) : 0);
}

// ---------------------------------------------------------------------------
// Атаки
// ---------------------------------------------------------------------------

extern Bitboard PawnAttacks[COLOR_NB][SQUARE_NB];
extern Bitboard KnightAttacks[SQUARE_NB];
extern Bitboard KingAttacks[SQUARE_NB];

inline Bitboard pawn_attacks_bb(Color c, Square s) {
    return PawnAttacks[int(c)][s];
}

// Таблицы магии строятся один раз при старте процесса.
void init_bitboards();

Bitboard bishop_attacks(Square s, Bitboard occupied);
Bitboard rook_attacks(Square s, Bitboard occupied);

inline Bitboard queen_attacks(Square s, Bitboard occupied) {
    return bishop_attacks(s, occupied) | rook_attacks(s, occupied);
}

// Атаки фигуры pt с клетки s при занятости occupied. Для пешек нужен цвет,
// поэтому используй PawnAttacks[color][s] или pawn_attacks_bb(). Для коней и
// короля занятость не важна.
inline Bitboard attacks_bb(PieceType pt, Square s, Bitboard occupied) {
    switch (pt) {
    case PAWN:
        return 0; // у пешки нет цвета в этом API
    case KNIGHT:
        return KnightAttacks[s];
    case BISHOP:
        return bishop_attacks(s, occupied);
    case ROOK:
        return rook_attacks(s, occupied);
    case QUEEN:
        return queen_attacks(s, occupied);
    case KING:
        return KingAttacks[s];
    default:
        return 0;
    }
}

} // namespace pike
