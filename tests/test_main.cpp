#include "bitboard.h"
#include "eval.h"
#include "movegen.h"
#include "perft.h"
#include "position.h"
#include "search.h"
#include "tt.h"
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

void test_tt_and_null_move() {
    static_assert(sizeof(TTEntry) == 32);
    TranspositionTable tt(1);
    CHECK(tt.probe(12345) == nullptr);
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

    // U8: go infinite игнорирует movetime/depth/nodes и soft/hard time;
    // единственный ограничитель — stop.
    {
        Position inf_pos;
        CHECK(inf_pos.set(START_FEN));
        TranspositionTable tt_inf(1);
        SearchLimits inf_limits;
        inf_limits.infinite = true;
        inf_limits.depth = 1;
        inf_limits.nodes = 1;
        inf_limits.movetime = 0;
        inf_limits.soft_time = 0;
        inf_limits.hard_time = 0;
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
            if (entry->flag != TT_EXACT) {
                saw_non_exact_flag = true;
            }
        }
        CHECK(saw_child);
        CHECK(saw_non_exact_flag);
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

        // Результат с прогретым чужой историей TT совпадает со свежим TT.
        TranspositionTable tt_history_fresh(1);
        const SearchResult shared_res = search(hist_b, history_limits, history_stop, tt_history);
        const SearchResult fresh_res =
            search(hist_b, history_limits, history_stop, tt_history_fresh);
        CHECK(shared_res.score == fresh_res.score);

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
        test_tt_and_null_move();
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
