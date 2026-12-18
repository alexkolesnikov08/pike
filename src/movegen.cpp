// SPDX-License-Identifier: GPL-3.0-or-later
#include "bitboard.h"
#include "movegen.h"

namespace pike {

namespace {

void add_promotions(MoveList& list, Square from, Square to) {
    list.add(make_promotion(from, to, QUEEN));
    list.add(make_promotion(from, to, ROOK));
    list.add(make_promotion(from, to, BISHOP));
    list.add(make_promotion(from, to, KNIGHT));
}

} // namespace

void generate_pseudo_legal(const Position& pos, MoveList& list) {
    list.size = 0;

    const Color us = pos.side_to_move();
    const Color them = ~us;
    const Bitboard occ = pos.occupied();
    // Короля соперника не бьём: даже на нелегальной позиции это не должно
    // приводить к взятию короля и UB в king_square().
    const Bitboard targets = ~pos.pieces(us) & ~pos.pieces(them, KING);

    // Пешки.
    Bitboard pawns = pos.pieces(us, PAWN);
    while (pawns != 0) {
        const Square from = pop_lsb(pawns);
        const Square to = Square(from + pawn_push(us));
        const bool promo = relative_rank_of(us, to) == RANK_8;

        if ((occ & square_bb(to)) == 0) {
            if (promo) {
                add_promotions(list, from, to);
            } else {
                list.add(make_move(from, to));
                if (relative_rank_of(us, from) == RANK_2) {
                    const Square to2 = Square(to + pawn_push(us));
                    if ((occ & square_bb(to2)) == 0) {
                        list.add(make_move(from, to2));
                    }
                }
            }
        }

        Bitboard captures = PawnAttacks[int(us)][from] & pos.pieces(them) & ~pos.pieces(them, KING);
        while (captures != 0) {
            const Square to_cap = pop_lsb(captures);
            if (relative_rank_of(us, to_cap) == RANK_8) {
                add_promotions(list, from, to_cap);
            } else {
                list.add(make_move(from, to_cap));
            }
        }

        if (pos.ep_square() != NO_SQUARE &&
            (PawnAttacks[int(us)][from] & square_bb(pos.ep_square())) != 0) {
            list.add(make_en_passant(from, pos.ep_square()));
        }
    }

    // Кони.
    Bitboard pieces = pos.pieces(us, KNIGHT);
    while (pieces != 0) {
        const Square from = pop_lsb(pieces);
        Bitboard attacks = KnightAttacks[from] & targets;
        while (attacks != 0) {
            list.add(make_move(from, pop_lsb(attacks)));
        }
    }

    // Слоны, ладьи, ферзи.
    static constexpr PieceType slider_types[3] = {BISHOP, ROOK, QUEEN};
    for (const PieceType pt : slider_types) {
        pieces = pos.pieces(us, pt);
        while (pieces != 0) {
            const Square from = pop_lsb(pieces);
            Bitboard attacks = attacks_bb(pt, from, occ) & targets;
            while (attacks != 0) {
                list.add(make_move(from, pop_lsb(attacks)));
            }
        }
    }

    // Король.
    const Square ksq = pos.king_square(us);
    Bitboard king_attacks = KingAttacks[ksq] & targets;
    while (king_attacks != 0) {
        list.add(make_move(ksq, pop_lsb(king_attacks)));
    }

    if (pos.in_check()) {
        return;
    }

    const int rights = pos.castling_rights();
    const Square e1 = relative_square(us, SQ_E1);
    const Square a1 = relative_square(us, SQ_A1);
    const Square h1 = relative_square(us, SQ_H1);
    const Square b1 = relative_square(us, SQ_B1);
    const Square c1 = relative_square(us, SQ_C1);
    const Square d1 = relative_square(us, SQ_D1);
    const Square f1 = relative_square(us, SQ_F1);
    const Square g1 = relative_square(us, SQ_G1);

    const Piece king = make_piece(us, KING);
    const Piece rook = make_piece(us, ROOK);

    const int short_right = us == WHITE ? WHITE_OO : BLACK_OO;
    const int long_right = us == WHITE ? WHITE_OOO : BLACK_OOO;

    if ((rights & short_right) != 0 && pos.piece_on(e1) == king && pos.piece_on(h1) == rook &&
        (occ & (square_bb(f1) | square_bb(g1))) == 0 && !pos.is_attacked(f1, occ, them) &&
        !pos.is_attacked(g1, occ, them)) {
        list.add(make_castling(e1, g1));
    }

    if ((rights & long_right) != 0 && pos.piece_on(e1) == king && pos.piece_on(a1) == rook &&
        (occ & (square_bb(b1) | square_bb(c1) | square_bb(d1))) == 0 &&
        !pos.is_attacked(d1, occ, them) && !pos.is_attacked(c1, occ, them)) {
        list.add(make_castling(e1, c1));
    }
}

} // namespace pike
