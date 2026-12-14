#include "bitboard.h"
#include "movegen.h"
#include "perft.h"
#include "position.h"
#include "zobrist.h"

#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <string>
#include <string_view>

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
    };
    for (const char* f : bad_fens) {
        Position pos;
        const std::string before = pos.fen();
        CHECK(!pos.set(f));
        CHECK(pos.fen() == before);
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

    CHECK(capture.set("rnbqkbnr/pppppppp/8/8/3pP3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1"));
    CHECK(capture.key() != no_ep.key());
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
        run_perft_cases(kQuickPerft, sizeof(kQuickPerft) / sizeof(kQuickPerft[0]));
        run_perft_cases(kFullPerft, sizeof(kFullPerft) / sizeof(kFullPerft[0]));
    } else if (quick_only) {
        run_perft_cases(kQuickPerft, sizeof(kQuickPerft) / sizeof(kQuickPerft[0]));
    } else {
        test_attacks();
        test_fen();
        test_zobrist_and_undo();
        run_perft_cases(kQuickPerft, sizeof(kQuickPerft) / sizeof(kQuickPerft[0]));
    }

    if (failures != 0) {
        std::cerr << failures << " failure(s)\n";
        return 1;
    }
    std::cout << "all ok\n";
    return 0;
}
