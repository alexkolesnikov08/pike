#include "bitboard.h"
#include "eval.h"
#include "movegen.h"
#include "perft.h"
#include "position.h"
#include "search.h"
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

    CHECK(capture.set("rnbqkbnr/ppp1pppp/8/8/3pP3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1"));
    CHECK(capture.key() != no_ep.key());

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

void test_search() {
    Position pos;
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
    const SearchResult opening = search(pos, limits, stop);
    CHECK(opening.best != MOVE_NONE);
    CHECK(opening.nodes > 0);
    CHECK(pos.is_legal(opening.best));

    // Мат в один: Qb8#.
    CHECK(pos.set("7k/8/6K1/8/8/8/8/1Q6 w - - 0 1"));
    limits.depth = 2;
    const SearchResult mate = search(pos, limits, stop);
    CHECK(mate.best == make_move(SQ_B1, SQ_B8));
    CHECK(mate.score > 30000);

    // Пат: ходов нет, оценка 0.
    CHECK(pos.set("7k/5Q2/6K1/8/8/8/8/8 b - - 0 1"));
    const SearchResult stalemate = search(pos, limits, stop);
    CHECK(stalemate.best == MOVE_NONE);
    CHECK(stalemate.score == 0);

    // Заранее взведённый stop: поиск обязан вернуть легальный ход, а не 0.
    CHECK(pos.set(START_FEN));
    std::atomic<bool> already_stopped{true};
    const SearchResult stopped = search(pos, limits, already_stopped);
    CHECK(stopped.best != MOVE_NONE);
    CHECK(pos.is_legal(stopped.best));

    // 50-ходовое правило и недостаточный материал — ничья.
    CHECK(pos.set("7k/8/8/8/8/8/8/KQ6 w - - 100 1"));
    const SearchResult fifty = search(pos, limits, stop);
    CHECK(fifty.score == 0);
    CHECK(pos.set("7k/8/8/8/8/8/8/K6K w - - 0 1") == false); // два белых короля
    CHECK(pos.set("7k/8/8/8/8/8/8/K7 w - - 0 1"));
    const SearchResult bare = search(pos, limits, stop);
    CHECK(bare.score == 0);

    // Повторение стартовой позиции (дважды) — поиск видит ничью.
    CHECK(pos.set(START_FEN));
    for (const char* move : {"g1f3", "g8f6", "f3g1", "f6g8"}) {
        const Move m = pos.move_from_uci(move);
        CHECK(m != MOVE_NONE);
        CHECK(pos.is_legal(m));
        pos.make_move(m);
    }
    const SearchResult repetition = search(pos, limits, stop);
    CHECK(repetition.score == 0);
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
        test_move_parsing();
        test_search();
        run_perft_cases(kQuickPerft, sizeof(kQuickPerft) / sizeof(kQuickPerft[0]));
        run_perft_cases(kFullPerft, sizeof(kFullPerft) / sizeof(kFullPerft[0]));
    } else if (quick_only) {
        run_perft_cases(kQuickPerft, sizeof(kQuickPerft) / sizeof(kQuickPerft[0]));
    } else {
        test_attacks();
        test_fen();
        test_zobrist_and_undo();
        test_move_parsing();
        test_search();
        run_perft_cases(kQuickPerft, sizeof(kQuickPerft) / sizeof(kQuickPerft[0]));
    }

    if (failures != 0) {
        std::cerr << failures << " failure(s)\n";
        return 1;
    }
    std::cout << "all ok\n";
    return 0;
}
