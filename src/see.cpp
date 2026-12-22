// SPDX-License-Identifier: GPL-3.0-or-later
#include "bitboard.h"
#include "see.h"

#include <algorithm>
#include <array>

namespace pike {

namespace {

constexpr std::array<int, PIECE_TYPE_NB> kSeeValue = {100, 320, 330, 500, 900, 20000};

int piece_value(PieceType pt) {
    return kSeeValue[static_cast<std::size_t>(pt)];
}

// Виртуальная позиция для размена на одной клетке: битборды фигур по цвету
// и типу, общая занятость и фигура, стоящая в данный момент на target.
struct SeeState {
    Bitboard pieces[COLOR_NB][PIECE_TYPE_NB]{};
    Bitboard occupied = 0;
    Square target = NO_SQUARE;
    Piece target_piece = NO_PIECE;
};

void see_remove(SeeState& s, Piece pc, Square sq) {
    const Bitboard bb = square_bb(sq);
    s.pieces[static_cast<int>(color_of(pc))][static_cast<int>(type_of(pc))] &= ~bb;
    s.occupied &= ~bb;
}

void see_add(SeeState& s, Piece pc, Square sq) {
    const Bitboard bb = square_bb(sq);
    s.pieces[static_cast<int>(color_of(pc))][static_cast<int>(type_of(pc))] |= bb;
    s.occupied |= bb;
}

Bitboard attackers_of_type(const SeeState& s, Color side, PieceType pt, Square to) {
    switch (pt) {
    case PAWN:
        return PawnAttacks[static_cast<int>(~side)][to] &
               s.pieces[static_cast<int>(side)][static_cast<int>(PAWN)];
    case KNIGHT:
        return KnightAttacks[to] & s.pieces[static_cast<int>(side)][static_cast<int>(KNIGHT)];
    case BISHOP:
        return bishop_attacks(to, s.occupied) &
               s.pieces[static_cast<int>(side)][static_cast<int>(BISHOP)];
    case ROOK:
        return rook_attacks(to, s.occupied) &
               s.pieces[static_cast<int>(side)][static_cast<int>(ROOK)];
    case QUEEN:
        return queen_attacks(to, s.occupied) &
               s.pieces[static_cast<int>(side)][static_cast<int>(QUEEN)];
    case KING:
        return KingAttacks[to] & s.pieces[static_cast<int>(side)][static_cast<int>(KING)];
    default:
        return 0;
    }
}

Bitboard pieces_excluding(const SeeState& s, Color side, PieceType pt, Square exclude) {
    Bitboard bb = s.pieces[static_cast<int>(side)][static_cast<int>(pt)];
    if (exclude != NO_SQUARE) {
        bb &= ~square_bb(exclude);
    }
    return bb;
}

// Атакована ли клетка sq фигурами цвета by при занятости occ; фигура на
// exclude считается снятой с доски (только что взята).
bool is_attacked_on(const SeeState& s, Square sq, Bitboard occ, Color by, Square exclude) {
    if ((PawnAttacks[static_cast<int>(~by)][sq] & pieces_excluding(s, by, PAWN, exclude)) != 0) {
        return true;
    }
    if ((KnightAttacks[sq] & pieces_excluding(s, by, KNIGHT, exclude)) != 0) {
        return true;
    }
    if ((KingAttacks[sq] & pieces_excluding(s, by, KING, exclude)) != 0) {
        return true;
    }
    const Bitboard bishops =
        pieces_excluding(s, by, BISHOP, exclude) | pieces_excluding(s, by, QUEEN, exclude);
    if ((bishop_attacks(sq, occ) & bishops) != 0) {
        return true;
    }
    const Bitboard rooks =
        pieces_excluding(s, by, ROOK, exclude) | pieces_excluding(s, by, QUEEN, exclude);
    return (rook_attacks(sq, occ) & rooks) != 0;
}

// Может ли фигура side с клетки from типа pt легально взять фигуру на target:
// после взятия свой король не должен оказаться под боем.
bool legal_attacker(const SeeState& s, Color side, Square from, PieceType pt) {
    const Square to = s.target;
    const Color enemy = ~side;
    const Bitboard occ_after = s.occupied & ~square_bb(from);
    if (pt == KING) {
        // Король остаётся на target; взятая фигура с target снимается.
        return !is_attacked_on(s, to, occ_after, enemy, to);
    }
    const Bitboard king_bb = s.pieces[static_cast<int>(side)][static_cast<int>(KING)];
    if (king_bb == 0) {
        return false;
    }
    const Square king_sq = lsb_square(king_bb);
    return !is_attacked_on(s, king_sq, occ_after, enemy, to);
}

} // namespace

int see(const Position& pos, Move m) {
    if (!is_ok(m)) {
        return 0;
    }
    const Square from = from_sq(m);
    const Square to = to_sq(m);
    const int flag = move_flag(m);
    const Piece moved = pos.piece_on(from);
    const Color us = pos.side_to_move();
    if (moved == NO_PIECE || color_of(moved) != us) {
        return 0;
    }
    if (flag == CASTLING) {
        return 0;
    }

    SeeState s;
    for (int c = 0; c < COLOR_NB; ++c) {
        for (int pt = 0; pt < PIECE_TYPE_NB; ++pt) {
            s.pieces[c][pt] = pos.pieces(static_cast<Color>(c), static_cast<PieceType>(pt));
        }
    }
    s.occupied = pos.occupied();
    s.target = to;

    const Piece captured = flag == EN_PASSANT ? make_piece(~us, PAWN) : pos.piece_on(to);
    if (captured != NO_PIECE && type_of(captured) == KING) {
        return 0;
    }

    int base_gain = 0;
    Piece placed = moved;
    if (flag == PROMOTION) {
        placed = make_piece(us, promotion_type(m));
        base_gain += piece_value(promotion_type(m)) - piece_value(PAWN);
    }

    if (captured != NO_PIECE) {
        base_gain += piece_value(type_of(captured));
        const Square capture_sq = flag == EN_PASSANT ? to - pawn_push(us) : to;
        see_remove(s, captured, capture_sq);
    }
    see_remove(s, moved, from);
    see_add(s, placed, to);
    s.target_piece = placed;

    // Последовательность значений фигур, которыми стороны по очереди берут на
    // target; seq[0] — только что сходившая фигура. promo_bonus[i] — прирост
    // материала от превращения на шаге i (для перевзвавшей пешки на последней
    // горизонтали); у seq[0] прирост уже учтён в base_gain. Затем назад от
    // конца считаем, стоит ли каждой стороне продолжать размен.
    std::array<int, 32> seq{};
    std::array<int, 32> promo_bonus{};
    std::size_t seq_len = 0;
    seq[seq_len++] = piece_value(type_of(placed));

    Color stm = ~us;
    while (type_of(s.target_piece) != KING) {
        Square attacker_sq = NO_SQUARE;
        PieceType attacker_pt = NO_PIECE_TYPE;
        // Младшая по стоимости фигура, которая легально бьёт target.
        for (int t = PAWN; t <= KING; ++t) {
            const PieceType pt = static_cast<PieceType>(t);
            Bitboard cand = attackers_of_type(s, stm, pt, to);
            while (cand != 0) {
                const Square sq = pop_lsb(cand);
                if (legal_attacker(s, stm, sq, pt)) {
                    attacker_sq = sq;
                    attacker_pt = pt;
                    break;
                }
            }
            if (attacker_sq != NO_SQUARE) {
                break;
            }
        }
        if (attacker_sq == NO_SQUARE) {
            break;
        }
        if (seq_len >= seq.size()) {
            break;
        }
        Piece placed_attacker = make_piece(stm, attacker_pt);
        int bonus = 0;
        if (attacker_pt == PAWN && relative_rank_of(stm, to) == RANK_8) {
            placed_attacker = make_piece(stm, QUEEN);
            bonus = piece_value(QUEEN) - piece_value(PAWN);
        }
        see_remove(s, s.target_piece, to);
        see_remove(s, make_piece(stm, attacker_pt), attacker_sq);
        see_add(s, placed_attacker, to);
        s.target_piece = placed_attacker;
        promo_bonus[seq_len] = bonus;
        seq[seq_len++] = piece_value(type_of(placed_attacker));
        stm = ~stm;
    }

    int opponent_gain = 0;
    for (std::size_t j = seq_len - 1; j-- > 0;) {
        opponent_gain = std::max(0, seq[j] + promo_bonus[j + 1] - opponent_gain);
    }
    return base_gain - opponent_gain;
}

bool see_ge(const Position& pos, Move m, int threshold) {
    return see(pos, m) >= threshold;
}

} // namespace pike
