#include "bitboard.h"
#include "movegen.h"
#include "perft.h"
#include "search.h"
#include "uci.h"

#include <algorithm>
#include <charconv>
#include <chrono>
#include <cstdlib>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>

namespace pike {

namespace {

using Clock = std::chrono::steady_clock;

constexpr const char* kEngineName = "Pike 0.1.0";

struct BenchPosition {
    const char* fen;
    int depth;
};

constexpr BenchPosition kBenchPositions[] = {
    {"rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1", 4},
    {"r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1", 4},
    {"8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1", 4},
    {"r3k2r/Pppp1ppp/1b3nbN/nP6/BBP1P3/q4N2/Pp1P2PP/R2Q1RK1 w kq - 0 1", 4},
    {"rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8", 3},
    {"r4rk1/1pp1qppp/p1np1n2/2b1p1B1/2B1P1b1/P1NP1N2/1PP1QPPP/R4RK1 w - - 0 10", 3},
};

long long elapsed_ms(Clock::time_point start) {
    return std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now() - start).count();
}

} // namespace

UCI::UCI() = default;

void UCI::send(std::string_view line) {
    std::lock_guard<std::mutex> lock(output_mutex_);
    std::cout << line << '\n' << std::flush;
}

void UCI::cmd_uci() {
    send("id name " + std::string(kEngineName));
    send("id author Pike");
    send("option name Hash type spin default 32 min 1 max 512");
    send("uciok");
}

void UCI::cmd_setoption(std::istringstream& is) {
    std::string token;
    if (!(is >> token) || token != "name") {
        return;
    }
    std::string name;
    std::string value;
    std::string part;
    while (is >> part) {
        if (part == "value") {
            is >> value;
            break;
        }
        if (!name.empty()) {
            name += ' ';
        }
        name += part;
    }
    if (name != "Hash") {
        return;
    }
    int mb = 0;
    const auto result = std::from_chars(value.data(), value.data() + value.size(), mb);
    if (value.empty() || result.ec != std::errc{} || result.ptr != value.data() + value.size() ||
        mb < 1 || mb > 512) {
        send("info string invalid Hash value");
        return;
    }
    // resize/clear нельзя делать, пока фоновый поиск читает TT.
    stop_search(false);
    tt_.resize(static_cast<std::size_t>(mb));
}

void UCI::cmd_display() {
    std::ostringstream out;
    for (int rank = RANK_8; rank >= RANK_1; --rank) {
        out << rank + 1 << " ";
        for (int file = FILE_A; file <= FILE_H; ++file) {
            const Piece pc = pos_.piece_on(make_square(file, rank));
            out << ' ';
            out << (pc == NO_PIECE ? '.' : piece_char(pc));
        }
        out << '\n';
    }
    out << "  a b c d e f g h\n";
    out << "fen: " << pos_.fen() << '\n';
    out << "key: " << std::hex << pos_.key() << std::dec << '\n';
    send(out.str());
}

void UCI::cmd_position(std::istringstream& is) {
    stop_search(false);

    std::string token;
    if (!(is >> token)) {
        return;
    }

    Position next;
    std::string moves_token;

    if (token == "startpos") {
        if (!next.set(START_FEN)) {
            send("info string failed to set startpos");
            return;
        }
        if (is >> moves_token && moves_token != "moves") {
            send("info string unexpected token after startpos: " + moves_token);
            return;
        }
    } else if (token == "fen") {
        std::string fen;
        std::string part;
        while (is >> part) {
            if (part == "moves") {
                moves_token = part;
                break;
            }
            if (!fen.empty()) {
                fen += ' ';
            }
            fen += part;
        }
        if (!next.set(fen)) {
            send("info string invalid fen");
            return;
        }
    } else {
        send("info string expected startpos or fen");
        return;
    }

    if (moves_token == "moves") {
        while (is >> token) {
            const Move m = next.move_from_uci(token);
            if (m == MOVE_NONE || !next.is_legal(m)) {
                send("info string illegal move: " + token);
                return;
            }
            next.make_move(m);
        }
    }

    pos_ = std::move(next);
}

