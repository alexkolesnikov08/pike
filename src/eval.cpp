// SPDX-License-Identifier: GPL-3.0-or-later
// PeSTO: материал + piece-square tables, tapered mg/eg.
// Таблицы из PeSTO's Evaluation Function (Ronald Friederich, RofChade/PeSTO),
// опубликованы на Chess Programming Wiki. Значения не меняем до SPSA.

#include "eval.h"
#include "network.h"

#include <algorithm>
#include <cstdlib>
#include <memory>

namespace pike {

namespace {

constexpr int MgValue[PIECE_TYPE_NB] = {82, 337, 365, 477, 1025, 0};
constexpr int EgValue[PIECE_TYPE_NB] = {94, 281, 297, 512, 936, 0};
constexpr int PhaseInc[PIECE_TYPE_NB] = {0, 1, 1, 2, 4, 0};

constexpr int MgPawn[SQUARE_NB] = {
    0,   0,  0,   0,   0,   0,  0,  0,   98,  134, 61, 95,  68, 126, 34, -11,
    -6,  7,  26,  31,  65,  56, 25, -20, -14, 13,  6,  21,  23, 12,  17, -23,
    -27, -2, -5,  12,  17,  6,  10, -25, -26, -4,  -4, -10, 3,  3,   33, -12,
    -35, -1, -20, -23, -15, 24, 38, -22, 0,   0,   0,  0,   0,  0,   0,  0,
};

constexpr int EgPawn[SQUARE_NB] = {
    0,  0,  0,  0,  0,  0, 0,  0,  178, 173, 158, 134, 147, 132, 165, 187, 94, 100, 85, 67, 56, 53,
    82, 84, 32, 24, 13, 5, -2, 4,  17,  17,  13,  9,   -3,  -7,  -7,  -8,  3,  -1,  4,  7,  -6, 1,
    0,  -5, -1, -8, 13, 8, 8,  10, 13,  0,   2,   -7,  0,   0,   0,   0,   0,  0,   0,  0,
};

constexpr int MgKnight[SQUARE_NB] = {
    -167, -89, -34, -49, 61, -97, -15, -107, -73,  -41, 72,  36,  23,  62,  7,   -17,
    -47,  60,  37,  65,  84, 129, 73,  44,   -9,   17,  19,  53,  37,  69,  18,  22,
    -13,  4,   16,  13,  28, 19,  21,  -8,   -23,  -9,  12,  10,  19,  17,  25,  -16,
    -29,  -53, -12, -3,  -1, 18,  -14, -19,  -105, -21, -58, -33, -17, -28, -19, -23,
};

constexpr int EgKnight[SQUARE_NB] = {
    -58, -38, -13, -28, -31, -27, -63, -99, -25, -8,  -25, -2,  -9,  -25, -24, -52,
    -24, -20, 10,  9,   -1,  -9,  -19, -41, -17, 3,   22,  22,  22,  11,  8,   -18,
    -18, -6,  16,  25,  16,  17,  4,   -18, -23, -3,  -1,  15,  10,  -3,  -20, -22,
    -42, -20, -10, -5,  -2,  -20, -23, -44, -29, -51, -23, -15, -22, -18, -50, -64,
};

constexpr int MgBishop[SQUARE_NB] = {
    -29, 4,  -82, -37, -25, -42, 7,  -8, -26, 16, -18, -13, 30,  59,  18,  -47,
    -16, 37, 43,  40,  35,  50,  37, -2, -4,  5,  19,  50,  37,  37,  7,   -2,
    -6,  13, 13,  26,  34,  12,  10, 4,  0,   15, 15,  15,  14,  27,  18,  10,
    4,   15, 16,  0,   7,   21,  33, 1,  -33, -3, -14, -21, -13, -12, -39, -21,
};

constexpr int EgBishop[SQUARE_NB] = {
    -14, -21, -11, -8, -7, -9, -17, -24, -8,  -4, 7,   -12, -3, -13, -4, -14,
    2,   -8,  0,   -1, -2, 6,  0,   4,   -3,  9,  12,  9,   14, 10,  3,  2,
    -6,  3,   13,  19, 7,  10, -3,  -9,  -12, -3, 8,   10,  13, 3,   -7, -15,
    -14, -18, -7,  -1, 4,  -9, -15, -27, -23, -9, -23, -5,  -9, -16, -5, -17,
};

constexpr int MgRook[SQUARE_NB] = {
    32,  42,  32,  51, 63, 9,  31, 43,  27,  32,  58,  62,  80, 67, 26,  44,
    -5,  19,  26,  36, 17, 45, 61, 16,  -24, -11, 7,   26,  24, 35, -8,  -20,
    -36, -26, -12, -1, 9,  -7, 6,  -23, -45, -25, -16, -17, 3,  0,  -5,  -33,
    -44, -16, -20, -9, -1, 11, -6, -71, -19, -13, 1,   17,  16, 7,  -37, -26,
};

constexpr int EgRook[SQUARE_NB] = {
    13, 10,  18, 15,  12, 12, 8, 5, 11, 13, 13,  11, -3, 3, 8,  3,  7,  7,   7,  5,   4,  -3,
    -5, -3,  4,  3,   13, 1,  2, 1, -1, 2,  3,   5,  8,  4, -5, -6, -8, -11, -4, 0,   -5, -1,
    -7, -12, -8, -16, -6, -6, 0, 2, -9, -9, -11, -3, -9, 2, 3,  -1, -5, -13, 4,  -20,
};

constexpr int MgQueen[SQUARE_NB] = {
    -28, 0,   29, 12,  59, 44, 43, 45, -24, -39, -5,  1,   -16, 57,  28,  54,
    -13, -17, 7,  8,   29, 56, 47, 57, -27, -27, -16, -16, -1,  17,  -2,  1,
    -9,  -26, -9, -10, -2, -4, 3,  -3, -14, 2,   -11, -2,  -5,  2,   14,  5,
    -35, -8,  11, 2,   8,  15, -3, 1,  -1,  -18, -9,  10,  -15, -25, -31, -50,
};

constexpr int EgQueen[SQUARE_NB] = {
    -9,  22,  22,  27,  27,  19,  10,  20,  -17, 20,  32,  41,  58, 25,  30,  0,
    -20, 6,   9,   49,  47,  35,  19,  9,   3,   22,  24,  45,  57, 40,  57,  36,
    -18, 28,  19,  47,  31,  34,  39,  23,  -16, -27, 15,  6,   9,  17,  10,  5,
    -22, -23, -30, -16, -16, -23, -36, -32, -33, -28, -22, -43, -5, -32, -20, -41,
};

constexpr int MgKing[SQUARE_NB] = {
    -65, 23, 16,  -15, -56, -34, 2,   13,  29,  -1,  -20, -7,  -8,  -4,  -38, -29,
    -9,  24, 2,   -16, -20, 6,   22,  -22, -17, -20, -12, -27, -30, -25, -14, -36,
    -49, -1, -27, -39, -46, -44, -33, -51, -14, -14, -22, -46, -44, -30, -15, -27,
    1,   7,  -8,  -64, -43, -16, 9,   8,   -15, 36,  12,  -54, 8,   -28, 24,  14,
};

constexpr int EgKing[SQUARE_NB] = {
    -74, -35, -18, -18, -11, 15, 4,  -17, -12, 17,  14,  17,  17,  38,  23,  11,
    10,  17,  23,  15,  20,  45, 44, 13,  -8,  22,  24,  27,  26,  33,  26,  3,
    -18, -4,  21,  24,  27,  23, 9,  -11, -19, -3,  11,  21,  23,  16,  7,   -9,
    -27, -11, 4,   13,  14,  4,  -5, -17, -53, -34, -21, -11, -28, -14, -24, -43,
};

constexpr const int* MgTable[PIECE_TYPE_NB] = {MgPawn, MgKnight, MgBishop, MgRook, MgQueen, MgKing};
constexpr const int* EgTable[PIECE_TYPE_NB] = {EgPawn, EgKnight, EgBishop, EgRook, EgQueen, EgKing};

struct Tables {
    int mg[COLOR_NB][PIECE_TYPE_NB][SQUARE_NB]{};
    int eg[COLOR_NB][PIECE_TYPE_NB][SQUARE_NB]{};

