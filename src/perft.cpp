// SPDX-License-Identifier: GPL-3.0-or-later
#include "movegen.h"
#include "perft.h"

#include <ostream>

namespace pike {

namespace {

bool move_is_legal_after_make(const Position& pos) {
    // После make_move очередь хода перешла сопернику, поэтому король
    // сделавшего ход — ~side, а атакуют его фигуры side.
    return !pos.is_attacked(pos.king_square(~pos.side_to_move()), pos.occupied(),
                            pos.side_to_move());
}

} // namespace

std::uint64_t perft(Position& pos, int depth) {
    if (depth <= 0) {
        return 1;
    }

    MoveList list;
    generate_pseudo_legal(pos, list);

    std::uint64_t nodes = 0;
    for (int i = 0; i < list.size; ++i) {
        const Move m = list.moves[i];
        pos.make_move(m);
        if (move_is_legal_after_make(pos)) {
            if (depth == 1) {
                ++nodes;
            } else {
                nodes += perft(pos, depth - 1);
            }
        }
        pos.unmake_move(m);
    }
    return nodes;
}

void perft_divide(Position& pos, int depth, std::ostream& out) {
    MoveList list;
    generate_pseudo_legal(pos, list);

    std::uint64_t total = 0;
    for (int i = 0; i < list.size; ++i) {
        const Move m = list.moves[i];
        pos.make_move(m);
        if (move_is_legal_after_make(pos)) {
            const std::uint64_t count = depth <= 1 ? 1 : perft(pos, depth - 1);
            total += count;
            out << move_to_uci(m) << ": " << count << '\n';
        }
        pos.unmake_move(m);
    }
    out << "\nNodes searched: " << total << '\n';
}

} // namespace pike