void UCI::start_search(const Limits& limits) {
    stop_search(true);
    suppress_bestmove_.store(false, std::memory_order_release);
    stop_.store(false, std::memory_order_release);

    const Position snapshot = pos_;
    search_thread_ = std::thread([this, snapshot, limits]() {
        SearchLimits search_limits;
        search_limits.depth = limits.depth;
        search_limits.nodes = limits.nodes;
        search_limits.movetime = limits.movetime;
        search_limits.infinite = limits.infinite;

        // P3 time management: soft проверяется между итерациями, hard —
        // в поиске каждые 1024 узла. База: usable/20 + inc/2,
        // hard <= min(3*soft, 0.81*usable); оставляем Move Overhead.
        if (!search_limits.infinite && search_limits.movetime < 0 && search_limits.depth <= 0 &&
            search_limits.nodes <= 0) {
            const Color us = snapshot.side_to_move();
            constexpr long long kMaxClock = 24LL * 60 * 60 * 1000; // сатурация 24 ч
            const long long raw_remaining = us == WHITE ? limits.wtime : limits.btime;
            const long long raw_increment = us == WHITE ? limits.winc : limits.binc;
            if (raw_remaining >= 0) {
                constexpr long long kMoveOverhead = 30;
                constexpr long long kMinThink = 20;
                const long long remaining = std::min(raw_remaining, kMaxClock);
                const long long increment = std::clamp(raw_increment, 0LL, kMaxClock);
                const long long usable = std::max(0LL, remaining - kMoveOverhead);
                const int div = limits.movestogo > 0 ? std::max(1, limits.movestogo) : 20;
                const long long base = std::min(usable / div + increment / 2, kMaxClock);
                long long soft = base;
                long long hard = std::min(3 * base, (81 * usable) / 100);
                if (hard < soft) {
                    soft = hard;
                }
                if (usable <= 2) {
                    soft = 0;
                    hard = 0;
                } else if (soft > 0 && soft < kMinThink) {
                    soft = std::min(hard, kMinThink);
                }
                search_limits.soft_time = std::max(0LL, soft);
                search_limits.hard_time = std::max(0LL, hard);
            }
        }
        if (!search_limits.infinite && search_limits.movetime < 0 && search_limits.soft_time < 0 &&
            search_limits.hard_time < 0 && search_limits.depth <= 0 && search_limits.nodes <= 0) {
            search_limits.depth = 6;
        }

        const auto on_info = [this](const SearchInfo& info) {
            std::ostringstream out;
            out << "info depth " << info.depth << " score ";
            constexpr int kMate = 31000;
            if (std::abs(info.score) > kMate - 128) {
                const int plies = kMate - std::abs(info.score);
                const int moves = (plies + 1) / 2;
                out << "mate " << (info.score > 0 ? moves : -moves);
            } else {
                out << "cp " << info.score;
            }
            out << " nodes " << info.nodes << " time " << info.time_ms;
            if (!info.pv.empty()) {
                out << " pv";
                for (const Move move : info.pv) {
                    out << ' ' << move_to_uci(move);
                }
            }
            send(out.str());
        };

        const SearchResult result = search(snapshot, search_limits, stop_, tt_, on_info);

        // UCI: в режиме infinite bestmove уходит только после stop.
        if (limits.infinite) {
            while (!stop_.load(std::memory_order_acquire)) {
                std::this_thread::sleep_for(std::chrono::milliseconds(1));
            }
        }

        if (!suppress_bestmove_.load(std::memory_order_acquire)) {
            send("bestmove " + move_to_uci(result.best));
        }
    });
}

void UCI::stop_search(bool emit_bestmove) {
    if (search_thread_.joinable()) {
        if (!emit_bestmove) {
            suppress_bestmove_.store(true, std::memory_order_release);
        }
        stop_.store(true, std::memory_order_release);
        search_thread_.join();
    }
}

