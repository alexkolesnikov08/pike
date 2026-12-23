// SPDX-License-Identifier: GPL-3.0-or-later
#include "bitboard.h"
#include "eval.h"
#include "movegen.h"
#include "movepicker.h"
#include "network.h"
#include "perft.h"
#include "position.h"
#include "search.h"
#include "see.h"
#include "syzygy.h"
#include "tt.h"
#include "uci.h"
#include "zobrist.h"

#include <algorithm>
#include <chrono>
#include <climits>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <string_view>
#include <thread>
#include <vector>

using namespace pike;

namespace {

int failures = 0;

#define CHECK(cond)                                                                                \
    do {                                                                                           \
        if (!(cond)) {                                                                             \
            std::cerr << __FILE__ << ':' << __LINE__ << " CHECK failed: " #cond "\n";              \
            ++failures;                                                                            \
        }                                                                                          \
    } while (false)

struct PerftCase {
    const char* name;
    const char* fen;
    int depth;
    std::uint64_t expected;
};

const PerftCase kQuickPerft[] = {
    {"startpos d1", "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1", 1, 20},
    {"startpos d2", "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1", 2, 400},
    {"startpos d3", "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1", 3, 8902},
    {"startpos d4", "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1", 4, 197281},
    {"kiwipete d1", "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1", 1, 48},
    {"kiwipete d2", "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1", 2,
     2039},
    {"kiwipete d3", "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1", 3,
     97862},
    {"pos3 d1", "8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1", 1, 14},
    {"pos3 d2", "8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1", 2, 191},
    {"pos3 d3", "8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1", 3, 2812},
    {"pos3 d4", "8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1", 4, 43238},
    {"pos4 d1", "r3k2r/Pppp1ppp/1b3nbN/nP6/BBP1P3/q4N2/Pp1P2PP/R2Q1RK1 w kq - 0 1", 1, 6},
    {"pos4 d2", "r3k2r/Pppp1ppp/1b3nbN/nP6/BBP1P3/q4N2/Pp1P2PP/R2Q1RK1 w kq - 0 1", 2, 264},
    {"pos4 d3", "r3k2r/Pppp1ppp/1b3nbN/nP6/BBP1P3/q4N2/Pp1P2PP/R2Q1RK1 w kq - 0 1", 3, 9467},
    {"pos4 d4", "r3k2r/Pppp1ppp/1b3nbN/nP6/BBP1P3/q4N2/Pp1P2PP/R2Q1RK1 w kq - 0 1", 4, 422333},
    {"pos5 d1", "rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8", 1, 44},
    {"pos5 d2", "rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8", 2, 1486},
    {"pos5 d3", "rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8", 3, 62379},
    {"pos6 d1", "r4rk1/1pp1qppp/p1np1n2/2b1p1B1/2B1P1b1/P1NP1N2/1PP1QPPP/R4RK1 w - - 0 10", 1, 46},
    {"pos6 d2", "r4rk1/1pp1qppp/p1np1n2/2b1p1B1/2B1P1b1/P1NP1N2/1PP1QPPP/R4RK1 w - - 0 10", 2,
     2079},
    {"pos6 d3", "r4rk1/1pp1qppp/p1np1n2/2b1p1B1/2B1P1b1/P1NP1N2/1PP1QPPP/R4RK1 w - - 0 10", 3,
     89890},
};

const PerftCase kFullPerft[] = {
    {"startpos d6", "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1", 6, 119060324},
    {"kiwipete d5", "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1", 5,
     193690690},
    {"pos3 d5", "8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1", 5, 674624},
    {"pos4 d5", "r3k2r/Pppp1ppp/1b3nbN/nP6/BBP1P3/q4N2/Pp1P2PP/R2Q1RK1 w kq - 0 1", 5, 15833292},
    {"pos5 d4", "rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8", 4, 2103487},
    {"pos6 d4", "r4rk1/1pp1qppp/p1np1n2/2b1p1B1/2B1P1b1/P1NP1N2/1PP1QPPP/R4RK1 w - - 0 10", 4,
     3894594},
};

void test_attacks() {
    CHECK(popcount(KnightAttacks[SQ_A1]) == 2);
    CHECK(popcount(KnightAttacks[make_square(FILE_D, RANK_4)]) == 8);
    CHECK(popcount(KingAttacks[SQ_A1]) == 3);
    CHECK(popcount(KingAttacks[make_square(FILE_D, RANK_4)]) == 8);
    CHECK(popcount(PawnAttacks[WHITE][make_square(FILE_A, RANK_2)]) == 1);
    CHECK(popcount(PawnAttacks[WHITE][make_square(FILE_B, RANK_2)]) == 2);
    CHECK(popcount(PawnAttacks[WHITE][SQ_A8]) == 0);

    CHECK(popcount(bishop_attacks(SQ_A1, 0)) == 7);
    CHECK(popcount(rook_attacks(SQ_A1, 0)) == 14);
    CHECK(popcount(queen_attacks(SQ_A1, 0)) == 21);

    // Ладья d4, занятость d6 и b4: атака упирается в занятые клетки.
    const Square d4 = make_square(FILE_D, RANK_4);
    const Bitboard occ =
        square_bb(make_square(FILE_D, RANK_6)) | square_bb(make_square(FILE_B, RANK_4));
    const Bitboard rook = rook_attacks(d4, occ);
    CHECK((rook & square_bb(make_square(FILE_D, RANK_6))) != 0);
    CHECK((rook & square_bb(make_square(FILE_D, RANK_7))) == 0);
    CHECK((rook & square_bb(make_square(FILE_B, RANK_4))) != 0);
    CHECK((rook & square_bb(make_square(FILE_A, RANK_4))) == 0);

    // Слон d4 упирается в e5.
    const Bitboard bocc = square_bb(make_square(FILE_E, RANK_5));
    const Bitboard bishop = bishop_attacks(d4, bocc);
    CHECK((bishop & square_bb(make_square(FILE_E, RANK_5))) != 0);
    CHECK((bishop & square_bb(make_square(FILE_F, RANK_6))) == 0);
    CHECK((bishop & square_bb(make_square(FILE_C, RANK_3))) != 0);
}

void test_fen() {
    const char* fens[] = {
        "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
        "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1",
        "8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1",
        "r3k2r/Pppp1ppp/1b3nbN/nP6/BBP1P3/q4N2/Pp1P2PP/R2Q1RK1 w kq - 0 1",
        "rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8",
        "r4rk1/1pp1qppp/p1np1n2/2b1p1B1/2B1P1b1/P1NP1N2/1PP1QPPP/R4RK1 w - - 0 10",
        "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1",
        "4k3/8/8/8/8/8/8/4K3 w - - 17 42",
        // Граничные счётчики FEN: INT_MAX представим и переживает round-trip.
        "4k3/8/8/8/8/8/8/4K2R w K - 2147483647 1",
        "4k3/8/8/8/8/8/8/4K2R b K - 2147483647 2147483647",
    };

    for (const char* f : fens) {
        Position pos;
        CHECK(pos.set(f));
        CHECK(pos.fen() == f);
        CHECK(pos.key() == pos.compute_key());
    }

    const char* bad_fens[] = {
        "",
        "8/8/8/8/8/8/8/8 w - - 0 1",
        "4k3/8/8/8/8/8/8/8 w - - 0 1",
        "4k3/8/8/8/8/8/8/4K2K w - - 0 1",
        "4k3/8/8/8/8/8/8/4K3 x - - 0 1",
        "4k3/8/8/8/8/8/8/4K3 w K - 0 1",
        "4k3/8/8/8/8/8/8/4K3 w - e3 0 1",
        "P3k3/8/8/8/8/8/8/4K3 w - - 0 1",
        "4k3/8/8/8/8/8/8/4K3 w - - -1 1",
        "4k3/8/8/8/8/8/8/4K3 w - - 0 0",
        "4k3/8/8/8/8/8/8/4K3",
        "4k3/8/8/8/8/8/8/4K3 w - - 0",
        "4k3/8/8/8/8/8/8/4K3 w - - 0 1 extra",
        "4k3/8/8/8/8/8/8/4K3 w - e3 0 1",
        "4k3/8/8/8/8/8/8/4K3 b - e3 0 1",
        "k7/8/8/8/8/8/8/R3K3 w - - 0 1",
        "8/8/8/8/8/8/3k4/3K4 w - - 0 1",
        "4k3/4p3/8/3PpP2/8/8/8/4K3 w - e6 0 1",
        "1qqqqqq1/q6q/2q4q/q6q/R1q4q/q6q/Rq4rB/kq1qqqbK b - - 0 1",
        "4k3/ppppppppp/8/8/8/8/PPPPPPPP/4K3 w - - 0 1",
        // 7 ферзей при 8 пешках: лишние ферзи не могли появиться.
        "4k3/8/8/8/8/8/PPPPPPPP/QQQQQQQK w - - 0 1",
        // Дубли символов прав рокировки отвергаются, а не нормализуются.
        "r3k2r/8/8/8/8/8/8/R3K2R w KK - 0 1",
        "r3k2r/8/8/8/8/8/8/R3K2R w KQK - 0 1",
        "r3k2r/8/8/8/8/8/8/R3K2R w qKq - 0 1",
        "r3k2r/8/8/8/8/8/8/R3K2R w KQkqK - 0 1",
        // Соседние цифры пустых клеток не нормализуются в одну цифру.
        "4k3/11111111/8/8/8/8/8/4K3 w - - 0 1",
        "4k3/17/8/8/8/8/8/4K3 w - - 0 1",
        "4k3/44/8/8/8/8/8/4K3 w - - 0 1",
        "4k3/8/8/8/8/8/11K5 w - - 0 1",
        // Значения > INT_MAX отвергает from_chars (out_of_range).
        "4k3/8/8/8/8/8/8/4K3 w - - 2147483648 1",
        "4k3/8/8/8/8/8/8/4K3 w - - 0 2147483648",
        "4k3/8/8/8/8/8/8/4K3 w - - 99999999999999999999 1",
        "4k3/8/8/8/8/8/8/4K3 w - - 0 99999999999999999999",
        "4k3/8/8/8/8/8/8/4K3 w - - -2147483649 1",
    };
    for (const char* f : bad_fens) {
        Position pos;
        const std::string before = pos.fen();
        CHECK(!pos.set(f));
        CHECK(pos.fen() == before);
    }

    // Одиночные цифры пустых клеток между фигурами валидны.
    {
        Position pos;
        CHECK(pos.set("4k3/1p6/8/3pP3/8/8/8/4K3 w - - 0 1"));
        CHECK(pos.fen() == "4k3/1p6/8/3pP3/8/8/8/4K3 w - - 0 1");
        CHECK(!pos.set("4k3/8/8/11111111/8/8/8/4K3 w - - 0 1"));
        CHECK(pos.fen() == "4k3/1p6/8/3pP3/8/8/8/4K3 w - - 0 1");
    }

    // Канонические права рокировки (в т.ч. неполный набор и "-") работают.
    {
        Position pos;
        CHECK(pos.set("r3k2r/8/8/8/8/8/8/R3K2R w Kq - 0 1"));
        CHECK(pos.fen() == "r3k2r/8/8/8/8/8/8/R3K2R w Kq - 0 1");
        CHECK(pos.castling_rights() == (WHITE_OO | BLACK_OOO));
        CHECK(pos.set("r3k2r/8/8/8/8/8/8/R3K2R b - - 0 1"));
        CHECK(pos.castling_rights() == NO_CASTLING);
    }

    // Насыщение счётчиков rule50/fullmove на INT_MAX: без signed overflow и UB,
    // unmake возвращает исходную позицию.
    {
        constexpr int kIntMax = 2147483647;
        Position pos;

        CHECK(pos.set("4k3/8/8/8/8/8/8/4K2R w K - 2147483647 1"));
        const std::string before = pos.fen();
        const Key before_key = pos.key();
        const Move quiet = pos.move_from_uci("e1e2");
        CHECK(quiet != MOVE_NONE);
        CHECK(pos.is_legal(quiet));
        pos.make_move(quiet);
        CHECK(pos.side_to_move() == BLACK);
        CHECK(pos.rule50() == kIntMax);
        CHECK(pos.fullmove() == 1);
        CHECK(pos.key() == pos.compute_key());
        CHECK(pos.fen() == "4k3/8/8/8/8/8/4K3/7R b - - 2147483647 1");
        pos.unmake_move(quiet);
        CHECK(pos.fen() == before);
        CHECK(pos.key() == before_key);
        CHECK(pos.rule50() == kIntMax);
        CHECK(pos.fullmove() == 1);

        // Null move белых тоже насыщает rule50, не меняя fullmove.
        CHECK(pos.set("4k3/8/8/8/8/8/8/4K3 w - - 2147483647 1"));
        const std::string null_before = pos.fen();
        const Key null_key = pos.key();
        pos.make_null();
        CHECK(pos.side_to_move() == BLACK);
        CHECK(pos.rule50() == kIntMax);
        CHECK(pos.fullmove() == 1);
        CHECK(pos.key() == pos.compute_key());
        CHECK(pos.fen() == "4k3/8/8/8/8/8/8/4K3 b - - 2147483647 1");
        pos.unmake_null();
        CHECK(pos.fen() == null_before);
        CHECK(pos.key() == null_key);

        // Ход чёрных при fullmove=INT_MAX насыщает номер хода.
        CHECK(pos.set("4k3/8/8/8/8/8/8/4K2R b K - 0 2147483647"));
        const std::string black_before = pos.fen();
        const Key black_key = pos.key();
        const Move black_quiet = pos.move_from_uci("e8e7");
        CHECK(black_quiet != MOVE_NONE);
        CHECK(pos.is_legal(black_quiet));
        pos.make_move(black_quiet);
        CHECK(pos.side_to_move() == WHITE);
        CHECK(pos.rule50() == 1);
        CHECK(pos.fullmove() == kIntMax);
        CHECK(pos.key() == pos.compute_key());
        CHECK(pos.fen() == "8/4k3/8/8/8/8/8/4K2R w K - 1 2147483647");
        pos.unmake_move(black_quiet);
        CHECK(pos.fen() == black_before);
        CHECK(pos.key() == black_key);

        // Null move чёрных при fullmove=INT_MAX не переполняет счётчик.
        CHECK(pos.set("4k3/8/8/8/8/8/8/4K2R b K - 0 2147483647"));
        const std::string black_null_before = pos.fen();
        const Key black_null_key = pos.key();
        pos.make_null();
        CHECK(pos.side_to_move() == WHITE);
        CHECK(pos.rule50() == 1);
        CHECK(pos.fullmove() == kIntMax);
        CHECK(pos.key() == pos.compute_key());
        pos.unmake_null();
        CHECK(pos.fen() == black_null_before);
        CHECK(pos.key() == black_null_key);

        // Сброс rule50 на пешечном ходу не зависит от насыщения.
        CHECK(pos.set("4k3/8/8/8/8/8/P7/4K3 w - - 2147483647 1"));
        const Move pawn_move = pos.move_from_uci("a2a3");
        CHECK(pawn_move != MOVE_NONE && pos.is_legal(pawn_move));
        pos.make_move(pawn_move);
        CHECK(pos.rule50() == 0);
        CHECK(pos.key() == pos.compute_key());
        pos.unmake_move(pawn_move);
        CHECK(pos.rule50() == kIntMax);
    }
}

void verify_tree(Position& pos, int depth) {
    CHECK(pos.key() == pos.compute_key());

    const std::string before_fen = pos.fen();
    const Key before_key = pos.key();

    if (depth == 0) {
        return;
    }

    MoveList list;
    generate_pseudo_legal(pos, list);
    for (int i = 0; i < list.size; ++i) {
        const Move m = list.moves[i];
        if (!pos.is_legal(m)) {
            continue;
        }
        pos.make_move(m);
        verify_tree(pos, depth - 1);
        pos.unmake_move(m);
        CHECK(pos.fen() == before_fen);
        CHECK(pos.key() == before_key);
    }
}

void test_zobrist_and_undo() {
    const char* fens[] = {
        "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
        "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1",
        "8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1",
        "r3k2r/Pppp1ppp/1b3nbN/nP6/BBP1P3/q4N2/Pp1P2PP/R2Q1RK1 w kq - 0 1",
        "rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8",
    };
    for (const char* f : fens) {
        Position pos;
        CHECK(pos.set(f));
        verify_tree(pos, 2);
    }

    // En passant хэшируется, только если взятие реально возможно.
    Position no_capture;
    Position capture;
    CHECK(no_capture.set("rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1"));
    Position no_ep;
    CHECK(no_ep.set("rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"));
    CHECK(no_capture.key() == no_ep.key());

    CHECK(capture.set("rnbqkbnr/ppp1pppp/8/8/3pP3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1"));
    // Та же доска без поля EP: ключ обязан различаться именно из-за EP.
    Position capture_no_ep;
    CHECK(capture_no_ep.set("rnbqkbnr/ppp1pppp/8/8/3pP3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"));
    CHECK(capture.ep_is_capturable());
    CHECK(capture.key() != capture_no_ep.key());

    // Связанная пешка: взятие на проходе нелегально, ключ не должен зависеть
    // от поля EP.
    Position pinned_ep;
    Position pinned_no_ep;
    CHECK(pinned_ep.set("8/8/8/K2pP2r/8/8/8/7k w - d6 0 1"));
    CHECK(pinned_no_ep.set("8/8/8/K2pP2r/8/8/8/7k w - - 0 1"));
    CHECK(pinned_ep.key() == pinned_no_ep.key());

    // А здесь взятие легально, ключи обязаны различаться.
    Position free_ep;
    Position free_no_ep;
    CHECK(free_ep.set("8/8/8/K2pP3/8/8/8/7k w - d6 0 1"));
    CHECK(free_no_ep.set("8/8/8/K2pP3/8/8/8/7k w - - 0 1"));
    CHECK(free_ep.key() != free_no_ep.key());
}

void test_tt_and_null_move() {
    static_assert(sizeof(TTEntry) == 32);
    static_assert(alignof(TTEntry) == 8);
    static_assert(sizeof(TTCluster) == 64);
    static_assert(alignof(TTCluster) == 64);
    static_assert(kTTClusterSize == 2);
    TranspositionTable tt(1);
    CHECK(tt.probe(12345) == nullptr);
    // Пустая запись (key=0, depth=-1) не является попаданием для probe(0)
    // ни после clear(), ни после resize().
    CHECK(tt.probe(0) == nullptr);
    tt.clear();
    CHECK(tt.probe(0) == nullptr);
    tt.resize(2);
    CHECK(tt.probe(0) == nullptr);
    tt.store(0, 0x777, 1, -7, TT_EXACT, MOVE_NONE, 3);
    const TTEntry* zero_entry = tt.probe(0);
    CHECK(zero_entry != nullptr);
    if (zero_entry != nullptr) {
        CHECK(zero_entry->key == 0);
        CHECK(zero_entry->history == 0x777);
        CHECK(zero_entry->depth == 1);
        CHECK(zero_entry->score == -7);
        CHECK(zero_entry->flag == TT_EXACT);
        CHECK(zero_entry->best == MOVE_NONE);
        CHECK(zero_entry->rule50 == 3);
        CHECK(zero_entry->eval == NO_EVAL);
        CHECK(!zero_entry->has_eval());
    }
    tt.clear();
    CHECK(tt.probe(0) == nullptr);
    tt.resize(1);
    CHECK(tt.probe(0) == nullptr);
    const Move e2e4 = make_move(make_square(FILE_E, RANK_2), make_square(FILE_E, RANK_4));
    tt.store(111, 0xABCDEF, 5, 42, TT_EXACT, e2e4, 12);
    const TTEntry* entry = tt.probe(111);
    CHECK(entry != nullptr);
    if (entry != nullptr) {
        CHECK(entry->history == 0xABCDEF);
        CHECK(entry->depth == 5);
        CHECK(entry->score == 42);
        CHECK(entry->flag == TT_EXACT);
        CHECK(entry->best == e2e4);
        CHECK(entry->rule50 == 12);
        CHECK(entry->eval == NO_EVAL);
    }
    // Мелкая запись с тем же ключом не должна затирать глубокую.
    tt.store(111, 0x1234, 3, 7, TT_UPPER, MOVE_NONE, 1);
    entry = tt.probe(111);
    CHECK(entry != nullptr && entry->depth == 5 && entry->score == 42);
    CHECK(entry != nullptr && entry->history == 0xABCDEF);
    // Равная глубина обновляет запись; rule50 (uint32) хранится точно.
    tt.store(111, 0x1234, 5, 99, TT_LOWER, MOVE_NONE, 300);
    entry = tt.probe(111);
    CHECK(entry != nullptr && entry->score == 99 && entry->flag == TT_LOWER);
    CHECK(entry != nullptr && entry->history == 0x1234);
    CHECK(entry != nullptr && entry->rule50 == 300);
    // Значения 300 и 255 не должны сливаться в одно.
    tt.store(112, 0, 5, 1, TT_EXACT, MOVE_NONE, 255);
    tt.store(113, 0, 5, 1, TT_EXACT, MOVE_NONE, 300);
    const TTEntry* e255 = tt.probe(112);
    const TTEntry* e300 = tt.probe(113);
    CHECK(e255 != nullptr && e255->rule50 == 255);
    CHECK(e300 != nullptr && e300->rule50 == 300);
    CHECK(e255 != nullptr && e300 != nullptr && e255->rule50 != e300->rule50);
    // INT_MAX хранится без потерь и сравнивается как int (search.cpp).
    tt.store(111, 0x1234, 5, 100, TT_EXACT, MOVE_NONE, 2147483647);
    entry = tt.probe(111);
    CHECK(entry != nullptr && entry->rule50 == 2147483647U);
    CHECK(entry != nullptr && static_cast<int>(entry->rule50) == 2147483647);
    // Отрицательное значение вне контракта зажимается в 0.
    tt.store(111, 0x1234, 5, 101, TT_EXACT, MOVE_NONE, -1);
    entry = tt.probe(111);
    CHECK(entry != nullptr && entry->rule50 == 0);
    tt.clear();
    CHECK(tt.probe(111) == nullptr);
    tt.resize(2);
    CHECK(tt.probe(111) == nullptr);
    tt.resize(1);
    CHECK(tt.probe(111) == nullptr);

    // История позиций для контекста повторений: ключ/castling/rule50.
    {
        Position hist;
        CHECK(hist.set(START_FEN));
        CHECK(hist.history_states().size() == 1);
        for (const char* move : {"e2e4", "e7e5", "e1e2"}) {
            const Move m = hist.move_from_uci(move);
            CHECK(m != MOVE_NONE && hist.is_legal(m));
            hist.make_move(m);
        }
        const auto states = hist.history_states();
        CHECK(states.size() == 4);
        CHECK(states.back().key == hist.key());
        CHECK(states.back().rule50 == 1);
        CHECK(states.back().castling != states[states.size() - 2].castling);
    }

    // last_move(): обновляется реальными ходами, переживает unmake/null и
    // сбрасывается на MOVE_NONE при set(FEN), null и возврате в начало.
    {
        Position last;
        CHECK(last.set(START_FEN));
        CHECK(last.last_move() == MOVE_NONE);
        const Move e2e4 = last.move_from_uci("e2e4");
        CHECK(e2e4 != MOVE_NONE && last.is_legal(e2e4));
        last.make_move(e2e4);
        CHECK(last.last_move() == e2e4);
        const Move e7e5 = last.move_from_uci("e7e5");
        CHECK(e7e5 != MOVE_NONE);
        // Проверка легальности (make/unmake на копии состояния) не меняет
        // последний ход.
        CHECK(last.is_legal(e7e5));
        CHECK(last.last_move() == e2e4);
        last.make_move(e7e5);
        CHECK(last.last_move() == e7e5);
        last.make_null();
        CHECK(last.last_move() == MOVE_NONE);
        last.unmake_null();
        CHECK(last.last_move() == e7e5);
        last.unmake_move(e7e5);
        CHECK(last.last_move() == e2e4);
        last.unmake_move(e2e4);
        CHECK(last.last_move() == MOVE_NONE);
        last.make_move(e2e4);
        CHECK(last.set("4k3/8/8/8/8/8/8/4K3 w - - 0 1"));
        CHECK(last.last_move() == MOVE_NONE);
    }

    // Null move: меняет сторону/EP, увеличивает rule50, ключ пересчитывается,
    // unmake всё возвращает.
    Position pos;
    CHECK(pos.set("4k3/8/8/3pP3/8/8/8/4K3 w - d6 77 10"));
    const std::string before = pos.fen();
    const Key before_key = pos.key();
    pos.make_null();
    CHECK(pos.side_to_move() == BLACK);
    CHECK(pos.ep_square() == NO_SQUARE);
    CHECK(pos.rule50() == 78);
    CHECK(pos.fullmove() == 10);
    CHECK(pos.key() == pos.compute_key());
    pos.unmake_null();
    CHECK(pos.fen() == before);
    CHECK(pos.key() == before_key);
    CHECK(pos.side_to_move() == WHITE);
    CHECK(pos.rule50() == 77);
}

void test_tt_clusters_eval_aging() {
    // Static eval: int16 + сентинел NO_EVAL, отрицательные значения и
    // обновление без оценки (прежняя оценка не теряется).
    {
        TranspositionTable tt(1);
        CHECK(tt.cluster_count() == 16384);
        CHECK(tt.entry_count() == 32768);
        tt.store(42, 0, 2, 10, TT_EXACT, MOVE_NONE, 0, 123);
        const TTEntry* entry = tt.probe(42);
        CHECK(entry != nullptr);
        if (entry != nullptr) {
            CHECK(entry->has_eval());
            CHECK(entry->eval == 123);
            CHECK(entry->generation == tt.generation());
        }
        tt.store(42, 0, 2, 11, TT_EXACT, MOVE_NONE, 0, -456);
        entry = tt.probe(42);
        CHECK(entry != nullptr && entry->has_eval() && entry->eval == -456);
        // Store без eval (NO_EVAL) при том же ключе сохраняет прежнюю оценку.
        tt.store(42, 0, 2, 12, TT_EXACT, MOVE_NONE, 0);
        entry = tt.probe(42);
        CHECK(entry != nullptr && entry->has_eval() && entry->eval == -456);
        CHECK(entry != nullptr && entry->score == 12);
        // NO_EVAL и значения вне int16 — «нет оценки»; края диапазона точны.
        tt.store(43, 0, 2, 1, TT_EXACT, MOVE_NONE, 0, NO_EVAL);
        entry = tt.probe(43);
        CHECK(entry != nullptr && !entry->has_eval() && entry->eval == NO_EVAL);
        tt.store(43, 0, 2, 1, TT_EXACT, MOVE_NONE, 0, 40000);
        entry = tt.probe(43);
        CHECK(entry != nullptr && !entry->has_eval());
        tt.store(43, 0, 2, 1, TT_EXACT, MOVE_NONE, 0, -40000);
        entry = tt.probe(43);
        CHECK(entry != nullptr && !entry->has_eval());
        tt.store(43, 0, 2, 1, TT_EXACT, MOVE_NONE, 0, 32766);
        entry = tt.probe(43);
        CHECK(entry != nullptr && entry->has_eval() && entry->eval == 32766);
        tt.store(43, 0, 2, 1, TT_EXACT, MOVE_NONE, 0, -32768);
        entry = tt.probe(43);
        CHECK(entry != nullptr && entry->has_eval() && entry->eval == -32768);
        // Глубина 0 — валидная запись (probe не путает с пустым слотом).
        tt.store(44, 0, 0, 5, TT_LOWER, MOVE_NONE, 0, 7);
        entry = tt.probe(44);
        CHECK(entry != nullptr && entry->depth == 0 && entry->flag == TT_LOWER);
    }

    // clear/resize/swap: поколение растёт, содержимое очищается/меняется
    // атомарно, размеры Hash 1/16/64 МБ дают ожидаемое число кластеров/слотов.
    {
        TranspositionTable a(1);
        TranspositionTable b(2);
        CHECK(a.cluster_count() == 16384);
        CHECK(a.entry_count() == 32768);
        CHECK(b.cluster_count() == 32768);
        CHECK(b.entry_count() == 65536);
        CHECK(a.cluster_count() * sizeof(TTCluster) == std::size_t{1} * 1024 * 1024);
        const std::uint8_t gen_before_clear = a.generation();
        a.clear();
        CHECK(a.generation() == static_cast<std::uint8_t>(gen_before_clear + 1U));
        CHECK(a.probe(0) == nullptr);
        a.store(7, 0, 1, 1, TT_EXACT, MOVE_NONE, 0, 5);
        const std::uint8_t gen_before_resize = a.generation();
        a.resize(4);
        CHECK(a.cluster_count() == 65536);
        CHECK(a.generation() == static_cast<std::uint8_t>(gen_before_resize + 1U));
        CHECK(a.probe(7) == nullptr);
        a.resize(1);
        CHECK(a.cluster_count() == 16384);

        const Move e2e4 = make_move(make_square(FILE_E, RANK_2), make_square(FILE_E, RANK_4));
        TranspositionTable x(1);
        TranspositionTable y(2);
        x.store(111, 0x11, 5, 42, TT_EXACT, e2e4, 3, 77);
        y.store(222, 0x22, 4, -9, TT_LOWER, MOVE_NONE, 1, -33);
        const std::uint8_t gx = x.generation();
        const std::uint8_t gy = y.generation();
        x.swap(y);
        CHECK(x.cluster_count() == 32768);
        CHECK(y.cluster_count() == 16384);
        CHECK(x.generation() == gy);
        CHECK(y.generation() == gx);
        const TTEntry* ex = x.probe(222);
        CHECK(ex != nullptr && ex->score == -9 && ex->eval == -33);
        CHECK(x.probe(111) == nullptr);
        const TTEntry* ey = y.probe(111);
        CHECK(ey != nullptr && ey->score == 42 && ey->eval == 77 && ey->best == e2e4);
        CHECK(y.probe(222) == nullptr);
    }
    for (const std::size_t mb : {std::size_t{1}, std::size_t{16}, std::size_t{64}}) {
        TranspositionTable tt(mb);
        const std::size_t expected_clusters = (mb * 1024 * 1024) / sizeof(TTCluster);
        CHECK(tt.cluster_count() == expected_clusters);
        CHECK(tt.entry_count() == expected_clusters * kTTClusterSize);
        CHECK(tt.cluster_count() * sizeof(TTCluster) == mb * 1024 * 1024);
        tt.store(0x1234, 0x55, 3, -7, TT_UPPER, MOVE_NONE, 4, 91);
        const TTEntry* entry = tt.probe(0x1234);
        CHECK(entry != nullptr && entry->score == -7 && entry->eval == 91);
        tt.clear();
        CHECK(tt.probe(0x1234) == nullptr);
        CHECK(tt.probe(0) == nullptr);
        tt.resize(1);
        CHECK(tt.cluster_count() == 16384);
        CHECK(tt.probe(0x1234) == nullptr);
    }

    // Кластер (2 слота): пустой слот занимается раньше вытеснения; в одном
    // поколении мелкая запись не вытесняет глубокую; равная глубина/мелкая
    // жертва обновляет более мелкий слот.
    {
        TranspositionTable tt(1);
        const Key stride = static_cast<Key>(tt.cluster_count());
        const Key k0 = 1;
        const Key k1 = 1 + stride;
        const Key k2 = 1 + 2 * stride;
        CHECK((k0 & (stride - 1)) == (k1 & (stride - 1)));
        CHECK((k0 & (stride - 1)) == (k2 & (stride - 1)));
        tt.store(k0, 0, 10, 1, TT_EXACT, MOVE_NONE, 0, 11);
        tt.store(k1, 0, 1, 2, TT_EXACT, MOVE_NONE, 0, 22);
        const TTEntry* e0 = tt.probe(k0);
        const TTEntry* e1 = tt.probe(k1);
        CHECK(e0 != nullptr && e0->depth == 10 && e0->eval == 11);
        CHECK(e1 != nullptr && e1->depth == 1 && e1->eval == 22);
        // Оба слота заняты текущим поколением и глубже новой записи.
        tt.store(k2, 0, 0, 3, TT_EXACT, MOVE_NONE, 0, 33);
        CHECK(tt.probe(k2) == nullptr);
        CHECK(tt.probe(k0) != nullptr);
        CHECK(tt.probe(k1) != nullptr);
        // Глубина 1 равна мелкому слоту k1 — вытесняет его, k0 цел.
        tt.store(k2, 0, 1, 3, TT_EXACT, MOVE_NONE, 0, 33);
        CHECK(tt.probe(k0) != nullptr && tt.probe(k0)->depth == 10);
        CHECK(tt.probe(k2) != nullptr && tt.probe(k2)->depth == 1);
        CHECK(tt.probe(k1) == nullptr);
    }

    // Aging: запись старого поколения уступает новой даже более мелкой;
    // из двух старых вытесняется более мелкая; та же запись того же
    // поколения с меньшей глубиной не перезаписывает глубокую.
    {
        TranspositionTable tt(1);
        const Key stride = static_cast<Key>(tt.cluster_count());
        const Key k0 = 1;
        const Key k1 = 1 + stride;
        const Key k2 = 1 + 2 * stride;
        tt.store(k0, 0, 10, 1, TT_EXACT, MOVE_NONE, 0, 11);
        tt.store(k2, 0, 1, 2, TT_EXACT, MOVE_NONE, 0, 22);
        tt.new_generation();
        // Новая запись глубины 0: оба слота старые, вытесняется k2 (глубина 1),
        // k0 (глубина 10) остаётся.
        tt.store(k1, 0, 0, 3, TT_EXACT, MOVE_NONE, 0, 33);
        const TTEntry* e1 = tt.probe(k1);
        const TTEntry* e0 = tt.probe(k0);
        CHECK(e1 != nullptr && e1->depth == 0 && e1->generation == tt.generation());
        CHECK(e0 != nullptr && e0->depth == 10);
        CHECK(tt.probe(k2) == nullptr);
        // Оставшаяся старая k0 (глубина 10) уступает новой k2 глубины 0.
        tt.store(k2, 0, 0, 4, TT_EXACT, MOVE_NONE, 0, 44);
        const TTEntry* e2 = tt.probe(k2);
        CHECK(e2 != nullptr && e2->depth == 0 && e2->generation == tt.generation());
        CHECK(tt.probe(k1) != nullptr);
        CHECK(tt.probe(k0) == nullptr);

        // Та же запись: в одном поколении мелкая не затирает глубокую,
        // в новом поколении — затирает.
        TranspositionTable same(1);
        same.store(0x2000, 0, 10, 100, TT_EXACT, MOVE_NONE, 0, 1);
        same.store(0x2000, 0, 1, 50, TT_EXACT, MOVE_NONE, 0, 2);
        const TTEntry* se = same.probe(0x2000);
        CHECK(se != nullptr && se->depth == 10 && se->score == 100 && se->eval == 1);
        same.new_generation();
        same.store(0x2000, 0, 1, 60, TT_EXACT, MOVE_NONE, 0, 3);
        se = same.probe(0x2000);
        CHECK(se != nullptr && se->depth == 1 && se->score == 60 && se->eval == 3);
        CHECK(se != nullptr && se->generation == same.generation());
    }

    // Обёртка uint8 generation: старые записи остаются валидными для probe,
    // clear() заполняет пустые слоты и не даёт probe(0) ложного попадания
    // даже после возврата generation к 0.
    {
        TranspositionTable tt(1);
        tt.store(0x1000, 0, 3, 7, TT_EXACT, MOVE_NONE, 0, 9);
        const std::uint8_t start = tt.generation();
        for (int i = 0; i < 256; ++i) {
            tt.new_generation();
        }
        CHECK(tt.generation() == start);
        const TTEntry* entry = tt.probe(0x1000);
        CHECK(entry != nullptr && entry->depth == 3 && entry->eval == 9);
        tt.clear();
        CHECK(tt.generation() == static_cast<std::uint8_t>(start + 1U));
        CHECK(tt.probe(0x1000) == nullptr);
        while (tt.generation() != 0) {
            tt.new_generation();
        }
        CHECK(tt.probe(0) == nullptr);
        tt.store(0, 0, 1, 5, TT_EXACT, MOVE_NONE, 0, 1);
        entry = tt.probe(0);
        CHECK(entry != nullptr && entry->score == 5);
    }

    // Static eval в поиске: дочерние записи depth 2 хранят evaluate(child),
    // а заранее записанная eval (даже с чужими history/rule50 и depth 0, без
    // TT-cutoff) переиспользуется в RFP и сокращает дерево; NO_EVAL — нет.
    {
        Position pos;
        CHECK(pos.set("4k3/8/8/8/8/8/4P3/4K3 w - - 0 1"));
        SearchLimits limits;
        limits.depth = 2;
        std::atomic<bool> stop{false};
        TranspositionTable tt_fresh(1);
        const SearchResult fresh = search(pos, limits, stop, tt_fresh);

        TranspositionTable tt_noeval(1);
        MoveList moves;
        generate_pseudo_legal(pos, moves);
        for (int i = 0; i < moves.size; ++i) {
            const Move m = moves.moves[i];
            if (!pos.is_legal(m)) {
                continue;
            }
            Position child = pos;
            child.make_move(m);
            tt_noeval.store(child.key(), std::uint64_t{0xDEADBEEF}, 0, 123, TT_EXACT, MOVE_NONE,
                            child.rule50() + 7);
        }
        const SearchResult noeval = search(pos, limits, stop, tt_noeval);
        CHECK(noeval.nodes == fresh.nodes);
        CHECK(noeval.score == fresh.score);
        CHECK(noeval.best == fresh.best);

        TranspositionTable tt_eval(1);
        for (int i = 0; i < moves.size; ++i) {
            const Move m = moves.moves[i];
            if (!pos.is_legal(m)) {
                continue;
            }
            Position child = pos;
            child.make_move(m);
            tt_eval.store(child.key(), std::uint64_t{0xDEADBEEF}, 0, 123, TT_EXACT, MOVE_NONE,
                          child.rule50() + 7, 10000);
        }
        const SearchResult reused = search(pos, limits, stop, tt_eval);
        CHECK(reused.score == fresh.score);
        CHECK(reused.best == fresh.best);
        CHECK(reused.nodes < fresh.nodes);
    }
}

void test_soft_gate() {
    // Truth table soft-гейта (24-й цикл): порог строго > soft/2, unstable
    // отключает гейт, soft < 0 отключает гейт целиком.
    CHECK(!should_stop_for_soft_budget(0, -1, false));
    CHECK(!should_stop_for_soft_budget(1000000, -1, false));
    CHECK(!should_stop_for_soft_budget(1000000, -1, true));
    CHECK(!should_stop_for_soft_budget(1000000, -100, false));
    // Стабильная итерация: граница soft/2 не срабатывает (строгое >)...
    CHECK(!should_stop_for_soft_budget(499, 1000, false));
    CHECK(!should_stop_for_soft_budget(500, 1000, false));
    // ...а дальше срабатывает сразу после половины soft, не дожидаясь 100%:
    // этот случай ловит мутант с порогом elapsed > soft_ms.
    CHECK(should_stop_for_soft_budget(501, 1000, false));
    CHECK(should_stop_for_soft_budget(600, 1000, false));
    CHECK(should_stop_for_soft_budget(999, 1000, false));
    // Нечётный soft: деление целочисленное, soft/2 = 500 при soft=1001.
    CHECK(!should_stop_for_soft_budget(500, 1001, false));
    CHECK(should_stop_for_soft_budget(501, 1001, false));
    // Нестабильная прошлая итерация: гейт не срабатывает ни после 50% soft,
    // ни после 100% — ловит мутант, игнорирующий unstable_last.
    CHECK(!should_stop_for_soft_budget(600, 1000, true));
    CHECK(!should_stop_for_soft_budget(1000000, 1000, true));
    // soft=0: порог 0, срабатывает при любом elapsed > 0.
    CHECK(!should_stop_for_soft_budget(0, 0, false));
    CHECK(should_stop_for_soft_budget(1, 0, false));
    CHECK(!should_stop_for_soft_budget(1, 0, true));

    // Интеграционный тест: без вызова гейта в run() поиск дошёл бы до
    // depth=8. soft=0 при hard=10000 мс: фейковые часы после глубины 1
    // показывают elapsed=1 мс (> soft/2 = 0), поэтому гейт обязан
    // прервать поиск на глубине 1. Время двигает только колбэк info —
    // тест детерминирован и не зависит от скорости машины/планировщика.
    {
        Position pos;
        CHECK(pos.set("r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 8;
        limits.soft_time = 0;
        limits.hard_time = 10000;
        std::atomic<bool> stop{false};
        long long fake_ms = 0;
        int info_count = 0;
        int last_info_depth = 0;
        const SearchResult res = search(
            pos, limits, stop, tt,
            [&](const SearchInfo& info) {
                ++info_count;
                last_info_depth = info.depth;
                fake_ms = 1;
            },
            [&] { return fake_ms; });
        CHECK(res.depth == 1);
        CHECK(info_count == 1);
        CHECK(last_info_depth == res.depth);
        CHECK(res.best != MOVE_NONE);
        CHECK(pos.is_legal(res.best));
    }

    // Решение о старте итерации (используется в run()): первая итерация
    // стартует всегда, дальше — тот же soft-гейт с порогом 50% и unstable.
    CHECK(should_start_next_iteration(1, 1000000, 0, false));
    CHECK(should_start_next_iteration(0, 1000000, 0, false));
    CHECK(should_start_next_iteration(2, 500, 1000, false));
    CHECK(!should_start_next_iteration(2, 501, 1000, false));
    CHECK(should_start_next_iteration(2, 501, 1000, true));
    CHECK(should_start_next_iteration(7, 1000000, -1, false));

    // Интеграция порога: колбэк info на глубине 1 выставляет фейковое
    // время 250 мс при soft=400 мс — строго между 50% (200) и 100% (400).
    // Корректный гейт останавливает поиск на глубине 1; мутант с порогом
    // 100% (elapsed > soft) и мутант без гейта уходят в глубину >= 2.
    // Фейковые часы детерминированы: никакого sleep и зависимости от
    // планировщика (под нагрузкой реальный elapsed прежнего sleep-теста
    // мог превысить 400 мс, и мутант порога 100% не ловился).
    {
        Position pos;
        CHECK(pos.set("8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 4;
        limits.soft_time = 400;
        limits.hard_time = 10000;
        std::atomic<bool> stop{false};
        long long fake_ms = 0;
        int info_count = 0;
        const SearchResult res = search(
            pos, limits, stop, tt,
            [&](const SearchInfo& info) {
                ++info_count;
                if (info.depth == 1) {
                    fake_ms = 250;
                }
            },
            [&] { return fake_ms; });
        CHECK(res.depth == 1);
        CHECK(info_count == 1);
    }

    // Интеграция unstable_last в проводке run(): на этой позиции
    // aspiration fail-low возникает на глубине 6 (score глубины 5 равен
    // 102, окно 102±25 на глубине 6 даёт fail-low и score 76), поэтому
    // unstable_last_ после глубины 6 истинна. Фейковые часы до глубины 5
    // стоят (elapsed=0 <= soft/2), колбэк на глубине 6 выставляет
    // elapsed=250 при soft=400 (250 > 200 = soft/2, но прошлая итерация
    // нестабильна) — корректный поиск обязан начать глубину 7. Мутант,
    // передающий в гейт жёсткое false вместо unstable_last_,
    // останавливается на глубине 6. Контроль: та же elapsed=250 на
    // стабильной итерации выше останавливает поиск (stable-блок).
    {
        Position pos;
        CHECK(pos.set("8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 7;
        limits.soft_time = 400;
        limits.hard_time = 10000;
        std::atomic<bool> stop{false};
        long long fake_ms = 0;
        int info_count = 0;
        const SearchResult res = search(
            pos, limits, stop, tt,
            [&](const SearchInfo& info) {
                ++info_count;
                if (info.depth == 6) {
                    fake_ms = 250;
                }
            },
            [&] { return fake_ms; });
        CHECK(res.depth == 7);
        CHECK(info_count == 7);
    }

    // Bypass soft-гейта из-за смены лучшего хода (best_changed), а не из-за
    // fail-low: на этой позиции лучший ход меняется d7e5 -> d6f4 между
    // глубинами 1 и 2 (проверено; aspiration до глубины 5 не работает,
    // root_fail_low на глубине 2 невозможен), а на глубине 3 он стабилен.
    // Фейковые часы на глубине 2 выставляют elapsed=250 при soft=400
    // (250 > 200 = soft/2): корректный код из-за unstable_last_ (best_changed)
    // начинает глубину 3, а после стабильной глубины 3 unstable_last_
    // сбрасывается — и гейт останавливает поиск на глубине 3. Мутант
    // `unstable_last_ = root_fail_low` остановился бы на глубине 2, мутант-
    // защёлка `unstable_last_ |= ...` ушёл бы до max_depth=6: оба варианта
    // ловятся CHECK(res.depth == 3).
    {
        Position pos;
        CHECK(pos.set("4rrk1/pp1n3p/3q2pQ/2pP4/2P1P3/P7/1P3PP1/3RR1K1 b - - 7 9"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 6;
        limits.soft_time = 400;
        limits.hard_time = 10000;
        std::atomic<bool> stop{false};
        long long fake_ms = 0;
        int info_count = 0;
        const SearchResult res = search(
            pos, limits, stop, tt,
            [&](const SearchInfo& info) {
                ++info_count;
                if (info.depth == 2) {
                    fake_ms = 250;
                }
            },
            [&] { return fake_ms; });
        CHECK(res.depth == 3);
        CHECK(info_count == 3);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }

    // Сброс unstable_last_ после fail-low ветки (глубина 9, soft 400):
    // на текущем порядке ходов глубина 6 — fail-low (score 76 при окне
    // 102±25), глубина 7 — fail-low (score 50 при окне 76±25), глубина 8 —
    // внутри окна (score 43 при 50±25) и стабильна.
    // elapsed=250 > soft/2 выставлен на глубине 6, поэтому корректный код
    // останавливается гейтом перед глубиной 9 (depth==8), а мутант-защёлка
    // `unstable_last_ |= ...` дошёл бы до глубины 9.
    {
        Position pos;
        CHECK(pos.set("8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 9;
        limits.soft_time = 400;
        limits.hard_time = 10000;
        std::atomic<bool> stop{false};
        long long fake_ms = 0;
        int info_count = 0;
        const SearchResult res = search(
            pos, limits, stop, tt,
            [&](const SearchInfo& info) {
                ++info_count;
                if (info.depth == 6) {
                    fake_ms = 250;
                }
            },
            [&] { return fake_ms; });
        CHECK(res.depth == 8);
        CHECK(info_count == 8);
    }

    // Fake-clock hard-дедлайн в check_limits(): soft большой (гейт между
    // итерациями не срабатывает: elapsed <= 100 << 10000/2), hard=100 мс.
    // Граница: elapsed == hard_ms_ (100) обязана остановить поиск
    // (сравнение >=), elapsed == 99 — ещё нет. Мутант, отключающий ветку
    // fake elapsed в check_limits(), сравнивал бы с реальным wall-clock
    // дедлайном start+100 мс и дошёл бы до глубины 6 (позиция дешёвая,
    // реальное время поиска — миллисекунды).
    {
        Position pos;
        CHECK(pos.set("8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 6;
        limits.soft_time = 10000;
        limits.hard_time = 100;
        std::atomic<bool> stop{false};
        long long fake_ms = 0;
        int info_count = 0;
        const SearchResult res = search(
            pos, limits, stop, tt,
            [&](const SearchInfo& info) {
                ++info_count;
                if (info.depth == 1) {
                    fake_ms = 100; // ровно hard_ms_: граница >=
                }
            },
            [&] { return fake_ms; });
        CHECK(res.depth == 1);
        CHECK(info_count == 1);
    }
    {
        Position pos;
        CHECK(pos.set("8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 6;
        limits.soft_time = 10000;
        limits.hard_time = 100;
        std::atomic<bool> stop{false};
        long long fake_ms = 0;
        int info_count = 0;
        const SearchResult res = search(
            pos, limits, stop, tt,
            [&](const SearchInfo& info) {
                ++info_count;
                if (info.depth == 1) {
                    fake_ms = 99; // ещё ниже hard: поиск продолжается
                } else if (info.depth == 2) {
                    fake_ms = 100; // ровно hard: следующая итерация не стартует
                }
            },
            [&] { return fake_ms; });
        CHECK(res.depth == 2);
        CHECK(info_count == 2);
    }

    // Bypass первой итерации в проводке run(): фейковые часы уже показывают
    // elapsed=60 > soft/2=50 с самого начала поиска (soft=100, hard=10000 —
    // hard не достигнут). Корректный код обязан выполнить глубину 1
    // (should_start_next_iteration при depth<=1 всегда истинна), а гейт
    // срабатывает только перед глубиной 2: depth==1, одна info. Мутант,
    // применяющий soft-гейт напрямую без bypass глубины 1, остановился бы
    // до первой итерации (depth==0, info_count==0).
    {
        Position pos;
        CHECK(pos.set("8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 3;
        limits.soft_time = 100;
        limits.hard_time = 10000;
        std::atomic<bool> stop{false};
        long long fake_ms = 60;
        int info_count = 0;
        const SearchResult res = search(
            pos, limits, stop, tt, [&](const SearchInfo&) { ++info_count; },
            [&] { return fake_ms; });
        CHECK(res.depth == 1);
        CHECK(info_count == 1);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }
}

void test_time_management() {
    // Move Overhead: 0 / 30 / 5000, overhead > remaining, отрицательные и
    // предельные значения, насыщение 24 ч.
    {
        const TimeBudget overhead0 = compute_time_budget(1000, 0, 0, 0);
        CHECK(overhead0.soft_ms == 50);
        CHECK(overhead0.hard_ms == 150);
        const TimeBudget overhead30 = compute_time_budget(1000, 0, 0, 30);
        CHECK(overhead30.soft_ms == 48);
        CHECK(overhead30.hard_ms == 144);
        const TimeBudget overhead_default = compute_time_budget(1000, 0, 0);
        CHECK(overhead_default.soft_ms == 48);
        CHECK(overhead_default.hard_ms == 144);
        // overhead == remaining и overhead > remaining -> usable=0 -> {0,0}.
        const TimeBudget overhead_eq = compute_time_budget(5000, 1000, 0, 5000);
        CHECK(overhead_eq.soft_ms == 0);
        CHECK(overhead_eq.hard_ms == 0);
        const TimeBudget overhead_gt = compute_time_budget(1000, 1000, 1, 5000);
        CHECK(overhead_gt.soft_ms == 0);
        CHECK(overhead_gt.hard_ms == 0);
        // 5000 при remaining=6000: usable=1000 -> те же (50,150), что и 0/1000.
        const TimeBudget overhead_big = compute_time_budget(6000, 0, 0, 5000);
        CHECK(overhead_big.soft_ms == 50);
        CHECK(overhead_big.hard_ms == 150);
        // Отрицательный overhead = 0 (не увеличивает usable сверх remaining).
        const TimeBudget overhead_neg = compute_time_budget(1000, 0, 0, -1);
        CHECK(overhead_neg.soft_ms == 50);
        CHECK(overhead_neg.hard_ms == 150);
        const TimeBudget overhead_min = compute_time_budget(1000, 0, 0, LLONG_MIN);
        CHECK(overhead_min.soft_ms == 50);
        CHECK(overhead_min.hard_ms == 150);
        const TimeBudget overhead_max = compute_time_budget(1000, 0, 0, LLONG_MAX);
        CHECK(overhead_max.soft_ms == 0);
        CHECK(overhead_max.hard_ms == 0);
        // remaining LLONG_MAX/LLONG_MIN и increment LLONG_MIN.
        const TimeBudget remaining_max = compute_time_budget(LLONG_MAX, 0, 0, 30);
        CHECK(remaining_max.soft_ms == 4319998);
        CHECK(remaining_max.hard_ms == 12959994);
        const TimeBudget remaining_min = compute_time_budget(LLONG_MIN, 0, 0, 0);
        CHECK(remaining_min.soft_ms == -1);
        CHECK(remaining_min.hard_ms == -1);
        const TimeBudget inc_min = compute_time_budget(1000, LLONG_MIN, 0, 30);
        CHECK(inc_min.soft_ms == 48);
        CHECK(inc_min.hard_ms == 144);
    }

    // movestogo: 1 / 20 / 0 / отрицательный / INT_MIN / INT_MAX; hard не выше
    // 0.81*usable и usable с учётом Move Overhead.
    {
        const TimeBudget movestogo1 = compute_time_budget(1000, 0, 1);
        CHECK(movestogo1.soft_ms == 785);
        CHECK(movestogo1.hard_ms == 785);
        const TimeBudget movestogo1_inc = compute_time_budget(1000, 10000, 1);
        CHECK(movestogo1_inc.soft_ms == 785);
        CHECK(movestogo1_inc.hard_ms == 785);
        const TimeBudget movestogo1_no_time = compute_time_budget(1000, 0, 1, 5000);
        CHECK(movestogo1_no_time.soft_ms == 0);
        CHECK(movestogo1_no_time.hard_ms == 0);
        const TimeBudget movestogo20 = compute_time_budget(1000, 0, 20);
        CHECK(movestogo20.soft_ms == 48);
        CHECK(movestogo20.hard_ms == 144);
        const TimeBudget movestogo0 = compute_time_budget(1000, 0, 0);
        CHECK(movestogo0.soft_ms == 48);
        CHECK(movestogo0.hard_ms == 144);
        const TimeBudget movestogo_neg = compute_time_budget(1000, 0, -5);
        CHECK(movestogo_neg.soft_ms == 48);
        CHECK(movestogo_neg.hard_ms == 144);
        const TimeBudget movestogo_intmin = compute_time_budget(1000, 0, INT_MIN);
        CHECK(movestogo_intmin.soft_ms == 48);
        CHECK(movestogo_intmin.hard_ms == 144);
        const TimeBudget movestogo_intmax = compute_time_budget(1000, 0, INT_MAX);
        CHECK(movestogo_intmax.soft_ms == 20);
        CHECK(movestogo_intmax.hard_ms == 20);
    }

    // Часы соперника: неизвестно/больше/равно -> без изменений; меньше или
    // равно половине нашего остатка -> soft ×6/5 с капом по hard.
    {
        const TimeBudget opp_unknown = compute_time_budget(1000, 0, 0, 30, -1);
        CHECK(opp_unknown.soft_ms == 48);
        CHECK(opp_unknown.hard_ms == 144);
        const TimeBudget opp_neg = compute_time_budget(1000, 0, 0, 30, INT_MIN);
        CHECK(opp_neg.soft_ms == 48);
        CHECK(opp_neg.hard_ms == 144);
        const TimeBudget opp_less = compute_time_budget(1000, 0, 0, 30, 200);
        CHECK(opp_less.soft_ms == 57);
        CHECK(opp_less.hard_ms == 144);
        // Граница 2*opp == remaining (у нас ровно двукратный запас).
        const TimeBudget opp_half = compute_time_budget(1000, 0, 0, 30, 500);
        CHECK(opp_half.soft_ms == 57);
        CHECK(opp_half.hard_ms == 144);
        const TimeBudget opp_zero = compute_time_budget(1000, 0, 0, 30, 0);
        CHECK(opp_zero.soft_ms == 57);
        CHECK(opp_zero.hard_ms == 144);
        const TimeBudget opp_more = compute_time_budget(1000, 0, 0, 30, 501);
        CHECK(opp_more.soft_ms == 48);
        CHECK(opp_more.hard_ms == 144);
        const TimeBudget opp_equal = compute_time_budget(1000, 0, 0, 30, 1000);
        CHECK(opp_equal.soft_ms == 48);
        CHECK(opp_equal.hard_ms == 144);
        const TimeBudget opp_huge = compute_time_budget(1000, 0, 0, 30, INT_MAX);
        CHECK(opp_huge.soft_ms == 48);
        CHECK(opp_huge.hard_ms == 144);
        const TimeBudget opp_max = compute_time_budget(1000, 0, 0, 30, LLONG_MAX);
        CHECK(opp_max.soft_ms == 48);
        CHECK(opp_max.hard_ms == 144);
        // Бонус не поднимает soft выше hard (movestogo=1: soft==hard==785).
        const TimeBudget opp_cap = compute_time_budget(1000, 0, 1, 30, 0);
        CHECK(opp_cap.soft_ms == 785);
        CHECK(opp_cap.hard_ms == 785);
        // Минимум kMinThink не меняется бонусом при малом base.
        const TimeBudget opp_small = compute_time_budget(100, 0, 0, 30, 0);
        CHECK(opp_small.soft_ms == 20);
        CHECK(opp_small.hard_ms == 20);
        // Насыщение 24 ч с бонусом: hard не меняется, soft <= hard.
        const TimeBudget opp_sat = compute_time_budget(kMaxTimeBudgetMs, LLONG_MAX, 0, 30, 0);
        CHECK(opp_sat.soft_ms == 57023997);
        CHECK(opp_sat.hard_ms == 69983975);
        CHECK(opp_sat.soft_ms <= opp_sat.hard_ms);
    }

    // Инварианты на сетке входов: 0 <= soft <= hard <= 0.81*usable.
    for (const long long remaining :
         {0LL, 1LL, 30LL, 31LL, 33LL, 40LL, 100LL, 1000LL, 600000LL, kMaxTimeBudgetMs, LLONG_MAX}) {
        for (const long long overhead : {0LL, 30LL, 100LL, 5000LL, LLONG_MAX}) {
            for (const int movestogo : {-1, 0, 1, 2, 20, 100, INT_MAX}) {
                for (const long long opponent : {-1LL, 0LL, 100LL, 1000LL, LLONG_MAX}) {
                    const TimeBudget budget =
                        compute_time_budget(remaining, 1000, movestogo, overhead, opponent);
                    CHECK(budget.soft_ms >= 0);
                    CHECK(budget.hard_ms >= 0);
                    CHECK(budget.soft_ms <= budget.hard_ms);
                    const long long rem = std::min(std::max(remaining, 0LL), kMaxTimeBudgetMs);
                    const long long ov = std::clamp(overhead, 0LL, kMaxTimeBudgetMs);
                    const long long usable = std::max(0LL, rem - ov);
                    CHECK(budget.hard_ms <= (81 * usable) / 100);
                }
            }
        }
    }

    // Прогноз следующей итерации и расширенный soft/hard-гейт.
    {
        CHECK(forecast_next_iteration_ms(-5) == 0);
        CHECK(forecast_next_iteration_ms(0) == 0);
        CHECK(forecast_next_iteration_ms(1) == 2);
        CHECK(forecast_next_iteration_ms(100) == 200);
        CHECK(forecast_next_iteration_ms(kMaxTimeBudgetMs / kNextIterFactor) == kMaxTimeBudgetMs);
        CHECK(forecast_next_iteration_ms(LLONG_MAX) == kMaxTimeBudgetMs);
        // Стабильная итерация: прогноз укладывается ровно в soft (граница <=)
        // и не укладывается при большем на 1.
        CHECK(!should_stop_for_soft_budget(400, 1000, false, 300, 2000));
        CHECK(should_stop_for_soft_budget(400, 1000, false, 301, 2000));
        CHECK(should_stop_for_soft_budget(401, 1000, false, 300, 2000));
        // Порог 50% soft по-прежнему работает при нулевом прогнозе.
        CHECK(!should_stop_for_soft_budget(500, 1000, false, 0, 2000));
        CHECK(should_stop_for_soft_budget(501, 1000, false, 0, 2000));
        // Нестабильная: soft-гейт и soft-прогноз отключены, hard-прогноз
        // действует (граница ровно hard — ещё стартуем, +1 — уже нет).
        CHECK(!should_stop_for_soft_budget(900, 1000, true, 100, 2000));
        CHECK(!should_stop_for_soft_budget(1800, 1000, true, 100, 2000));
        CHECK(should_stop_for_soft_budget(1801, 1000, true, 100, 2000));
        CHECK(!should_stop_for_soft_budget(1000000, 1000, true, 0, -1));
        // soft < 0 (movetime/infinite/depth/nodes): гейт и прогноз выключены.
        CHECK(!should_stop_for_soft_budget(1000000, -1, false, 1000000, 100));
        CHECK(!should_stop_for_soft_budget(1000000, -1, true, 1000000, 100));
        // Отрицательная длительность -> прогноз 0; большие значения без
        // переполнения при вычислении elapsed + forecast.
        CHECK(!should_stop_for_soft_budget(400, 1000, false, -100, 2000));
        CHECK(!should_stop_for_soft_budget(LLONG_MAX - 2, LLONG_MAX, true, 1, LLONG_MAX));
        CHECK(should_stop_for_soft_budget(LLONG_MAX - 1, LLONG_MAX, true, 1, LLONG_MAX));
        // should_start_next_iteration: первая итерация всегда стартует,
        // дальше — тот же гейт с прогнозом и hard-капом.
        CHECK(should_start_next_iteration(1, 1000000, 0, false, 1000000, 0));
        CHECK(!should_start_next_iteration(2, 400, 1000, false, 301, 2000));
        CHECK(should_start_next_iteration(2, 400, 1000, false, 300, 2000));
        CHECK(!should_start_next_iteration(2, 1801, 1000, true, 100, 2000));
        CHECK(should_start_next_iteration(2, 1800, 1000, true, 100, 2000));
        CHECK(should_start_next_iteration(2, 1000000, -1, false, 1000000, 100));
    }

    // Скачок оценки: строго > kScoreJumpCp, без UB на краях int; переход в
    // мат считается нестабильностью.
    {
        CHECK(kScoreJumpCp == 50);
        CHECK(!is_score_jump(100, 100));
        CHECK(!is_score_jump(100, 150));
        CHECK(!is_score_jump(100, 50));
        CHECK(is_score_jump(100, 151));
        CHECK(is_score_jump(100, 49));
        CHECK(is_score_jump(-100, -151));
        CHECK(is_score_jump(-100, -49));
        CHECK(is_score_jump(0, INT_MAX));
        CHECK(is_score_jump(INT_MIN, INT_MAX));
        CHECK(is_score_jump(INT_MIN, INT_MIN + 51));
        CHECK(!is_score_jump(INT_MIN, INT_MIN + 50));
        CHECK(is_score_jump(0, 31000 - 5));
    }

    // Интеграция прогноза: stable-итерация, elapsed=150 <= soft/2=200, но
    // 150 + 2*150 = 450 > soft=400 — новая итерация не стартует. Мутант без
    // прогноза уходит дальше глубины 1 (на этой позиции до depth 6).
    {
        Position pos;
        CHECK(pos.set("8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 6;
        limits.soft_time = 400;
        limits.hard_time = 10000;
        std::atomic<bool> stop{false};
        long long fake_ms = 0;
        int info_count = 0;
        const SearchResult res = search(
            pos, limits, stop, tt,
            [&](const SearchInfo& info) {
                ++info_count;
                if (info.depth == 1) {
                    fake_ms = 150;
                }
            },
            [&] { return fake_ms; });
        CHECK(res.depth == 1);
        CHECK(info_count == 1);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }
    // Контроль: тот же старт с elapsed=100 (100 + 2*100 = 300 <= soft=400)
    // прогноз укладывается — глубина 2 стартует.
    {
        Position pos;
        CHECK(pos.set("8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 2;
        limits.soft_time = 400;
        limits.hard_time = 10000;
        std::atomic<bool> stop{false};
        long long fake_ms = 0;
        int info_count = 0;
        const SearchResult res = search(
            pos, limits, stop, tt,
            [&](const SearchInfo& info) {
                ++info_count;
                if (info.depth == 1) {
                    fake_ms = 100;
                }
            },
            [&] { return fake_ms; });
        CHECK(res.depth == 2);
        CHECK(info_count == 2);
    }

    // Нестабильная итерация (fail-low на глубине 6) идёт дальше soft, но
    // hard-прогноз 250 + 2*250 = 750: при hard=750 глубина 7 стартует, при
    // hard=749 — нет. Мутант, игнорирующий hard-прогноз, уходит в depth 7
    // даже при hard=749.
    for (const long long hard_ms : {749LL, 750LL}) {
        Position pos;
        CHECK(pos.set("8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 7;
        limits.soft_time = 400;
        limits.hard_time = hard_ms;
        std::atomic<bool> stop{false};
        long long fake_ms = 0;
        int info_count = 0;
        const SearchResult res = search(
            pos, limits, stop, tt,
            [&](const SearchInfo& info) {
                ++info_count;
                if (info.depth == 6) {
                    fake_ms = 250;
                }
            },
            [&] { return fake_ms; });
        const int expected_depth = hard_ms == 750 ? 7 : 6;
        CHECK(res.depth == expected_depth);
        CHECK(info_count == expected_depth);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }

    // Fail-high на корне (aspiration re-search на глубине 5: score 1051 ->
    // 1087, лучший ход тот же, скачок 36 <= 50 cp) помечает итерацию
    // нестабильной: при elapsed=250 > soft/2 поиск обязан начать глубину 6.
    // Мутант без root_fail_high останавливается на глубине 5.
    {
        Position pos;
        CHECK(pos.set("4k3/P7/8/8/8/8/8/4K3 w - - 0 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 6;
        limits.soft_time = 400;
        limits.hard_time = 10000;
        std::atomic<bool> stop{false};
        long long fake_ms = 0;
        int info_count = 0;
        const SearchResult res = search(
            pos, limits, stop, tt,
            [&](const SearchInfo& info) {
                ++info_count;
                if (info.depth == 5) {
                    fake_ms = 250;
                }
            },
            [&] { return fake_ms; });
        CHECK(res.depth == 6);
        CHECK(info_count == 6);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }

    // Скачок оценки на глубине 2 (151 -> 98, diff 53 > 50; лучший ход тот же,
    // aspiration ещё не работает) помечает итерацию нестабильной: при
    // elapsed=250 > soft/2 поиск обязан начать глубину 3. Мутант без
    // score_jump останавливается на глубине 2.
    {
        Position pos;
        CHECK(pos.set("4k3/8/8/8/1p6/8/8/1N2K3 w - - 0 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 3;
        limits.soft_time = 400;
        limits.hard_time = 10000;
        std::atomic<bool> stop{false};
        long long fake_ms = 0;
        int info_count = 0;
        const SearchResult res = search(
            pos, limits, stop, tt,
            [&](const SearchInfo& info) {
                ++info_count;
                if (info.depth == 2) {
                    fake_ms = 250;
                }
            },
            [&] { return fake_ms; });
        CHECK(res.depth == 3);
        CHECK(info_count == 3);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }

    // Явный movetime (soft_ms = -1): прогноз не применяется даже при
    // elapsed=6000 и last_dur=6000 при hard=10000 — глубина 3 стартует.
    {
        Position pos;
        CHECK(pos.set("8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 3;
        limits.movetime = 10000;
        std::atomic<bool> stop{false};
        long long fake_ms = 0;
        int info_count = 0;
        const SearchResult res = search(
            pos, limits, stop, tt,
            [&](const SearchInfo& info) {
                ++info_count;
                if (info.depth == 1) {
                    fake_ms = 6000;
                }
            },
            [&] { return fake_ms; });
        CHECK(res.depth == 3);
        CHECK(info_count == 3);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }
}

void test_lmr_reduction() {
    // Эталон: старая double-формула с теми же клампами, что у Q16-helper
    // (индексы логарифмов зажаты в [1, 256], редукция — в [0, depth-2]).
    const auto reference = [](int depth, int legal) {
        const int d = std::clamp(depth, 1, 256);
        const int l = std::clamp(legal, 1, 256);
        const int raw = 1 + static_cast<int>(std::log(static_cast<double>(d)) *
                                             std::log(static_cast<double>(l)) / 2.0);
        return std::min(raw, std::max(0, depth - 2));
    };
    // Полный диапазон: для depth 3..128 и legal 2..256 Q16-таблица обязана
    // давать те же значения, что double-формула (проверено; 126*255 пар —
    // микросекунды). Ловит смену таблицы/формулы/клампа внутри диапазона.
    for (int depth = 3; depth <= 128; ++depth) {
        for (int legal = 2; legal <= 256; ++legal) {
            CHECK(lmr_reduction(depth, legal) == reference(depth, legal));
        }
    }
    // Клампы вне диапазона: legal > 256 зажимается в таблицу. Мутант с
    // незажатым std::log(legal) здесь отличается (при legal 512/1000
    // double-формула без клампа на глубине 128 даёт 16/17 вместо 14).
    for (const int legal : {257, 300, 512, 1000, 100000}) {
        for (const int depth : {3, 10, 12, 34, 64, 128}) {
            CHECK(lmr_reduction(depth, legal) == reference(depth, legal));
            CHECK(lmr_reduction(depth, legal) == lmr_reduction(depth, 256));
        }
    }
    CHECK(lmr_reduction(128, 512) == 14);
    CHECK(lmr_reduction(128, 1000) == 14);
    CHECK(lmr_reduction(10, 512) == 7);
    // depth > 256 зажимается в таблицу: тот же результат, что на 256.
    CHECK(lmr_reduction(300, 256) == lmr_reduction(256, 256));
    CHECK(lmr_reduction(1000, 256) == 16);
    CHECK(lmr_reduction(1000, 10) == 7);
    // depth <= 2: редукция упирается в кап depth-2 == 0.
    CHECK(lmr_reduction(2, 256) == 0);
    CHECK(lmr_reduction(1, 256) == 0);
    CHECK(lmr_reduction(0, 256) == 0);
    // legal <= 1: ln(legal) == 0 по таблице, сырая редукция 1.
    CHECK(lmr_reduction(10, 1) == 1);
    CHECK(lmr_reduction(10, 0) == 1);
    // Точные spot-значения.
    CHECK(lmr_reduction(3, 2) == 1);
    CHECK(lmr_reduction(3, 256) == 1);
    CHECK(lmr_reduction(10, 20) == 4);
    CHECK(lmr_reduction(64, 100) == 10);
    CHECK(lmr_reduction(128, 256) == 14);
    // Края int: depth-2 при depth == INT_MIN/INT_MIN+1 переполнял int (UB,
    // UBSan на прямом вызове). depth < 3 — редукция 0 при любом legal;
    // legal < 2 при depth >= 3 — прежние 1 (ln по таблице 0, сырая
    // редукция 1); большие depth/legal зажимаются в таблицу (256).
    for (const int legal : {INT_MIN, -1, 0, 1, 2, 256, INT_MAX}) {
        CHECK(lmr_reduction(INT_MIN, legal) == 0);
        CHECK(lmr_reduction(INT_MIN + 1, legal) == 0);
        CHECK(lmr_reduction(-1, legal) == 0);
        CHECK(lmr_reduction(0, legal) == 0);
        CHECK(lmr_reduction(1, legal) == 0);
        CHECK(lmr_reduction(2, legal) == 0);
    }
    CHECK(lmr_reduction(3, INT_MIN) == 1);
    CHECK(lmr_reduction(3, -1) == 1);
    CHECK(lmr_reduction(3, 0) == 1);
    CHECK(lmr_reduction(3, 1) == 1);
    CHECK(lmr_reduction(10, INT_MIN) == 1);
    CHECK(lmr_reduction(10, INT_MAX) == lmr_reduction(10, 256));
    CHECK(lmr_reduction(INT_MAX, 256) == lmr_reduction(256, 256));
    CHECK(lmr_reduction(INT_MAX, 256) == 16);
    CHECK(lmr_reduction(INT_MAX, INT_MAX) == 16);
    CHECK(lmr_reduction(INT_MAX, INT_MIN) == 1);
    CHECK(lmr_reduction(INT_MAX, 0) == 1);
    CHECK(lmr_reduction(INT_MAX, 1) == 1);
    CHECK(lmr_reduction(INT_MAX, 2) == lmr_reduction(256, 2));
}

void test_check_extension() {
    // Границы: depth < 64 строго, ply < 2*root_depth строго.
    CHECK(check_extension_allowed(63, 0, 1));
    CHECK(check_extension_allowed(63, 1, 1));
    CHECK(!check_extension_allowed(63, 2, 1));
    CHECK(!check_extension_allowed(64, 0, 1));
    CHECK(!check_extension_allowed(65, 0, 128));
    for (const int root_depth : {1, 10, 128}) {
        CHECK(check_extension_allowed(63, 2 * root_depth - 1, root_depth));
        CHECK(!check_extension_allowed(63, 2 * root_depth, root_depth));
        CHECK(!check_extension_allowed(63, 2 * root_depth + 1, root_depth));
        CHECK(!check_extension_allowed(64, 0, root_depth));
        CHECK(check_extension_allowed(0, 0, root_depth));
    }
    // root_depth == 0: ply < 0 невозможно при ply >= 0.
    CHECK(!check_extension_allowed(1, 0, 0));
}

void test_rfp() {
    // Применимость RFP: базовый случай — не-PV, не корень, не шах,
    // глубина в [1, kRfpMaxDepth], rule50 < 90, beta не матовая оценка.
    CHECK(rfp_applicable(1, 1, false, false, 0, 0));
    CHECK(rfp_applicable(kRfpMaxDepth, 1, false, false, 0, 0));
    CHECK(rfp_applicable(4, 127, false, false, 0, 50));

    // PV-узел: RFP запрещён при любых прочих подходящих условиях.
    CHECK(!rfp_applicable(1, 1, true, false, 0, 0));
    CHECK(!rfp_applicable(kRfpMaxDepth, 32, true, false, 0, -500));
    // Корень (ply == 0) и отрицательный ply.
    CHECK(!rfp_applicable(1, 0, false, false, 0, 0));
    CHECK(!rfp_applicable(1, -1, false, false, 0, 0));
    // Шах: RFP не применяется, даже если все прочие условия выполнены.
    CHECK(!rfp_applicable(1, 1, false, true, 0, 0));
    CHECK(!rfp_applicable(kRfpMaxDepth, 10, false, true, 0, -300));

    // Глубина: 0/отрицательная/выше капа/переполнение.
    CHECK(!rfp_applicable(0, 1, false, false, 0, 0));
    CHECK(!rfp_applicable(-1, 1, false, false, 0, 0));
    CHECK(!rfp_applicable(INT_MIN, 1, false, false, 0, 0));
    CHECK(!rfp_applicable(kRfpMaxDepth + 1, 1, false, false, 0, 0));
    CHECK(!rfp_applicable(INT_MAX, 1, false, false, 0, 0));

    // Гард 50-ходового правила: 89 ещё можно, 90/100/INT_MAX — нельзя.
    CHECK(rfp_applicable(1, 1, false, false, kRfpRule50Limit - 1, 0));
    CHECK(!rfp_applicable(1, 1, false, false, kRfpRule50Limit, 0));
    CHECK(!rfp_applicable(1, 1, false, false, 100, 0));
    CHECK(!rfp_applicable(1, 1, false, false, INT_MAX, 0));

    // Матовые/бесконечные границы beta: |beta| < MATE - MAX_PLY.
    // В search.cpp MATE=31000, MAX_PLY=128 => граница 30872.
    constexpr int kMateLimit = 31000 - 128;
    CHECK(rfp_applicable(1, 1, false, false, 0, kMateLimit - 1));
    CHECK(rfp_applicable(1, 1, false, false, 0, -(kMateLimit - 1)));
    CHECK(!rfp_applicable(1, 1, false, false, 0, kMateLimit));
    CHECK(!rfp_applicable(1, 1, false, false, 0, -kMateLimit));
    CHECK(!rfp_applicable(1, 1, false, false, 0, kMateLimit + 1));
    CHECK(!rfp_applicable(1, 1, false, false, 0, -kMateLimit - 1));
    CHECK(!rfp_applicable(1, 1, false, false, 0, 31000));
    CHECK(!rfp_applicable(1, 1, false, false, 0, -31000));
    CHECK(!rfp_applicable(1, 1, false, false, 0, INT_MAX));
    CHECK(!rfp_applicable(1, 1, false, false, 0, INT_MIN));

    // Порог отсечения: static_eval >= beta + kRfpMargin * depth.
    // Граница ровно равна порогу — отсечение срабатывает (>=), на 1 cp
    // ниже — нет; margin растёт с глубиной.
    CHECK(rfp_margin_ok(0 + kRfpMargin, 0, 1));
    CHECK(!rfp_margin_ok(0 + kRfpMargin - 1, 0, 1));
    CHECK(rfp_margin_ok(0 + kRfpMargin + 1, 0, 1));
    CHECK(rfp_margin_ok(500 + 3 * kRfpMargin, 500, 3));
    CHECK(!rfp_margin_ok(500 + 3 * kRfpMargin - 1, 500, 3));
    CHECK(rfp_margin_ok(-50 + kRfpMaxDepth * kRfpMargin, -50, kRfpMaxDepth));
    CHECK(!rfp_margin_ok(-50 + kRfpMaxDepth * kRfpMargin - 1, -50, kRfpMaxDepth));
    // Отрицательный beta: порог сдвигается вниз вместе с beta.
    CHECK(rfp_margin_ok(-40, -200, 2)); // -200 + 160 = -40
    CHECK(!rfp_margin_ok(-41, -200, 2));
    // Глубина вне [1, kRfpMaxDepth] — отсечения нет даже при огромной оценке.
    CHECK(!rfp_margin_ok(INT_MAX, INT_MIN, 0));
    CHECK(!rfp_margin_ok(INT_MAX, INT_MIN, -1));
    CHECK(!rfp_margin_ok(INT_MAX, INT_MIN, kRfpMaxDepth + 1));
    CHECK(!rfp_margin_ok(INT_MAX, INT_MIN, INT_MAX));
    // Края int: порог считается в 64 битах, без переполнения beta+margin*depth.
    CHECK(!rfp_margin_ok(INT_MAX, INT_MAX, 1));
    CHECK(!rfp_margin_ok(INT_MIN, INT_MIN, 1));
    CHECK(rfp_margin_ok(INT_MAX, INT_MIN, 1));
    CHECK(!rfp_margin_ok(0, INT_MAX - 100, 1)); // порог INT_MAX-20, 0 ниже
    CHECK(rfp_margin_ok(INT_MAX - 20, INT_MAX - 100, 1));
    CHECK(!rfp_margin_ok(INT_MAX - 21, INT_MAX - 100, 1));

    // Полное отсечение с гардом терминальности: без легального хода (пат/мат)
    // отсечения нет даже при колоссальном превышении порога. Это ловит
    // снятие has_legal_move-гарда в rfp_cutoff/search, иначе пат получил бы
    // статическую оценку материала вместо 0.
    CHECK(rfp_cutoff(kRfpMargin, 0, 1, true));
    CHECK(!rfp_cutoff(kRfpMargin - 1, 0, 1, true));
    CHECK(rfp_cutoff(100000, -100000, kRfpMaxDepth, true));
    CHECK(!rfp_cutoff(100000, -100000, kRfpMaxDepth, false));
    CHECK(!rfp_cutoff(INT_MAX, INT_MIN, 1, false));
    CHECK(!rfp_cutoff(INT_MAX, INT_MIN, INT_MAX, true));
    CHECK(rfp_cutoff(INT_MAX, INT_MIN, 1, true));
}

void test_razor() {
    // Применимость razoring: базовый случай — не-PV, не корень, не шах,
    // глубина 1..kRazorMaxDepth, rule50 < 90, alpha не в матовой области.
    CHECK(razor_applicable(1, 1, false, false, 0, 0));
    CHECK(razor_applicable(kRazorMaxDepth, 1, false, false, 0, 0));
    CHECK(razor_applicable(2, 127, false, false, 0, 50));

    // PV-узел: razoring запрещён при любых прочих подходящих условиях.
    CHECK(!razor_applicable(1, 1, true, false, 0, 0));
    CHECK(!razor_applicable(kRazorMaxDepth, 32, true, false, 0, -500));
    // Корень (ply == 0) и отрицательный ply.
    CHECK(!razor_applicable(1, 0, false, false, 0, 0));
    CHECK(!razor_applicable(1, -1, false, false, 0, 0));
    // Шах: razoring не применяется, даже если все прочие условия выполнены.
    CHECK(!razor_applicable(1, 1, false, true, 0, 0));
    CHECK(!razor_applicable(kRazorMaxDepth, 10, false, true, 0, -300));

    // Глубина: 0/отрицательная/выше капа/переполнение.
    CHECK(!razor_applicable(0, 1, false, false, 0, 0));
    CHECK(!razor_applicable(-1, 1, false, false, 0, 0));
    CHECK(!razor_applicable(INT_MIN, 1, false, false, 0, 0));
    CHECK(!razor_applicable(kRazorMaxDepth + 1, 1, false, false, 0, 0));
    CHECK(!razor_applicable(INT_MAX, 1, false, false, 0, 0));

    // Гард 50-ходового правила: 89 ещё можно, 90/100/INT_MAX — нельзя.
    CHECK(razor_applicable(1, 1, false, false, kRazorRule50Limit - 1, 0));
    CHECK(!razor_applicable(1, 1, false, false, kRazorRule50Limit, 0));
    CHECK(!razor_applicable(1, 1, false, false, 100, 0));
    CHECK(!razor_applicable(1, 1, false, false, INT_MAX, 0));

    // Матовые/бесконечные границы alpha: |alpha| < MATE - MAX_PLY.
    // В search.cpp MATE=31000, MAX_PLY=128 => граница 30872.
    constexpr int kMateLimit = 31000 - 128;
    CHECK(razor_applicable(1, 1, false, false, 0, kMateLimit - 1));
    CHECK(razor_applicable(1, 1, false, false, 0, -(kMateLimit - 1)));
    CHECK(!razor_applicable(1, 1, false, false, 0, kMateLimit));
    CHECK(!razor_applicable(1, 1, false, false, 0, -kMateLimit));
    CHECK(!razor_applicable(1, 1, false, false, 0, kMateLimit + 1));
    CHECK(!razor_applicable(1, 1, false, false, 0, -kMateLimit - 1));
    CHECK(!razor_applicable(1, 1, false, false, 0, 31000));
    CHECK(!razor_applicable(1, 1, false, false, 0, -31000));
    CHECK(!razor_applicable(1, 1, false, false, 0, INT_MAX));
    CHECK(!razor_applicable(1, 1, false, false, 0, INT_MIN));

    // Порог razoring: static_eval < alpha - margin(depth),
    // margin(depth) = kRazorMarginBase + kRazorMarginPerDepth * depth
    // (400/700/1000 cp на глубинах 1/2/3). Граница строгая (<).
    CHECK(razor_margin_ok(-401, 0, 1)); // 0 - 400 = -400
    CHECK(!razor_margin_ok(-400, 0, 1));
    CHECK(!razor_margin_ok(-399, 0, 1));
    CHECK(razor_margin_ok(500 - (kRazorMarginBase + 3 * kRazorMarginPerDepth) - 1, 500, 3));
    CHECK(!razor_margin_ok(500 - (kRazorMarginBase + 3 * kRazorMarginPerDepth), 500, 3));
    CHECK(razor_margin_ok(-901, -200, 2)); // -200 - 700 = -900
    CHECK(!razor_margin_ok(-900, -200, 2));
    CHECK(razor_margin_ok(1000 - (kRazorMarginBase + kRazorMarginPerDepth) - 1, 1000, 1));
    CHECK(!razor_margin_ok(1000 - (kRazorMarginBase + kRazorMarginPerDepth), 1000, 1));

    // Глубина вне [1, kRazorMaxDepth] — порога нет даже при крайних оценках.
    CHECK(!razor_margin_ok(INT_MIN, INT_MAX, 0));
    CHECK(!razor_margin_ok(INT_MIN, INT_MAX, -1));
    CHECK(!razor_margin_ok(INT_MIN, INT_MAX, kRazorMaxDepth + 1));
    CHECK(!razor_margin_ok(INT_MIN, INT_MAX, INT_MAX));
    CHECK(!razor_margin_ok(INT_MIN, INT_MAX, INT_MIN));

    // Края int: порог в 64 битах, без переполнения alpha - margin.
    CHECK(razor_margin_ok(INT_MIN, INT_MAX, 3));
    CHECK(!razor_margin_ok(INT_MAX, INT_MIN, 3));
    CHECK(razor_margin_ok(INT_MAX - 401, INT_MAX, 1)); // порог INT_MAX - 400
    CHECK(!razor_margin_ok(INT_MAX - 400, INT_MAX, 1));
    CHECK(!razor_margin_ok(INT_MIN, INT_MIN, 1)); // порог ниже INT_MIN
    CHECK(!razor_margin_ok(INT_MAX, INT_MAX, kRazorMaxDepth));
}

void test_lmp() {
    // Применимость LMP: базовый случай — не-PV, не корень, не шах,
    // глубина 1..kLmpMaxDepth, rule50 < kLmpRule50Limit.
    CHECK(lmp_applicable(1, 1, false, false, 0));
    CHECK(lmp_applicable(kLmpMaxDepth, 1, false, false, 0));
    CHECK(lmp_applicable(4, 127, false, false, 50));

    // PV-узел: LMP запрещён при любых прочих подходящих условиях.
    CHECK(!lmp_applicable(1, 1, true, false, 0));
    CHECK(!lmp_applicable(kLmpMaxDepth, 32, true, false, 0));
    // Корень (ply == 0) и отрицательный ply.
    CHECK(!lmp_applicable(1, 0, false, false, 0));
    CHECK(!lmp_applicable(1, -1, false, false, 0));
    // Шах: LMP не применяется, даже если все прочие условия выполнены.
    CHECK(!lmp_applicable(1, 1, false, true, 0));
    CHECK(!lmp_applicable(kLmpMaxDepth, 10, false, true, 0));

    // Глубина: 0/отрицательная/выше капа/переполнение.
    CHECK(!lmp_applicable(0, 1, false, false, 0));
    CHECK(!lmp_applicable(-1, 1, false, false, 0));
    CHECK(!lmp_applicable(INT_MIN, 1, false, false, 0));
    CHECK(!lmp_applicable(kLmpMaxDepth + 1, 1, false, false, 0));
    CHECK(!lmp_applicable(INT_MAX, 1, false, false, 0));

    // Гард 50-ходового правила: 89 ещё можно, 90/100/INT_MAX — нельзя.
    CHECK(lmp_applicable(1, 1, false, false, kLmpRule50Limit - 1));
    CHECK(!lmp_applicable(1, 1, false, false, kLmpRule50Limit));
    CHECK(!lmp_applicable(1, 1, false, false, 100));
    CHECK(!lmp_applicable(1, 1, false, false, INT_MAX));

    // Порог от глубины: kLmpBase + depth*depth (4/7/12/19 на 1..4);
    // вне допустимой глубины порог неприменим (0).
    CHECK(lmp_move_limit(1) == 4);
    CHECK(lmp_move_limit(2) == 7);
    CHECK(lmp_move_limit(3) == 12);
    CHECK(lmp_move_limit(kLmpMaxDepth) == 19);
    CHECK(lmp_move_limit(0) == 0);
    CHECK(lmp_move_limit(-1) == 0);
    CHECK(lmp_move_limit(INT_MIN) == 0);
    CHECK(lmp_move_limit(kLmpMaxDepth + 1) == 0);
    CHECK(lmp_move_limit(INT_MAX) == 0);

    // Граница счётчика: ровно limit легальных ходов ещё не режем, limit+1 —
    // режем; проверяется на каждой глубине 1..4.
    for (int depth = 1; depth <= kLmpMaxDepth; ++depth) {
        const int limit = lmp_move_limit(depth);
        CHECK(!lmp_prune(limit, depth, 1, false, false, 0, true, false));
        CHECK(lmp_prune(limit + 1, depth, 1, false, false, 0, true, false));
        // Взятия (включая e.p.), все превращения (quiet=false) и ходы с
        // шахом не режутся даже далеко за порогом.
        CHECK(!lmp_prune(100000, depth, 1, false, false, 0, false, false));
        CHECK(!lmp_prune(100000, depth, 1, false, false, 0, true, true));
        CHECK(!lmp_prune(100000, depth, 1, false, false, 0, false, true));
    }
    // Гарды узла: PV, корень, шах, rule50 и глубина вне диапазона не режут
    // даже при колоссальном числе легальных ходов.
    CHECK(!lmp_prune(INT_MAX, 1, 1, true, false, 0, true, false));
    CHECK(!lmp_prune(INT_MAX, 1, 0, false, false, 0, true, false));
    CHECK(!lmp_prune(INT_MAX, 1, -1, false, false, 0, true, false));
    CHECK(!lmp_prune(INT_MAX, 1, 1, false, true, 0, true, false));
    CHECK(!lmp_prune(INT_MAX, 1, 1, false, false, kLmpRule50Limit, true, false));
    CHECK(!lmp_prune(INT_MAX, 0, 1, false, false, 0, true, false));
    CHECK(!lmp_prune(INT_MAX, kLmpMaxDepth + 1, 1, false, false, 0, true, false));
    CHECK(!lmp_prune(INT_MAX, INT_MAX, 1, false, false, 0, true, false));
    CHECK(!lmp_prune(INT_MAX, INT_MIN, 1, false, false, 0, true, false));
    // Отрицательный счётчик (защита от переполнения/некорректного входа).
    CHECK(!lmp_prune(-1, 1, 1, false, false, 0, true, false));
    CHECK(lmp_prune(INT_MAX, 1, 1, false, false, 0, true, false));
}

void test_iir() {
    // Применимость IIR: базовый случай — не-PV, не корень, не шах,
    // глубина >= kIirMinDepth, rule50 < kIirRule50Limit, нет TT-хода.
    CHECK(iir_applicable(kIirMinDepth, 1, false, false, 0, false));
    CHECK(iir_applicable(kIirMinDepth + 1, 127, false, false, 50, false));
    CHECK(iir_applicable(64, 1, false, false, 0, false));
    CHECK(iir_applicable(INT_MAX, 1, false, false, 0, false));

    // PV-узел: IIR запрещён при любых прочих подходящих условиях.
    CHECK(!iir_applicable(kIirMinDepth, 1, true, false, 0, false));
    CHECK(!iir_applicable(16, 32, true, false, 20, false));
    // Корень (ply == 0) и отрицательный ply.
    CHECK(!iir_applicable(kIirMinDepth, 0, false, false, 0, false));
    CHECK(!iir_applicable(kIirMinDepth, -1, false, false, 0, false));
    // Шах: IIR не применяется.
    CHECK(!iir_applicable(kIirMinDepth, 1, false, true, 0, false));
    CHECK(!iir_applicable(16, 10, false, true, 20, false));
    // Наличие TT-хода: редукция не нужна.
    CHECK(!iir_applicable(kIirMinDepth, 1, false, false, 0, true));
    CHECK(!iir_applicable(16, 10, false, false, 20, true));

    // Глубина: 3 и ниже (включая отрицательные/INT_MIN) — без редукции.
    CHECK(!iir_applicable(kIirMinDepth - 1, 1, false, false, 0, false));
    CHECK(!iir_applicable(0, 1, false, false, 0, false));
    CHECK(!iir_applicable(-1, 1, false, false, 0, false));
    CHECK(!iir_applicable(INT_MIN, 1, false, false, 0, false));

    // Гард 50-ходового правила: 89 ещё можно, 90/100/INT_MAX — нельзя.
    CHECK(iir_applicable(kIirMinDepth, 1, false, false, kIirRule50Limit - 1, false));
    CHECK(!iir_applicable(kIirMinDepth, 1, false, false, kIirRule50Limit, false));
    CHECK(!iir_applicable(kIirMinDepth, 1, false, false, 100, false));
    CHECK(!iir_applicable(kIirMinDepth, 1, false, false, INT_MAX, false));

    // Редукция ровно на 1 при применимости; иначе глубина не меняется.
    CHECK(kIirReduction == 1);
    CHECK(iir_depth(kIirMinDepth, 1, false, false, 0, false) == kIirMinDepth - 1);
    CHECK(iir_depth(10, 1, false, false, 0, false) == 9);
    CHECK(iir_depth(INT_MAX, 1, false, false, 0, false) == INT_MAX - 1);
    CHECK(iir_depth(kIirMinDepth - 1, 1, false, false, 0, false) == kIirMinDepth - 1);
    CHECK(iir_depth(INT_MIN, 1, false, false, 0, false) == INT_MIN);
    CHECK(iir_depth(10, 0, false, false, 0, false) == 10);               // корень
    CHECK(iir_depth(10, 1, true, false, 0, false) == 10);                // PV
    CHECK(iir_depth(10, 1, false, true, 0, false) == 10);                // шах
    CHECK(iir_depth(10, 1, false, false, 0, true) == 10);                // есть TT-ход
    CHECK(iir_depth(10, 1, false, false, kIirRule50Limit, false) == 10); // rule50
    // Ровно одна редукция: повторное применение не доходит до 0/минуса
    // на минимальной глубине (важно для отсутствия двойного уменьшения).
    CHECK(iir_depth(kIirMinDepth, 1, false, false, 0, false) == 3);
    CHECK(!iir_applicable(iir_depth(kIirMinDepth, 1, false, false, 0, false), 1, false, false, 0,
                          false));
}

void test_history_gravity() {
    // Gravity-обновление: entry += bonus - entry*|bonus|/kHistoryMax, клампы
    // входа/бонуса/результата; формула детерминированная и без переполнений.
    CHECK(history_gravity_update(0, 0) == 0);
    CHECK(history_gravity_update(0, 100) == 100);
    CHECK(history_gravity_update(0, -100) == -100);
    // Затухающий шаг: 8192 + 8192 - 8192*8192/16384 = 12288.
    CHECK(history_gravity_update(8192, 8192) == 12288);
    CHECK(history_gravity_update(8192, -8192) == -4096);
    CHECK(history_gravity_update(-8192, 8192) == 4096);
    CHECK(history_gravity_update(-8192, -8192) == -12288);
    // Малый бонус: 10000 + 100 - 10000*100/16384(=61) = 10039.
    CHECK(history_gravity_update(10000, 100) == 10039);
    // Фиксированные точки ±kHistoryMax: положительный/отрицательный бонус у
    // потолка не выводит запись за диапазон.
    CHECK(history_gravity_update(kHistoryMax, 100) == kHistoryMax);
    CHECK(history_gravity_update(-kHistoryMax, -100) == -kHistoryMax);
    CHECK(history_gravity_update(kHistoryMax, 8192) == kHistoryMax);
    CHECK(history_gravity_update(-kHistoryMax, -8192) == -kHistoryMax);
    // Края int: |INT_MIN| в 64 битах, произведение не переполняется, результат
    // насыщается в [-kHistoryMax, kHistoryMax].
    CHECK(history_gravity_update(INT_MAX, INT_MAX) == kHistoryMax);
    CHECK(history_gravity_update(INT_MIN, INT_MIN) == -kHistoryMax);
    CHECK(history_gravity_update(INT_MAX, INT_MIN) == -kHistoryMax);
    CHECK(history_gravity_update(INT_MIN, INT_MAX) == kHistoryMax);
    CHECK(history_gravity_update(0, 50000) == kHistoryMax);
    CHECK(history_gravity_update(0, -50000) == -kHistoryMax);
    CHECK(history_gravity_update(0, INT_MIN) == -kHistoryMax);
    // Затухание между поисками: деление на 2 с усечением к нулю.
    CHECK(history_decay(0) == 0);
    CHECK(history_decay(100) == 50);
    CHECK(history_decay(101) == 50);
    CHECK(history_decay(-101) == -50);
    CHECK(history_decay(1) == 0);
    CHECK(history_decay(-1) == 0);
    CHECK(history_decay(kHistoryMax) == kHistoryMax / 2);
    CHECK(history_decay(INT_MIN) == INT_MIN / 2);
    CHECK(history_decay(INT_MAX) == INT_MAX / 2);
}

void test_search_state() {
    SearchState state;
    CHECK(!state.has_any_history());
    CHECK(!state.has_any_countermove());
    CHECK(!state.has_any_continuation());
    for (int slot = 0; slot < 2; ++slot) {
        CHECK(state.killer(0, slot) == MOVE_NONE);
        CHECK(state.killer(kMaxSearchPly - 1, slot) == MOVE_NONE);
        CHECK(state.killer(-1, slot) == MOVE_NONE);
        CHECK(state.killer(kMaxSearchPly, slot) == MOVE_NONE);
    }
    CHECK(state.killer(0, -1) == MOVE_NONE);
    CHECK(state.killer(0, 2) == MOVE_NONE);

    const Square e2 = make_square(FILE_E, RANK_2);
    const Square e4 = make_square(FILE_E, RANK_4);
    const Square d2 = make_square(FILE_D, RANK_2);
    const Square d4 = make_square(FILE_D, RANK_4);
    const Square g1 = make_square(FILE_G, RANK_1);
    const Square f3 = make_square(FILE_F, RANK_3);
    const Square e7 = make_square(FILE_E, RANK_7);
    const Square e5 = make_square(FILE_E, RANK_5);
    const Square d7 = make_square(FILE_D, RANK_7);
    const Square d5 = make_square(FILE_D, RANK_5);

    // History: gravity-обновления (положительное/отрицательное), цвет
    // разделён, невалидные координаты игнорируются.
    state.update_history(WHITE, e2, e4, 100);
    CHECK(state.history(WHITE, e2, e4) == 100);
    CHECK(state.history(BLACK, e2, e4) == 0);
    state.update_history(WHITE, e2, e4, 8192);
    CHECK(state.history(WHITE, e2, e4) == 8242); // 100+8192-100*8192/16384
    state.update_history(WHITE, d2, d4, -100);
    CHECK(state.history(WHITE, d2, d4) == -100);
    state.update_history(BLACK, d2, d4, INT_MAX);
    CHECK(state.history(BLACK, d2, d4) == kHistoryMax);
    state.update_history(WHITE, -1, e4, 500);
    state.update_history(WHITE, e2, SQUARE_NB, 500);
    state.update_history(static_cast<Color>(2), e2, e4, 500);
    CHECK(state.history(WHITE, e2, e4) == 8242);
    CHECK(state.history(WHITE, -1, e4) == 0);
    CHECK(state.history(WHITE, e2, SQUARE_NB) == 0);
    CHECK(state.has_any_history());

    // Killers: сдвиг при новом ходе, дубль первого не сдвигает слоты,
    // невалидный ply/ход игнорируется.
    const Move killer_m1 = make_move(e2, e4);
    const Move killer_m2 = make_move(d2, d4);
    state.record_killer(3, killer_m1);
    CHECK(state.killer(3, 0) == killer_m1);
    CHECK(state.killer(3, 1) == MOVE_NONE);
    state.record_killer(3, killer_m2);
    CHECK(state.killer(3, 0) == killer_m2);
    CHECK(state.killer(3, 1) == killer_m1);
    state.record_killer(3, killer_m2);
    CHECK(state.killer(3, 0) == killer_m2);
    CHECK(state.killer(3, 1) == killer_m1);
    state.record_killer(-1, killer_m1);
    state.record_killer(kMaxSearchPly, killer_m1);
    state.record_killer(4, MOVE_NONE);
    CHECK(state.killer(-1, 0) == MOVE_NONE);
    CHECK(state.killer(4, 0) == MOVE_NONE);

    // Countermove: таблица по (цвет предыдущего хода, from, to), цвета не
    // смешиваются, невалидные координаты не пишутся.
    const Move cm_reply = make_move(g1, f3);
    state.set_countermove(BLACK, e7, e5, cm_reply);
    CHECK(state.countermove(BLACK, e7, e5) == cm_reply);
    CHECK(state.countermove(WHITE, e7, e5) == MOVE_NONE);
    CHECK(state.countermove(BLACK, d7, d5) == MOVE_NONE);
    state.set_countermove(BLACK, -1, e5, cm_reply);
    state.set_countermove(static_cast<Color>(2), e7, e5, cm_reply);
    CHECK(state.countermove(BLACK, -1, e5) == MOVE_NONE);
    CHECK(state.countermove(BLACK, e7, e5) == cm_reply);
    CHECK(state.has_any_countermove());

    // Continuation history: двумерная плоская таблица (slot, prev_key,
    // cur_key); границы [0, kContKeyCount) проверяются на чтении/записи,
    // срез начинается с cur_key и содержит ровно kContKeyCount значений.
    const int prev_key = KNIGHT * SQUARE_NB + f3;
    const int cur_key = PAWN * SQUARE_NB + e4;
    CHECK(prev_key >= 0 && prev_key < kContKeyCount);
    CHECK(cur_key >= 0 && cur_key < kContKeyCount);
    state.update_continuation(0, prev_key, cur_key, 8192);
    CHECK(state.continuation(0, prev_key, cur_key) == 8192);
    CHECK(state.continuation(1, prev_key, cur_key) == 0);
    state.update_continuation(0, prev_key, cur_key, 8192);
    CHECK(state.continuation(0, prev_key, cur_key) == 12288);
    state.update_continuation(1, prev_key, cur_key, -100);
    CHECK(state.continuation(1, prev_key, cur_key) == -100);
    const int* slice = state.continuation_slice(0, prev_key);
    CHECK(slice != nullptr);
    if (slice != nullptr) {
        CHECK(slice[cur_key] == 12288);
        CHECK(slice[0] == 0);
        CHECK(slice[kContKeyCount - 1] == 0);
    }
    CHECK(state.continuation_slice(0, -1) == nullptr);
    CHECK(state.continuation_slice(0, kContKeyCount) == nullptr);
    CHECK(state.continuation_slice(-1, prev_key) == nullptr);
    CHECK(state.continuation_slice(2, prev_key) == nullptr);
    CHECK(state.continuation(-1, prev_key, cur_key) == 0);
    CHECK(state.continuation(2, prev_key, cur_key) == 0);
    CHECK(state.continuation(0, -1, cur_key) == 0);
    CHECK(state.continuation(0, kContKeyCount, cur_key) == 0);
    CHECK(state.continuation(0, prev_key, -1) == 0);
    CHECK(state.continuation(0, prev_key, kContKeyCount) == 0);
    state.update_continuation(0, -1, cur_key, 500);
    state.update_continuation(0, kContKeyCount, cur_key, 500);
    state.update_continuation(0, prev_key, kContKeyCount, 500);
    state.update_continuation(2, prev_key, cur_key, 500);
    CHECK(state.continuation(0, prev_key, cur_key) == 12288);
    CHECK(state.has_any_continuation());

    // Затухание: history/continuation делятся на 2 (включая отрицательные),
    // killers теряют второй слот, countermove сохраняется.
    SearchState decay_state;
    const Square a1 = make_square(FILE_A, RANK_1);
    const Square a2 = make_square(FILE_A, RANK_2);
    const Square a3 = make_square(FILE_A, RANK_3);
    const Square b1 = make_square(FILE_B, RANK_1);
    const Square b2 = make_square(FILE_B, RANK_2);
    const Square b3 = make_square(FILE_B, RANK_3);
    decay_state.update_history(WHITE, a1, a2, 100);
    decay_state.update_history(WHITE, b1, b2, -101);
    decay_state.update_continuation(0, prev_key, cur_key, 100);
    decay_state.update_continuation(1, prev_key, cur_key, -101);
    decay_state.record_killer(2, killer_m1);
    decay_state.record_killer(2, killer_m2);
    decay_state.set_countermove(BLACK, e7, e5, cm_reply);
    decay_state.decay();
    CHECK(decay_state.history(WHITE, a1, a2) == 50);
    CHECK(decay_state.history(WHITE, b1, b2) == -50);
    CHECK(decay_state.continuation(0, prev_key, cur_key) == 50);
    CHECK(decay_state.continuation(1, prev_key, cur_key) == -50);
    CHECK(decay_state.killer(2, 0) == killer_m2);
    CHECK(decay_state.killer(2, 1) == MOVE_NONE);
    CHECK(decay_state.countermove(BLACK, e7, e5) == cm_reply);

    // clear() (ucinewgame/новое состояние) обнуляет все таблицы.
    decay_state.clear();
    CHECK(!decay_state.has_any_history());
    CHECK(!decay_state.has_any_countermove());
    CHECK(!decay_state.has_any_continuation());
    CHECK(decay_state.history(WHITE, a1, a2) == 0);
    CHECK(decay_state.history(WHITE, b1, b2) == 0);
    CHECK(decay_state.continuation(0, prev_key, cur_key) == 0);
    CHECK(decay_state.killer(2, 0) == MOVE_NONE);
    CHECK(decay_state.killer(2, 1) == MOVE_NONE);
    CHECK(decay_state.countermove(BLACK, e7, e5) == MOVE_NONE);
}

void test_see() {
    Position pos;

    // Простой размен: пешка берёт незащищённую пешку.
    CHECK(pos.set("4k3/8/8/3p4/4P3/8/8/4K3 w - - 0 1"));
    Move m = pos.move_from_uci("e4d5");
    CHECK(m != MOVE_NONE && pos.is_legal(m));
    CHECK(see(pos, m) == 100);
    CHECK(see_ge(pos, m, 100));
    CHECK(!see_ge(pos, m, 101));

    // Защищённая пешка: взятие с равным разменом.
    CHECK(pos.set("4k3/8/2p5/3p4/4P3/8/8/4K3 w - - 0 1"));
    m = pos.move_from_uci("e4d5");
    CHECK(m != MOVE_NONE && pos.is_legal(m));
    CHECK(see(pos, m) == 0);
    CHECK(see_ge(pos, m, 0));
    CHECK(!see_ge(pos, m, 1));

    // Взятие с поддержкой: после размена пешек белая пешка остаётся.
    CHECK(pos.set("4k3/8/2p5/3p4/2P1P3/8/8/4K3 w - - 0 1"));
    m = pos.move_from_uci("e4d5");
    CHECK(m != MOVE_NONE && pos.is_legal(m));
    CHECK(see(pos, m) == 100);

    // Ладья берёт пешку, защищённую конём: потеря ладьи.
    CHECK(pos.set("4k3/8/5n2/3p4/8/8/8/3RK3 w - - 0 1"));
    m = pos.move_from_uci("d1d5");
    CHECK(m != MOVE_NONE && pos.is_legal(m));
    CHECK(see(pos, m) == -400);
    CHECK(!see_ge(pos, m, 0));

    // Рентген: после Rxd5 Rxd5 cxd5 вступает вторая ладья d8.
    CHECK(pos.set("3rk3/3r4/8/3p4/2P5/8/8/3RK3 w - - 0 1"));
    m = pos.move_from_uci("d1d5");
    CHECK(m != MOVE_NONE && pos.is_legal(m));
    CHECK(see(pos, m) == 0);

    // Связка: конь e7 связан ладьёй e1 с королём e8 и не может перевзяться
    // на d5, поэтому взятие пешки выигрывает материал.
    CHECK(pos.set("4k3/4n3/8/3p4/2P5/8/8/K3R3 w - - 0 1"));
    m = pos.move_from_uci("c4d5");
    CHECK(m != MOVE_NONE && pos.is_legal(m));
    CHECK(see(pos, m) == 100);

    // Взятие на проходе: цель пустая, снимается пешка d5.
    CHECK(pos.set("k7/8/8/3pP3/8/8/8/K7 w - d6 0 1"));
    m = pos.move_from_uci("e5d6");
    CHECK(m != MOVE_NONE && move_flag(m) == EN_PASSANT && pos.is_legal(m));
    CHECK(see(pos, m) == 100);
    // То же взятие на проходе, но ладья d8 перехватывает пешку d6.
    CHECK(pos.set("k2r4/8/8/3pP3/8/8/8/K7 w - d6 0 1"));
    m = pos.move_from_uci("e5d6");
    CHECK(m != MOVE_NONE && move_flag(m) == EN_PASSANT && pos.is_legal(m));
    CHECK(see(pos, m) == 0);

    // Превращения: прирост материала от смены пешки на фигуру входит в SEE.
    CHECK(pos.set("7k/P7/8/8/8/8/8/7K w - - 0 1"));
    CHECK(see(pos, pos.move_from_uci("a7a8q")) == 800);
    CHECK(see(pos, pos.move_from_uci("a7a8r")) == 400);
    CHECK(see(pos, pos.move_from_uci("a7a8b")) == 230);
    CHECK(see(pos, pos.move_from_uci("a7a8n")) == 220);
    // Взятие с превращением: пешка b7 берёт ладью a8.
    CHECK(pos.set("r6k/1P6/8/8/8/8/8/7K w - - 0 1"));
    m = pos.move_from_uci("b7a8q");
    CHECK(m != MOVE_NONE && move_flag(m) == PROMOTION && pos.is_legal(m));
    CHECK(see(pos, m) == 1300);
    // То же, но ладья b8 отыгрывает ферзя: 500 + 800 - 900 = 400.
    CHECK(pos.set("rr5k/1P6/8/8/8/8/8/7K w - - 0 1"));
    m = pos.move_from_uci("b7a8q");
    CHECK(m != MOVE_NONE && pos.is_legal(m));
    CHECK(see(pos, m) == 400);

    // Тихий ход: SEE отрицателен, если фигура попадает под выгодное взятие.
    CHECK(pos.set("4k3/8/8/8/1p6/8/8/1N2K3 w - - 0 1"));
    CHECK(see(pos, pos.move_from_uci("b1d2")) == 0);
    const Move nc3 = pos.move_from_uci("b1c3");
    CHECK(nc3 != MOVE_NONE && pos.is_legal(nc3));
    CHECK(see(pos, nc3) == -320);
    CHECK(!see_ge(pos, nc3, 0));
    CHECK(see_ge(pos, nc3, -320));
    CHECK(!see_ge(pos, nc3, -319));

    // Рокировка — материал не меняется.
    CHECK(pos.set("4k3/8/8/8/8/8/8/4K2R w K - 0 1"));
    m = pos.move_from_uci("e1g1");
    CHECK(m != MOVE_NONE && move_flag(m) == CASTLING && pos.is_legal(m));
    CHECK(see(pos, m) == 0);

    // Перевзятие пешкой с превращением на последней горизонтали: после
    // a6xa8 чёрной ладьи белая пешка b7 берёт a8=Q, поэтому для чёрных
    // 500 - (500 + 800) = -800 (раньше превращение не учитывалось и было 0).
    CHECK(pos.set("R3k3/1P6/r7/8/8/8/8/4K3 b - - 0 1"));
    m = pos.move_from_uci("a6a8");
    CHECK(m != MOVE_NONE && pos.is_legal(m));
    CHECK(see(pos, m) == -800);
    CHECK(!see_ge(pos, m, 0));
    // Цепочка с превращением: после b7xa8=Q вторая ладья a5 берёт ферзя;
    // 500 - (500 + 800) + 900 = +100.
    CHECK(pos.set("R3k3/1P6/r7/r7/8/8/8/4K3 b - - 0 1"));
    m = pos.move_from_uci("a6a8");
    CHECK(m != MOVE_NONE && pos.is_legal(m));
    CHECK(see(pos, m) == 100);

    // Король как перевзватывающий атакующий: Rxd7 берёт коня, но король e8
    // легально берёт ладью на d7 -> 320 - 500 = -180.
    CHECK(pos.set("4k3/3n4/8/8/8/8/8/3RK3 w - - 0 1"));
    m = pos.move_from_uci("d1d7");
    CHECK(m != MOVE_NONE && pos.is_legal(m));
    CHECK(see(pos, m) == -180);
    CHECK(!see_ge(pos, m, 0));
    // Если d7 защищено пешкой c6, король не может перевзять (поле под боем),
    // поэтому взятие коня выигрывает 320.
    CHECK(pos.set("4k3/3n4/2P5/8/8/8/8/3RK3 w - - 0 1"));
    m = pos.move_from_uci("d1d7");
    CHECK(m != MOVE_NONE && pos.is_legal(m));
    CHECK(see(pos, m) == 320);

    // Цвет пешечных атак: чёрная пешка e4 берёт d3.
    CHECK(pos.set("4k3/8/8/8/4p3/3P4/8/4K3 b - - 0 1"));
    m = pos.move_from_uci("e4d3");
    CHECK(m != MOVE_NONE && pos.is_legal(m));
    CHECK(see(pos, m) == 100);
}

void test_movepicker() {
    // Раздельная генерация тактических и тихих ходов — точное разбиение
    // полной генерации с сохранением относительного порядка внутри категорий.
    const char* fens[] = {
        "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
        "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1",
        "4k3/P6p/8/3pP3/8/8/8/4K3 w - d6 0 1",
        "4k3/8/8/8/8/8/4r3/4K3 w - - 0 1",
        "r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1",
    };
    for (const char* fen : fens) {
        Position pos;
        CHECK(pos.set(fen));
        MoveList all;
        MoveList tactical;
        MoveList quiet;
        generate_pseudo_legal(pos, all);
        generate_pseudo_legal_tactical(pos, tactical);
        generate_pseudo_legal_quiet(pos, quiet);
        const auto is_tactical = [&](Move m) {
            return move_flag(m) == PROMOTION || move_flag(m) == EN_PASSANT ||
                   pos.piece_on(to_sq(m)) != NO_PIECE;
        };
        int ti = 0;
        int qi = 0;
        for (int i = 0; i < all.size; ++i) {
            const Move m = all.moves[i];
            if (is_tactical(m)) {
                CHECK(ti < tactical.size && tactical.moves[ti] == m);
                ++ti;
            } else {
                CHECK(qi < quiet.size && quiet.moves[qi] == m);
                ++qi;
            }
        }
        CHECK(ti == tactical.size);
        CHECK(qi == quiet.size);
        CHECK(tactical.size + quiet.size == all.size);
    }

    // Стадии MovePicker: TT -> хорошие тактические -> killers -> тихие по
    // history -> плохие взятия. В see_order_pos Qxd5 — плохое взятие (SEE -400),
    // g4f5/g4h5 — хорошие; при равных history сохраняется порядок генерации.
    {
        Position pos;
        CHECK(pos.set("4k3/8/2p5/3r1p1p/6P1/8/8/3QK3 w - - 0 1"));
        const Move tt = pos.move_from_uci("d1e2");
        const Move killer1 = pos.move_from_uci("e1f1");
        const Move killer2 = pos.move_from_uci("e1f2");
        const Move good_f5 = pos.move_from_uci("g4f5");
        const Move good_h5 = pos.move_from_uci("g4h5");
        const Move bad = pos.move_from_uci("d1d5");
        CHECK(pos.is_legal(tt) && pos.is_legal(killer1) && pos.is_legal(killer2));
        CHECK(pos.is_legal(good_f5) && pos.is_legal(good_h5) && pos.is_legal(bad));
        CHECK(see(pos, bad) < 0);
        CHECK(see(pos, good_f5) >= 0 && see(pos, good_h5) >= 0);

        int hist[SQUARE_NB][SQUARE_NB]{};
        MoveList quiet_gen;
        generate_pseudo_legal_quiet(pos, quiet_gen);
        for (int i = 0; i < quiet_gen.size; ++i) {
            const Move m = quiet_gen.moves[i];
            hist[from_sq(m)][to_sq(m)] = ((i * 7) % 3) * 100;
        }
        hist[from_sq(tt)][to_sq(tt)] = 500'000;

        MovePickerWorkspace ws;
        MovePicker picker(ws, pos, MovePicker::Mode::All, tt, killer1, killer2, hist);
        std::vector<Move> order;
        for (Move m = picker.next(); m != MOVE_NONE; m = picker.next()) {
            order.push_back(m);
        }
        MoveList all;
        generate_pseudo_legal(pos, all);
        CHECK(order.size() == static_cast<std::size_t>(all.size));
        for (int i = 0; i < all.size; ++i) {
            CHECK(std::count(order.begin(), order.end(), all.moves[i]) == 1);
        }
        CHECK(order.size() >= 6);
        CHECK(order[0] == tt);
        // Хорошие взятия одной стоимости — в порядке генерации (f5 раньше h5).
        CHECK(order[1] == good_f5);
        CHECK(order[2] == good_h5);
        CHECK(order[3] == killer1);
        CHECK(order[4] == killer2);
        CHECK(order.back() == bad);

        std::vector<Move> expected_quiets;
        for (int i = 0; i < quiet_gen.size; ++i) {
            const Move m = quiet_gen.moves[i];
            if (m == tt || m == killer1 || m == killer2) {
                continue;
            }
            expected_quiets.push_back(m);
        }
        // stable_sort сохраняет порядок генерации при равных оценках.
        std::stable_sort(expected_quiets.begin(), expected_quiets.end(), [&](Move a, Move b) {
            return hist[from_sq(a)][to_sq(a)] > hist[from_sq(b)][to_sq(b)];
        });
        CHECK(order.size() == 1 + 2 + 2 + expected_quiets.size() + 1);
        for (std::size_t i = 0; i < expected_quiets.size(); ++i) {
            CHECK(order[5 + i] == expected_quiets[i]);
        }

        // Повторный прогон детерминирован.
        MovePickerWorkspace ws2;
        MovePicker picker2(ws2, pos, MovePicker::Mode::All, tt, killer1, killer2, hist);
        std::vector<Move> order2;
        for (Move m = picker2.next(); m != MOVE_NONE; m = picker2.next()) {
            order2.push_back(m);
        }
        CHECK(order == order2);

        // Невалидный TT/killer не выдумывается, дубль killer выдаётся один
        // раз, взятие в слоте killer остаётся в стадии плохих взятий.
        const Move bogus = make_move(SQ_E1, SQ_E1);
        {
            MovePickerWorkspace ws_dup;
            MovePicker dup(ws_dup, pos, MovePicker::Mode::All, tt, killer1, killer1, hist);
            std::vector<Move> dup_order;
            for (Move m = dup.next(); m != MOVE_NONE; m = dup.next()) {
                dup_order.push_back(m);
            }
            CHECK(dup_order.size() == order.size());
            for (int i = 0; i < all.size; ++i) {
                CHECK(std::count(dup_order.begin(), dup_order.end(), all.moves[i]) == 1);
            }
            CHECK(dup_order[0] == tt);
            CHECK(dup_order[1] == good_f5);
            CHECK(dup_order[2] == good_h5);
            CHECK(std::count(dup_order.begin(), dup_order.end(), killer1) == 1);
            CHECK(std::find(dup_order.begin(), dup_order.end(), killer1) == dup_order.begin() + 3);
            CHECK(dup_order.back() == bad);
        }
        {
            MovePickerWorkspace ws_bad;
            MovePicker with_bad(ws_bad, pos, MovePicker::Mode::All, bogus, bad, killer1, hist);
            std::vector<Move> with_bad_order;
            for (Move m = with_bad.next(); m != MOVE_NONE; m = with_bad.next()) {
                with_bad_order.push_back(m);
            }
            CHECK(with_bad_order.size() == order.size());
            CHECK(std::count(with_bad_order.begin(), with_bad_order.end(), bogus) == 0);
            CHECK(std::count(with_bad_order.begin(), with_bad_order.end(), bad) == 1);
            CHECK(with_bad_order.back() == bad);
            CHECK(std::count(with_bad_order.begin(), with_bad_order.end(), killer1) == 1);
            // Без TT хорошие тактические идут первыми, взятие killer1 не
            // выдаётся как killer, а валидный killer2 — после тактических.
            CHECK(with_bad_order[0] == good_f5);
            CHECK(with_bad_order[1] == good_h5);
            CHECK(with_bad_order[2] == killer1);
        }
        {
            MovePickerWorkspace ws_tt_killer;
            MovePicker with_tt_killer(ws_tt_killer, pos, MovePicker::Mode::All, tt, tt, bogus,
                                      hist);
            std::vector<Move> ttk_order;
            for (Move m = with_tt_killer.next(); m != MOVE_NONE; m = with_tt_killer.next()) {
                ttk_order.push_back(m);
            }
            CHECK(ttk_order.size() == order.size());
            for (int i = 0; i < all.size; ++i) {
                CHECK(std::count(ttk_order.begin(), ttk_order.end(), all.moves[i]) == 1);
            }
            CHECK(ttk_order[0] == tt);
            CHECK(ttk_order[1] == good_f5);
            CHECK(ttk_order[2] == good_h5);
            // TT в слоте killer и невалидный bogus не попадают в killer-стадию.
            CHECK(ttk_order[3] != killer1 && ttk_order[3] != killer2);
            CHECK(std::count(ttk_order.begin(), ttk_order.end(), bogus) == 0);
        }
    }

    // Промоушены: все четыре превращения идут в хорошей тактической стадии
    // по стоимости фигуры (Q, R, B, N) и выше тихих ходов.
    {
        Position pos;
        CHECK(pos.set("4k3/P7/8/8/8/8/8/4K3 w - - 0 1"));
        int hist[SQUARE_NB][SQUARE_NB]{};
        MovePickerWorkspace ws;
        MovePicker picker(ws, pos, MovePicker::Mode::All, MOVE_NONE, MOVE_NONE, MOVE_NONE, hist);
        std::vector<Move> order;
        for (Move m = picker.next(); m != MOVE_NONE; m = picker.next()) {
            order.push_back(m);
        }
        CHECK(order.size() >= 4);
        CHECK(order[0] == pos.move_from_uci("a7a8q"));
        CHECK(order[1] == pos.move_from_uci("a7a8r"));
        CHECK(order[2] == pos.move_from_uci("a7a8b"));
        CHECK(order[3] == pos.move_from_uci("a7a8n"));
    }

    // CapturesOnly (qsearch вне шаха) выдаёт ровно тактические ходы в том же
    // порядке, что и полная выдача после фильтрации, и не генерирует тихие.
    {
        Position pos;
        CHECK(pos.set("4k3/8/2p5/3r1p1p/6P1/8/8/3QK3 w - - 0 1"));
        const Move killer1 = pos.move_from_uci("e1f1");
        const Move killer2 = pos.move_from_uci("e1f2");
        int hist[SQUARE_NB][SQUARE_NB]{};
        for (int i = 0; i < SQUARE_NB; ++i) {
            for (int j = 0; j < SQUARE_NB; ++j) {
                hist[i][j] = ((i * 64 + j) % 5) * 100;
            }
        }
        MovePickerWorkspace ws_all;
        MovePicker all(ws_all, pos, MovePicker::Mode::All, MOVE_NONE, killer1, killer2, hist);
        std::vector<Move> all_order;
        for (Move m = all.next(); m != MOVE_NONE; m = all.next()) {
            all_order.push_back(m);
        }
        std::vector<Move> expected;
        for (Move m : all_order) {
            if (move_flag(m) == PROMOTION || move_flag(m) == EN_PASSANT ||
                pos.piece_on(to_sq(m)) != NO_PIECE) {
                expected.push_back(m);
            }
        }
        MovePickerWorkspace ws_cap;
        MovePicker caps(ws_cap, pos, MovePicker::Mode::CapturesOnly, MOVE_NONE, killer1, killer2,
                        hist);
        std::vector<Move> cap_order;
        for (Move m = caps.next(); m != MOVE_NONE; m = caps.next()) {
            cap_order.push_back(m);
        }
        CHECK(!expected.empty());
        CHECK(cap_order == expected);
        for (Move m : cap_order) {
            CHECK(move_flag(m) == PROMOTION || move_flag(m) == EN_PASSANT ||
                  pos.piece_on(to_sq(m)) != NO_PIECE);
        }
    }
}

void test_movepicker_heuristics() {
    auto collect = [](MovePicker& picker) {
        std::vector<Move> order;
        for (Move m = picker.next(); m != MOVE_NONE; m = picker.next()) {
            order.push_back(m);
        }
        return order;
    };

    Position pos;
    CHECK(pos.set("4k3/8/8/8/8/8/4P3/4K3 w - - 0 1"));
    const Move e2e3 = pos.move_from_uci("e2e3");
    const Move e2e4 = pos.move_from_uci("e2e4");
    const Move e1d1 = pos.move_from_uci("e1d1");
    const Move e1d2 = pos.move_from_uci("e1d2");
    const Move e1f1 = pos.move_from_uci("e1f1");
    const Move e1f2 = pos.move_from_uci("e1f2");
    CHECK(e2e3 != MOVE_NONE && e2e4 != MOVE_NONE && e1d1 != MOVE_NONE);
    CHECK(e1d2 != MOVE_NONE && e1f1 != MOVE_NONE && e1f2 != MOVE_NONE);
    CHECK(pos.is_legal(e2e3) && pos.is_legal(e2e4) && pos.is_legal(e1d1));
    CHECK(pos.is_legal(e1d2) && pos.is_legal(e1f1) && pos.is_legal(e1f2));

    int hist[SQUARE_NB][SQUARE_NB]{};
    hist[from_sq(e1f2)][to_sq(e1f2)] = 500;

    // Стадия Countermove: TT -> killer1 -> killer2 -> countermove -> тихие
    // по history. Countermove не дублируется и идёт выше даже более
    // приоритетного по history тихого хода.
    {
        MovePickerWorkspace ws;
        MovePicker picker(ws, pos, MovePicker::Mode::All, e1d2, e1d1, e1f1, hist, e2e3);
        const std::vector<Move> order = collect(picker);
        CHECK(order.size() == 6);
        CHECK(order[0] == e1d2);
        CHECK(order[1] == e1d1);
        CHECK(order[2] == e1f1);
        CHECK(order[3] == e2e3);
        CHECK(order[4] == e1f2);
        CHECK(order[5] == e2e4);
    }
    // Countermove совпал с TT/killer, невалиден или не тихий — не выдаётся
    // отдельной стадией и не дублируется (валидность и quiet-фильтр).
    {
        MovePickerWorkspace ws;
        MovePicker picker(ws, pos, MovePicker::Mode::All, e1d2, e1d1, e1f1, hist, e1d1);
        const std::vector<Move> order = collect(picker);
        CHECK(order.size() == 6);
        CHECK(std::count(order.begin(), order.end(), e1d1) == 1);
        CHECK(order[3] == e1f2);
        CHECK(std::count(order.begin(), order.end(), e2e3) == 1);
    }
    {
        MovePickerWorkspace ws;
        MovePicker picker(ws, pos, MovePicker::Mode::All, e1d2, e1d1, e1f1, hist, e1d2);
        const std::vector<Move> order = collect(picker);
        CHECK(order.size() == 6);
        CHECK(std::count(order.begin(), order.end(), e1d2) == 1);
        CHECK(order[3] == e1f2);
    }
    {
        const Move bogus = make_move(SQ_E1, SQ_E1);
        MovePickerWorkspace ws;
        MovePicker picker(ws, pos, MovePicker::Mode::All, e1d2, e1d1, e1f1, hist, bogus);
        const std::vector<Move> order = collect(picker);
        CHECK(order.size() == 6);
        CHECK(std::count(order.begin(), order.end(), bogus) == 0);
        CHECK(order[3] == e1f2);
    }
    {
        Position cpos;
        CHECK(cpos.set("4k3/8/8/8/8/3p4/4P3/4K3 w - - 0 1"));
        const Move capture = cpos.move_from_uci("e2d3");
        CHECK(capture != MOVE_NONE && cpos.is_legal(capture));
        int chist[SQUARE_NB][SQUARE_NB]{};
        MovePickerWorkspace ws;
        MovePicker picker(ws, cpos, MovePicker::Mode::All, MOVE_NONE, MOVE_NONE, MOVE_NONE, chist,
                          capture);
        const std::vector<Move> order = collect(picker);
        CHECK(!order.empty());
        CHECK(order[0] == capture);
        CHECK(std::count(order.begin(), order.end(), capture) == 1);
    }

    // Continuation history: оценка тихого хода = history + cont1 + cont2 по
    // ключу (тип фигуры*64 + to); при равенстве сохраняется индекс генерации.
    {
        int chist[SQUARE_NB][SQUARE_NB]{};
        int cont1[kContKeyCount]{};
        int cont2[kContKeyCount]{};
        const auto key_of = [&](Move m) {
            return int(type_of(pos.piece_on(from_sq(m)))) * SQUARE_NB + to_sq(m);
        };
        chist[from_sq(e1d1)][to_sq(e1d1)] = 250;
        cont1[key_of(e2e3)] = 100;
        cont1[key_of(e1f1)] = 300;
        cont2[key_of(e1f1)] = 200;
        cont2[key_of(e2e4)] = -50;
        auto score_of = [&](Move m) {
            return chist[from_sq(m)][to_sq(m)] + cont1[key_of(m)] + cont2[key_of(m)];
        };
        MoveList quiet_gen;
        generate_pseudo_legal_quiet(pos, quiet_gen);
        std::vector<Move> expected;
        for (int i = 0; i < quiet_gen.size; ++i) {
            expected.push_back(quiet_gen.moves[i]);
        }
        std::stable_sort(expected.begin(), expected.end(),
                         [&](Move a, Move b) { return score_of(a) > score_of(b); });
        MovePickerWorkspace ws;
        MovePicker picker(ws, pos, MovePicker::Mode::All, MOVE_NONE, MOVE_NONE, MOVE_NONE, chist,
                          MOVE_NONE, cont1, cont2);
        const std::vector<Move> order = collect(picker);
        CHECK(order == expected);
        CHECK(order.size() == 6);
        CHECK(order[0] == e1f1);
        CHECK(order[1] == e1d1);
        CHECK(order[2] == e2e3);
        CHECK(order[5] == e2e4);
        // Повторный прогон детерминирован.
        MovePickerWorkspace ws2;
        MovePicker picker2(ws2, pos, MovePicker::Mode::All, MOVE_NONE, MOVE_NONE, MOVE_NONE, chist,
                           MOVE_NONE, cont1, cont2);
        CHECK(collect(picker2) == order);
    }

    // CapturesOnly не трогает тихие стадии: countermove и continuation
    // history не меняют выдачу тактических ходов (и не добавляют тихие).
    {
        Position cpos;
        CHECK(cpos.set("4k3/8/8/8/8/3p4/4P3/4K3 w - - 0 1"));
        const Move capture = cpos.move_from_uci("e2d3");
        const Move quiet_cm = cpos.move_from_uci("e1d1");
        CHECK(capture != MOVE_NONE && quiet_cm != MOVE_NONE);
        CHECK(cpos.is_legal(capture) && cpos.is_legal(quiet_cm));
        int chist[SQUARE_NB][SQUARE_NB]{};
        int cont1[kContKeyCount]{};
        int cont2[kContKeyCount]{};
        for (int i = 0; i < kContKeyCount; ++i) {
            cont1[i] = 1000;
            cont2[i] = 1000;
        }
        MovePickerWorkspace ws_plain;
        MovePicker plain(ws_plain, cpos, MovePicker::Mode::CapturesOnly, MOVE_NONE, MOVE_NONE,
                         MOVE_NONE, chist);
        const std::vector<Move> plain_order = collect(plain);
        MovePickerWorkspace ws_extra;
        MovePicker extra(ws_extra, cpos, MovePicker::Mode::CapturesOnly, MOVE_NONE, MOVE_NONE,
                         MOVE_NONE, chist, quiet_cm, cont1, cont2);
        const std::vector<Move> extra_order = collect(extra);
        CHECK(extra_order == plain_order);
        CHECK(!plain_order.empty());
        CHECK(std::count(extra_order.begin(), extra_order.end(), quiet_cm) == 0);
        CHECK(extra_order[0] == capture);
        for (Move m : extra_order) {
            CHECK(move_flag(m) == PROMOTION || move_flag(m) == EN_PASSANT ||
                  cpos.piece_on(to_sq(m)) != NO_PIECE);
        }
    }

    // Без тактических ходов CapturesOnly пуст даже при заданных countermove
    // и continuation history.
    {
        int chist[SQUARE_NB][SQUARE_NB]{};
        int cont1[kContKeyCount]{};
        int cont2[kContKeyCount]{};
        MovePickerWorkspace ws;
        MovePicker picker(ws, pos, MovePicker::Mode::CapturesOnly, MOVE_NONE, MOVE_NONE, MOVE_NONE,
                          chist, e2e3, cont1, cont2);
        CHECK(collect(picker).empty());
    }
}

void test_known_draw_pv() {
    // Инвариант pv[0] == bestmove на нетерминальном известном ничейном
    // корне (26-й цикл): negamax возвращает 0 до заполнения PV, поэтому
    // info обязан подставить fallback-ход result.best в PV. Мутант без
    // этого fallback эмитит пустой PV при реальном bestmove.
    const auto count_legal = [](Position& p) {
        MoveList list;
        generate_pseudo_legal(p, list);
        int n = 0;
        for (int i = 0; i < list.size; ++i) {
            if (p.is_legal(list.moves[i])) {
                ++n;
            }
        }
        return n;
    };
    const char* draw_fens[] = {
        "4k3/8/8/8/8/8/8/4K2R w - - 100 1", // rule50 >= 100
        "8/8/4k3/8/8/4K3/8/8 w - - 0 1",    // KvK, недостаточный материал
        "8/8/4k3/8/8/4K3/8/5B2 w - - 0 1",  // KB vs K, недостаточный материал
    };
    for (const char* fen : draw_fens) {
        Position p;
        CHECK(p.set(fen));
        CHECK(count_legal(p) >= 2);
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 1;
        std::atomic<bool> stop{false};
        int info_count = 0;
        SearchInfo last;
        bool got_info = false;
        const SearchResult res = search(p, limits, stop, tt, [&](const SearchInfo& info) {
            last = info;
            got_info = true;
            ++info_count;
        });
        CHECK(got_info);
        CHECK(info_count == 1);
        CHECK(res.best != MOVE_NONE);
        CHECK(p.is_legal(res.best));
        CHECK(res.score == 0);
        CHECK(res.depth == 1);
        CHECK(last.depth == 1);
        CHECK(!last.pv.empty());
        if (!last.pv.empty()) {
            CHECK(last.pv.size() == 1);
            CHECK(last.pv[0] == res.best);
            CHECK(p.is_legal(last.pv[0]));
        }
    }
    // Известная ничья + searchmoves: PV обязан быть разрешённым ходом.
    {
        Position p;
        CHECK(p.set("4k3/8/8/8/8/8/8/4K2R w - - 100 1"));
        const Move h1h2 = p.move_from_uci("h1h2");
        const Move e1d1 = p.move_from_uci("e1d1");
        CHECK(h1h2 != MOVE_NONE && p.is_legal(h1h2));
        CHECK(e1d1 != MOVE_NONE && p.is_legal(e1d1));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 1;
        limits.searchmoves = {h1h2, e1d1};
        std::atomic<bool> stop{false};
        SearchInfo last;
        bool got_info = false;
        const SearchResult res = search(p, limits, stop, tt, [&](const SearchInfo& info) {
            last = info;
            got_info = true;
        });
        CHECK(got_info);
        CHECK(res.best == h1h2 || res.best == e1d1);
        CHECK(!last.pv.empty());
        if (!last.pv.empty()) {
            CHECK(last.pv[0] == res.best);
            CHECK(p.is_legal(last.pv[0]));
        }
    }
    // Терминальный корень (мат/пат): PV пуст, best == MOVE_NONE —
    // фейковый PV добавлять нельзя.
    for (const char* fen : {"7k/6Q1/6K1/8/8/8/8/8 b - - 0 1", "7k/5Q2/6K1/8/8/8/8/8 b - - 0 1"}) {
        Position p;
        CHECK(p.set(fen));
        CHECK(count_legal(p) == 0);
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 1;
        std::atomic<bool> stop{false};
        int info_count = 0;
        SearchInfo last;
        bool got_info = false;
        const SearchResult res = search(p, limits, stop, tt, [&](const SearchInfo& info) {
            last = info;
            got_info = true;
            ++info_count;
        });
        CHECK(got_info);
        CHECK(info_count == 1);
        CHECK(res.best == MOVE_NONE);
        CHECK(last.pv.empty());
    }
    // searchmoves без единого разрешённого легального хода
    // (root_no_allowed): fallback MOVE_NONE, PV не должен становиться
    // фейковым.
    {
        Position p;
        CHECK(p.set("4k3/8/8/8/8/8/4r3/4K3 w - - 0 1"));
        const Move bad = p.move_from_uci("e1e3");
        CHECK(bad != MOVE_NONE);
        CHECK(!p.is_legal(bad));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 1;
        limits.searchmoves = {bad};
        std::atomic<bool> stop{false};
        SearchInfo last;
        bool got_info = false;
        const SearchResult res = search(p, limits, stop, tt, [&](const SearchInfo& info) {
            last = info;
            got_info = true;
        });
        CHECK(got_info);
        CHECK(res.best == MOVE_NONE);
        CHECK(res.score == 0);
        CHECK(last.pv.empty());
    }
    // Одиночный ход: PV уже содержит ход, оценка настоящая (depth 1).
    {
        Position p;
        CHECK(p.set("7k/8/8/8/8/8/6q1/7K w - - 0 1"));
        const Move expected = p.move_from_uci("h1g2");
        CHECK(expected != MOVE_NONE && p.is_legal(expected));
        CHECK(count_legal(p) == 1);
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 1;
        std::atomic<bool> stop{false};
        SearchInfo last;
        bool got_info = false;
        const SearchResult res = search(p, limits, stop, tt, [&](const SearchInfo& info) {
            last = info;
            got_info = true;
        });
        CHECK(got_info);
        CHECK(res.best == expected);
        CHECK(res.nodes > 0);
        CHECK(last.pv.size() == 1 && last.pv[0] == expected);
    }
}

void test_search() {
    Position pos;
    TranspositionTable tt(1);
    CHECK(pos.set(START_FEN));
    CHECK(evaluate(pos) == 10);
    CHECK(pos.set("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR b KQkq - 0 1"));
    CHECK(evaluate(pos) == 10); // tempo для стороны, которая ходит

    // Ориентация таблиц: пешка на 7-й линии должна цениться выше, чем на 2-й.
    CHECK(pos.set("4k3/8/8/8/8/8/P7/4K3 w - - 0 1"));
    const int pawn_a2 = evaluate(pos);
    CHECK(pos.set("4k3/P7/8/8/8/8/8/4K3 w - - 0 1"));
    const int pawn_a7 = evaluate(pos);
    CHECK(pawn_a7 > pawn_a2 + 50);

    // Смена стороны хода на той же доске: разница только в tempo.
    CHECK(pos.set("r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1"));
    const int kiwipete_w = evaluate(pos);
    CHECK(pos.set("r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R b KQkq - 0 1"));
    const int kiwipete_b = evaluate(pos);
    CHECK(kiwipete_w + kiwipete_b == 20);

    CHECK(pos.set(START_FEN));
    SearchLimits limits;
    limits.depth = 3;
    std::atomic<bool> stop{false};
    const SearchResult opening = search(pos, limits, stop, tt);
    CHECK(opening.best != MOVE_NONE);
    CHECK(opening.nodes > 0);
    CHECK(pos.is_legal(opening.best));

    // Мат в один: Qb8#.
    CHECK(pos.set("7k/8/6K1/8/8/8/8/1Q6 w - - 0 1"));
    limits.depth = 2;
    const SearchResult mate = search(pos, limits, stop, tt);
    CHECK(mate.best == make_move(SQ_B1, SQ_B8));
    CHECK(mate.score > 30000);

    // Ранний выход после найденного мата (25-й цикл): при limits.depth=6
    // (не infinite) поиск обязан остановиться на фактической глубине мата.
    // Мутант с удалённым break в run() доходит до глубины 6 и эмитит лишние
    // info-строки — его ловят точные depth/info_count.
    {
        // Мат в 1: Qb8#.
        CHECK(pos.set("7k/8/6K1/8/8/8/8/1Q6 w - - 0 1"));
        TranspositionTable tt_mate1(1);
        SearchLimits mate1_limits;
        mate1_limits.depth = 6;
        std::atomic<bool> mate1_stop{false};
        int mate1_info = 0;
        const SearchResult mate1 = search(pos, mate1_limits, mate1_stop, tt_mate1,
                                          [&](const SearchInfo&) { ++mate1_info; });
        CHECK(mate1.best == make_move(SQ_B1, SQ_B8));
        CHECK(mate1.score > 30000);
        CHECK(mate1.depth == 1);
        CHECK(mate1_info == 1);

        // Мат в 2 (K+Q vs K): глубина 2/score 30997 при лимите 6.
        CHECK(pos.set("1k6/8/2K5/8/8/7Q/8/8 w - - 0 1"));
        TranspositionTable tt_mate2(1);
        SearchLimits mate2_limits;
        mate2_limits.depth = 6;
        std::atomic<bool> mate2_stop{false};
        int mate2_info = 0;
        const SearchResult mate2 = search(pos, mate2_limits, mate2_stop, tt_mate2,
                                          [&](const SearchInfo&) { ++mate2_info; });
        CHECK(mate2.score == 30997);
        CHECK(mate2.score > 30000);
        CHECK(mate2.depth == 2);
        CHECK(mate2_info == 2);
        CHECK(mate2.best != MOVE_NONE && pos.is_legal(mate2.best));
    }

    // Мат имеет приоритет над 50-ходовой ничьей (rule50=99 -> 100 после Qb8#).
    CHECK(pos.set("7k/8/6K1/8/8/8/8/1Q6 w - - 99 1"));
    for (const int mate_depth : {1, 2}) {
        TranspositionTable tt_mate(1);
        SearchLimits mate_limits;
        mate_limits.depth = mate_depth;
        std::atomic<bool> mate_stop{false};
        const SearchResult fifty_mate = search(pos, mate_limits, mate_stop, tt_mate);
        CHECK(fifty_mate.best == make_move(SQ_B1, SQ_B8));
        CHECK(fifty_mate.score > 30000);
    }

    // Уже заматованная позиция при rule50 >= 100 — мат, а не ничья.
    CHECK(pos.set("7k/6Q1/6K1/8/8/8/8/8 b - - 100 1"));
    {
        TranspositionTable tt_mated(1);
        SearchLimits mated_limits;
        mated_limits.depth = 2;
        std::atomic<bool> mated_stop{false};
        const SearchResult mated = search(pos, mated_limits, mated_stop, tt_mated);
        CHECK(mated.best == MOVE_NONE);
        CHECK(mated.score < -30000);
    }

    // Пат при rule50 >= 100 остаётся ничьей 0.
    CHECK(pos.set("7k/5Q2/6K1/8/8/8/8/8 b - - 100 1"));
    {
        TranspositionTable tt_stale100(1);
        SearchLimits stale_limits;
        stale_limits.depth = 1;
        std::atomic<bool> stale_stop{false};
        const SearchResult stale100 = search(pos, stale_limits, stale_stop, tt_stale100);
        CHECK(stale100.best == MOVE_NONE);
        CHECK(stale100.score == 0);
    }

    // Пат: ходов нет, оценка 0.
    CHECK(pos.set("7k/5Q2/6K1/8/8/8/8/8 b - - 0 1"));
    const SearchResult stalemate = search(pos, limits, stop, tt);
    CHECK(stalemate.best == MOVE_NONE);
    CHECK(stalemate.score == 0);

    // S3: пат на листе qsearch обязан оцениваться в 0, а не в stand-pat
    // материала (единственный ход e4c6 приводит к пату чёрных).
    CHECK(pos.set("k6b/pnp3p1/N5P1/8/4B3/8/8/K7 w - - 0 1"));
    {
        TranspositionTable tt_stale_leaf(1);
        SearchLimits stale_leaf_limits;
        stale_leaf_limits.depth = 1;
        std::atomic<bool> stale_leaf_stop{false};
        const SearchResult stale_leaf =
            search(pos, stale_leaf_limits, stale_leaf_stop, tt_stale_leaf);
        CHECK(stale_leaf.best == pos.move_from_uci("e4c6"));
        CHECK(stale_leaf.score == 0);
    }
    CHECK(pos.set("k6b/pnp3p1/N1B3P1/8/8/8/8/K7 b - - 0 1"));
    {
        TranspositionTable tt_stale_root(1);
        SearchLimits stale_root_limits;
        stale_root_limits.depth = 1;
        std::atomic<bool> stale_root_stop{false};
        const SearchResult stale_root =
            search(pos, stale_root_limits, stale_root_stop, tt_stale_root);
        CHECK(stale_root.best == MOVE_NONE);
        CHECK(stale_root.score == 0);
    }

    // Заранее взведённый stop: поиск обязан вернуть легальный ход, а не 0.
    CHECK(pos.set(START_FEN));
    std::atomic<bool> already_stopped{true};
    const SearchResult stopped = search(pos, limits, already_stopped, tt);
    CHECK(stopped.best != MOVE_NONE);
    CHECK(pos.is_legal(stopped.best));

    // 50-ходовое правило и недостаточный материал — ничья.
    CHECK(pos.set("7k/8/8/8/8/8/8/KQ6 w - - 100 1"));
    const SearchResult fifty = search(pos, limits, stop, tt);
    CHECK(fifty.score == 0);
    // На rule50=99 без мата за один ход любая тихая попытка упирается в
    // 50-ходовую ничью (NMP-гард rule50 и draw_kind).
    CHECK(pos.set("k7/8/2K5/8/8/8/8/7Q w - - 99 1"));
    {
        TranspositionTable tt_rule99(1);
        SearchLimits rule99_limits;
        rule99_limits.depth = 3;
        std::atomic<bool> rule99_stop{false};
        const SearchResult rule99 = search(pos, rule99_limits, rule99_stop, tt_rule99);
        CHECK(rule99.score == 0);
        CHECK(rule99.best != MOVE_NONE);
        CHECK(pos.is_legal(rule99.best));
    }
    CHECK(pos.set("7k/8/8/8/8/8/8/K6K w - - 0 1") == false); // два белых короля
    CHECK(pos.set("7k/8/8/8/8/8/8/K7 w - - 0 1"));
    const SearchResult bare = search(pos, limits, stop, tt);
    CHECK(bare.score == 0);
    // Один слон/конь без пешек и тяжёлых фигур — недостаточный материал.
    CHECK(pos.set("8/8/4k3/8/8/4K3/8/5B2 w - - 0 1"));
    {
        TranspositionTable tt_bishop(1);
        SearchLimits bishop_limits;
        bishop_limits.depth = 2;
        std::atomic<bool> bishop_stop{false};
        const SearchResult bishop_only = search(pos, bishop_limits, bishop_stop, tt_bishop);
        CHECK(bishop_only.score == 0);
        CHECK(bishop_only.best != MOVE_NONE);
    }

    // Регрессия 12-го цикла: три одноцветных слона (b1/d1/f1 — один
    // цветовой комплекс) без пешек/ладей/ферзей/коней — недостаточный
    // материал, ничья 0, а не +1033 по материальной оценке.
    CHECK(pos.set("8/8/4k3/8/8/4K3/8/1B1B1B2 w - - 0 1"));
    {
        TranspositionTable tt_three_bishops(1);
        SearchLimits three_limits;
        three_limits.depth = 3;
        std::atomic<bool> three_stop{false};
        const SearchResult three_bishops = search(pos, three_limits, three_stop, tt_three_bishops);
        CHECK(three_bishops.score == 0);
        CHECK(three_bishops.best != MOVE_NONE);
        CHECK(pos.is_legal(three_bishops.best));
        // Положительный случай: два слона разных цветов (b1 и c1) —
        // материал достаточен для мата, поиск не считает это ничьей.
        CHECK(pos.set("8/8/4k3/8/8/4K3/8/1BB5 w - - 0 1"));
        TranspositionTable tt_two_bishops(1);
        const SearchResult two_bishops = search(pos, three_limits, three_stop, tt_two_bishops);
        CHECK(two_bishops.score != 0);
        CHECK(two_bishops.best != MOVE_NONE);
        CHECK(pos.is_legal(two_bishops.best));
    }

    // S2: историческое повторение на корне не обрывает поиск (ply==0 не
    // считает повторение ничьей), но повторения глубже корня ловятся.
    CHECK(pos.set(START_FEN));
    for (const char* move : {"g1f3", "g8f6", "f3g1", "f6g8"}) {
        const Move m = pos.move_from_uci(move);
        CHECK(m != MOVE_NONE);
        CHECK(pos.is_legal(m));
        pos.make_move(m);
    }
    {
        TranspositionTable tt_rep_root(1);
        SearchLimits rep_root_limits;
        rep_root_limits.depth = 4;
        std::atomic<bool> rep_root_stop{false};
        SearchInfo last_info;
        bool got_info = false;
        const SearchResult repetition =
            search(pos, rep_root_limits, rep_root_stop, tt_rep_root, [&](const SearchInfo& info) {
                last_info = info;
                got_info = true;
            });
        CHECK(repetition.score != 0);
        CHECK(repetition.best != MOVE_NONE);
        CHECK(repetition.best != pos.move_from_uci("a2a3"));
        CHECK(pos.is_legal(repetition.best));
        CHECK(got_info);
        CHECK(!last_info.pv.empty());
    }

    // Регрессия P3-ревью: TT не должен переиспользовать оценку из другого
    // контекста 50-ходового правила.
    {
        TranspositionTable tt_rule(1);
        SearchLimits lim;
        lim.depth = 4;
        std::atomic<bool> st{false};
        CHECK(pos.set("7k/8/8/8/8/8/8/KQ6 w - - 0 1"));
        const SearchResult warm = search(pos, lim, st, tt_rule);
        CHECK(warm.score > 0);
        CHECK(pos.set("7k/8/8/8/8/8/8/KQ6 w - - 98 1"));
        const SearchResult warm98 = search(pos, lim, st, tt_rule);
        CHECK(warm98.score == 0);
        tt_rule.clear();
        const SearchResult fresh98 = search(pos, lim, st, tt_rule);
        CHECK(fresh98.score == 0);
    }

    // Регрессия 7-го цикла: hist + depth*depth в int переполнялся при
    // неограниченной глубине (depth > ~46337). Позиция с rule50=98 быстро
    // доходит до огромной глубины из-за 50-ходового правила, старый код
    // падал под UBSan. С 12-го цикла глубина итераций явно зажата
    // kMaxSearchDepth (128): глубина 50000 не выполняется, поиск обязан
    // завершиться на капе легальным ходом и счётом 0.
    {
        Position deep_pos;
        CHECK(deep_pos.set("7k/8/8/8/8/8/8/KQ6 w - - 98 1"));
        TranspositionTable tt_deep(1);
        SearchLimits deep_limits;
        deep_limits.depth = 50000;
        std::atomic<bool> deep_stop{false};
        const SearchResult deep = search(deep_pos, deep_limits, deep_stop, tt_deep);
        CHECK(deep.depth == kMaxSearchDepth);
        CHECK(deep.score == 0);
        CHECK(deep.best != MOVE_NONE);
        CHECK(deep_pos.is_legal(deep.best));
    }

    // Регрессия 11-го цикла + кап 12-го: глубина kMaxSearchDepth+10 без
    // callback-stop обязана вернуться ровно с капа — если кап убрать,
    // вернётся 138 (быстрый discriminating тест на той же позиции
    // rule50=98 KQ vs K, где итерации дёшевы из-за 50-ходового правила).
    // Вход INT_MAX теперь тоже принимается без UB/зависания и без
    // callback: кап выполняет 128 итераций и возвращает depth==кап.
    {
        Position max_pos;
        CHECK(max_pos.set("7k/8/8/8/8/8/8/KQ6 w - - 98 1"));

        TranspositionTable tt_over(1);
        SearchLimits over_limits;
        over_limits.depth = kMaxSearchDepth + 10;
        std::atomic<bool> over_stop{false};
        const SearchResult over_res = search(max_pos, over_limits, over_stop, tt_over);
        CHECK(over_res.depth == kMaxSearchDepth);
        CHECK(over_res.score == 0);
        CHECK(over_res.best != MOVE_NONE);
        CHECK(max_pos.is_legal(over_res.best));

        CHECK(max_pos.set("7k/8/8/8/8/8/8/KQ6 w - - 98 1"));
        TranspositionTable tt_max(1);
        SearchLimits max_limits;
        max_limits.depth = INT_MAX;
        std::atomic<bool> max_stop{false};
        const SearchResult max_res = search(max_pos, max_limits, max_stop, tt_max);
        CHECK(max_res.depth == kMaxSearchDepth);
        CHECK(max_res.score == 0);
        CHECK(max_res.best != MOVE_NONE);
        CHECK(max_pos.is_legal(max_res.best));
    }

    // Повторение не должно оставлять в TT ложную нулевую оценку.
    {
        TranspositionTable tt_rep(1);
        SearchLimits lim;
        lim.depth = 3;
        std::atomic<bool> st{false};
        CHECK(pos.set(START_FEN));
        for (const char* move : {"g1f3", "g8f6", "f3g1", "f6g8"}) {
            const Move m = pos.move_from_uci(move);
            CHECK(m != MOVE_NONE && pos.is_legal(m));
            pos.make_move(m);
        }
        const SearchResult rep = search(pos, lim, st, tt_rep);
        CHECK(rep.score != 0); // на корне повторение не ничья
        CHECK(rep.best != MOVE_NONE);
        // Результат корня зависит от истории повторений — в TT он не пишется.
        CHECK(tt_rep.probe(pos.key()) == nullptr);
        CHECK(pos.set(START_FEN));
        const SearchResult normal = search(pos, lim, st, tt_rep);
        CHECK(normal.score != 0);
        CHECK(normal.best != MOVE_NONE);
    }

    // Лимит узлов соблюдается строго, ход остаётся легальным.
    for (const int node_limit : {1, 2, 3, 7, 28, 100, 257, 1000}) {
        Position cpos;
        CHECK(cpos.set(START_FEN));
        TranspositionTable tt_nodes(1);
        SearchLimits lim;
        lim.depth = 10;
        lim.nodes = node_limit;
        std::atomic<bool> st{false};
        const SearchResult res = search(cpos, lim, st, tt_nodes);
        CHECK(res.nodes <= static_cast<std::uint64_t>(node_limit));
        CHECK(res.best != MOVE_NONE);
        CHECK(cpos.is_legal(res.best));
        CHECK(cpos.fen() == std::string(START_FEN));
    }

    // PV из info: все ходы легальны, в т.ч. при прогретом TT.
    {
        Position pv_pos;
        CHECK(pv_pos.set(START_FEN));
        TranspositionTable tt_pv(1);
        SearchLimits lim;
        lim.depth = 4;
        std::atomic<bool> st{false};
        for (int run = 0; run < 2; ++run) {
            SearchInfo last;
            bool got_info = false;
            const SearchResult res = search(pv_pos, lim, st, tt_pv, [&](const SearchInfo& info) {
                last = info;
                got_info = true;
            });
            CHECK(res.best != MOVE_NONE);
            CHECK(got_info);
            CHECK(last.pv.size() >= 2);
            Position walk = pv_pos;
            for (const Move m : last.pv) {
                CHECK(walk.is_legal(m));
                walk.make_move(m);
            }
        }
    }

    // U2: при limits.nodes > 0 и depth == 0 max_depth не ограничен 6.
    {
        Position nodes_pos;
        CHECK(nodes_pos.set(START_FEN));
        TranspositionTable tt_nodes_depth(1);
        SearchLimits node_depth_limits;
        node_depth_limits.depth = 0;
        node_depth_limits.nodes = 200000;
        std::atomic<bool> node_depth_stop{false};
        const SearchResult node_depth =
            search(nodes_pos, node_depth_limits, node_depth_stop, tt_nodes_depth);
        CHECK(node_depth.depth > 6);
        CHECK(node_depth.nodes <= 200000);
        CHECK(node_depth.best != MOVE_NONE);
        CHECK(nodes_pos.is_legal(node_depth.best));
    }

    // U8: явные movetime/soft/hard действуют и в infinite, как depth/nodes;
    // без явных временных лимитов infinite ограничивает только внешний stop.
    {
        // Без явных лимитов (movetime/soft/hard == -1, depth/nodes == 0)
        // поиск идёт до callback-stop на глубине >= 2.
        Position inf_pos;
        CHECK(inf_pos.set(START_FEN));
        TranspositionTable tt_inf(1);
        SearchLimits inf_limits;
        inf_limits.infinite = true;
        inf_limits.depth = 0;
        inf_limits.nodes = 0;
        inf_limits.movetime = -1;
        inf_limits.soft_time = -1;
        inf_limits.hard_time = -1;
        std::atomic<bool> inf_stop{false};
        int last_depth = 0;
        const SearchResult inf =
            search(inf_pos, inf_limits, inf_stop, tt_inf, [&](const SearchInfo& info) {
                last_depth = info.depth;
                if (info.depth >= 2) {
                    inf_stop.store(true);
                }
            });
        CHECK(inf.depth >= 2);
        CHECK(last_depth >= 2);
        CHECK(inf.nodes > 1);
        CHECK(inf.best != MOVE_NONE);
        CHECK(inf_pos.is_legal(inf.best));
    }
    {
        // Явный movetime=0 в infinite завершается сразу, без углубления
        // (fallback-ход), а не ждёт внешнего stop. Дедлайн уже прошёл до
        // первой итерации: check_limits() в начале цикла глубины сразу
        // останавливает поиск, поэтому info не эмитится вовсе. Мутант без
        // этой пред-итерационной проверки успевает глубину 1 и info —
        // его ловит именно info_count == 0 (проверено дифференциальной
        // копией: без проверки depth=4/nodes=1024/info=4).
        Position inf_mt_pos;
        CHECK(inf_mt_pos.set(START_FEN));
        TranspositionTable tt_inf_mt(1);
        SearchLimits inf_mt_limits;
        inf_mt_limits.infinite = true;
        inf_mt_limits.movetime = 0;
        std::atomic<bool> inf_mt_stop{false};
        int inf_mt_info_count = 0;
        const SearchResult inf_mt = search(inf_mt_pos, inf_mt_limits, inf_mt_stop, tt_inf_mt,
                                           [&](const SearchInfo&) { ++inf_mt_info_count; });
        CHECK(inf_mt.depth <= 1);
        CHECK(inf_mt_info_count == 0);
        CHECK(inf_mt.best != MOVE_NONE);
        CHECK(inf_mt_pos.is_legal(inf_mt.best));

        // Аналогично явные soft/hard=0 в infinite завершаются сразу:
        // тот же истёкший дедлайн до первой итерации, info нет.
        TranspositionTable tt_inf_tm(1);
        SearchLimits inf_tm_limits;
        inf_tm_limits.infinite = true;
        inf_tm_limits.soft_time = 0;
        inf_tm_limits.hard_time = 0;
        std::atomic<bool> inf_tm_stop{false};
        int inf_tm_info_count = 0;
        const SearchResult inf_tm = search(inf_mt_pos, inf_tm_limits, inf_tm_stop, tt_inf_tm,
                                           [&](const SearchInfo&) { ++inf_tm_info_count; });
        CHECK(inf_tm.depth <= 1);
        CHECK(inf_tm_info_count == 0);
        CHECK(inf_tm.best != MOVE_NONE);
        CHECK(inf_mt_pos.is_legal(inf_tm.best));
    }
    {
        // Явный depth=1 в infinite останавливается на глубине <= 1.
        Position inf_depth_pos;
        CHECK(inf_depth_pos.set(START_FEN));
        TranspositionTable tt_inf_depth(1);
        SearchLimits inf_depth_limits;
        inf_depth_limits.infinite = true;
        inf_depth_limits.depth = 1;
        std::atomic<bool> inf_depth_stop{false};
        int max_depth = 0;
        bool got_depth_info = false;
        const SearchResult inf_depth = search(inf_depth_pos, inf_depth_limits, inf_depth_stop,
                                              tt_inf_depth, [&](const SearchInfo& info) {
                                                  got_depth_info = true;
                                                  if (info.depth > max_depth) {
                                                      max_depth = info.depth;
                                                  }
                                              });
        CHECK(inf_depth.depth <= 1);
        CHECK(got_depth_info);
        CHECK(max_depth <= 1);
        CHECK(inf_depth.best != MOVE_NONE);
        CHECK(inf_depth_pos.is_legal(inf_depth.best));
    }
    {
        // Явный nodes в infinite не превышается. При nodes=1 поиск может
        // завершиться до первой итерации на fallback-ходе, поэтому depth
        // не проверяем.
        for (const long long node_limit : {1LL, 100LL}) {
            Position inf_nodes_pos;
            CHECK(inf_nodes_pos.set(START_FEN));
            TranspositionTable tt_inf_nodes(1);
            SearchLimits inf_nodes_limits;
            inf_nodes_limits.infinite = true;
            inf_nodes_limits.nodes = node_limit;
            std::atomic<bool> inf_nodes_stop{false};
            const SearchResult inf_nodes =
                search(inf_nodes_pos, inf_nodes_limits, inf_nodes_stop, tt_inf_nodes);
            CHECK(inf_nodes.nodes <= static_cast<std::uint64_t>(node_limit));
            CHECK(inf_nodes.best != MOVE_NONE);
            CHECK(inf_nodes_pos.is_legal(inf_nodes.best));
        }
    }

    // Регрессия 3-го цикла: корневая ничья обязана считаться узлом и
    // подчиняться лимиту узлов, иначе поиск до огромной глубины не
    // останавливался (nodes 0, bestmove не приходил).
    {
        Position kvk;
        CHECK(kvk.set("8/8/4k3/8/8/4K3/8/8 w - - 0 1"));
        TranspositionTable tt_kvk(1);
        SearchLimits kvk_limits;
        kvk_limits.depth = 100000000;
        kvk_limits.nodes = 1;
        std::atomic<bool> kvk_stop{false};
        int kvk_info_count = 0;
        const SearchResult kvk_res =
            search(kvk, kvk_limits, kvk_stop, tt_kvk, [&](const SearchInfo&) { ++kvk_info_count; });
        CHECK(kvk_res.nodes == 1);
        CHECK(kvk_res.score == 0);
        CHECK(kvk_res.best != MOVE_NONE);
        CHECK(kvk.is_legal(kvk_res.best));
        CHECK(kvk_info_count == 1);
    }

    // searchmoves: корень ищет только разрешённые ходы.
    {
        Position sm_pos;
        CHECK(sm_pos.set(START_FEN));
        const Move e2e4 = sm_pos.move_from_uci("e2e4");
        const Move d2d4 = sm_pos.move_from_uci("d2d4");
        CHECK(e2e4 != MOVE_NONE && sm_pos.is_legal(e2e4));
        CHECK(d2d4 != MOVE_NONE && sm_pos.is_legal(d2d4));
        {
            TranspositionTable tt_sm1(1);
            SearchLimits sm1_limits;
            sm1_limits.depth = 1;
            sm1_limits.searchmoves = {e2e4};
            std::atomic<bool> sm1_stop{false};
            const SearchResult sm1 = search(sm_pos, sm1_limits, sm1_stop, tt_sm1);
            CHECK(sm1.best == e2e4);
            CHECK(sm_pos.is_legal(sm1.best));
        }
        {
            TranspositionTable tt_sm2(1);
            SearchLimits sm2_limits;
            sm2_limits.depth = 1;
            sm2_limits.searchmoves = {e2e4, d2d4};
            std::atomic<bool> sm2_stop{false};
            const SearchResult sm2 = search(sm_pos, sm2_limits, sm2_stop, tt_sm2);
            CHECK(sm2.best == e2e4 || sm2.best == d2d4);
            CHECK(sm_pos.is_legal(sm2.best));
        }
        {
            // Глубже одной итерации корень по-прежнему ограничен списком.
            TranspositionTable tt_sm3(1);
            SearchLimits sm3_limits;
            sm3_limits.depth = 3;
            sm3_limits.searchmoves = {e2e4, d2d4};
            std::atomic<bool> sm3_stop{false};
            const SearchResult sm3 = search(sm_pos, sm3_limits, sm3_stop, tt_sm3);
            CHECK(sm3.best == e2e4 || sm3.best == d2d4);
            CHECK(sm_pos.is_legal(sm3.best));
        }
    }

    // searchmoves + TT: корневая запись хранит оценку подмножества ходов
    // и не должна попадать в TT (иначе загрязнит не-корневые узлы).
    {
        Position tt_sm_pos;
        CHECK(tt_sm_pos.set("4k3/8/8/8/3Q4/8/1p6/n3K3 w - - 0 1"));
        const Move e1e2 = tt_sm_pos.move_from_uci("e1e2");
        CHECK(e1e2 != MOVE_NONE && tt_sm_pos.is_legal(e1e2));
        // Минимум два разрешённых хода: при одном разрешённом ход
        // ограничивается одной итерацией depth 1 и тест пройдёт даже при
        // снятом guard записи корня в TT.
        const Move d4b2 = tt_sm_pos.move_from_uci("d4b2");
        CHECK(d4b2 != MOVE_NONE && tt_sm_pos.is_legal(d4b2));
        {
            TranspositionTable tt_sm_root(1);
            SearchLimits sm_root_limits;
            sm_root_limits.depth = 3;
            sm_root_limits.searchmoves = {e1e2, d4b2};
            std::atomic<bool> sm_root_stop{false};
            const SearchResult sm_root =
                search(tt_sm_pos, sm_root_limits, sm_root_stop, tt_sm_root);
            CHECK(sm_root.best == e1e2 || sm_root.best == d4b2);
            CHECK(sm_root.best != MOVE_NONE && tt_sm_pos.is_legal(sm_root.best));
            CHECK(tt_sm_root.probe(tt_sm_pos.key()) == nullptr);
        }
        {
            // Контроль: без searchmoves корневая запись пишется как раньше.
            TranspositionTable tt_plain_root(1);
            SearchLimits plain_root_limits;
            plain_root_limits.depth = 1;
            std::atomic<bool> plain_root_stop{false};
            const SearchResult plain_root =
                search(tt_sm_pos, plain_root_limits, plain_root_stop, tt_plain_root);
            CHECK(plain_root.best != MOVE_NONE && tt_sm_pos.is_legal(plain_root.best));
            CHECK(tt_plain_root.probe(tt_sm_pos.key()) != nullptr);
        }
    }

    // searchmoves + рокировка: fallback обязан проверять полную легальность
    // (mover_king_safe не ловит битую транзитную клетку f1).
    {
        Position illegal_castle;
        CHECK(illegal_castle.set("4k3/8/8/8/8/8/5r2/R3K2R w KQ - 0 1"));
        const Move bad_oo = illegal_castle.move_from_uci("e1g1");
        CHECK(bad_oo != MOVE_NONE && move_flag(bad_oo) == CASTLING);
        CHECK(!illegal_castle.is_legal(bad_oo));
        {
            TranspositionTable tt_bad_castle(1);
            SearchLimits bad_castle_limits;
            bad_castle_limits.depth = 1;
            bad_castle_limits.searchmoves = {bad_oo};
            std::atomic<bool> bad_castle_stop{false};
            const SearchResult bad_castle =
                search(illegal_castle, bad_castle_limits, bad_castle_stop, tt_bad_castle);
            CHECK(bad_castle.best != bad_oo);
            CHECK(bad_castle.best == MOVE_NONE);
            CHECK(bad_castle.score == 0);
        }

        Position legal_castle;
        CHECK(legal_castle.set("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1"));
        const Move good_oo = legal_castle.move_from_uci("e1g1");
        CHECK(good_oo != MOVE_NONE && move_flag(good_oo) == CASTLING);
        CHECK(legal_castle.is_legal(good_oo));
        {
            TranspositionTable tt_good_castle(1);
            SearchLimits good_castle_limits;
            good_castle_limits.depth = 1;
            good_castle_limits.searchmoves = {good_oo};
            std::atomic<bool> good_castle_stop{false};
            const SearchResult good_castle =
                search(legal_castle, good_castle_limits, good_castle_stop, tt_good_castle);
            CHECK(good_castle.best == good_oo);
            CHECK(legal_castle.is_legal(good_castle.best));
        }
    }

    // searchmoves без разрешённых ходов в позиции в шахе: ложного мата
    // быть не должно. Позиция в шахе от ладьи e2, легальных ходов три
    // (Kd1/Kf1/Kxe2); searchmoves={e1e3} — ход существует синтаксически,
    // но нелегален. Ожидаем нейтральный 0/MOVE_NONE, а без searchmoves —
    // обычный легальный ход с не-матовой оценкой. Фактически заматованный
    // корень с тем же нелегальным searchmoves по-прежнему даёт мат.
    {
        Position check_pos;
        CHECK(check_pos.set("4k3/8/8/8/8/8/4r3/4K3 w - - 0 1"));
        CHECK(check_pos.in_check());
        MoveList check_list;
        generate_pseudo_legal(check_pos, check_list);
        int check_legal_count = 0;
        for (int i = 0; i < check_list.size; ++i) {
            if (check_pos.is_legal(check_list.moves[i])) {
                ++check_legal_count;
            }
        }
        CHECK(check_legal_count >= 2);
        const Move bad_king = check_pos.move_from_uci("e1e3");
        CHECK(bad_king != MOVE_NONE);
        CHECK(!check_pos.is_legal(bad_king));
        {
            TranspositionTable tt_check_sm(1);
            SearchLimits check_sm_limits;
            check_sm_limits.depth = 3;
            check_sm_limits.searchmoves = {bad_king};
            std::atomic<bool> check_sm_stop{false};
            const SearchResult check_sm =
                search(check_pos, check_sm_limits, check_sm_stop, tt_check_sm);
            CHECK(check_sm.best == MOVE_NONE);
            CHECK(check_sm.score == 0);
            CHECK(check_sm.score != -31000);
            CHECK(check_sm.depth == 1);
        }
        {
            TranspositionTable tt_check_plain(1);
            SearchLimits check_plain_limits;
            check_plain_limits.depth = 3;
            std::atomic<bool> check_plain_stop{false};
            const SearchResult check_plain =
                search(check_pos, check_plain_limits, check_plain_stop, tt_check_plain);
            CHECK(check_plain.best != MOVE_NONE);
            CHECK(check_pos.is_legal(check_plain.best));
            CHECK(check_plain.score != -31000);
            CHECK(check_plain.score > -30000);
        }
        {
            Position mated_pos;
            CHECK(mated_pos.set("7k/6Q1/6K1/8/8/8/8/8 b - - 0 1"));
            CHECK(mated_pos.in_check());
            const Move bad_mated = mated_pos.move_from_uci("h8g8");
            CHECK(bad_mated != MOVE_NONE);
            CHECK(!mated_pos.is_legal(bad_mated));
            TranspositionTable tt_mated_sm(1);
            SearchLimits mated_sm_limits;
            mated_sm_limits.depth = 3;
            mated_sm_limits.searchmoves = {bad_mated};
            std::atomic<bool> mated_sm_stop{false};
            const SearchResult mated_sm =
                search(mated_pos, mated_sm_limits, mated_sm_stop, tt_mated_sm);
            CHECK(mated_sm.best == MOVE_NONE);
            CHECK(mated_sm.score == -31000);
        }
    }

    // Одиночный ход 13-го цикла: ровно один легальный корневой ход
    // (CONCEPT.md «Одиночный ход играем сразу») не тратит бюджет на
    // итеративное углубление (depth 1), но получает честную оценку
    // depth 1 с матом/терминалом и quiescence, а не выдуманный cp 0.
    {
        Position single;
        CHECK(single.set("7k/8/8/8/8/8/6q1/7K w - - 0 1"));
        // Программная проверка предпосылки: легальных ходов ровно один,
        // и это Kxg2 (ферзь на g2 не защищён, остальные клетки короля
        // под ударом ферзя).
        MoveList single_list;
        generate_pseudo_legal(single, single_list);
        int legal_count = 0;
        Move only_move = MOVE_NONE;
        for (int i = 0; i < single_list.size; ++i) {
            const Move m = single_list.moves[i];
            if (single.is_legal(m)) {
                ++legal_count;
                only_move = m;
            }
        }
        const Move expected = single.move_from_uci("h1g2");
        CHECK(expected != MOVE_NONE);
        CHECK(single.is_legal(expected));
        CHECK(legal_count == 1);
        CHECK(only_move == expected);

        TranspositionTable tt_single(1);
        SearchLimits single_limits;
        single_limits.movetime = 3000;
        std::atomic<bool> single_stop{false};
        int single_info_count = 0;
        SearchInfo single_last;
        const auto single_start = std::chrono::steady_clock::now();
        const SearchResult single_res =
            search(single, single_limits, single_stop, tt_single, [&](const SearchInfo& info) {
                single_last = info;
                ++single_info_count;
            });
        const long long single_elapsed_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                                                std::chrono::steady_clock::now() - single_start)
                                                .count();
        CHECK(single_res.best == expected);
        CHECK(single_res.nodes > 0);
        CHECK(single_res.score == 0); // Kxg2 -> K vs K, честная ничья
        CHECK(single_res.depth == 1);
        CHECK(single_elapsed_ms < 1000);
        CHECK(single_info_count == 1);
        CHECK(single_last.nodes > 0);
        CHECK(single_last.pv.size() == 1 && single_last.pv[0] == expected);

        // searchmoves с ровно одним разрешённым ходом — тоже shortcut,
        // даже если легальных ходов в позиции много.
        Position sm_single;
        CHECK(sm_single.set(START_FEN));
        const Move e2e4 = sm_single.move_from_uci("e2e4");
        CHECK(e2e4 != MOVE_NONE && sm_single.is_legal(e2e4));
        TranspositionTable tt_sm_single(1);
        SearchLimits sm_single_limits;
        sm_single_limits.movetime = 3000;
        sm_single_limits.searchmoves = {e2e4};
        std::atomic<bool> sm_single_stop{false};
        const auto sm_start = std::chrono::steady_clock::now();
        const SearchResult sm_single_res =
            search(sm_single, sm_single_limits, sm_single_stop, tt_sm_single);
        const long long sm_elapsed_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                                            std::chrono::steady_clock::now() - sm_start)
                                            .count();
        CHECK(sm_single_res.best == e2e4);
        CHECK(sm_single_res.nodes > 0);
        CHECK(sm_single_res.depth == 1);
        CHECK(sm_elapsed_ms < 1000);

        // Одиночный ход, ставящий мат: оценка обязана быть матом, а не cp 0.
        {
            Position mate_single;
            CHECK(mate_single.set("7k/8/6K1/8/8/8/8/1Q6 w - - 0 1"));
            const Move b1b8 = mate_single.move_from_uci("b1b8");
            CHECK(b1b8 != MOVE_NONE && mate_single.is_legal(b1b8));
            TranspositionTable tt_mate_single(1);
            SearchLimits mate_single_limits;
            mate_single_limits.depth = 4;
            mate_single_limits.searchmoves = {b1b8};
            std::atomic<bool> mate_single_stop{false};
            SearchInfo mate_single_last;
            const SearchResult mate_single_res =
                search(mate_single, mate_single_limits, mate_single_stop, tt_mate_single,
                       [&](const SearchInfo& info) { mate_single_last = info; });
            CHECK(mate_single_res.best == b1b8);
            CHECK(mate_single_res.score == 30999);
            CHECK(mate_single_res.depth == 1);
            CHECK(mate_single_res.nodes > 0);
            CHECK(mate_single_last.score == 30999);
            CHECK(mate_single_last.pv.size() == 1 && mate_single_last.pv[0] == b1b8);
        }

        // Дедупликация searchmoves: {m, m} — всё ещё ровно один разрешённый
        // ход, поиск ограничен depth 1 (одна info с pv из этого хода),
        // несмотря на depth=4 в лимитах. Мутант без дедупликации в
        // first_legal_moves считает дубли отдельными ходами и идёт на depth 4.
        {
            TranspositionTable tt_dup(1);
            SearchLimits dup_limits;
            dup_limits.depth = 4;
            dup_limits.searchmoves = {e2e4, e2e4};
            std::atomic<bool> dup_stop{false};
            int dup_info_count = 0;
            SearchInfo dup_last;
            const SearchResult dup_res =
                search(sm_single, dup_limits, dup_stop, tt_dup, [&](const SearchInfo& info) {
                    dup_last = info;
                    ++dup_info_count;
                });
            CHECK(dup_res.best == e2e4);
            CHECK(dup_res.nodes > 0);
            CHECK(dup_res.depth == 1);
            CHECK(dup_info_count == 1);
            CHECK(dup_last.depth == 1 && dup_last.nodes > 0);
            CHECK(dup_last.pv.size() == 1 && dup_last.pv[0] == e2e4);
        }
        // Контроль: дубли плюс второй различный ход — shortcut уже не
        // срабатывает, поиск идёт как обычно (nodes>0).
        {
            const Move d2d4_dup = sm_single.move_from_uci("d2d4");
            CHECK(d2d4_dup != MOVE_NONE && sm_single.is_legal(d2d4_dup));
            TranspositionTable tt_dup2(1);
            SearchLimits dup2_limits;
            dup2_limits.depth = 2;
            dup2_limits.searchmoves = {e2e4, e2e4, d2d4_dup};
            std::atomic<bool> dup2_stop{false};
            const SearchResult dup2_res = search(sm_single, dup2_limits, dup2_stop, tt_dup2);
            CHECK(dup2_res.nodes > 0);
            CHECK(dup2_res.best == e2e4 || dup2_res.best == d2d4_dup);
            CHECK(sm_single.is_legal(dup2_res.best));
        }

        // Позиция с 2+ ходами shortcut не срабатывает: поиск идёт как обычно.
        Position many;
        CHECK(many.set(START_FEN));
        TranspositionTable tt_many(1);
        SearchLimits many_limits;
        many_limits.depth = 2;
        std::atomic<bool> many_stop{false};
        const SearchResult many_res = search(many, many_limits, many_stop, tt_many);
        CHECK(many_res.nodes > 0);
        CHECK(many_res.best != MOVE_NONE);
        CHECK(many.is_legal(many_res.best));

        // Известная ничья (rule50=100) с ровно одним ходом: одна итерация
        // depth 1, честный score 0 и одна info с pv хода; терминальные
        // корни не затрагиваются.
        Position draw_single;
        CHECK(draw_single.set("7k/8/8/8/8/8/6q1/7K w - - 100 1"));
        const Move draw_expected = draw_single.move_from_uci("h1g2");
        CHECK(draw_expected != MOVE_NONE && draw_single.is_legal(draw_expected));
        TranspositionTable tt_draw_single(1);
        SearchLimits draw_single_limits;
        draw_single_limits.depth = 3;
        std::atomic<bool> draw_single_stop{false};
        int draw_single_info_count = 0;
        SearchInfo draw_single_last;
        const SearchResult draw_single_res =
            search(draw_single, draw_single_limits, draw_single_stop, tt_draw_single,
                   [&](const SearchInfo& info) {
                       draw_single_last = info;
                       ++draw_single_info_count;
                   });
        CHECK(draw_single_res.best == draw_expected);
        CHECK(draw_single_res.nodes > 0);
        CHECK(draw_single_res.score == 0);
        CHECK(draw_single_res.depth == 1);
        CHECK(draw_single_info_count == 1);
        CHECK(draw_single_last.nodes > 0 && draw_single_last.score == 0);
        CHECK(draw_single_last.depth == 1);
        CHECK(draw_single_last.pv.size() == 1 && draw_single_last.pv[0] == draw_expected);

        // Shortcut при уже установленном внешнем stop: info не эмитится
        // (подавление ponder остаётся в UCI-обёртке), но результат с
        // fallback-ходом возвращается для обычного stop/bestmove.
        TranspositionTable tt_stopped_single(1);
        SearchLimits stopped_single_limits;
        stopped_single_limits.depth = 3;
        std::atomic<bool> stopped_single_stop{true};
        int stopped_single_info_count = 0;
        const SearchResult stopped_single_res =
            search(single, stopped_single_limits, stopped_single_stop, tt_stopped_single,
                   [&](const SearchInfo&) { ++stopped_single_info_count; });
        CHECK(stopped_single_res.best == expected);
        CHECK(stopped_single_info_count == 0);

        // Одиночный ход при истёкшем дедлайне (movetime 0, без внешнего
        // stop): check_limits прерывает цикл до negamax — info не эмитится,
        // depth остаётся 0, только bestmove.
        TranspositionTable tt_deadline_single(1);
        SearchLimits deadline_single_limits;
        deadline_single_limits.movetime = 0;
        deadline_single_limits.infinite = false;
        std::atomic<bool> deadline_single_stop{false};
        int deadline_single_info_count = 0;
        const SearchResult deadline_single_res =
            search(single, deadline_single_limits, deadline_single_stop, tt_deadline_single,
                   [&](const SearchInfo&) { ++deadline_single_info_count; });
        CHECK(deadline_single_res.best == expected);
        CHECK(single.is_legal(deadline_single_res.best));
        CHECK(deadline_single_res.nodes == 0);
        CHECK(deadline_single_res.depth == 0);
        CHECK(deadline_single_res.score == 0);
        CHECK(deadline_single_info_count == 0);
    }

    // TM: насыщение 24 ч для remaining/increment и hard-cap 0.81*usable.
    {
        const TimeBudget saturated = compute_time_budget(30LL * 60 * 60 * 1000, 0, 20);
        CHECK(saturated.soft_ms == 4319998);
        CHECK(saturated.hard_ms == 12959994);
        const TimeBudget huge_increment = compute_time_budget(1000, LLONG_MAX, 0);
        CHECK(huge_increment.soft_ms == 785);
        CHECK(huge_increment.hard_ms == 785);
        // Чувствителен именно к верхней границе increment (24 ч): при
        // remaining=1000 результат выше тот же и без неё (hard-cap режет).
        // Здесь: increment clampится в 86400000, usable=86399970,
        // base=86399970/20 + 86400000/2 = 4319998 + 43200000 = 47519998,
        // hard=min(3*base, 81*usable/100)=min(142559994, 69983975)=69983975.
        // Без верхнего clamp increment base насытился бы в 24 ч, и
        // hard < soft притянул бы soft к hard: было бы (69983975, 69983975).
        const TimeBudget huge_increment_24h =
            compute_time_budget(24LL * 60 * 60 * 1000, LLONG_MAX, 0);
        CHECK(huge_increment_24h.soft_ms == 47519998);
        CHECK(huge_increment_24h.hard_ms == 69983975);
        // Ветка movestogo: remaining=1000, increment=0 -> usable=970,
        // hard-cap = 81*970/100 = 785.
        // div=1: base=970, hard=min(2910,785)=785, soft=785 (785 < 970).
        const TimeBudget movestogo1 = compute_time_budget(1000, 0, 1);
        CHECK(movestogo1.soft_ms == 785);
        CHECK(movestogo1.hard_ms == 785);
        // div=2: base=485, hard=min(1455,785)=785, soft=485.
        const TimeBudget movestogo2 = compute_time_budget(1000, 0, 2);
        CHECK(movestogo2.soft_ms == 485);
        CHECK(movestogo2.hard_ms == 785);
        // div=20 (movestogo=0): base=48, hard=min(144,785)=144.
        const TimeBudget movestogo0 = compute_time_budget(1000, 0, 0);
        CHECK(movestogo0.soft_ms == 48);
        CHECK(movestogo0.hard_ms == 144);
        // Чувствительный к clamp тест: без clamp(0..24ч) отрицательный
        // increment дал бы отрицательные soft/hard (base = 48 - 50000).
        // С clamp: usable=970, base=970/20+0=48, hard=min(144, 785)=144.
        const TimeBudget negative_increment = compute_time_budget(1000, -100000, 0);
        CHECK(negative_increment.soft_ms == 48);
        CHECK(negative_increment.hard_ms == 144);
        // Регрессия 7-го цикла: при большом movestogo base округляется в 0,
        // и минимум kMinThink=20 должен поднимать soft/hard, но не выше
        // hard-cap floor(0.81*usable).
        // remaining=100: usable=70, div=100, base=0, hard-cap=56,
        // hard=min(max(0,20),56)=20, soft=20.
        const TimeBudget big_movestogo = compute_time_budget(100, 0, 100);
        CHECK(big_movestogo.soft_ms == 20);
        CHECK(big_movestogo.hard_ms == 20);
        // remaining=40: usable=10, base=0, hard-cap=8, hard=8, soft=8.
        const TimeBudget tiny_movestogo = compute_time_budget(40, 0, 100);
        CHECK(tiny_movestogo.soft_ms == 8);
        CHECK(tiny_movestogo.hard_ms == 8);
        // remaining=100, div=20: usable=70, base=3, hard=min(max(9,20),56)=20,
        // soft поднимается с 3 до 20.
        const TimeBudget small_base = compute_time_budget(100, 0, 0);
        CHECK(small_base.soft_ms == 20);
        CHECK(small_base.hard_ms == 20);
        // usable=3 (remaining=33) — первая точка выше отсечения usable<=2:
        // base=0, hard_cap=floor(81*3/100)=2, hard=min(max(0,20),2)=2,
        // soft=min(hard,20)=2. Мутант `usable <= 3 -> {0,0}` здесь падает.
        const TimeBudget usable3 = compute_time_budget(33, 0, 0);
        CHECK(usable3.soft_ms == 2);
        CHECK(usable3.hard_ms == 2);
        // usable=4 (remaining=34): hard_cap=floor(81*4/100)=3 — аналогично {3,3}.
        const TimeBudget usable4 = compute_time_budget(34, 0, 0);
        CHECK(usable4.soft_ms == 3);
        CHECK(usable4.hard_ms == 3);
        // usable<=2 по-прежнему {0,0}, даже с большим increment.
        const TimeBudget almost_no_time = compute_time_budget(32, 1000, 0);
        CHECK(almost_no_time.soft_ms == 0);
        CHECK(almost_no_time.hard_ms == 0);
        const TimeBudget no_time = compute_time_budget(30, 1000, 0);
        CHECK(no_time.soft_ms == 0);
        CHECK(no_time.hard_ms == 0);
        const TimeBudget no_clock = compute_time_budget(-1, 0, 0);
        CHECK(no_clock.soft_ms == -1);
        CHECK(no_clock.hard_ms == -1);
    }

    // Регрессия 3-го цикла: infinite на терминальной позиции / корневой
    // известной ничьей не должен гонять итерации 1..64. Одной итерации
    // достаточно; в UCI-режиме дальше ждёт внешний stop. Корректный код
    // без внешнего stop эмитит ровно одну info (depth=1): проверки ниже
    // требуют == 1, чтобы ловить и отсутствие info, и лишние итерации.
    {
        for (const char* fen :
             {"7k/6Q1/6K1/8/8/8/8/8 b - - 100 1", "7k/6Q1/6K1/8/8/8/8/8 b - - 0 1"}) {
            Position mated_pos;
            CHECK(mated_pos.set(fen));
            TranspositionTable tt_mated_inf(1);
            SearchLimits mated_inf_limits;
            mated_inf_limits.infinite = true;
            std::atomic<bool> mated_inf_stop{false};
            int mated_info_count = 0;
            const SearchResult mated_inf =
                search(mated_pos, mated_inf_limits, mated_inf_stop, tt_mated_inf,
                       [&](const SearchInfo&) { ++mated_info_count; });
            CHECK(mated_info_count == 1);
            CHECK(mated_inf.best == MOVE_NONE);
            CHECK(mated_inf.score < -30000);
        }
        for (const char* fen :
             {"7k/5Q2/6K1/8/8/8/8/8 b - - 100 1", "7k/5Q2/6K1/8/8/8/8/8 b - - 0 1"}) {
            Position stale_pos;
            CHECK(stale_pos.set(fen));
            TranspositionTable tt_stale_inf(1);
            SearchLimits stale_inf_limits;
            stale_inf_limits.infinite = true;
            std::atomic<bool> stale_inf_stop{false};
            int stale_info_count = 0;
            const SearchResult stale_inf =
                search(stale_pos, stale_inf_limits, stale_inf_stop, tt_stale_inf,
                       [&](const SearchInfo&) { ++stale_info_count; });
            CHECK(stale_info_count == 1);
            CHECK(stale_inf.best == MOVE_NONE);
            CHECK(stale_inf.score == 0);
        }
        // Корневая известная ничья с легальными ходами: одна итерация,
        // score 0 и легальный fallback-ход.
        for (const char* fen :
             {"7k/8/8/8/8/8/8/KQ6 w - - 100 1", "8/8/4k3/8/8/4K3/8/8 w - - 0 1"}) {
            Position draw_pos;
            CHECK(draw_pos.set(fen));
            TranspositionTable tt_draw_inf(1);
            SearchLimits draw_inf_limits;
            draw_inf_limits.infinite = true;
            std::atomic<bool> draw_inf_stop{false};
            int draw_info_count = 0;
            const SearchResult draw_inf =
                search(draw_pos, draw_inf_limits, draw_inf_stop, tt_draw_inf,
                       [&](const SearchInfo&) { ++draw_info_count; });
            CHECK(draw_info_count == 1);
            CHECK(draw_inf.score == 0);
            CHECK(draw_inf.best != MOVE_NONE);
            CHECK(draw_pos.is_legal(draw_inf.best));
        }
    }

    // S4/check extension: поиск в шахе находит мат в один Qxg4#.
    {
        Position check_pos;
        CHECK(check_pos.set("8/8/1r6/8/Q5qk/4PK2/8/8 w - - 0 1"));
        TranspositionTable tt_check(1);
        SearchLimits check_limits;
        check_limits.depth = 2;
        std::atomic<bool> check_stop{false};
        const SearchResult check_mate = search(check_pos, check_limits, check_stop, tt_check);
        CHECK(check_mate.best == check_pos.move_from_uci("a4g4"));
        CHECK(check_mate.score > 30000);
    }

    // S6: null-поиск может сам дойти до rule50=100; такой 0 не должен давать
    // ложный NMP-cutoff. При root rule50=88 и depth 14 старый код выбирал
    // a1b2 из-за ложного cutoff, корректный поиск — b1c3.
    {
        Position nmp_pos;
        CHECK(nmp_pos.set("k7/8/8/8/8/8/8/KN2n3 w - - 88 1"));
        TranspositionTable tt_nmp(1);
        SearchLimits nmp_limits;
        nmp_limits.depth = 14;
        std::atomic<bool> nmp_stop{false};
        const SearchResult nmp_res = search(nmp_pos, nmp_limits, nmp_stop, tt_nmp);
        CHECK(nmp_res.depth == 14);
        CHECK(nmp_res.best == nmp_pos.move_from_uci("b1c3"));
        CHECK(nmp_res.score == 0);
    }

    // Регрессия 14-го цикла: пат после null-хода. В поиске этой позиции
    // на глубине 8 встречаются узлы (depth>=3, не шах, rule50<90,
    // не пешечный материал, static eval >= beta при beta<=0), где после
    // do_null() соперник остаётся без легальных ходов и не под шахом.
    // Дочерний negamax возвращал 0 с rep_dependent=false, и старый код
    // принимал это за NMP-cutoff. После фикса null-поиск там не
    // применяется и идут реальные ходы.
    // На depth 8 с работающими SEE-сортировкой, SEE-отсечениями,
    // RFP, razoring, LMP, IIR и history/countermove/continuation корректно
    // nodes=11974 (score=0; best=b7g2 задаётся порядком при равной оценке),
    // мутант opponent_has_move=true даёт другое число узлов. score/best на
    // этом FEN совпадают даже на depth 12, дискриминатор только nodes.
    {
        Position nmp_stale;
        CHECK(nmp_stale.set("2B4k/1q6/4Q1K1/8/8/8/8/8 b - - 0 1"));
        TranspositionTable tt_nmp_stale(1);
        SearchLimits nmp_stale_limits;
        nmp_stale_limits.depth = 8;
        std::atomic<bool> nmp_stale_stop{false};
        const SearchResult nmp_stale_res =
            search(nmp_stale, nmp_stale_limits, nmp_stale_stop, tt_nmp_stale);
        CHECK(nmp_stale_res.depth == 8);
        CHECK(nmp_stale_res.best == nmp_stale.move_from_uci("b7g2"));
        CHECK(nmp_stale_res.score == 0);
        CHECK(nmp_stale_res.nodes == 11974);
    }

    // Регрессия запрета второго null подряд: на этой позиции на глубине 8
    // узел сразу после null-хода дважды удовлетворяет условиям NMP
    // (depth>=3, не шах, static eval >= beta, непешечный материал), но
    // allow_null=false. На staged-порядке с RFP, razoring, IIR и
    // history/countermove/continuation корректно score == 6, best == c1d2,
    // nodes == 16815; мутант allow_null=false -> true меняет
    // score/best/nodes (до RFP было score == 7, nodes == 35979).
    {
        Position dn_pos;
        CHECK(dn_pos.set("2k3r1/pp3ppp/8/8/8/8/PP3PPP/2K3R1 w - - 0 1"));
        TranspositionTable tt_dn(1);
        SearchLimits dn_limits;
        dn_limits.depth = 8;
        std::atomic<bool> dn_stop{false};
        const SearchResult dn_res = search(dn_pos, dn_limits, dn_stop, tt_dn);
        CHECK(dn_res.depth == 8);
        CHECK(dn_res.score == 6);
        CHECK(dn_res.best == dn_pos.move_from_uci("c1d2"));
        CHECK(dn_res.nodes == 16815);
        CHECK(dn_res.best != MOVE_NONE && dn_pos.is_legal(dn_res.best));
    }

    // TT: корневая запись EXACT с корректным best/rule50, дочерние записи
    // имеют флаги (включая UPPER/LOWER), history и rule50.
    {
        Position tt_pos;
        CHECK(tt_pos.set(START_FEN));
        TranspositionTable tt_probe(1);
        SearchLimits probe_limits;
        probe_limits.depth = 1;
        std::atomic<bool> probe_stop{false};
        const SearchResult probe_res = search(tt_pos, probe_limits, probe_stop, tt_probe);
        const TTEntry* root_entry = tt_probe.probe(tt_pos.key());
        CHECK(root_entry != nullptr);
        if (root_entry != nullptr) {
            CHECK(root_entry->best == probe_res.best);
            CHECK(root_entry->depth >= 1);
            CHECK(root_entry->flag == TT_EXACT);
            CHECK(root_entry->rule50 == tt_pos.rule50());
            CHECK(root_entry->history != 0);
        }

        TranspositionTable tt_children(1);
        probe_limits.depth = 2;
        search(tt_pos, probe_limits, probe_stop, tt_children);
        MoveList moves;
        generate_pseudo_legal(tt_pos, moves);
        bool saw_child = false;
        bool saw_non_exact_flag = false;
        bool saw_eval = false;
        for (int i = 0; i < moves.size; ++i) {
            const Move m = moves.moves[i];
            if (!tt_pos.is_legal(m)) {
                continue;
            }
            Position child = tt_pos;
            child.make_move(m);
            const TTEntry* entry = tt_children.probe(child.key());
            if (entry == nullptr || entry->depth < 1) {
                continue;
            }
            saw_child = true;
            CHECK(entry->rule50 == child.rule50());
            CHECK(entry->history != 0);
            if (entry->has_eval()) {
                saw_eval = true;
                CHECK(entry->eval == evaluate(child));
            }
            if (entry->flag != TT_EXACT) {
                saw_non_exact_flag = true;
            }
        }
        CHECK(saw_child);
        CHECK(saw_non_exact_flag);
        CHECK(saw_eval);
    }

    // TT: при одинаковом ключе, но другом history/rule50 записи не должны
    // переиспользоваться; проверяем, что поля контекста действительно различны
    // и поиск обновляет запись под свой контекст.
    {
        Position hist_a;
        CHECK(hist_a.set(START_FEN));
        for (const char* move : {"g1f3", "g8f6", "f3g1", "f6g8"}) {
            hist_a.make_move(hist_a.move_from_uci(move));
        }
        Position hist_b;
        CHECK(hist_b.set(START_FEN));
        for (const char* move : {"b1c3", "b8c6", "c3b1", "c6b8"}) {
            hist_b.make_move(hist_b.move_from_uci(move));
        }
        CHECK(hist_a.key() == hist_b.key());
        CHECK(hist_a.rule50() == hist_b.rule50());
        const auto states_a = hist_a.history_states();
        const auto states_b = hist_b.history_states();
        CHECK(states_a.size() == states_b.size());
        CHECK(states_a.size() > 2 && states_a[1].key != states_b[1].key);

        TranspositionTable tt_history(1);
        SearchLimits history_limits;
        history_limits.depth = 2;
        std::atomic<bool> history_stop{false};
        search(hist_a, history_limits, history_stop, tt_history);

        // Ход g1f3 в hist_a возвращает позицию из истории (повторение на
        // ply=1): ниже корня оно распознаётся и TT не пишется.
        Position repeated_child = hist_a;
        const Move nf3 = hist_a.move_from_uci("g1f3");
        repeated_child.make_move(nf3);
        CHECK(tt_history.probe(repeated_child.key()) == nullptr);

        // Ход g1h3 в обеих историях не повторение, но history-контекст разный.
        Position child_a = hist_a;
        child_a.make_move(hist_a.move_from_uci("g1h3"));
        const TTEntry* entry_a = tt_history.probe(child_a.key());
        CHECK(entry_a != nullptr);
        Key history_a = 0;
        if (entry_a != nullptr) {
            history_a = entry_a->history;
            CHECK(entry_a->history != 0);
            CHECK(entry_a->rule50 == child_a.rule50());
        }

        search(hist_b, history_limits, history_stop, tt_history);
        Position child_b = hist_b;
        child_b.make_move(hist_b.move_from_uci("g1h3"));
        CHECK(child_a.key() == child_b.key());
        CHECK(child_a.rule50() == child_b.rule50());
        const TTEntry* entry_b = tt_history.probe(child_b.key());
        CHECK(entry_b != nullptr);
        if (entry_b != nullptr) {
            CHECK(entry_b->history != history_a);
            CHECK(entry_b->rule50 == child_b.rule50());
        }

        // Результат с прогретым чужой историей TT совпадает со свежим TT:
        // score, best, depth и финальная PV из info (nodes не сравниваем —
        // при прогретом TT поиск может пройти меньше узлов).
        TranspositionTable tt_history_fresh(1);
        SearchInfo shared_last_info;
        SearchInfo fresh_last_info;
        bool shared_got_info = false;
        bool fresh_got_info = false;
        const SearchResult shared_res =
            search(hist_b, history_limits, history_stop, tt_history, [&](const SearchInfo& info) {
                shared_last_info = info;
                shared_got_info = true;
            });
        const SearchResult fresh_res = search(hist_b, history_limits, history_stop,
                                              tt_history_fresh, [&](const SearchInfo& info) {
                                                  fresh_last_info = info;
                                                  fresh_got_info = true;
                                              });
        CHECK(shared_got_info);
        CHECK(fresh_got_info);
        CHECK(shared_res.score == fresh_res.score);
        CHECK(shared_res.best == fresh_res.best);
        CHECK(shared_res.depth == fresh_res.depth);
        CHECK(shared_last_info.pv == fresh_last_info.pv);

        // rule50 — часть ключа cutoff: та же доска с другим rule50 обновляет
        // запись под новое значение счётчика.
        Position rule_pos;
        CHECK(rule_pos.set(START_FEN));
        TranspositionTable tt_rule50(1);
        SearchLimits rule_limits;
        rule_limits.depth = 2;
        std::atomic<bool> rule_stop{false};
        search(rule_pos, rule_limits, rule_stop, tt_rule50);
        Position rule_child = rule_pos;
        rule_child.make_move(rule_pos.move_from_uci("g1f3"));
        const TTEntry* rule_entry = tt_rule50.probe(rule_child.key());
        CHECK(rule_entry != nullptr);
        if (rule_entry != nullptr) {
            CHECK(rule_entry->rule50 == rule_child.rule50());
        }
        Position rule_pos2;
        CHECK(rule_pos2.set("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 1 1"));
        search(rule_pos2, rule_limits, rule_stop, tt_rule50);
        Position rule_child2 = rule_pos2;
        rule_child2.make_move(rule_pos2.move_from_uci("g1f3"));
        CHECK(rule_child.key() == rule_child2.key());
        CHECK(rule_child.rule50() != rule_child2.rule50());
        const TTEntry* rule_entry2 = tt_rule50.probe(rule_child2.key());
        CHECK(rule_entry2 != nullptr);
        if (rule_entry2 != nullptr) {
            CHECK(rule_entry2->rule50 == rule_child2.rule50());
        }
    }

    // Гарды futility/NMP (25-й цикл): позиции подобраны фаззингом вне репо
    // так, что удаление каждого гарда меняет score/best/nodes (точные
    // значения проверены на дифференциальных копиях с мутантами).
    {
        // C3: NMP-гард has_non_pawn_material. Позиция — только пешки и
        // короли (гарда нет, NMP запрещён корректно). На текущем порядке
        // ходов с RFP+LMP и history-эвристиками корректно:
        // score=-6/best=e1e2/nodes=2870. Мутант без NMP-гарда меняет nodes
        // (score/best совпадают) — дискриминатор по nodes.
        Position pawn_pos;
        CHECK(pawn_pos.set("4k3/pppp4/8/8/8/8/PPPP4/4K3 w - - 0 1"));
        TranspositionTable tt_pawn_nmp(1);
        SearchLimits pawn_limits;
        pawn_limits.depth = 7;
        std::atomic<bool> pawn_stop{false};
        const SearchResult pawn_res = search(pawn_pos, pawn_limits, pawn_stop, tt_pawn_nmp);
        CHECK(pawn_res.depth == 7);
        CHECK(pawn_res.score == -6);
        CHECK(pawn_res.best == pawn_pos.move_from_uci("e1e2"));
        CHECK(pawn_res.nodes == 2870);
        CHECK(pawn_res.best != MOVE_NONE && pawn_pos.is_legal(pawn_res.best));
    }
    {
        // C2+C4: одна позиция ловит гарды rule50 futility/NMP/RFP (rule50 92
        // base, после четырёх тихих полуходов 96). На текущем порядке ходов,
        // SEE, RFP, razoring, LMP и history-эвристиках корректно:
        // score=0/best=c1c6/nodes=6530 (при равной нулевой оценке нескольких
        // ходов лучший задаёт порядок). Снятие RFP-гарда rule50<90 меняет
        // score/best/nodes (score и best расходятся с baseline); мутанты
        // futility/NMP-гардов меняют nodes (score/best могут совпадать).
        // Ходы играются на живой позиции, чтобы история повторений
        // совпала с фаззинговой (поиск читает history_states).
        Position fifty_pos;
        CHECK(fifty_pos.set("8/8/4k3/8/8/4K3/8/2R1R3 w - - 92 1"));
        for (const char* uci : {"e1e2", "e6f7", "e3e4", "f7e6"}) {
            const Move m = fifty_pos.move_from_uci(uci);
            CHECK(m != MOVE_NONE && fifty_pos.is_legal(m));
            fifty_pos.make_move(m);
        }
        CHECK(fifty_pos.rule50() == 96);
        TranspositionTable tt_fifty_guard(1);
        SearchLimits fifty_limits;
        fifty_limits.depth = 6;
        std::atomic<bool> fifty_stop{false};
        const SearchResult fifty_res = search(fifty_pos, fifty_limits, fifty_stop, tt_fifty_guard);
        CHECK(fifty_res.depth == 6);
        CHECK(fifty_res.score == 0);
        CHECK(fifty_res.best == fifty_pos.move_from_uci("c1c6"));
        CHECK(fifty_res.nodes == 6530);
        CHECK(fifty_res.best != MOVE_NONE && fifty_pos.is_legal(fifty_res.best));
    }
    {
        // C1: futility-гард повторения (rep_it->second >= 2). История с
        // обратимыми циклами ладья/король: позиция в истории встречается
        // дважды+, и тихий futility-ход на глубине 1 в неё проверяем.
        // На depth 6 ветка гарда недостижима, поэтому глубина 6 ничего не
        // различает; на depth 7 на текущем порядке ходов, SEE, RFP,
        // razoring, LMP, IIR и history-эвристиках корректно:
        // score=480, best=g1h1, nodes=1271. После включения RFP мутант без
        // этого гарда здесь даёт те же значения (эффект маскируется RFP),
        // точные значения сохранены как регрессия поиска.
        Position rep_pos;
        CHECK(rep_pos.set("8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1"));
        for (const char* uci : {"b4b1", "c7c5", "b1g1", "h5h7", "g1c1", "h7h8", "c1g1", "h8h7",
                                "g1c1", "h7h8", "c1g1", "h8h7"}) {
            const Move m = rep_pos.move_from_uci(uci);
            CHECK(m != MOVE_NONE && rep_pos.is_legal(m));
            rep_pos.make_move(m);
        }
        TranspositionTable tt_rep_guard(1);
        SearchLimits rep_limits;
        rep_limits.depth = 7;
        std::atomic<bool> rep_stop{false};
        const SearchResult rep_res = search(rep_pos, rep_limits, rep_stop, tt_rep_guard);
        CHECK(rep_res.depth == 7);
        CHECK(rep_res.score == 480);
        CHECK(rep_res.best == rep_pos.move_from_uci("g1h1"));
        CHECK(rep_res.nodes == 1271);
        CHECK(rep_res.best != MOVE_NONE && rep_pos.is_legal(rep_res.best));
    }

    // Aspiration (depth >= 5), LMR и PV: на depth 6 info-строки продолжаются,
    // PV легален, счёт ненулевой.
    {
        Position asp_pos;
        CHECK(asp_pos.set(START_FEN));
        TranspositionTable tt_asp(1);
        SearchLimits asp_limits;
        asp_limits.depth = 6;
        std::atomic<bool> asp_stop{false};
        SearchInfo last_info;
        int info_count = 0;
        const SearchResult asp_res =
            search(asp_pos, asp_limits, asp_stop, tt_asp, [&](const SearchInfo& info) {
                last_info = info;
                ++info_count;
            });
        CHECK(asp_res.depth == 6);
        CHECK(info_count >= 6);
        CHECK(last_info.depth == 6);
        CHECK(last_info.score != 0);
        CHECK(last_info.pv.size() >= 2);
        Position walk = asp_pos;
        for (const Move m : last_info.pv) {
            CHECK(walk.is_legal(m));
            walk.make_move(m);
        }
    }

    // Дискриминирующая регрессия aspiration: на этой позиции поиск с окном
    // ±25 на глубине >= 5 на текущем порядке ходов, SEE, RFP, razoring, LMP,
    // IIR и history-эвристиках даёт staged score=76/nodes=2333; при
    // отключённом aspiration мутант даёт другие nodes/score. Стартовая
    // позиция из блока выше такого различия не даёт.
    {
        Position asp2_pos;
        CHECK(asp2_pos.set("8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1"));
        TranspositionTable tt_asp2(1);
        SearchLimits asp2_limits;
        asp2_limits.depth = 6;
        std::atomic<bool> asp2_stop{false};
        const SearchResult asp2_res = search(asp2_pos, asp2_limits, asp2_stop, tt_asp2);
        CHECK(asp2_res.depth == 6);
        CHECK(asp2_res.score == 76);
        CHECK(asp2_res.nodes == 2333);
    }

    // Дискриминирующая регрессия aspiration fail-high: на этой позиции
    // на глубине 8 поиск выходит за search_beta и после re-search с RFP,
    // razoring, LMP, IIR и history-эвристиками получает
    // score=158/best=d7e5/nodes=17993. Мутант, оставляющий только fail-low
    // ветку, даёт другие score/nodes (best == d7e5 совпадает), то есть
    // ловится по score и nodes.
    {
        Position asp_fh_pos;
        CHECK(asp_fh_pos.set("4rrk1/pp1n3p/3q2pQ/2pP4/2P1P3/P7/1P3PP1/3RR1K1 b - - 7 9"));
        TranspositionTable tt_asp_fh(1);
        SearchLimits asp_fh_limits;
        asp_fh_limits.depth = 8;
        std::atomic<bool> asp_fh_stop{false};
        const SearchResult asp_fh_res = search(asp_fh_pos, asp_fh_limits, asp_fh_stop, tt_asp_fh);
        CHECK(asp_fh_res.depth == 8);
        CHECK(asp_fh_res.score == 158);
        CHECK(asp_fh_res.nodes == 17993);
        CHECK(asp_fh_res.best == asp_fh_pos.move_from_uci("d7e5"));
        CHECK(asp_fh_res.best != MOVE_NONE && asp_fh_pos.is_legal(asp_fh_res.best));
    }

    // SEE-сортировка и SEE-отсечения: на этой позиции Qxd5 — ядовитое взятие
    // (ладья d5 защищена пешкой c6, SEE -400), а gxh5 — хорошее (SEE +100).
    // Хорошие взятия идут выше тихих, плохие — ниже; точные
    // score=390/best=d1e2/nodes=2247 фиксируют порядок и отсечения.
    {
        Position see_order_pos;
        CHECK(see_order_pos.set("4k3/8/2p5/3r1p1p/6P1/8/8/3QK3 w - - 0 1"));
        const Move bad_capture = see_order_pos.move_from_uci("d1d5");
        const Move good_capture = see_order_pos.move_from_uci("g4h5");
        CHECK(bad_capture != MOVE_NONE && good_capture != MOVE_NONE);
        CHECK(see(see_order_pos, bad_capture) == -400);
        CHECK(see(see_order_pos, good_capture) == 100);
        TranspositionTable tt_see_order(1);
        SearchLimits see_order_limits;
        see_order_limits.depth = 5;
        std::atomic<bool> see_order_stop{false};
        const SearchResult see_order_res =
            search(see_order_pos, see_order_limits, see_order_stop, tt_see_order);
        CHECK(see_order_res.depth == 5);
        CHECK(see_order_res.score == 390);
        CHECK(see_order_res.best == see_order_pos.move_from_uci("d1e2"));
        CHECK(see_order_res.nodes == 2247);
        CHECK(see_order_res.best != MOVE_NONE && see_order_pos.is_legal(see_order_res.best));
    }

    // SEE-отсечение плохих взятий в qsearch: у белых единственное взятие
    // Qxd5 (SEE -800, пешка c6 защищает d5; при взятии ферзь теряется).
    // На depth 3 с SEE-отсечением, RFP, razoring, LMP, IIR и
    // history-эвристиками корректно score=808/nodes=876; мутант без
    // SEE-отсечения в qsearch меняет nodes (score/best совпадают) —
    // дискриминатор по nodes.
    {
        Position see_qsearch_pos;
        CHECK(see_qsearch_pos.set("4k3/8/2p5/3p4/8/8/8/3QK3 w - - 0 1"));
        const Move bad_capture = see_qsearch_pos.move_from_uci("d1d5");
        CHECK(bad_capture != MOVE_NONE && see(see_qsearch_pos, bad_capture) == -800);
        TranspositionTable tt_see_qsearch(1);
        SearchLimits see_qsearch_limits;
        see_qsearch_limits.depth = 3;
        std::atomic<bool> see_qsearch_stop{false};
        const SearchResult see_qsearch_res =
            search(see_qsearch_pos, see_qsearch_limits, see_qsearch_stop, tt_see_qsearch);
        CHECK(see_qsearch_res.depth == 3);
        CHECK(see_qsearch_res.score == 808);
        CHECK(see_qsearch_res.nodes == 876);
        CHECK(see_qsearch_res.best != MOVE_NONE && see_qsearch_pos.is_legal(see_qsearch_res.best));
    }

    // SEE-отсечения в negamax реально срабатывают внутри дерева: после
    // тихого хода белых чёрные могут взять Rxd4 (пешка d4 защищена c3,
    // SEE = -400), а на малых глубинах встречаются и тихие подбои с SEE
    // ниже -100*depth. На depth 5 с RFP, LMP, IIR и history-эвристиками
    // корректно score=-341/best=e1e2/nodes=962; мутант без SEE-отсечений
    // меняет nodes (score/best совпадают). SEE считается до do_move на
    // исходной позиции; иначе оба отсечения мертвы.
    {
        Position see_negamax_pos;
        CHECK(see_negamax_pos.set("3rk3/8/8/8/3P4/2P5/8/4K3 w - - 0 1"));
        TranspositionTable tt_see_negamax(1);
        SearchLimits see_negamax_limits;
        see_negamax_limits.depth = 5;
        std::atomic<bool> see_negamax_stop{false};
        const SearchResult see_negamax_res =
            search(see_negamax_pos, see_negamax_limits, see_negamax_stop, tt_see_negamax);
        CHECK(see_negamax_res.depth == 5);
        CHECK(see_negamax_res.score == -341);
        CHECK(see_negamax_res.best == see_negamax_pos.move_from_uci("e1e2"));
        CHECK(see_negamax_res.nodes == 962);
        CHECK(see_negamax_res.best != MOVE_NONE && see_negamax_pos.is_legal(see_negamax_res.best));
    }
}

void test_search_rfp() {
    // Интеграция RFP: на Kiwipete depth 4 отсечение реально срабатывает
    // внутри negamax (только не-PV узлы вне шаха, depth 1..8, rule50<90):
    // корректно score=37/best=d5e6/nodes=20373. При отключённом RFP
    // дерево другое (дискриминатор по nodes при тех же score/best).
    {
        Position pos;
        CHECK(pos.set("r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 4;
        std::atomic<bool> stop{false};
        const SearchResult res = search(pos, limits, stop, tt);
        CHECK(res.depth == 4);
        CHECK(res.score == 37);
        CHECK(res.best == pos.move_from_uci("d5e6"));
        CHECK(res.nodes == 20373);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }

    // Терминальные и ничейные узлы не получают ложный RFP-cutoff:
    // у патового корня и при rule50>=100 результат 0 (а не статическая
    // оценка материала), у заматованного корня — мат.
    {
        Position stale;
        CHECK(stale.set("7k/5Q2/6K1/8/8/8/8/8 b - - 0 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 3;
        std::atomic<bool> stop{false};
        const SearchResult res = search(stale, limits, stop, tt);
        CHECK(res.best == MOVE_NONE);
        CHECK(res.score == 0);
    }
    {
        Position fifty;
        CHECK(fifty.set("7k/8/8/8/8/8/8/KQ6 w - - 100 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 3;
        std::atomic<bool> stop{false};
        const SearchResult res = search(fifty, limits, stop, tt);
        CHECK(res.score == 0);
        CHECK(res.best != MOVE_NONE && fifty.is_legal(res.best));
    }
    {
        Position mated;
        CHECK(mated.set("7k/6Q1/6K1/8/8/8/8/8 b - - 0 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 3;
        std::atomic<bool> stop{false};
        const SearchResult res = search(mated, limits, stop, tt);
        CHECK(res.best == MOVE_NONE);
        CHECK(res.score == -31000);
    }
}

void test_search_razoring() {
    // Интеграция razoring: на этой позиции на depth 3 razoring реально
    // срабатывает и сокращает дерево: с LMP и history-эвристиками корректно
    // score=1549, best=c6d7, nodes=264. При отключённом razoring дерево
    // другое (score/best те же). Если возвращать qsearch-оценку даже при
    // qsearch > alpha (без гарда razor_score <= alpha), получается другой
    // score/nodes — блок ловит оба мутанта.
    {
        Position pos;
        CHECK(pos.set("4k3/3n4/2P5/8/8/8/8/3RK3 w - - 0 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 3;
        std::atomic<bool> stop{false};
        const SearchResult res = search(pos, limits, stop, tt);
        CHECK(res.depth == 3);
        CHECK(res.score == 1549);
        CHECK(res.best == pos.move_from_uci("c6d7"));
        CHECK(res.nodes == 264);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }

    // Гард PV: razoring не должен применяться на PV-узлах. На depth 5 в
    // этой позиции с LMP и history-эвристиками корректно nodes=1709
    // (score=1591, best=c6d7). Сам pv_node-гард проверяется unit-тестом
    // razor_applicable и регрессией aspiration fail-high ниже (снятие гарда
    // меняет там nodes).
    {
        Position pos;
        CHECK(pos.set("4k3/3n4/2P5/8/8/8/8/3RK3 w - - 0 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 5;
        std::atomic<bool> stop{false};
        const SearchResult res = search(pos, limits, stop, tt);
        CHECK(res.depth == 5);
        CHECK(res.score == 1591);
        CHECK(res.best == pos.move_from_uci("c6d7"));
        CHECK(res.nodes == 1709);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }

    // Гард шаха: в шахе razoring запрещён. На depth 5 правильно
    // score=0/best=b7g2/nodes=2654; мутант без in_check-гарда даёт другое
    // число узлов (score/best совпадают) — ловится по nodes.
    {
        Position pos;
        CHECK(pos.set("2B4k/1q6/4Q1K1/8/8/8/8/8 b - - 0 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 5;
        std::atomic<bool> stop{false};
        const SearchResult res = search(pos, limits, stop, tt);
        CHECK(res.depth == 5);
        CHECK(res.score == 0);
        CHECK(res.best == pos.move_from_uci("b7g2"));
        CHECK(res.nodes == 2654);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }

    // Гард rule50: при rule50 >= 90 razoring выключен (как RFP/NMP).
    // На depth 3 с rule50=98 корректно score=0/best=b1f5/nodes=122;
    // мутант без rule50-гарда даёт другое число узлов.
    {
        Position pos;
        CHECK(pos.set("7k/8/8/8/8/8/8/KQ6 w - - 98 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 3;
        std::atomic<bool> stop{false};
        const SearchResult res = search(pos, limits, stop, tt);
        CHECK(res.depth == 3);
        CHECK(res.score == 0);
        CHECK(res.best == pos.move_from_uci("b1f5"));
        CHECK(res.nodes == 122);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }

    // Терминальные и ничейные позиции не получают ложный razoring-cutoff:
    // пат и rule50>=100 дают 0, заматованный корень — мат.
    {
        Position stale;
        CHECK(stale.set("7k/5Q2/6K1/8/8/8/8/8 b - - 0 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 3;
        std::atomic<bool> stop{false};
        const SearchResult res = search(stale, limits, stop, tt);
        CHECK(res.best == MOVE_NONE);
        CHECK(res.score == 0);
    }
    {
        Position fifty;
        CHECK(fifty.set("7k/8/8/8/8/8/8/KQ6 w - - 100 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 3;
        std::atomic<bool> stop{false};
        const SearchResult res = search(fifty, limits, stop, tt);
        CHECK(res.score == 0);
        CHECK(res.best != MOVE_NONE && fifty.is_legal(res.best));
    }
    {
        Position mated;
        CHECK(mated.set("7k/6Q1/6K1/8/8/8/8/8 b - - 0 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 3;
        std::atomic<bool> stop{false};
        const SearchResult res = search(mated, limits, stop, tt);
        CHECK(res.best == MOVE_NONE);
        CHECK(res.score == -31000);
    }
}

void test_search_lmp() {
    // Интеграция LMP: на стартовой позиции depth 4 в не-PV узлах малых
    // глубин реально срабатывает и сокращает дерево: с history-эвристиками
    // корректно score=10/best=g1f3/nodes=344. При отключённом LMP дерево
    // больше (score/best те же) — дискриминатор по nodes.
    {
        Position pos;
        CHECK(pos.set(START_FEN));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 4;
        std::atomic<bool> stop{false};
        const SearchResult res = search(pos, limits, stop, tt);
        CHECK(res.depth == 4);
        CHECK(res.score == 10);
        CHECK(res.best == pos.move_from_uci("g1f3"));
        CHECK(res.nodes == 344);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }

    // Гард PV: на depth 2 (корень PV) нельзя резать корневые тихие ходы.
    // Корректно score=10/best=g1f3/nodes=87; мутант без pv_node-гарда даёт
    // другие score/nodes.
    {
        Position pos;
        CHECK(pos.set(START_FEN));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 2;
        std::atomic<bool> stop{false};
        const SearchResult res = search(pos, limits, stop, tt);
        CHECK(res.depth == 2);
        CHECK(res.score == 10);
        CHECK(res.best == pos.move_from_uci("g1f3"));
        CHECK(res.nodes == 87);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }

    // Гард шаха узла: чёрный король в шахе после тихого хода белых на
    // depth 2 (не-PV) имеет 6 тихих ответов; в шахе LMP запрещён.
    // Корректно score=581/best=a8b7/nodes=100; мутант без in_check-гарда
    // режет ответы после 4-го и меняет nodes.
    {
        Position pos;
        CHECK(pos.set("K7/8/8/4k3/8/8/7P/R7 w - - 0 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 2;
        std::atomic<bool> stop{false};
        const SearchResult res = search(pos, limits, stop, tt);
        CHECK(res.depth == 2);
        CHECK(res.score == 581);
        CHECK(res.best == pos.move_from_uci("a8b7"));
        CHECK(res.nodes == 100);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }

    // Гард тихого шаха: тихий ход a8h8 (шах) не должен резаться LMP.
    // Корректно score=-608/best=h1g2/nodes=145; мутант без gives_check-
    // гарда даёт nodes=143 (score/best совпадают).
    {
        Position pos;
        CHECK(pos.set("r7/8/4k3/8/8/8/P7/7K w - - 0 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 3;
        std::atomic<bool> stop{false};
        const SearchResult res = search(pos, limits, stop, tt);
        CHECK(res.depth == 3);
        CHECK(res.score == -608);
        CHECK(res.best == pos.move_from_uci("h1g2"));
        CHECK(res.nodes == 145);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }

    // Гард 50-ходового правила: при rule50=90 LMP выключен.
    // Корректно score=604/best=a1a8/nodes=293; мутант без rule50-гарда
    // даёт nodes=246 (score/best совпадают).
    {
        Position pos;
        CHECK(pos.set("8/8/4k3/8/8/4K3/8/R7 w - - 90 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 3;
        std::atomic<bool> stop{false};
        const SearchResult res = search(pos, limits, stop, tt);
        CHECK(res.depth == 3);
        CHECK(res.score == 604);
        CHECK(res.best == pos.move_from_uci("a1a8"));
        CHECK(res.nodes == 293);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }

    // Эвристика LMP не пишется в TT: при lmp_pruned TT-запись узла
    // пропускается. Корректно nodes=611 на depth 5; мутант, снимающий
    // пропуск записи, меняет nodes (score/best совпадают).
    {
        Position pos;
        CHECK(pos.set(START_FEN));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 5;
        std::atomic<bool> stop{false};
        const SearchResult res = search(pos, limits, stop, tt);
        CHECK(res.depth == 5);
        CHECK(res.score == 23);
        CHECK(res.best == pos.move_from_uci("g1f3"));
        CHECK(res.nodes == 611);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }

    // Регрессия futility+LMP: на futility-узле LMP не применяется, поэтому
    // возвращается согласованная верхняя граница futility_base + 300, а
    // защищённый draw-гардом ход в повторение не теряется.
    // История — обратимый цикл, возвращающий исходный FEN в корень.
    // SearchState задаёт history для b1a3=100, чтобы после затухания
    // (100 -> 50) и положительного бонуса h1g2 на depth 1 (за лучший ход)
    // корень на depth 2 по-прежнему начинал с b1a3: это изолирует локальный
    // futility+LMP-guard от эффекта history gravity. Ход h1g2 попадает в
    // не-PV узел чёрных depth=1: у белых конь и две пешки, static eval
    // чёрных -375, futility_base + 300 = -75 < 0 и <= alpha = -1; у чёрных
    // 6 легальных тихих ходов (порог LMP depth=1 равен 4), а e4f5 — шестой
    // легальный ход и возвращает в повторяющуюся позицию истории (ничья 0).
    // Futility пропускает остальные тихие ходы, но e4f5 защищён его
    // draw-гардом; LMP на futility-узле выключен, ход ищется и даёт 0:
    // корректно score=0/best=b1a3/nodes=8. Мутант без !futility режет e4f5
    // по LMP (legal=6>4), узел возвращает отрицательный cutoff
    // min(alpha=-1, futility_base+300=-75) = -75 вместо 0; корень видит +75
    // > alpha=0 и делает лишнюю PVS-перепроверку полного окна (score всё ещё
    // 0 и best=b1a3, но nodes=16), поэтому регрессия ловится по точному
    // счётчику узлов (проверено мутантом).
    {
        Position pos;
        CHECK(pos.set("8/8/8/8/4k3/8/5P1P/1N5K w - - 0 1"));
        for (const char* uci : {"b1a3", "e4f5", "a3b1", "f5e5", "h1g2", "e5f5", "g2h1", "f5e4"}) {
            const Move m = pos.move_from_uci(uci);
            CHECK(m != MOVE_NONE && pos.is_legal(m));
            pos.make_move(m);
        }
        CHECK(pos.side_to_move() == WHITE);
        const Move b1a3 = pos.move_from_uci("b1a3");
        const Move h1g2 = pos.move_from_uci("h1g2");
        CHECK(b1a3 != MOVE_NONE && h1g2 != MOVE_NONE);
        SearchState state;
        state.update_history(WHITE, from_sq(b1a3), to_sq(b1a3), 100);
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 2;
        limits.searchmoves = {b1a3, h1g2};
        std::atomic<bool> stop{false};
        const SearchResult res = search(pos, limits, stop, tt, {}, {}, &state);
        CHECK(res.depth == 2);
        CHECK(res.score == 0);
        CHECK(res.best == b1a3);
        CHECK(res.nodes == 8);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }

    // Терминальные/ничейные позиции не ломаются LMP: пат и rule50>=100
    // дают 0, заматованный корень — мат.
    {
        Position stale;
        CHECK(stale.set("7k/5Q2/6K1/8/8/8/8/8 b - - 0 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 3;
        std::atomic<bool> stop{false};
        const SearchResult res = search(stale, limits, stop, tt);
        CHECK(res.best == MOVE_NONE);
        CHECK(res.score == 0);
    }
    {
        Position mated;
        CHECK(mated.set("7k/6Q1/6K1/8/8/8/8/8 b - - 0 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 3;
        std::atomic<bool> stop{false};
        const SearchResult res = search(mated, limits, stop, tt);
        CHECK(res.best == MOVE_NONE);
        CHECK(res.score == -31000);
    }
    {
        Position fifty;
        CHECK(fifty.set("7k/8/8/8/8/8/8/KQ6 w - - 100 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 3;
        std::atomic<bool> stop{false};
        const SearchResult res = search(fifty, limits, stop, tt);
        CHECK(res.score == 0);
        CHECK(res.best != MOVE_NONE && fifty.is_legal(res.best));
    }
}

void test_search_iir() {
    // Интеграция IIR: на глубине 6 в не-PV узлах без TT-хода редукция
    // реально срабатывает и меняет результат поиска: с history-эвристиками
    // корректно score=10/best=e2a6/nodes=41081. При отключённом IIR
    // получается другое дерево (дискриминатор по score/best/nodes).
    {
        Position pos;
        CHECK(pos.set("r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 6;
        std::atomic<bool> stop{false};
        const SearchResult res = search(pos, limits, stop, tt);
        CHECK(res.depth == 6);
        CHECK(res.score == 10);
        CHECK(res.best == pos.move_from_uci("e2a6"));
        CHECK(res.nodes == 41081);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }

    // Гард PV: на не-PV узлах редукция разрешена, на PV — нет. На этой
    // позиции depth 6 корректно score=620/best=e3d4/nodes=3519; мутант без
    // pv_node-гарда меняет score и nodes (дискриминатор по ним).
    {
        Position pos;
        CHECK(pos.set("8/8/4k3/8/8/4K3/8/R7 w - - 0 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 6;
        std::atomic<bool> stop{false};
        const SearchResult res = search(pos, limits, stop, tt);
        CHECK(res.depth == 6);
        CHECK(res.score == 620);
        CHECK(res.best == pos.move_from_uci("e3d4"));
        CHECK(res.nodes == 3519);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }

    // Гард шаха: в шахе IIR не применяется. На depth 7 в этой позиции
    // корректно score=0/best=b7g2/nodes=7561; мутант без in_check-гарда
    // меняет nodes (score/best совпадают).
    {
        Position pos;
        CHECK(pos.set("2B4k/1q6/4Q1K1/8/8/8/8/8 b - - 0 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 7;
        std::atomic<bool> stop{false};
        const SearchResult res = search(pos, limits, stop, tt);
        CHECK(res.depth == 7);
        CHECK(res.score == 0);
        CHECK(res.best == pos.move_from_uci("b7g2"));
        CHECK(res.nodes == 7561);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }

    // Гард 50-ходового правила: при rule50 >= 90 IIR выключен. На depth 5
    // с rule50=90 корректно score=619/nodes=2166; мутант без rule50-гарда
    // меняет nodes (score/best совпадают).
    {
        Position pos;
        CHECK(pos.set("8/8/4k3/8/8/4K3/8/R7 w - - 90 1"));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 5;
        std::atomic<bool> stop{false};
        const SearchResult res = search(pos, limits, stop, tt);
        CHECK(res.depth == 5);
        CHECK(res.score == 619);
        CHECK(res.best == pos.move_from_uci("a1a8"));
        CHECK(res.nodes == 2166);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }

    // Наличие TT-хода и порог глубины: на стартовой позиции depth 5
    // корректно nodes=611. Мутант без has_tt_move-гарда (редуцирует узлы
    // даже с готовым TT-ходом) и мутант с порогом depth >= 3 вместо 4
    // меняют nodes (score/best совпадают).
    {
        Position pos;
        CHECK(pos.set(START_FEN));
        TranspositionTable tt(1);
        SearchLimits limits;
        limits.depth = 5;
        std::atomic<bool> stop{false};
        const SearchResult res = search(pos, limits, stop, tt);
        CHECK(res.depth == 5);
        CHECK(res.score == 23);
        CHECK(res.best == pos.move_from_uci("g1f3"));
        CHECK(res.nodes == 611);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }
}

void test_search_history_persistence() {
    Position pos;
    CHECK(pos.set(START_FEN));
    SearchLimits limits;
    limits.depth = 4;
    std::atomic<bool> stop{false};

    // Два независимых свежих прогона детерминированы; за поиск state
    // наполняется всеми видами эвристик, включая отрицательные fail-low
    // записи history.
    {
        SearchState s1;
        SearchState s2;
        TranspositionTable tt1(1);
        TranspositionTable tt2(1);
        const SearchResult r1 = search(pos, limits, stop, tt1, {}, {}, &s1);
        const SearchResult r2 = search(pos, limits, stop, tt2, {}, {}, &s2);
        CHECK(r1.depth == 4);
        CHECK(r1.score == 10);
        CHECK(r1.best == pos.move_from_uci("g1f3"));
        CHECK(r1.nodes == 344);
        CHECK(r2.nodes == r1.nodes);
        CHECK(r2.score == r1.score);
        CHECK(r2.best == r1.best);
        CHECK(s1.has_any_history());
        CHECK(s1.has_any_continuation());
        CHECK(s1.has_any_countermove());
        bool any_positive = false;
        bool any_negative = false;
        int sample_color = -1;
        int sample_from = -1;
        int sample_to = -1;
        int sample_value = 0;
        for (int c = 0; c < COLOR_NB; ++c) {
            for (int from = 0; from < SQUARE_NB; ++from) {
                for (int to = 0; to < SQUARE_NB; ++to) {
                    const int value = s1.history(static_cast<Color>(c), from, to);
                    if (value > 0) {
                        any_positive = true;
                    }
                    if (value < 0) {
                        any_negative = true;
                    }
                    if (value != 0 && sample_color < 0) {
                        sample_color = c;
                        sample_from = from;
                        sample_to = to;
                        sample_value = value;
                    }
                }
            }
        }
        CHECK(any_positive);
        CHECK(any_negative);
        CHECK(sample_color >= 0 && sample_value != 0);
        CHECK(s1.history(static_cast<Color>(sample_color), sample_from, sample_to) == sample_value);
    }

    // Перенос между поисками: второй поиск с тем же state (после затухания)
    // и свежим TT меняет дерево по сравнению со свежим state; сброс состояния
    // возвращает исходное поведение. Затухание применяется ровно один раз в
    // начале нового поиска: поиск с уже взведённым stop только затухает и
    // ничего не обновляет.
    {
        SearchState shared;
        TranspositionTable tt_first(1);
        const SearchResult first = search(pos, limits, stop, tt_first, {}, {}, &shared);
        CHECK(first.nodes == 344);

        int hist_color = -1;
        int hist_from = -1;
        int hist_to = -1;
        int hist_value = 0;
        for (int c = 0; c < COLOR_NB && hist_color < 0; ++c) {
            for (int from = 0; from < SQUARE_NB && hist_color < 0; ++from) {
                for (int to = 0; to < SQUARE_NB; ++to) {
                    const int value = shared.history(static_cast<Color>(c), from, to);
                    if (value != 0) {
                        hist_color = c;
                        hist_from = from;
                        hist_to = to;
                        hist_value = value;
                        break;
                    }
                }
            }
        }
        int cont_slot = -1;
        int cont_prev = -1;
        int cont_cur = -1;
        int cont_value = 0;
        for (int slot = 0; slot < 2 && cont_slot < 0; ++slot) {
            for (int prev = 0; prev < kContKeyCount && cont_slot < 0; ++prev) {
                for (int cur = 0; cur < kContKeyCount; ++cur) {
                    const int value = shared.continuation(slot, prev, cur);
                    if (value != 0) {
                        cont_slot = slot;
                        cont_prev = prev;
                        cont_cur = cur;
                        cont_value = value;
                        break;
                    }
                }
            }
        }
        CHECK(hist_color >= 0 && cont_slot >= 0);
        CHECK(hist_value != 0 && cont_value != 0);

        // Копия state с уже взведённым stop: поиск только затухает
        // (ровно один раз) и ничего не обновляет.
        SearchState decay_only = shared;
        SearchState expected = shared;
        expected.decay();
        std::atomic<bool> stopped{true};
        TranspositionTable tt_stopped(1);
        search(pos, limits, stopped, tt_stopped, {}, {}, &decay_only);
        CHECK(decay_only.history(static_cast<Color>(hist_color), hist_from, hist_to) ==
              expected.history(static_cast<Color>(hist_color), hist_from, hist_to));
        CHECK(decay_only.continuation(cont_slot, cont_prev, cont_cur) ==
              expected.continuation(cont_slot, cont_prev, cont_cur));
        CHECK(expected.history(static_cast<Color>(hist_color), hist_from, hist_to) ==
              history_decay(hist_value));
        CHECK(expected.continuation(cont_slot, cont_prev, cont_cur) == history_decay(cont_value));

        SearchState fresh;
        TranspositionTable tt_shared(1);
        TranspositionTable tt_fresh(1);
        const SearchResult shared_res = search(pos, limits, stop, tt_shared, {}, {}, &shared);
        const SearchResult fresh_res = search(pos, limits, stop, tt_fresh, {}, {}, &fresh);
        CHECK(shared_res.nodes == 316);
        CHECK(fresh_res.nodes == 344);
        CHECK(shared_res.nodes != fresh_res.nodes);
        CHECK(shared_res.score == fresh_res.score);
        CHECK(shared_res.best == fresh_res.best);

        // Повтор всей последовательности с нуля даёт те же nodes/score/best.
        SearchState shared2;
        TranspositionTable tt_a(1);
        TranspositionTable tt_b(1);
        const SearchResult first2 = search(pos, limits, stop, tt_a, {}, {}, &shared2);
        const SearchResult shared_res2 = search(pos, limits, stop, tt_b, {}, {}, &shared2);
        CHECK(first2.nodes == first.nodes);
        CHECK(first2.score == first.score);
        CHECK(first2.best == first.best);
        CHECK(shared_res2.nodes == shared_res.nodes);
        CHECK(shared_res2.score == shared_res.score);
        CHECK(shared_res2.best == shared_res.best);
    }

    // Затухание killers/countermove/history/continuation ровно один раз на
    // новый поиск: старый killer2 очищается, killer1 и countermove остаются,
    // history/continuation делятся на 2 (включая отрицательные значения).
    {
        SearchState s;
        const Move m1 = make_move(make_square(FILE_E, RANK_2), make_square(FILE_E, RANK_4));
        const Move m2 = make_move(make_square(FILE_D, RANK_2), make_square(FILE_D, RANK_4));
        const Move reply = make_move(make_square(FILE_G, RANK_1), make_square(FILE_F, RANK_3));
        const Square e7 = make_square(FILE_E, RANK_7);
        const Square e5 = make_square(FILE_E, RANK_5);
        const Square a2 = make_square(FILE_A, RANK_2);
        const Square a3 = make_square(FILE_A, RANK_3);
        const Square b2 = make_square(FILE_B, RANK_2);
        const Square b3 = make_square(FILE_B, RANK_3);
        const int prev_key = KNIGHT * SQUARE_NB + make_square(FILE_F, RANK_3);
        const int cur_key = PAWN * SQUARE_NB + make_square(FILE_E, RANK_4);
        s.record_killer(0, m1);
        s.record_killer(0, m2);
        s.set_countermove(BLACK, e7, e5, reply);
        s.update_history(WHITE, a2, a3, 100);
        s.update_history(WHITE, b2, b3, -101);
        s.update_continuation(0, prev_key, cur_key, 100);
        std::atomic<bool> stopped{true};
        TranspositionTable tt(1);
        search(pos, limits, stopped, tt, {}, {}, &s);
        CHECK(s.killer(0, 0) == m2);
        CHECK(s.killer(0, 1) == MOVE_NONE);
        CHECK(s.countermove(BLACK, e7, e5) == reply);
        CHECK(s.history(WHITE, a2, a3) == 50);
        CHECK(s.history(WHITE, b2, b3) == -50);
        CHECK(s.continuation(0, prev_key, cur_key) == 50);
    }

    // Сброс (ucinewgame/новое состояние): clear() возвращает нулевое
    // состояние, и поиск после него совпадает со свежим SearchState.
    {
        SearchState s;
        TranspositionTable tt_seed(1);
        search(pos, limits, stop, tt_seed, {}, {}, &s);
        CHECK(s.has_any_history());
        CHECK(s.has_any_continuation());
        CHECK(s.has_any_countermove());
        s.clear();
        CHECK(!s.has_any_history());
        CHECK(!s.has_any_countermove());
        CHECK(!s.has_any_continuation());

        SearchState fresh;
        TranspositionTable tt_cleared(1);
        TranspositionTable tt_fresh(1);
        const SearchResult cleared = search(pos, limits, stop, tt_cleared, {}, {}, &s);
        const SearchResult fresh_res = search(pos, limits, stop, tt_fresh, {}, {}, &fresh);
        CHECK(cleared.nodes == 344);
        CHECK(cleared.nodes == fresh_res.nodes);
        CHECK(cleared.score == fresh_res.score);
        CHECK(cleared.best == fresh_res.best);
    }

    // Сигнатура по умолчанию (state == nullptr) создаёт свежее локальное
    // состояние и не переносит историю между вызовами.
    {
        TranspositionTable tt1(1);
        TranspositionTable tt2(1);
        const SearchResult r1 = search(pos, limits, stop, tt1);
        const SearchResult r2 = search(pos, limits, stop, tt2);
        CHECK(r1.nodes == 344);
        CHECK(r1.nodes == r2.nodes);
        CHECK(r1.score == r2.score);
        CHECK(r1.best == r2.best);
    }
}

void test_move_parsing() {
    Position pos;

    CHECK(pos.set("4k3/P7/8/8/8/8/8/4K3 w - - 0 1"));
    const Move promotion = pos.move_from_uci("a7a8q");
    CHECK(move_flag(promotion) == PROMOTION);
    CHECK(promotion_type(promotion) == QUEEN);
    CHECK(pos.is_legal(promotion));

    const Move underpromotion = pos.move_from_uci("a7a8n");
    CHECK(move_flag(underpromotion) == PROMOTION);
    CHECK(promotion_type(underpromotion) == KNIGHT);

    CHECK(pos.move_from_uci("a7a8") == MOVE_NONE);
    CHECK(pos.move_from_uci("a7a8x") == MOVE_NONE);
    CHECK(pos.move_from_uci("a7a8k") == MOVE_NONE);

    const std::string before_fen = pos.fen();
    const Key before_key = pos.key();
    pos.make_move(promotion);
    CHECK(pos.piece_on(SQ_A8) == W_QUEEN);
    CHECK(pos.key() == pos.compute_key());
    pos.unmake_move(promotion);
    CHECK(pos.fen() == before_fen);
    CHECK(pos.key() == before_key);

    // Превращение всеми фигурами n/b/r/q: разбор, легальность, make/unmake,
    // фигура на поле, ключ и FEN round-trip.
    {
        const char promo_chars[] = {'n', 'b', 'r', 'q'};
        const PieceType promo_types[] = {KNIGHT, BISHOP, ROOK, QUEEN};
        Position promo_pos;
        CHECK(promo_pos.set("4k3/P7/8/8/8/8/8/4K3 w - - 0 1"));
        const std::string start_fen = promo_pos.fen();
        const Key start_key = promo_pos.key();
        for (int i = 0; i < 4; ++i) {
            std::string uci = "a7a8";
            uci += promo_chars[i];
            const Move m = promo_pos.move_from_uci(uci);
            CHECK(m != MOVE_NONE);
            CHECK(move_flag(m) == PROMOTION);
            CHECK(promotion_type(m) == promo_types[i]);
            CHECK(promo_pos.is_legal(m));
            promo_pos.make_move(m);
            const Piece promoted = make_piece(WHITE, promo_types[i]);
            const Square a7 = make_square(FILE_A, RANK_7);
            CHECK(promo_pos.piece_on(SQ_A8) == promoted);
            CHECK(promo_pos.piece_on(a7) == NO_PIECE);
            CHECK(promo_pos.key() == promo_pos.compute_key());
            std::string expected_fen(1, piece_char(promoted));
            expected_fen += "3k3/8/8/8/8/8/8/4K3 b - - 0 1";
            CHECK(promo_pos.fen() == expected_fen);
            promo_pos.unmake_move(m);
            CHECK(promo_pos.fen() == start_fen);
            CHECK(promo_pos.key() == start_key);
            CHECK(promo_pos.piece_on(a7) == W_PAWN);
            CHECK(promo_pos.piece_on(SQ_A8) == NO_PIECE);
        }
    }

    CHECK(pos.set("4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1"));
    const Move ep = pos.move_from_uci("e5d6");
    CHECK(move_flag(ep) == EN_PASSANT);
    CHECK(pos.is_legal(ep));
    pos.make_move(ep);
    CHECK(pos.piece_on(make_square(FILE_D, RANK_6)) == W_PAWN);
    CHECK(pos.piece_on(make_square(FILE_D, RANK_5)) == NO_PIECE);
    CHECK(pos.key() == pos.compute_key());
    pos.unmake_move(ep);
    CHECK(pos.fen() == "4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1");

    CHECK(pos.set("r3k2r/8/8/8/8/8/8/R3K2R b KQkq - 0 1"));
    const Move long_castle = pos.move_from_uci("e8c8");
    CHECK(move_flag(long_castle) == CASTLING);
    CHECK(pos.is_legal(long_castle));

    // Рокировка: легальные ходы и make/unmake для обеих сторон.
    {
        Position castle;
        CHECK(castle.set("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1"));
        const std::string start_fen = castle.fen();
        const Key start_key = castle.key();

        const Move oo = castle.move_from_uci("e1g1");
        CHECK(oo != MOVE_NONE && move_flag(oo) == CASTLING && castle.is_legal(oo));
        castle.make_move(oo);
        CHECK(castle.piece_on(SQ_G1) == W_KING);
        CHECK(castle.piece_on(SQ_F1) == W_ROOK);
        CHECK(castle.piece_on(SQ_E1) == NO_PIECE);
        CHECK(castle.piece_on(SQ_H1) == NO_PIECE);
        CHECK(castle.castling_rights() == (BLACK_OO | BLACK_OOO));
        CHECK(castle.key() == castle.compute_key());
        CHECK(castle.fen() == "r3k2r/8/8/8/8/8/8/R4RK1 b kq - 1 1");
        castle.unmake_move(oo);
        CHECK(castle.fen() == start_fen);
        CHECK(castle.key() == start_key);

        const Move ooo = castle.move_from_uci("e1c1");
        CHECK(ooo != MOVE_NONE && move_flag(ooo) == CASTLING && castle.is_legal(ooo));
        castle.make_move(ooo);
        CHECK(castle.piece_on(SQ_C1) == W_KING);
        CHECK(castle.piece_on(SQ_D1) == W_ROOK);
        CHECK(castle.piece_on(SQ_A1) == NO_PIECE);
        CHECK(castle.piece_on(SQ_E1) == NO_PIECE);
        CHECK(castle.castling_rights() == (BLACK_OO | BLACK_OOO));
        CHECK(castle.key() == castle.compute_key());
        CHECK(castle.fen() == "r3k2r/8/8/8/8/8/8/2KR3R b kq - 1 1");
        castle.unmake_move(ooo);
        CHECK(castle.fen() == start_fen);
        CHECK(castle.key() == start_key);

        CHECK(castle.set("r3k2r/8/8/8/8/8/8/R3K2R b KQkq - 0 1"));
        const std::string black_start_fen = castle.fen();
        const Key black_start_key = castle.key();
        const Move black_oo = castle.move_from_uci("e8g8");
        CHECK(black_oo != MOVE_NONE && move_flag(black_oo) == CASTLING);
        CHECK(castle.is_legal(black_oo));
        castle.make_move(black_oo);
        CHECK(castle.piece_on(SQ_G8) == B_KING);
        CHECK(castle.piece_on(SQ_F8) == B_ROOK);
        CHECK(castle.castling_rights() == (WHITE_OO | WHITE_OOO));
        CHECK(castle.key() == castle.compute_key());
        CHECK(castle.fen() == "r4rk1/8/8/8/8/8/8/R3K2R w KQ - 1 2");
        castle.unmake_move(black_oo);
        CHECK(castle.fen() == black_start_fen);
        CHECK(castle.key() == black_start_key);
    }

    // Рокировка запрещена под шахом, через битое поле, на битое поле,
    // при занятых клетках и без соответствующего права.
    {
        Position castle;
        // Белый король под шахом ладьи e2.
        CHECK(castle.set("4k3/8/8/8/8/8/4r3/R3K2R w KQ - 0 1"));
        const Move oo = castle.move_from_uci("e1g1");
        const Move ooo = castle.move_from_uci("e1c1");
        CHECK(oo != MOVE_NONE && move_flag(oo) == CASTLING);
        CHECK(ooo != MOVE_NONE && move_flag(ooo) == CASTLING);
        CHECK(!castle.is_legal(oo));
        CHECK(!castle.is_legal(ooo));

        // Битая клетка f1 на пути короля (королевский фланг); ферзевый легален.
        CHECK(castle.set("4k3/8/8/8/8/8/5r2/R3K2R w KQ - 0 1"));
        CHECK(!castle.is_legal(castle.move_from_uci("e1g1")));
        CHECK(castle.is_legal(castle.move_from_uci("e1c1")));

        // Битая клетка g1 (пункт назначения короля).
        CHECK(castle.set("4k3/8/8/8/8/8/6r1/R3K2R w KQ - 0 1"));
        CHECK(!castle.is_legal(castle.move_from_uci("e1g1")));

        // Битая клетка d1 на пути короля (ферзевый фланг).
        CHECK(castle.set("4k3/8/8/8/8/8/3r4/R3K2R w KQ - 0 1"));
        CHECK(!castle.is_legal(castle.move_from_uci("e1c1")));

        // Битая клетка c1 (пункт назначения короля).
        CHECK(castle.set("4k3/8/8/8/8/8/2r5/R3K2R w KQ - 0 1"));
        CHECK(!castle.is_legal(castle.move_from_uci("e1c1")));

        // Занятые клетки на пути/пункте назначения.
        CHECK(castle.set("4k3/8/8/8/8/8/8/R3KB1R w KQ - 0 1"));
        const Move blocked_oo = castle.move_from_uci("e1g1");
        CHECK(blocked_oo != MOVE_NONE && move_flag(blocked_oo) == CASTLING);
        CHECK(!castle.is_legal(blocked_oo));
        CHECK(castle.set("4k3/8/8/8/8/8/8/RN2K2R w KQ - 0 1"));
        const Move blocked_ooo = castle.move_from_uci("e1c1");
        CHECK(blocked_ooo != MOVE_NONE && move_flag(blocked_ooo) == CASTLING);
        CHECK(!castle.is_legal(blocked_ooo));

        // Права отсутствуют в FEN, хотя фигуры стоят на исходных клетках.
        CHECK(castle.set("r3k2r/8/8/8/8/8/8/R3K2R w - - 0 1"));
        const Move no_rights_oo = castle.move_from_uci("e1g1");
        const Move no_rights_ooo = castle.move_from_uci("e1c1");
        CHECK(no_rights_oo != MOVE_NONE && move_flag(no_rights_oo) == CASTLING);
        CHECK(no_rights_ooo != MOVE_NONE && move_flag(no_rights_ooo) == CASTLING);
        CHECK(!castle.is_legal(no_rights_oo));
        CHECK(!castle.is_legal(no_rights_ooo));
    }

    // Связанная пешка: взятие на проходе оставило бы короля под шахом ладьи
    // по 5-й горизонтали, поэтому оно нелегально.
    {
        Position pinned;
        CHECK(pinned.set("8/8/8/K2pP2r/8/8/8/7k w - d6 0 1"));
        const std::string before_pinned_fen = pinned.fen();
        const Key before_pinned_key = pinned.key();
        const Move ep_pinned = pinned.move_from_uci("e5d6");
        CHECK(ep_pinned != MOVE_NONE && move_flag(ep_pinned) == EN_PASSANT);
        CHECK(!pinned.is_legal(ep_pinned));
        CHECK(!pinned.ep_is_capturable());
        CHECK(pinned.fen() == before_pinned_fen);
        CHECK(pinned.key() == before_pinned_key);
        CHECK(pinned.piece_on(make_square(FILE_E, RANK_5)) == W_PAWN);
        CHECK(pinned.piece_on(make_square(FILE_D, RANK_5)) == B_PAWN);
    }
}

bool pv_is_legal_and_unique(const Position& start, const std::vector<Move>& pv,
                            Move expected_best) {
    if (pv.empty() || pv[0] != expected_best) {
        return false;
    }
    Position pos = start;
    std::vector<Key> keys;
    keys.push_back(pos.key());
    for (const Move m : pv) {
        if (m == MOVE_NONE || !pos.is_legal(m)) {
            return false;
        }
        pos.make_move(m);
        const Key k = pos.key();
        if (std::find(keys.begin(), keys.end(), k) != keys.end()) {
            return false;
        }
        keys.push_back(k);
    }
    return true;
}

SearchResult search_with_tb(const char* fen, int depth, const SyzygyTablebase* tb, int probe_depth,
                            int probe_limit, bool fifty_rule, SearchInfo* last_info = nullptr,
                            const std::vector<Move>& searchmoves = {}) {
    Position pos;
    CHECK(pos.set(fen));
    TranspositionTable tt(4);
    SearchLimits limits;
    limits.depth = depth;
    limits.searchmoves = searchmoves;
    SearchTablebaseConfig cfg;
    cfg.tb = tb;
    cfg.probe_depth = probe_depth;
    cfg.probe_limit = probe_limit;
    cfg.fifty_move_rule = fifty_rule;
    std::atomic<bool> stop{false};
    SearchInfo info_copy;
    const auto on_info = [&](const SearchInfo& info) { info_copy = info; };
    const SearchResult result = search(pos, limits, stop, tt, on_info, {}, nullptr, nullptr,
                                       tb != nullptr ? &cfg : nullptr);
    if (last_info != nullptr) {
        *last_info = info_copy;
    }
    return result;
}

void test_syzygy_probe() {
    const std::string fixture_dir = PIKE_TEST_FIXTURE_DIR;
    SyzygyTablebase tb;
    CHECK(tb.empty());
    CHECK(tb.wdl_table_count() == 0);
    CHECK(tb.dtz_table_count() == 0);
    const SyzygyTablebase::LoadStats stats = tb.load(fixture_dir);
    CHECK(stats.wdl == 7);
    CHECK(stats.dtz == 7);
    CHECK(stats.skipped == 0);
    CHECK(!tb.empty());
    CHECK(tb.wdl_table_count() == 7);
    CHECK(tb.dtz_table_count() == 7);

    struct ProbeCase {
        const char* fen;
        int wdl;
        int dtz;
    };
    const ProbeCase cases[] = {
        {"4k3/8/8/8/8/8/8/4KQ2 w - - 0 1", 2, 15},   {"4k3/8/8/8/8/8/8/4KQ2 b - - 0 1", -2, -18},
        {"4k2q/8/8/8/8/8/8/4K3 w - - 0 1", -2, -16}, {"4k2q/8/8/8/8/8/8/4K3 b - - 0 1", 2, 13},
        {"4k3/8/8/8/8/8/8/4KR2 w - - 0 1", 2, 27},   {"4k3/8/8/8/8/8/8/4KR2 b - - 0 1", -2, -28},
        {"4k3/8/8/8/8/8/8/4KB2 w - - 0 1", 0, 0},    {"4k3/8/8/8/8/8/8/4KN2 b - - 0 1", 0, 0},
        {"8/8/8/8/8/2k5/2q5/2K5 w - - 0 1", -2, -1}, {"4k3/8/8/8/8/8/4P3/4K3 w - - 0 1", 2, 9},
        {"4k3/8/8/8/8/8/4P3/4K3 b - - 0 1", 0, 0},   {"8/4P3/8/8/8/8/8/4K2k w - - 0 1", 2, 1},
        {"8/4P3/8/8/8/8/8/4K2k b - - 0 1", -2, -2},  {"8/8/8/8/8/4k3/4p3/4K3 w - - 0 1", 0, 0},
        {"4k3/8/8/8/8/5n2/8/4K3 w - - 0 1", 0, 0},   {"4k3/8/8/8/2n5/8/8/4K2N b - - 0 1", 0, 0},
        {"4k3/8/8/8/8/8/1B6/4K2b w - - 0 1", 0, 0},  {"4k3/8/8/8/8/8/1n6/4K2N w - - 0 1", 0, 0},
        {"8/8/8/8/8/2k5/4n3/2K3N1 w - - 0 1", 0, 0},
    };
    for (const ProbeCase& c : cases) {
        Position pos;
        CHECK(pos.set(c.fen));
        const std::string fen_before = pos.fen();
        const Key key_before = pos.key();
        int wdl = 99;
        CHECK(tb.probe_wdl(pos, wdl));
        CHECK(wdl == c.wdl);
        CHECK(pos.fen() == fen_before);
        CHECK(pos.key() == key_before);
        int dtz = 99;
        CHECK(tb.probe_dtz(pos, dtz));
        CHECK(dtz == c.dtz);
        CHECK(pos.fen() == fen_before);
        CHECK(pos.key() == key_before);
    }

    // Пустой путь и несуществующий каталог: таблиц нет, без падений.
    {
        SyzygyTablebase empty_tb;
        SyzygyTablebase::LoadStats s = empty_tb.load("");
        CHECK(s.wdl == 0 && s.dtz == 0 && s.skipped == 0);
        CHECK(empty_tb.empty());
        s = empty_tb.load("/definitely/does/not/exist/pike-syzygy");
        CHECK(s.wdl == 0 && s.dtz == 0 && empty_tb.empty());
        Position pos;
        CHECK(pos.set("4k3/8/8/8/8/8/8/4KQ2 w - - 0 1"));
        int wdl = 99;
        int dtz = 99;
        CHECK(!empty_tb.probe_wdl(pos, wdl));
        CHECK(!empty_tb.probe_dtz(pos, dtz));
        CHECK(pos.fen() == "4k3/8/8/8/8/8/8/4KQ2 w - - 0 1");
    }

    // Несколько каталогов через ':'.
    {
        SyzygyTablebase multi_tb;
        const std::string paths = fixture_dir + ":/definitely/missing/dir";
        const SyzygyTablebase::LoadStats s = multi_tb.load(paths);
        CHECK(s.wdl == 7 && s.dtz == 7);
    }

    // Битые/чужие файлы пропускаются.
    {
        namespace fs = std::filesystem;
        std::error_code ec;
        const fs::path tmp = fs::temp_directory_path(ec) / "pike_syzygy_test_bad_fixtures";
        fs::remove_all(tmp, ec);
        fs::create_directories(tmp, ec);
        {
            std::ofstream out(tmp / "BADvK.rtbw", std::ios::binary);
            const std::string junk(80, 'x');
            out.write(junk.data(), static_cast<std::streamsize>(junk.size()));
        }
        {
            std::ofstream out(tmp / "KQvK.rtbw", std::ios::binary);
            out.write("short", 5);
        }
        {
            std::ofstream out(tmp / "notes.txt");
            out << "ignore";
        }
        {
            // Валидный по magic файл, но с испорченным телом: проба не падает.
            std::ifstream in(fixture_dir + "/KQvK.rtbw", std::ios::binary);
            std::string bytes((std::istreambuf_iterator<char>(in)),
                              std::istreambuf_iterator<char>());
            for (std::size_t i = 16; i < bytes.size(); ++i) {
                bytes[i] = static_cast<char>(0);
            }
            std::ofstream out(tmp / "KQvK_corrupt.rtbw", std::ios::binary);
            out.write(bytes.data(), static_cast<std::streamsize>(bytes.size()));
        }
        SyzygyTablebase bad_tb;
        const SyzygyTablebase::LoadStats s = bad_tb.load(tmp.string());
        CHECK(s.wdl == 0 && s.dtz == 0);
        CHECK(s.skipped >= 3);
        CHECK(bad_tb.empty());

        // Файл с верной сигнатурой/размером, но испорченным телом: загрузка
        // заголовка проходит, проба безопасно возвращает false без падения.
        const fs::path body_dir = tmp / "body";
        fs::create_directories(body_dir, ec);
        {
            std::ifstream in(fixture_dir + "/KQvK.rtbw", std::ios::binary);
            std::string bytes((std::istreambuf_iterator<char>(in)),
                              std::istreambuf_iterator<char>());
            for (std::size_t i = 16; i < bytes.size(); ++i) {
                bytes[i] = static_cast<char>(0);
            }
            std::ofstream out(body_dir / "KQvK.rtbw", std::ios::binary);
            out.write(bytes.data(), static_cast<std::streamsize>(bytes.size()));
        }
        SyzygyTablebase body_tb;
        const SyzygyTablebase::LoadStats body_stats = body_tb.load(body_dir.string());
        CHECK(body_stats.wdl == 1 && body_stats.dtz == 0);
        {
            Position pos;
            CHECK(pos.set("4k3/8/8/8/8/8/8/4KQ2 b - - 0 1"));
            int wdl = 99;
            int dtz = 99;
            CHECK(!body_tb.probe_wdl(pos, wdl));
            CHECK(!body_tb.probe_dtz(pos, dtz));
            CHECK(pos.fen() == "4k3/8/8/8/8/8/8/4KQ2 b - - 0 1");
        }
        fs::remove_all(tmp, ec);
    }

    // Рокировка не поддерживается таблицами: проба отклоняется.
    {
        Position pos;
        CHECK(pos.set("4k3/8/8/8/8/8/8/4K2R w K - 0 1"));
        int wdl = 99;
        int dtz = 99;
        CHECK(!tb.probe_wdl(pos, wdl));
        CHECK(!tb.probe_dtz(pos, dtz));
    }
    // En passant не даёт неверного результата: при отсутствии нужной
    // таблицы (KPvKP) проба недоступна, позиция не меняется.
    {
        Position pos;
        CHECK(pos.set("4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1"));
        const std::string before = pos.fen();
        int wdl = 99;
        int dtz = 99;
        CHECK(!tb.probe_wdl(pos, wdl));
        CHECK(!tb.probe_dtz(pos, dtz));
        CHECK(pos.fen() == before);
    }

    // Классификация WDL ±1/±2 с 50-ходовым правилом.
    int out = 99;
    CHECK(classify_syzygy_wdl(2, 0, true, 0, false, out) && out == 1);
    CHECK(classify_syzygy_wdl(-2, 0, true, 0, false, out) && out == -1);
    CHECK(classify_syzygy_wdl(1, 0, true, 0, false, out) && out == 0);
    CHECK(classify_syzygy_wdl(-1, 0, true, 0, false, out) && out == 0);
    CHECK(classify_syzygy_wdl(1, 50, true, 0, false, out) && out == 0);
    CHECK(classify_syzygy_wdl(-1, 50, true, 0, false, out) && out == 0);
    CHECK(classify_syzygy_wdl(1, 0, false, 0, false, out) && out == 1);
    CHECK(classify_syzygy_wdl(-1, 0, false, 0, false, out) && out == -1);
    CHECK(classify_syzygy_wdl(2, 50, false, 0, false, out) && out == 1);
    CHECK(classify_syzygy_wdl(-2, 50, false, 0, false, out) && out == -1);
    CHECK(classify_syzygy_wdl(2, 50, true, 10, true, out) && out == 1);
    CHECK(classify_syzygy_wdl(-2, 50, true, -10, true, out) && out == -1);
    CHECK(classify_syzygy_wdl(2, 90, true, 15, true, out) && out == 0);
    CHECK(classify_syzygy_wdl(-2, 90, true, -15, true, out) && out == 0);
    CHECK(!classify_syzygy_wdl(2, 50, true, 0, false, out));
    CHECK(!classify_syzygy_wdl(2, 50, true, 10, false, out));
    CHECK(!classify_syzygy_wdl(2, 90, true, 10, true, out));
    CHECK(!classify_syzygy_wdl(-2, 90, true, -10, true, out));
    CHECK(!classify_syzygy_wdl(2, 50, true, -10, true, out));
}

void test_syzygy_corrupt_bodies() {
    namespace fs = std::filesystem;
    const std::string fixture_dir = PIKE_TEST_FIXTURE_DIR;
    const auto read_file = [](const fs::path& path) {
        std::ifstream in(path, std::ios::binary);
        return std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
    };
    const auto write_file = [](const fs::path& path, const std::string& bytes) {
        std::ofstream out(path, std::ios::binary);
        out.write(bytes.data(), static_cast<std::streamsize>(bytes.size()));
    };
    std::error_code ec;
    const fs::path tmp = fs::temp_directory_path(ec) / "pike_syzygy_corrupt_bodies";
    fs::remove_all(tmp, ec);
    fs::create_directories(tmp, ec);

    const std::string good_wdl = read_file(fs::path(fixture_dir) / "KQvK.rtbw");
    const std::string good_dtz = read_file(fs::path(fixture_dir) / "KQvK.rtbz");
    const char* fen = "4k3/8/8/8/8/8/8/4KQ2 w - - 0 1";

    // Валидный заголовок/размер, но нулевая таблица размеров блоков и
    // смещённый индекс: разбор блока обязан быстро завершиться отказом.
    {
        std::string bad_dtz = good_dtz;
        CHECK(bad_dtz.size() > 686);
        // KQvK.rtbz: индексная запись на 662 (block=0, offset=0xffff),
        // таблица размеров блоков на 668 (9 записей по 2 байта).
        for (int i = 662; i < 666; ++i) {
            bad_dtz[static_cast<std::size_t>(i)] = 0;
        }
        bad_dtz[666] = static_cast<char>(0xff);
        bad_dtz[667] = static_cast<char>(0xff);
        for (int i = 668; i < 686; ++i) {
            bad_dtz[static_cast<std::size_t>(i)] = 0;
        }
        write_file(tmp / "KQvK.rtbw", good_wdl);
        write_file(tmp / "KQvK.rtbz", bad_dtz);
        SyzygyTablebase tb;
        const SyzygyTablebase::LoadStats stats = tb.load(tmp.string());
        CHECK(stats.wdl == 1 && stats.dtz == 1);
        Position pos;
        CHECK(pos.set(fen));
        const std::string before = pos.fen();
        int dtz = 99;
        const auto start = std::chrono::steady_clock::now();
        CHECK(!tb.probe_dtz(pos, dtz));
        const auto elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(
                                 std::chrono::steady_clock::now() - start)
                                 .count();
        CHECK(elapsed < 1000);
        CHECK(pos.fen() == before);
    }

    // Испорченный флаг стороны DTZ заставляет fallback уходить в цикл
    // ChangeStm; ограничение глубины должно вернуть отказ, а не зависнуть.
    {
        std::string bad_dtz = good_dtz;
        CHECK(bad_dtz.size() > 10);
        bad_dtz[10] = static_cast<char>(bad_dtz[10] ^ 0x01);
        write_file(tmp / "KQvK.rtbw", good_wdl);
        write_file(tmp / "KQvK.rtbz", bad_dtz);
        SyzygyTablebase tb;
        const SyzygyTablebase::LoadStats stats = tb.load(tmp.string());
        CHECK(stats.wdl == 1 && stats.dtz == 1);
        Position pos;
        CHECK(pos.set(fen));
        const std::string before = pos.fen();
        int wdl = 99;
        int dtz = 99;
        CHECK(tb.probe_wdl(pos, wdl) && wdl == 2);
        const auto start = std::chrono::steady_clock::now();
        CHECK(!tb.probe_dtz(pos, dtz));
        const auto elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(
                                 std::chrono::steady_clock::now() - start)
                                 .count();
        CHECK(elapsed < 1000);
        CHECK(pos.fen() == before);
    }

    // Усечения и порча полей заголовка/тела: без OOB и падений (в том
    // числе под ASan/UBSan).
    std::vector<std::string> variants;
    {
        std::string v = good_dtz;
        v.resize(16);
        variants.push_back(v);
    }
    {
        std::string v = good_dtz;
        v[11] = static_cast<char>(0xff); // blocksize
        variants.push_back(v);
    }
    {
        std::string v = good_dtz;
        v[12] = static_cast<char>(0xff); // idxbits
        variants.push_back(v);
    }
    {
        std::string v = good_dtz;
        for (int i = 14; i < 18; ++i) {
            v[static_cast<std::size_t>(i)] = static_cast<char>(0xff);
        }
        variants.push_back(v);
    }
    {
        std::string v = good_dtz;
        v[18] = 0; // max_len < min_len
        variants.push_back(v);
    }
    {
        std::string v = good_dtz;
        v[19] = static_cast<char>(0xff); // min_len
        variants.push_back(v);
    }
    {
        std::string v = good_dtz;
        v[32] = static_cast<char>(0xff); // num_syms
        v[33] = static_cast<char>(0xff);
        variants.push_back(v);
    }
    {
        std::string v = good_dtz;
        v[34] = 0; // цикл в таблице паттернов (s1=0, s2=0)
        v[35] = 0;
        v[36] = 0;
        variants.push_back(v);
    }
    {
        std::string v = good_dtz;
        for (int i = 662; i < 666; ++i) {
            v[static_cast<std::size_t>(i)] = static_cast<char>(0xff);
        }
        variants.push_back(v);
    }
    {
        std::string v = good_dtz;
        for (std::size_t i = 704; i < v.size(); ++i) {
            v[i] = 0;
        }
        variants.push_back(v);
    }
    for (const std::string& variant : variants) {
        write_file(tmp / "KQvK.rtbw", good_wdl);
        write_file(tmp / "KQvK.rtbz", variant);
        SyzygyTablebase tb;
        const SyzygyTablebase::LoadStats stats = tb.load(tmp.string());
        CHECK(stats.wdl == 1 && stats.dtz == 1);
        Position pos;
        CHECK(pos.set(fen));
        const std::string before = pos.fen();
        const Key before_key = pos.key();
        int wdl = 99;
        int dtz = 99;
        const auto start = std::chrono::steady_clock::now();
        tb.probe_wdl(pos, wdl);
        tb.probe_dtz(pos, dtz);
        const auto elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(
                                 std::chrono::steady_clock::now() - start)
                                 .count();
        CHECK(elapsed < 1000);
        CHECK(pos.fen() == before);
        CHECK(pos.key() == before_key);
    }

    // Зеркальное имя файла (KvKQ) находит таблицу и даёт те же значения.
    {
        const fs::path mirror_dir = tmp / "mirror";
        fs::create_directories(mirror_dir, ec);
        write_file(mirror_dir / "KvKQ.rtbw", good_wdl);
        write_file(mirror_dir / "KvKQ.rtbz", good_dtz);
        SyzygyTablebase tb;
        const SyzygyTablebase::LoadStats stats = tb.load(mirror_dir.string());
        CHECK(stats.wdl == 1 && stats.dtz == 1);
        struct Case {
            const char* fen;
            int wdl;
            int dtz;
        };
        const Case cases[] = {
            {"4k3/8/8/8/8/8/8/4KQ2 w - - 0 1", 2, 15},
            {"4k3/8/8/8/8/8/8/4KQ2 b - - 0 1", -2, -18},
            {"4k2q/8/8/8/8/8/8/4K3 w - - 0 1", -2, -16},
            {"4k2q/8/8/8/8/8/8/4K3 b - - 0 1", 2, 13},
        };
        for (const Case& c : cases) {
            Position pos;
            CHECK(pos.set(c.fen));
            int wdl = 99;
            int dtz = 99;
            CHECK(tb.probe_wdl(pos, wdl) && wdl == c.wdl);
            CHECK(tb.probe_dtz(pos, dtz) && dtz == c.dtz);
        }
    }

    // Неподдерживаемые материалы (>4 фигур или enc_type != 0) пропускаются.
    {
        const fs::path unsupported_dir = tmp / "unsupported";
        fs::create_directories(unsupported_dir, ec);
        write_file(unsupported_dir / "KQQvKQ.rtbw", good_wdl);
        write_file(unsupported_dir / "KRRvK.rtbw", good_wdl);
        SyzygyTablebase tb;
        const SyzygyTablebase::LoadStats stats = tb.load(unsupported_dir.string());
        CHECK(stats.wdl == 0 && stats.dtz == 0);
        CHECK(stats.skipped == 2);
        CHECK(tb.empty());
    }

    fs::remove_all(tmp, ec);
}

void test_syzygy_search() {
    const std::string fixture_dir = PIKE_TEST_FIXTURE_DIR;
    SyzygyTablebase tb;
    const SyzygyTablebase::LoadStats stats = tb.load(fixture_dir);
    CHECK(stats.wdl == 7 && stats.dtz == 7);

    // Без TB (nullptr / пустая таблица) результаты прежние, бит-в-бит.
    {
        Position pos;
        CHECK(pos.set("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"));
        TranspositionTable tt1(4);
        TranspositionTable tt2(4);
        TranspositionTable tt3(4);
        SearchLimits limits;
        limits.depth = 4;
        std::atomic<bool> stop{false};
        SearchInfo info1;
        SearchInfo info2;
        SearchInfo info3;
        const SearchResult r1 =
            search(pos, limits, stop, tt1, [&](const SearchInfo& i) { info1 = i; });
        SearchTablebaseConfig null_cfg;
        const SearchResult r2 = search(
            pos, limits, stop, tt2, [&](const SearchInfo& i) { info2 = i; }, {}, nullptr, nullptr,
            &null_cfg);
        SyzygyTablebase empty_tb;
        SearchTablebaseConfig empty_cfg;
        empty_cfg.tb = &empty_tb;
        const SearchResult r3 = search(
            pos, limits, stop, tt3, [&](const SearchInfo& i) { info3 = i; }, {}, nullptr, nullptr,
            &empty_cfg);
        CHECK(r1.nodes == r2.nodes && r1.nodes == r3.nodes);
        CHECK(r1.score == r2.score && r1.score == r3.score);
        CHECK(r1.best == r2.best && r1.best == r3.best);
        CHECK(info1.pv == info2.pv && info1.pv == info3.pv);
    }

    // KQvK победа: TB-оценка, лучший ход по DTZ, PV расширен и легален.
    {
        const char* fen = "4k3/8/8/8/8/8/8/4KQ2 w - - 0 1";
        SearchInfo info;
        const SearchResult res = search_with_tb(fen, 4, &tb, 1, 7, true, &info);
        CHECK(res.score == kTbWin);
        Position expect_pos;
        CHECK(expect_pos.set(fen));
        CHECK(res.best == expect_pos.move_from_uci("f1f6"));
        CHECK(info.pv.size() > 1);
        CHECK(info.pv.size() <= 20);
        Position pos;
        CHECK(pos.set(fen));
        CHECK(pv_is_legal_and_unique(pos, info.pv, res.best));
        int raw = 0;
        CHECK(tb.probe_wdl(pos, raw) && raw == 2);
        // Без TB оценка не TB-победа (ловим мутант «выключить пробу»).
        const SearchResult no_tb = search_with_tb(fen, 4, nullptr, 1, 7, true);
        CHECK(no_tb.score != kTbWin && std::abs(no_tb.score) < kTbWin - 1000);
    }

    // KQvK поражение (чёрные): отрицательная TB-оценка и легальный PV.
    {
        const char* fen = "4k3/8/8/8/8/8/8/4KQ2 b - - 0 1";
        SearchInfo info;
        const SearchResult res = search_with_tb(fen, 4, &tb, 1, 7, true, &info);
        CHECK(res.score == -kTbWin);
        CHECK(res.best != MOVE_NONE);
        Position pos;
        CHECK(pos.set(fen));
        CHECK(pv_is_legal_and_unique(pos, info.pv, res.best));
        CHECK(info.pv.size() > 1);
    }

    // Цветовая ориентация: чёрный ферзь (KvKQ) — для стороны хода проигрыш.
    {
        const char* fen = "4k2q/8/8/8/8/8/8/4K3 w - - 0 1";
        SearchInfo info;
        const SearchResult res = search_with_tb(fen, 4, &tb, 1, 7, true, &info);
        CHECK(res.score == -kTbWin);
        Position pos;
        CHECK(pos.set(fen));
        CHECK(pv_is_legal_and_unique(pos, info.pv, res.best));
    }

    // Ничьи KBvK/KNvK (известная ничья движка) и KBvKB/KNvKN (TB-ничья).
    for (const char* fen :
         {"4k3/8/8/8/8/8/8/4KB2 w - - 0 1", "4k3/8/8/8/8/8/8/4KN2 w - - 0 1",
          "4k3/8/8/8/8/8/1B6/4K2b w - - 0 1", "4k3/8/8/8/8/8/1n6/4K2N w - - 0 1"}) {
        SearchInfo info;
        const SearchResult res = search_with_tb(fen, 4, &tb, 1, 7, true, &info);
        CHECK(res.score == 0);
        Position pos;
        CHECK(pos.set(fen));
        CHECK(pv_is_legal_and_unique(pos, info.pv, res.best));
        CHECK(info.pv.size() > 1);
    }

    // TB-ничья без недостаточного материала: чёрный король бьёт ферзя.
    {
        const char* fen = "8/8/8/8/8/8/2k5/K1Q5 b - - 0 1";
        SearchInfo info;
        const SearchResult res = search_with_tb(fen, 4, &tb, 1, 7, true, &info);
        CHECK(res.score == 0);
        Position pos;
        CHECK(pos.set(fen));
        CHECK(pv_is_legal_and_unique(pos, info.pv, res.best));
    }

    // Фильтрация корня: ход-пат отсекается, выбирается оптимальный по DTZ.
    {
        const char* fen = "8/8/6K1/8/3Q4/8/8/7k w - - 0 1";
        SearchInfo info;
        const SearchResult res = search_with_tb(fen, 4, &tb, 1, 7, true, &info);
        CHECK(res.score == kTbWin);
        Position pos;
        CHECK(pos.set(fen));
        CHECK(res.best == pos.move_from_uci("d4b2"));
        CHECK(res.best != pos.move_from_uci("d4f2"));
        CHECK(pv_is_legal_and_unique(pos, info.pv, res.best));
    }

    // Терминальные корни: мат/пат до пробы, не TB-оценка.
    {
        const char* mate_fen = "8/8/8/8/8/2k5/2q5/2K5 w - - 0 1";
        const SearchResult mate_res = search_with_tb(mate_fen, 3, &tb, 1, 7, true);
        CHECK(mate_res.best == MOVE_NONE);
        CHECK(mate_res.score == -31000);
        const char* stale_fen = "7k/5Q2/6K1/8/8/8/8/8 b - - 0 1";
        SearchInfo stale_info;
        const SearchResult stale_res = search_with_tb(stale_fen, 3, &tb, 1, 7, true, &stale_info);
        CHECK(stale_res.best == MOVE_NONE);
        CHECK(stale_res.score == 0);
        CHECK(stale_info.pv.empty());
    }

    // 50-ходовое правило: при rule50=90 и Syzygy50MoveRule=true победа
    // превращается в ничью, при false — остаётся победой.
    {
        const char* fen = "4k3/8/8/8/8/8/8/4KQ2 w - - 90 1";
        Position pos;
        CHECK(pos.set(fen));
        int raw = 0;
        CHECK(tb.probe_wdl(pos, raw) && raw == 2);
        const SearchResult with_rule = search_with_tb(fen, 4, &tb, 1, 7, true);
        CHECK(with_rule.score == 0);
        const SearchResult without_rule = search_with_tb(fen, 4, &tb, 1, 7, false);
        CHECK(without_rule.score == kTbWin);
    }

    // SyzygyProbeLimit: 0 отключает; root limit=2 отключает; для TB в
    // дочернем узле 4-фигурный корень KQvKP (нет таблицы) -> после взятия
    // KQvK: limit=3 включает, limit=2 выключает.
    {
        const char* kqk = "4k3/8/8/8/8/8/8/4KQ2 w - - 0 1";
        CHECK(search_with_tb(kqk, 4, &tb, 1, 0, true).score != kTbWin);
        CHECK(search_with_tb(kqk, 4, &tb, 1, 2, true).score != kTbWin);
        SearchTablebaseConfig disabled_cfg;
        disabled_cfg.tb = &tb;
        disabled_cfg.probe_limit = 0;
        Position pos;
        CHECK(pos.set(kqk));
        TranspositionTable tt(4);
        SearchLimits limits;
        limits.depth = 4;
        std::atomic<bool> stop{false};
        const SearchResult disabled =
            search(pos, limits, stop, tt, {}, {}, nullptr, nullptr, &disabled_cfg);
        CHECK(disabled.score != kTbWin);
    }
    {
        const char* fen = "7k/3p4/8/8/Q7/8/8/K7 w - - 0 1";
        Position pos;
        CHECK(pos.set(fen));
        const SearchResult limit3 = search_with_tb(fen, 2, &tb, 1, 3, true);
        CHECK(std::abs(limit3.score) >= kTbWin - 10);
        CHECK(limit3.best == pos.move_from_uci("a4d7"));
        const SearchResult limit2 = search_with_tb(fen, 2, &tb, 1, 2, true);
        CHECK(std::abs(limit2.score) < kTbWin - 1000);
        const SearchResult depth2 = search_with_tb(fen, 2, &tb, 2, 3, true);
        CHECK(std::abs(depth2.score) < kTbWin - 1000);
        const SearchResult depth3 = search_with_tb(fen, 3, &tb, 2, 3, true);
        CHECK(std::abs(depth3.score) >= kTbWin - 10);
    }

    // searchmoves + TB: ограничение корневых ходов сохраняется.
    {
        const char* fen = "4k3/8/8/8/8/8/8/4KQ2 w - - 0 1";
        Position pos;
        CHECK(pos.set(fen));
        const Move only = pos.move_from_uci("e1d1");
        std::vector<Move> moves{only};
        SearchInfo info;
        const SearchResult res = search_with_tb(fen, 4, &tb, 1, 7, true, &info, moves);
        CHECK(res.score == kTbWin);
        CHECK(res.best == only);
        CHECK(pv_is_legal_and_unique(pos, info.pv, res.best));
    }
}

void test_network_fixture() {
    namespace fs = std::filesystem;
    const fs::path dir(PIKE_NETWORK_FIXTURE_DIR);
    const fs::path net_path = dir / "tiny_b1_silu.pkbn";
    const fs::path expected_path = dir / "tiny_b1_silu.expected";
    unload_eval_network();
    CHECK(!has_eval_network());

    Network net;
    std::string error;
    CHECK(net.load(net_path.string(), error));
    CHECK(net.loaded());
    CHECK(net.describe() == "B1 768->8->4->1 silu params=6193");
    CHECK(net.parameter_count() == 6193);

    std::ifstream expected(expected_path);
    CHECK(expected.good());
    std::string line;
    int checked = 0;
    while (std::getline(expected, line)) {
        if (line.empty()) {
            continue;
        }
        const std::size_t tab1 = line.find('\t');
        const std::size_t tab2 = line.find('\t', tab1 + 1);
        CHECK(tab1 != std::string::npos && tab2 != std::string::npos);
        if (tab1 == std::string::npos || tab2 == std::string::npos) {
            continue;
        }
        const float expected_logit = std::stof(line.substr(0, tab1));
        const int expected_cp = std::stoi(line.substr(tab1 + 1, tab2 - tab1 - 1));
        const std::string fen = line.substr(tab2 + 1);
        Position pos;
        CHECK(pos.set(fen));
        const float got = net.logit(pos);
        CHECK(std::abs(got - expected_logit) <= 1e-4f);
        CHECK(net.eval_cp(pos) == expected_cp);
        ++checked;
    }
    CHECK(checked == 8);

    // Глобальная загрузка для evaluate(): сеть имеет приоритет, unload
    // возвращает классический PeSTO.
    Position start;
    CHECK(start.set(START_FEN));
    const int classic_eval = evaluate(start);
    CHECK(load_eval_network(net_path.string(), error));
    CHECK(has_eval_network());
    CHECK(eval_network_parameters() == 6193);
    CHECK(eval_network_info() == net.describe());
    CHECK(evaluate(start) == net.eval_cp(start));
    {
        TranspositionTable net_tt(1);
        SearchLimits net_limits;
        net_limits.depth = 2;
        std::atomic<bool> net_stop{false};
        const SearchResult net_result = search(start, net_limits, net_stop, net_tt);
        CHECK(is_ok(net_result.best));
        CHECK(start.is_legal(net_result.best));
        CHECK(net_result.nodes > 0);
    }
    unload_eval_network();
    CHECK(!has_eval_network());
    CHECK(evaluate(start) == classic_eval);

    // Битый файл: неверная контрольная сумма, magic и версия отвергаются.
    const fs::path tmp_dir = fs::temp_directory_path() / "pike_network_test";
    std::error_code ec;
    fs::create_directories(tmp_dir, ec);
    const std::vector<std::uint8_t> original = [&]() {
        std::ifstream in(net_path, std::ios::binary);
        return std::vector<std::uint8_t>((std::istreambuf_iterator<char>(in)),
                                         std::istreambuf_iterator<char>());
    }();
    auto write_variant = [&](const char* name, const std::vector<std::uint8_t>& bytes) {
        const fs::path path = tmp_dir / name;
        std::ofstream out(path, std::ios::binary);
        out.write(reinterpret_cast<const char*>(bytes.data()),
                  static_cast<std::streamsize>(bytes.size()));
        return path;
    };
    std::vector<std::uint8_t> bad = original;
    bad.back() ^= 0x01U;
    const fs::path bad_sha = write_variant("bad_sha.pkbn", bad);
    Network bad_net;
    CHECK(!bad_net.load(bad_sha.string(), error));
    CHECK(!bad_net.loaded());
    CHECK(error.find("sha256") != std::string::npos);

    bad = original;
    bad[0] = static_cast<std::uint8_t>('X');
    const fs::path bad_magic = write_variant("bad_magic.pkbn", bad);
    CHECK(!bad_net.load(bad_magic.string(), error));
    CHECK(error.find("magic") != std::string::npos);

    bad = original;
    bad[4] = 99;
    const fs::path bad_version = write_variant("bad_version.pkbn", bad);
    CHECK(!bad_net.load(bad_version.string(), error));
    CHECK(error.find("версия") != std::string::npos);

    CHECK(!load_eval_network((tmp_dir / "missing.pkbn").string(), error));
    CHECK(!has_eval_network());
    fs::remove_all(tmp_dir, ec);
}

void test_uci_fuzz_syzygy() {
    UCI uci(1);
    uci.fuzz_input("uci\n"
                   "isready\n"
                   "setoption name SyzygyPath value /no/such path/with spaces:/other\n"
                   "setoption name SyzygyPath\n"
                   "setoption name SyzygyPath value\n"
                   "setoption name SyzygyProbeDepth value 0\n"
                   "setoption name SyzygyProbeDepth value 1\n"
                   "setoption name SyzygyProbeDepth value 101\n"
                   "setoption name Syzygy50MoveRule value maybe\n"
                   "setoption name Syzygy50MoveRule value false\n"
                   "setoption name SyzygyProbeLimit value 8\n"
                   "setoption name SyzygyProbeLimit value 0\n"
                   "setoption name SyzygyProbeLimit value 7\n"
                   "ucinewgame\n"
                   "quit\n");
    CHECK(true);
}

void test_ponder_search() {
    // 1. Во время pondering (ponderhit=false) наш soft/hard/movetime не
    // ограничивают поиск: идут все глубины до depth-лимита, даже если
    // часы уже далеко за hard и soft=hard=0/movetime=0.
    {
        Position pos;
        CHECK(pos.set("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"));
        TranspositionTable tt(1);
        std::atomic<bool> stop{false};
        std::atomic<bool> hit{false};
        long long fake_ms = 1000;
        std::vector<int> depths;
        SearchLimits limits;
        limits.depth = 4;
        limits.soft_time = 0;
        limits.hard_time = 0;
        const SearchResult res = search(
            pos, limits, stop, tt, [&](const SearchInfo& info) { depths.push_back(info.depth); },
            [&] { return fake_ms; }, nullptr, &hit);
        CHECK(res.depth == 4);
        CHECK(res.nodes > 0);
        CHECK(depths == std::vector<int>({1, 2, 3, 4}));
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
        CHECK(res.ponder != MOVE_NONE);
        Position child = pos;
        child.make_move(res.best);
        Position probe = child;
        CHECK(probe.is_legal(res.ponder));
    }
    {
        // То же для явного movetime=0.
        Position pos;
        CHECK(pos.set("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"));
        TranspositionTable tt(1);
        std::atomic<bool> stop{false};
        std::atomic<bool> hit{false};
        long long fake_ms = 1000;
        SearchLimits limits;
        limits.depth = 3;
        limits.movetime = 0;
        int info_count = 0;
        const SearchResult res = search(
            pos, limits, stop, tt, [&](const SearchInfo&) { ++info_count; },
            [&] { return fake_ms; }, nullptr, &hit);
        CHECK(res.depth == 3);
        CHECK(info_count == 3);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }
    {
        // Nodes-лимит продолжает действовать во время pondering.
        Position pos;
        CHECK(pos.set("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"));
        TranspositionTable tt(1);
        std::atomic<bool> stop{false};
        std::atomic<bool> hit{false};
        long long fake_ms = 0;
        SearchLimits limits;
        limits.depth = 8;
        limits.nodes = 500;
        limits.movetime = 10;
        const SearchResult res =
            search(pos, limits, stop, tt, {}, [&] { return fake_ms; }, nullptr, &hit);
        CHECK(res.nodes <= 500);
        CHECK(res.nodes > 0);
        CHECK(res.depth >= 1);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }

    // 2. После ponderhit бюджет считается от момента hit, а не от старта
    // pondering; поиск продолжается с того же места (без рестарта).
    {
        Position pos;
        CHECK(pos.set("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"));
        TranspositionTable tt(1);
        std::atomic<bool> stop{false};
        std::atomic<bool> hit{false};
        long long fake_ms = 0;
        std::vector<int> depths;
        std::vector<std::uint64_t> nodes_at_depth;
        SearchLimits limits;
        limits.depth = 6;
        limits.soft_time = 400;
        limits.hard_time = 10000;
        const SearchResult res = search(
            pos, limits, stop, tt,
            [&](const SearchInfo& info) {
                depths.push_back(info.depth);
                nodes_at_depth.push_back(info.nodes);
                if (info.depth == 1) {
                    // До hit время уже больше soft/2 и soft — должно
                    // игнорироваться в ponder-режиме.
                    fake_ms = 700;
                } else if (info.depth == 2) {
                    hit.store(true, std::memory_order_release);
                    fake_ms = 5000; // hit_base_ms_ зафиксирует 5000
                } else if (info.depth == 3) {
                    // 150 мс после hit: > soft/2 (200? нет), но прогноз
                    // 2*150=300 не укладывается в soft=400 -> стоп.
                    fake_ms = 5150;
                }
            },
            [&] { return fake_ms; }, nullptr, &hit);
        CHECK(depths == std::vector<int>({1, 2, 3}));
        CHECK(res.depth == 3);
        CHECK(nodes_at_depth.size() == 3);
        CHECK(res.nodes > nodes_at_depth[1]);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }
    {
        // Hard-дедлайн после hit: hard=100 мс от hit (raw=5000 -> 5100),
        // а не от старта поиска (иначе стоп был бы на depth 2).
        Position pos;
        CHECK(pos.set("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"));
        TranspositionTable tt(1);
        std::atomic<bool> stop{false};
        std::atomic<bool> hit{false};
        long long fake_ms = 0;
        std::vector<int> depths;
        SearchLimits limits;
        limits.depth = 6;
        limits.soft_time = 10000;
        limits.hard_time = 100;
        const SearchResult res = search(
            pos, limits, stop, tt,
            [&](const SearchInfo& info) {
                depths.push_back(info.depth);
                if (info.depth == 1) {
                    fake_ms = 1000; // до hit hard=100 уже превышен — игнор
                } else if (info.depth == 2) {
                    hit.store(true, std::memory_order_release);
                    fake_ms = 5000;
                } else if (info.depth == 3) {
                    fake_ms = 5100; // ровно hard от hit -> стоп до depth 4
                }
            },
            [&] { return fake_ms; }, nullptr, &hit);
        CHECK(depths == std::vector<int>({1, 2, 3}));
        CHECK(res.depth == 3);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }

    // 3. ponderhit до старта поиска: сразу обычный режим, бюджет от старта.
    {
        Position pos;
        CHECK(pos.set("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"));
        TranspositionTable tt(1);
        std::atomic<bool> stop{false};
        std::atomic<bool> hit{true};
        long long fake_ms = 0;
        int info_count = 0;
        SearchLimits limits;
        limits.depth = 6;
        limits.movetime = 100;
        const SearchResult res = search(
            pos, limits, stop, tt,
            [&](const SearchInfo& info) {
                ++info_count;
                if (info.depth == 1) {
                    fake_ms = 99;
                } else if (info.depth == 2) {
                    fake_ms = 100; // hard от старта: дальше не идём
                }
            },
            [&] { return fake_ms; }, nullptr, &hit);
        CHECK(res.depth == 2);
        CHECK(info_count == 2);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
    }
    {
        // Контроль: тот же hit=true, но без ponder-указателя — то же время.
        Position pos;
        CHECK(pos.set("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"));
        TranspositionTable tt(1);
        std::atomic<bool> stop{false};
        long long fake_ms = 0;
        int info_count = 0;
        SearchLimits limits;
        limits.depth = 6;
        limits.movetime = 100;
        const SearchResult res = search(
            pos, limits, stop, tt,
            [&](const SearchInfo& info) {
                ++info_count;
                if (info.depth == 1) {
                    fake_ms = 99;
                } else if (info.depth == 2) {
                    fake_ms = 100;
                }
            },
            [&] { return fake_ms; });
        CHECK(res.depth == 2);
        CHECK(info_count == 2);
    }

    // 4. stop во время pondering прерывает поиск без ponderhit.
    {
        Position pos;
        CHECK(pos.set("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"));
        TranspositionTable tt(1);
        std::atomic<bool> stop{false};
        std::atomic<bool> hit{false};
        long long fake_ms = 1000;
        int info_count = 0;
        SearchLimits limits;
        limits.depth = 8;
        limits.movetime = 1;
        const SearchResult res = search(
            pos, limits, stop, tt,
            [&](const SearchInfo& info) {
                ++info_count;
                if (info.depth == 2) {
                    stop.store(true, std::memory_order_release);
                }
            },
            [&] { return fake_ms; }, nullptr, &hit);
        CHECK(res.depth == 2);
        CHECK(info_count == 2);
        CHECK(res.best != MOVE_NONE && pos.is_legal(res.best));
        CHECK(res.ponder != MOVE_NONE);
    }

    // 5. Предсказание ответа из PV и fallback из TT дочерней позиции.
    {
        Position pos;
        CHECK(pos.set("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"));
        TranspositionTable tt(1);
        std::atomic<bool> stop{false};
        SearchLimits limits;
        limits.depth = 3;
        SearchInfo last;
        const SearchResult res =
            search(pos, limits, stop, tt, [&](const SearchInfo& info) { last = info; });
        CHECK(res.ponder != MOVE_NONE);
        CHECK(last.pv.size() >= 2);
        CHECK(last.pv[0] == res.best);
        CHECK(res.ponder == last.pv[1]);
        Position child = pos;
        child.make_move(res.best);
        Position probe = child;
        CHECK(probe.is_legal(res.ponder));

        // TT-fallback: поиск остановлен до первой итерации (movetime=0),
        // PV пуст, но в TT дочерней позиции есть легальный ответ.
        TranspositionTable tt_empty(1);
        SearchLimits stop_limits;
        stop_limits.movetime = 0;
        std::atomic<bool> stop2{false};
        const SearchResult stopped = search(pos, stop_limits, stop2, tt_empty);
        CHECK(stopped.best != MOVE_NONE && pos.is_legal(stopped.best));
        CHECK(stopped.depth == 0);
        CHECK(stopped.ponder == MOVE_NONE);

        Position tt_child = pos;
        tt_child.make_move(stopped.best);
        Move legal_reply = MOVE_NONE;
        MoveList moves;
        generate_pseudo_legal(tt_child, moves);
        for (int i = 0; i < moves.size; ++i) {
            Position probe = tt_child;
            if (probe.is_legal(moves.moves[i])) {
                legal_reply = moves.moves[i];
                break;
            }
        }
        CHECK(legal_reply != MOVE_NONE);
        TranspositionTable tt_reply(1);
        tt_reply.store(tt_child.key(), 0, 5, 0, TT_EXACT, legal_reply, tt_child.rule50());
        {
            std::atomic<bool> stop3{false};
            const SearchResult res_tt = search(pos, stop_limits, stop3, tt_reply);
            CHECK(res_tt.best == stopped.best);
            CHECK(res_tt.ponder == legal_reply);
        }
        // Нелегальный TT-ход после best не становится предсказанием.
        const Move white_move = pos.move_from_uci("e2e4");
        CHECK(white_move != MOVE_NONE);
        CHECK(!tt_child.is_legal(white_move));
        TranspositionTable tt_bad(1);
        tt_bad.store(tt_child.key(), 0, 5, 0, TT_EXACT, white_move, tt_child.rule50());
        {
            std::atomic<bool> stop4{false};
            const SearchResult res_bad = search(pos, stop_limits, stop4, tt_bad);
            CHECK(res_bad.best == stopped.best);
            CHECK(res_bad.ponder == MOVE_NONE);
        }
    }
    {
        // Терминальный корень (мат): best=0000, предсказания нет.
        Position mated;
        CHECK(mated.set("7k/6Q1/6K1/8/8/8/8/8 b - - 0 1"));
        CHECK(mated.in_check());
        TranspositionTable tt(1);
        std::atomic<bool> stop{false};
        SearchLimits limits;
        limits.depth = 2;
        const SearchResult res = search(mated, limits, stop, tt);
        CHECK(res.best == MOVE_NONE);
        CHECK(res.ponder == MOVE_NONE);
    }
}

void run_perft_cases(const PerftCase* cases, std::size_t count) {
    for (std::size_t i = 0; i < count; ++i) {
        const PerftCase& tc = cases[i];
        Position pos;
        if (!pos.set(tc.fen)) {
            std::cerr << "bad FEN in perft case " << tc.name << '\n';
            ++failures;
            continue;
        }
        const auto start = std::chrono::steady_clock::now();
        const std::uint64_t nodes = perft(pos, tc.depth);
        const auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                            std::chrono::steady_clock::now() - start)
                            .count();
        const bool ok = nodes == tc.expected;
        std::cout << (ok ? "ok   " : "FAIL ") << tc.name << ": " << nodes << " (expected "
                  << tc.expected << ") " << ms << " ms";
        if (ms > 0) {
            std::cout << " " << (nodes / static_cast<std::uint64_t>(ms)) << " knps";
        }
        std::cout << '\n';
        CHECK(ok);
        CHECK(pos.fen() == std::string(tc.fen));
    }
}

} // namespace

int main(int argc, char** argv) {
    init_bitboards();
    Zobrist::init();

    bool quick_only = false;
    bool full = false;
    for (int i = 1; i < argc; ++i) {
        const std::string_view arg = argv[i];
        if (arg == "--quick") {
            quick_only = true;
        } else if (arg == "--full") {
            full = true;
        } else {
            std::cerr << "unknown argument: " << arg << '\n';
            return 2;
        }
    }

    if (full) {
        test_attacks();
        test_fen();
        test_zobrist_and_undo();
        test_tt_and_null_move();
        test_tt_clusters_eval_aging();
        test_move_parsing();
        test_soft_gate();
        test_time_management();
        test_lmr_reduction();
        test_check_extension();
        test_rfp();
        test_razor();
        test_lmp();
        test_iir();
        test_history_gravity();
        test_search_state();
        test_see();
        test_movepicker();
        test_movepicker_heuristics();
        test_known_draw_pv();
        test_search();
        test_search_rfp();
        test_search_razoring();
        test_search_lmp();
        test_search_iir();
        test_search_history_persistence();
        test_syzygy_probe();
        test_syzygy_corrupt_bodies();
        test_syzygy_search();
        test_network_fixture();
        test_uci_fuzz_syzygy();
        test_ponder_search();
        run_perft_cases(kQuickPerft, sizeof(kQuickPerft) / sizeof(kQuickPerft[0]));
        run_perft_cases(kFullPerft, sizeof(kFullPerft) / sizeof(kFullPerft[0]));
    } else if (quick_only) {
        run_perft_cases(kQuickPerft, sizeof(kQuickPerft) / sizeof(kQuickPerft[0]));
    } else {
        test_attacks();
        test_fen();
        test_zobrist_and_undo();
        test_tt_and_null_move();
        test_tt_clusters_eval_aging();
        test_move_parsing();
        test_soft_gate();
        test_time_management();
        test_lmr_reduction();
        test_check_extension();
        test_rfp();
        test_razor();
        test_lmp();
        test_iir();
        test_history_gravity();
        test_search_state();
        test_see();
        test_movepicker();
        test_movepicker_heuristics();
        test_known_draw_pv();
        test_search();
        test_search_rfp();
        test_search_razoring();
        test_search_lmp();
        test_search_iir();
        test_search_history_persistence();
        test_syzygy_probe();
        test_syzygy_corrupt_bodies();
        test_syzygy_search();
        test_network_fixture();
        test_uci_fuzz_syzygy();
        test_ponder_search();
        run_perft_cases(kQuickPerft, sizeof(kQuickPerft) / sizeof(kQuickPerft[0]));
    }

    if (failures != 0) {
        std::cerr << failures << " failure(s)\n";
        return 1;
    }
    std::cout << "all ok\n";
    return 0;
}
