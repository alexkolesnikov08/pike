// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include <cstdint>
#include <string>
#include <string_view>

namespace pike {

using Bitboard = std::uint64_t;
using Key = std::uint64_t;
using Move = std::uint16_t;

// ---------------------------------------------------------------------------
// Цвета и фигуры
// ---------------------------------------------------------------------------

enum Color : int { WHITE = 0, BLACK = 1, COLOR_NB = 2 };

constexpr Color operator~(Color c) {
    return Color(c ^ 1);
}

enum PieceType : int {
    PAWN = 0,
    KNIGHT,
    BISHOP,
    ROOK,
    QUEEN,
    KING,
    PIECE_TYPE_NB = 6,
    NO_PIECE_TYPE = 6
};

// Белые: 0..5, чёрные: 6..11.
enum Piece : int {
    W_PAWN = 0,
    W_KNIGHT,
    W_BISHOP,
    W_ROOK,
    W_QUEEN,
    W_KING,
    B_PAWN,
    B_KNIGHT,
    B_BISHOP,
    B_ROOK,
    B_QUEEN,
    B_KING,
    PIECE_NB = 12,
    NO_PIECE = 12
};

constexpr Piece make_piece(Color c, PieceType pt) {
    return Piece(int(c) * 6 + int(pt));
}
constexpr PieceType type_of(Piece pc) {
    return PieceType(int(pc) % 6);
}
constexpr Color color_of(Piece pc) {
    return Color(int(pc) / 6);
}
constexpr bool is_ok(Piece pc) {
    return pc >= W_PAWN && pc < PIECE_NB;
}

// ---------------------------------------------------------------------------
// Клетки
// ---------------------------------------------------------------------------

using Square = int;

constexpr Square NO_SQUARE = -1;
constexpr int SQUARE_NB = 64;

constexpr bool is_ok(Square s) {
    return s >= 0 && s < SQUARE_NB;
}
constexpr Square make_square(int file, int rank) {
    return Square(rank * 8 + file);
}
constexpr int file_of(Square s) {
    return s & 7;
}
constexpr int rank_of(Square s) {
    return s >> 3;
}

constexpr int FILE_A = 0, FILE_B = 1, FILE_C = 2, FILE_D = 3;
constexpr int FILE_E = 4, FILE_F = 5, FILE_G = 6, FILE_H = 7;
constexpr int RANK_1 = 0, RANK_2 = 1, RANK_3 = 2, RANK_4 = 3;
constexpr int RANK_5 = 4, RANK_6 = 5, RANK_7 = 6, RANK_8 = 7;

constexpr Square SQ_A1 = 0, SQ_B1 = 1, SQ_C1 = 2, SQ_D1 = 3;
constexpr Square SQ_E1 = 4, SQ_F1 = 5, SQ_G1 = 6, SQ_H1 = 7;
constexpr Square SQ_A8 = 56, SQ_B8 = 57, SQ_C8 = 58, SQ_D8 = 59;
constexpr Square SQ_E8 = 60, SQ_F8 = 61, SQ_G8 = 62, SQ_H8 = 63;

constexpr Square relative_square(Color c, Square s) {
    return Square(s ^ (int(c) * 56));
}
constexpr int relative_rank_of(Color c, Square s) {
    return c == WHITE ? rank_of(s) : 7 - rank_of(s);
}
constexpr int pawn_push(Color c) {
    return c == WHITE ? 8 : -8;
}

// ---------------------------------------------------------------------------
// Ходы
// ---------------------------------------------------------------------------

// 16 бит: from (6), to (6), тип превращения (2), флаг (2).
enum MoveFlag : int {
    NORMAL = 0,
    PROMOTION = 1,
    EN_PASSANT = 2,
    CASTLING = 3,
};

constexpr Move MOVE_NONE = 0;

constexpr Move make_move(Square from, Square to) {
    return Move(unsigned(from) | (unsigned(to) << 6));
}
constexpr Move make_promotion(Square from, Square to, PieceType pt) {
    return Move(unsigned(from) | (unsigned(to) << 6) | (unsigned(int(pt) - int(KNIGHT)) << 12) |
                (unsigned(PROMOTION) << 14));
}
constexpr Move make_en_passant(Square from, Square to) {
    return Move(unsigned(from) | (unsigned(to) << 6) | (unsigned(EN_PASSANT) << 14));
}
constexpr Move make_castling(Square from, Square to) {
    return Move(unsigned(from) | (unsigned(to) << 6) | (unsigned(CASTLING) << 14));
}

constexpr Square from_sq(Move m) {
    return Square(m & 0x3F);
}
constexpr Square to_sq(Move m) {
    return Square((m >> 6) & 0x3F);
}
constexpr int move_flag(Move m) {
    return int(m >> 14);
}
constexpr PieceType promotion_type(Move m) {
    return PieceType(int(KNIGHT) + int((m >> 12) & 3));
}
constexpr bool is_ok(Move m) {
    return is_ok(from_sq(m)) && is_ok(to_sq(m)) && from_sq(m) != to_sq(m);
}

// ---------------------------------------------------------------------------
// Права на рокировку
// ---------------------------------------------------------------------------

enum CastlingRight : int {
    NO_CASTLING = 0,
    WHITE_OO = 1,
    WHITE_OOO = 2,
    BLACK_OO = 4,
    BLACK_OOO = 8,
    ANY_CASTLING = 15
};

// ---------------------------------------------------------------------------
// Текст
// ---------------------------------------------------------------------------

inline char piece_type_char(PieceType pt) {
    return "pnbrqk"[int(pt)];
}

inline char piece_char(Piece pc) {
    const char c = piece_type_char(type_of(pc));
    return color_of(pc) == WHITE ? char(c - 'a' + 'A') : c;
}

inline std::string move_to_uci(Move m) {
    if (!is_ok(m)) {
        return "0000";
    }
    std::string s;
    s += char('a' + file_of(from_sq(m)));
    s += char('1' + rank_of(from_sq(m)));
    s += char('a' + file_of(to_sq(m)));
    s += char('1' + rank_of(to_sq(m)));
    if (move_flag(m) == PROMOTION) {
        s += piece_type_char(promotion_type(m));
    }
    return s;
}

constexpr std::string_view START_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1";

inline Square square_from_string(std::string_view s) {
    if (s.size() != 2) {
        return NO_SQUARE;
    }
    if (s[0] < 'a' || s[0] > 'h' || s[1] < '1' || s[1] > '8') {
        return NO_SQUARE;
    }
    return make_square(s[0] - 'a', s[1] - '1');
}

} // namespace pike