void UCI::cmd_go(std::istringstream& is) {
    Limits limits;
    bool ponder = false;
    std::string token;
    while (is >> token) {
        if (token == "infinite") {
            limits.infinite = true;
        } else if (token == "ponder") {
            ponder = true;
        } else if (token == "wtime" || token == "btime" || token == "winc" || token == "binc" ||
                   token == "movetime" || token == "movestogo" || token == "depth" ||
                   token == "nodes" || token == "mate") {
            long long value = 0;
            if (!(is >> value)) {
                break;
            }
            if (token == "wtime") {
                limits.wtime = value;
            } else if (token == "btime") {
                limits.btime = value;
            } else if (token == "winc") {
                limits.winc = value;
            } else if (token == "binc") {
                limits.binc = value;
            } else if (token == "movetime") {
                limits.movetime = value;
            } else if (token == "movestogo") {
                limits.movestogo = static_cast<int>(value);
            } else if (token == "depth") {
                limits.depth = static_cast<int>(value);
            } else if (token == "nodes") {
                limits.nodes = value;
            }
        } else {
            // Неизвестный токен (searchmoves и будущие расширения) не должен
            // обрывать разбор следующих лимитов.
            continue;
        }
    }

    if (ponder) {
        // Ponder не рекламируется и не поддерживается: не запускаем поиск,
        // иначе GUI получит bestmove, которого не ждёт.
        send("info string ponder not supported");
        return;
    }
    start_search(limits);
}

void UCI::cmd_perft(std::istringstream& is) {
    stop_search(false);

    int depth = 1;
    is >> depth;
    if (depth < 1 || depth > 6) {
        send("info string perft depth must be 1..6 (full perft — pike_tests --full)");
        return;
    }

    Position pos = pos_;
    const auto start = Clock::now();
    const std::uint64_t nodes = perft(pos, depth);
    const long long ms = elapsed_ms(start);
    const long long nps = ms > 0 ? static_cast<long long>(nodes) * 1000 / ms : 0;

    std::ostringstream out;
    out << "info string perft depth " << depth << " nodes " << nodes << " time_ms " << ms << " nps "
        << nps;
    send(out.str());
}

void UCI::cmd_bench() {
    stop_search(false);

    const auto start = Clock::now();
    std::uint64_t total = 0;

    for (const auto& entry : kBenchPositions) {
        Position pos;
        if (!pos.set(entry.fen)) {
            send("info string bench: bad fen");
            return;
        }
        const std::uint64_t nodes = perft(pos, entry.depth);
        total += nodes;

        std::ostringstream out;
        out << "info string bench depth " << entry.depth << " nodes " << nodes << " fen "
            << entry.fen;
        send(out.str());
    }

    const long long ms = elapsed_ms(start);
    std::ostringstream out;
    out << "Nodes searched : " << total << "\ntime_ms : " << ms;
    send(out.str());
}

void UCI::loop() {
    init_bitboards();

    std::string line;
    while (std::getline(std::cin, line)) {
        std::istringstream is(line);
        std::string token;
        if (!(is >> token)) {
            continue;
        }

        if (token == "uci") {
            cmd_uci();
        } else if (token == "isready") {
            send("readyok");
        } else if (token == "position") {
            cmd_position(is);
        } else if (token == "go") {
            stop_search(true);
            cmd_go(is);
        } else if (token == "stop") {
            stop_search(true);
        } else if (token == "quit") {
            stop_search(false);
            break;
        } else if (token == "perft") {
            cmd_perft(is);
        } else if (token == "bench") {
            cmd_bench();
        } else if (token == "d") {
            cmd_display();
        } else if (token == "setoption") {
            cmd_setoption(is);
        } else if (token == "ucinewgame") {
            stop_search(false);
            tt_.clear();
        } else if (token == "ponderhit") {
            // Ponder не поддерживается.
        } else {
            send("info string unknown command: " + token);
        }
    }

    stop_search(false);
}

} // namespace pike