    Tables() {
        for (int c = 0; c < COLOR_NB; ++c) {
            for (int pt = 0; pt < PIECE_TYPE_NB; ++pt) {
                for (Square sq = SQ_A1; sq <= SQ_H8; ++sq) {
                    // Таблицы PeSTO записаны с a8=0. У нас a1=0, поэтому
                    // белым нужен переворот по вертикали, чёрным — прямой индекс.
                    const Square index = c == WHITE ? Square(sq ^ 56) : sq;
                    mg[c][pt][sq] = MgValue[pt] + MgTable[pt][index];
                    eg[c][pt][sq] = EgValue[pt] + EgTable[pt][index];
                }
            }
        }
    }
};

const Tables& tables() {
    static const Tables t;
    return t;
}

std::unique_ptr<Network> g_network;

} // namespace

bool load_eval_network(const std::string& path, std::string& error) {
    auto fresh = std::make_unique<Network>();
    if (!fresh->load(path, error)) {
        return false;
    }
    g_network = std::move(fresh);
    return true;
}

void unload_eval_network() {
    g_network.reset();
}

bool has_eval_network() {
    return g_network != nullptr;
}

std::uint64_t eval_network_parameters() {
    return g_network != nullptr ? g_network->parameter_count() : 0;
}

std::string eval_network_info() {
    return g_network != nullptr ? g_network->describe() : "classic";
}

float eval_network_logit(const Position& pos) {
    return g_network != nullptr ? g_network->logit(pos) : 0.0f;
}

int evaluate(const Position& pos) {
    if (g_network != nullptr) {
        return g_network->eval_cp(pos);
    }
    const Tables& t = tables();
    int mg[COLOR_NB] = {0, 0};
    int eg[COLOR_NB] = {0, 0};
    int phase = 0;

    for (const Color c : {WHITE, BLACK}) {
        for (const PieceType pt : {PAWN, KNIGHT, BISHOP, ROOK, QUEEN, KING}) {
            Bitboard bb = pos.pieces(c, pt);
            while (bb != 0) {
                const Square sq = pop_lsb(bb);
                mg[int(c)] += t.mg[int(c)][int(pt)][sq];
                eg[int(c)] += t.eg[int(c)][int(pt)][sq];
            }
            if (pt != PAWN && pt != KING) {
                phase += PhaseInc[int(pt)] * popcount(pos.pieces(c, pt));
            }
        }
        if (popcount(pos.pieces(c, BISHOP)) >= 2) {
            mg[int(c)] += 30;
            eg[int(c)] += 50;
        }
    }

    // Простейшая конверсия эндшпиля: если у соперника только король, а у
    // сильной стороны есть лишний материал, гоним короля к краю и подводим
    // своего. Без этого KQK/KRK/KBNK могут ходить по кругу до 50 ходов.
    if (pos.pieces(PAWN) == 0) {
        for (const Color c : {WHITE, BLACK}) {
            const Color them = ~c;
            if ((pos.pieces(them) & ~pos.pieces(them, KING)) == 0 &&
                (pos.pieces(c) & ~pos.pieces(c, KING)) != 0) {
                const Square strong_king = pos.king_square(c);
                const Square weak_king = pos.king_square(them);
                const int edge = std::min({file_of(weak_king), 7 - file_of(weak_king),
                                           rank_of(weak_king), 7 - rank_of(weak_king)});
                const int king_distance =
                    std::max(std::abs(file_of(strong_king) - file_of(weak_king)),
                             std::abs(rank_of(strong_king) - rank_of(weak_king)));
                int bonus = (3 - edge) * 40 + (14 - king_distance) * 4;

                // KBNK: гнать короля в угол цвета слона.
                const Bitboard bishops = pos.pieces(c, BISHOP);
                const Bitboard knights = pos.pieces(c, KNIGHT);
                if (popcount(bishops) == 1 && popcount(knights) == 1 &&
                    popcount(pos.pieces(c) & ~pos.pieces(c, KING)) == 2) {
                    const Square bishop = lsb_square(bishops);
                    const bool light = ((file_of(bishop) + rank_of(bishop)) & 1) != 0;
                    const Square corner1 = light ? SQ_A8 : SQ_A1;
                    const Square corner2 = light ? SQ_H1 : SQ_H8;
                    const auto chebyshev = [](Square a, Square b) {
                        return std::max(std::abs(file_of(a) - file_of(b)),
                                        std::abs(rank_of(a) - rank_of(b)));
                    };
                    const int corner_distance =
                        std::min(chebyshev(weak_king, corner1), chebyshev(weak_king, corner2));
                    bonus += (7 - corner_distance) * 25;
                }

                mg[int(c)] += bonus;
                eg[int(c)] += bonus;
            }
        }
    }

    const Color us = pos.side_to_move();
    const int mg_score = mg[int(us)] - mg[int(~us)];
    const int eg_score = eg[int(us)] - eg[int(~us)];
    const int mg_phase = std::min(phase, 24);
    const int eg_phase = 24 - mg_phase;
    const int score = (mg_score * mg_phase + eg_score * eg_phase) / 24;
    return score + 10; // tempo
}

} // namespace pike
