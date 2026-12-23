// SPDX-License-Identifier: GPL-3.0-or-later
#include "bitboard.h"
#include "eval.h"
#include "movegen.h"
#include "perft.h"
#include "search.h"
#include "uci.h"

#include <algorithm>
#include <charconv>
#include <chrono>
#include <cstdlib>
#include <exception>
#include <iostream>
#include <limits>
#include <memory>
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

std::string lower_ascii(std::string_view text) {
    std::string out(text);
    for (char& c : out) {
        if (c >= 'A' && c <= 'Z') {
            c = static_cast<char>(c - 'A' + 'a');
        }
    }
    return out;
}

bool parse_int64_strict(std::string_view text, long long& out) {
    if (text.empty()) {
        return false;
    }
    long long value = 0;
    const char* begin = text.data();
    const char* end = begin + text.size();
    const auto result = std::from_chars(begin, end, value);
    if (result.ec != std::errc{} || result.ptr != end) {
        return false;
    }
    out = value;
    return true;
}

} // namespace

UCI::UCI(std::size_t hash_mb) : tt_(hash_mb) {}

void UCI::send(std::string_view line) {
    if (fuzz_mode_) {
        return;
    }
    std::lock_guard<std::mutex> lock(output_mutex_);
    std::cout << line << '\n' << std::flush;
}

void UCI::cmd_uci() {
    send("id name " + std::string(kEngineName));
    send("id author Pike");
    send("option name Hash type spin default 32 min 1 max 512");
    send("option name Move Overhead type spin default 30 min 0 max 5000");
    send("option name EvalFile type string default <empty>");
    send("option name Ponder type check default false");
    send("option name SyzygyPath type string default <empty>");
    send("option name SyzygyProbeDepth type spin default 1 min 1 max 100");
    send("option name Syzygy50MoveRule type check default true");
    send("option name SyzygyProbeLimit type spin default 7 min 0 max 7");
    send("uciok");
}

void UCI::cmd_setoption(std::istringstream& is) {
    std::string token;
    if (!(is >> token) || lower_ascii(token) != "name") {
        return;
    }
    std::string name;
    std::string part;
    bool found_value = false;
    while (is >> part) {
        if (lower_ascii(part) == "value") {
            found_value = true;
            break;
        }
        if (!name.empty()) {
            name += ' ';
        }
        name += part;
    }
    const std::string lower_name = lower_ascii(name);
    if (lower_name == "evalfile") {
        if (!found_value) {
            send("info string invalid EvalFile value");
            return;
        }
        std::string path;
        std::getline(is, path);
        std::size_t start = 0;
        while (start < path.size() && (path[start] == ' ' || path[start] == '\t')) {
            ++start;
        }
        std::size_t end = path.size();
        while (end > start &&
               (path[end - 1] == ' ' || path[end - 1] == '\t' || path[end - 1] == '\r')) {
            --end;
        }
        path = path.substr(start, end - start);
        if (fuzz_mode_) {
            return;
        }
        stop_search(false);
        if (path.empty()) {
            unload_eval_network();
            send("info string EvalFile cleared (classical eval)");
            return;
        }
        std::string error;
        if (!load_eval_network(path, error)) {
            unload_eval_network();
            send("info string EvalFile load failed: " + error + " (classical eval)");
            return;
        }
        send("info string EvalFile loaded: " + eval_network_info());
        return;
    }
    if (lower_name == "syzygypath") {
        if (!found_value) {
            send("info string invalid SyzygyPath value");
            return;
        }
        std::string value;
        std::getline(is, value);
        std::size_t start = 0;
        while (start < value.size() && (value[start] == ' ' || value[start] == '\t')) {
            ++start;
        }
        std::size_t end = value.size();
        while (end > start &&
               (value[end - 1] == ' ' || value[end - 1] == '\t' || value[end - 1] == '\r')) {
            --end;
        }
        value = value.substr(start, end - start);
        if (fuzz_mode_) {
            return;
        }
        std::unique_ptr<SyzygyTablebase> fresh;
        SyzygyTablebase::LoadStats stats;
        try {
            fresh = std::make_unique<SyzygyTablebase>();
            stats = fresh->load(value);
        } catch (const std::exception&) {
            send("info string Syzygy load failed");
            return;
        }
        stop_search(false);
        syzygy_ = std::move(*fresh);
        syzygy_path_ = value;
        std::ostringstream out;
        out << "info string Syzygy tables loaded: " << stats.wdl << " WDL, " << stats.dtz << " DTZ";
        if (stats.skipped > 0) {
            out << " (skipped " << stats.skipped << ")";
        }
        send(out.str());
        return;
    }
    std::string value;
    if (found_value) {
        is >> value;
    }
    if (lower_name == "ponder") {
        const std::string lower_value = lower_ascii(value);
        if (lower_value != "true" && lower_value != "false") {
            send("info string invalid Ponder value");
            return;
        }
        if (fuzz_mode_) {
            return;
        }
        stop_search(false);
        ponder_option_ = lower_value == "true";
        return;
    }
    if (lower_name == "move overhead") {
        long long parsed = 0;
        if (!parse_int64_strict(value, parsed) || parsed < kMinMoveOverheadMs ||
            parsed > kMaxMoveOverheadMs) {
            send("info string invalid Move Overhead value");
            return;
        }
        if (fuzz_mode_) {
            return;
        }
        stop_search(false);
        move_overhead_ms_ = static_cast<int>(parsed);
        return;
    }
    if (lower_name == "syzygyprobedepth") {
        long long parsed = 0;
        if (!parse_int64_strict(value, parsed) || parsed < 1 || parsed > 100) {
            send("info string invalid SyzygyProbeDepth value");
            return;
        }
        if (fuzz_mode_) {
            return;
        }
        stop_search(false);
        syzygy_probe_depth_ = static_cast<int>(parsed);
        return;
    }
    if (lower_name == "syzygy50moverule") {
        const std::string lower_value = lower_ascii(value);
        if (lower_value != "true" && lower_value != "false") {
            send("info string invalid Syzygy50MoveRule value");
            return;
        }
        if (fuzz_mode_) {
            return;
        }
        stop_search(false);
        syzygy_50_move_rule_ = lower_value == "true";
        return;
    }
    if (lower_name == "syzygyprobelimit") {
        long long parsed = 0;
        if (!parse_int64_strict(value, parsed) || parsed < 0 || parsed > 7) {
            send("info string invalid SyzygyProbeLimit value");
            return;
        }
        if (fuzz_mode_) {
            return;
        }
        stop_search(false);
        syzygy_probe_limit_ = static_cast<int>(parsed);
        return;
    }
    if (lower_name != "hash") {
        return;
    }
    int mb = 0;
    const auto result = std::from_chars(value.data(), value.data() + value.size(), mb);
    if (value.empty() || result.ec != std::errc{} || result.ptr != value.data() + value.size() ||
        mb < 1 || mb > 512) {
        send("info string invalid Hash value");
        return;
    }
    if (fuzz_mode_) {
        return;
    }
    // Транзакционно: сначала выделяем новый TT. При ошибке аллокации
    // активный поиск не останавливается и не подавляется — старый TT цел.
    // Только после успешной аллокации останавливаем поиск (он читает TT) и
    // атомарно подменяем таблицу; старый буфер освобождает fresh.
    try {
        TranspositionTable fresh(static_cast<std::size_t>(mb));
        stop_search(false);
        tt_.swap(fresh);
    } catch (const std::exception&) {
        send("info string Hash resize failed");
    }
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
    std::string token;
    if (!(is >> token)) {
        send("info string expected startpos or fen");
        return;
    }

    Position next;
    bool has_moves = false;
    const std::string keyword = lower_ascii(token);

    if (keyword == "startpos") {
        if (!next.set(START_FEN)) {
            send("info string failed to set startpos");
            return;
        }
        std::string after;
        if (is >> after) {
            if (lower_ascii(after) != "moves") {
                send("info string unexpected token after startpos: " + after);
                return;
            }
            has_moves = true;
        }
    } else if (keyword == "fen") {
        std::string fen;
        std::string part;
        while (is >> part) {
            if (lower_ascii(part) == "moves") {
                has_moves = true;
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

    if (has_moves) {
        while (is >> token) {
            // Как в searchmoves: ходы нормализуем к нижнему регистру,
            // в сообщении об ошибке остаётся исходный токен.
            const Move m = next.move_from_uci(lower_ascii(token));
            if (m == MOVE_NONE || !next.is_legal(m)) {
                send("info string illegal move: " + token);
                return;
            }
            next.make_move(m);
        }
    }

    // Команда валидна целиком: только теперь можно остановить активный поиск
    // и заменить позицию. Ошибочный ввод не должен убивать go infinite.
    stop_search(false);
    pos_ = std::move(next);
}

UCI::PredictionKind UCI::prediction_usable(Move& reply_out) {
    Move best = MOVE_NONE;
    Move reply = MOVE_NONE;
    Key parent_key = 0;
    Key child_key = 0;
    {
        std::lock_guard<std::mutex> lock(bestmove_mutex_);
        best = last_bestmove_;
        reply = ponder_reply_;
        parent_key = ponder_parent_key_;
        child_key = ponder_child_key_;
    }
    if (best == MOVE_NONE || reply == MOVE_NONE) {
        return PredictionKind::None;
    }
    // Стандартный UCI-поток: GUI присылает position ... moves M R, то есть
    // pos_ уже после хода-пондера соперника R, теперь наш ход. Ключ и
    // last_move однозначно подтверждают позицию P+M+R.
    if (pos_.last_move() == reply && pos_.key() == child_key) {
        reply_out = reply;
        return PredictionKind::Child;
    }
    // Нестандартный поток: position ... moves M, pos_ после нашего хода M
    // (ход соперника); R должен быть легален в pos_ и применяется к копии.
    if (pos_.last_move() == best && pos_.key() == parent_key) {
        Position probe = pos_;
        if (!probe.is_legal(reply)) {
            return PredictionKind::None;
        }
        reply_out = reply;
        return PredictionKind::Parent;
    }
    return PredictionKind::None;
}

void UCI::record_prediction(const Position& searched, const SearchResult& result) {
    last_bestmove_ = MOVE_NONE;
    ponder_reply_ = MOVE_NONE;
    ponder_parent_key_ = 0;
    ponder_child_key_ = 0;
    if (result.best == MOVE_NONE) {
        return;
    }
    Position child = searched;
    if (!child.is_legal(result.best)) {
        return;
    }
    child.make_move(result.best);
    last_bestmove_ = result.best;
    ponder_parent_key_ = child.key();
    if (result.ponder == MOVE_NONE) {
        return;
    }
    Position grandchild = child;
    if (!grandchild.is_legal(result.ponder)) {
        return;
    }
    grandchild.make_move(result.ponder);
    ponder_reply_ = result.ponder;
    ponder_child_key_ = grandchild.key();
}

void UCI::start_search(const Limits& limits) {
    if (fuzz_mode_) {
        return;
    }
    stop_search(true);
    {
        std::lock_guard<std::mutex> lock(bestmove_mutex_);
        suppress_bestmove_ = false;
    }
    {
        std::lock_guard<std::mutex> lock(wait_mutex_);
        stop_.store(false, std::memory_order_release);
        ponderhit_.store(false, std::memory_order_release);
    }

    Position search_pos = pos_;
    bool ponder_prediction = false;
    if (limits.ponder) {
        Move predicted_reply = MOVE_NONE;
        const PredictionKind kind = prediction_usable(predicted_reply);
        if (kind == PredictionKind::Parent) {
            // Нестандартный поток position ... moves M: применяем
            // предсказанный ответ R (теперь наш ход).
            search_pos.make_move(predicted_reply);
            ponder_prediction = true;
        } else if (kind == PredictionKind::Child) {
            // Стандартный поток position ... moves M R: pos_ уже после R
            // (наш ход), применять R повторно нельзя.
            ponder_prediction = true;
        }
    }
    const bool wait_before_search = limits.ponder && !ponder_prediction;
    const int move_overhead_ms = move_overhead_ms_;
    SearchTablebaseConfig tb_config;
    bool tb_active = false;
    if (!syzygy_.empty() && syzygy_probe_limit_ > 0) {
        tb_config.tb = &syzygy_;
        tb_config.probe_depth = syzygy_probe_depth_;
        tb_config.probe_limit = syzygy_probe_limit_;
        tb_config.fifty_move_rule = syzygy_50_move_rule_;
        tb_active = true;
    }
    search_thread_ = std::thread([this, search_pos, limits, move_overhead_ms, wait_before_search,
                                  ponder_prediction, tb_config, tb_active]() {
        SearchLimits search_limits;
        search_limits.depth = limits.depth;
        search_limits.nodes = limits.nodes;
        search_limits.movetime = limits.movetime;
        search_limits.infinite = limits.infinite;
        search_limits.searchmoves = limits.searchmoves;

        // P3 time management: soft проверяется между итерациями, hard —
        // в поиске каждые 1024 узла. База: usable/20 + inc/2, где
        // usable = remaining - Move Overhead; hard <= min(3*soft, 0.81*usable).
        // При известном запасе времени против часов соперника soft слегка
        // растёт (с капом по hard). Явный movetime сюда не попадает.
        // В обоих вариантах предсказания (Parent после применения R и Child
        // без него) search_pos — позиция P+M+R с нашим ходом, поэтому
        // side_to_move() корректно выбирает наши часы (wtime/btime).
        if (search_limits.movetime < 0) {
            const Color us = search_pos.side_to_move();
            const long long raw_remaining = us == WHITE ? limits.wtime : limits.btime;
            const long long raw_increment = us == WHITE ? limits.winc : limits.binc;
            const long long raw_opponent = us == WHITE ? limits.btime : limits.wtime;
            if (raw_remaining >= 0) {
                const TimeBudget budget = compute_time_budget(
                    raw_remaining, raw_increment, limits.movestogo, move_overhead_ms, raw_opponent);
                search_limits.soft_time = budget.soft_ms;
                search_limits.hard_time = budget.hard_ms;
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
                const int moves = std::max(1, (plies + 1) / 2);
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

        // Fallback без валидного предсказания: до ponderhit/stop поиск не
        // запускается, как раньше. При предсказании поиск уже идёт сразу
        // (search() получает указатель на ponderhit_ и сам переключает
        // тайм-бюджет на момент hit).
        if (wait_before_search) {
            std::unique_lock<std::mutex> lock(wait_mutex_);
            wait_cv_.wait(lock, [this] {
                return ponderhit_.load(std::memory_order_acquire) ||
                       stop_.load(std::memory_order_acquire);
            });
        }

        const std::atomic<bool>* ponder_hit_ptr = ponder_prediction ? &ponderhit_ : nullptr;
        const SearchResult result =
            search(search_pos, search_limits, stop_, tt_, on_info, {}, &search_state_,
                   ponder_hit_ptr, tb_active ? &tb_config : nullptr);

        // Настоящий pondering: поиск мог завершиться по depth/nodes (или
        // быть остановлен) до ponderhit — bestmove не печатаем, пока GUI не
        // пришлёт ponderhit или stop.
        if (limits.ponder && !ponderhit_.load(std::memory_order_acquire) &&
            !stop_.load(std::memory_order_acquire)) {
            std::unique_lock<std::mutex> lock(wait_mutex_);
            wait_cv_.wait(lock, [this] {
                return ponderhit_.load(std::memory_order_acquire) ||
                       stop_.load(std::memory_order_acquire);
            });
        }

        // UCI: в режиме infinite bestmove уходит только после stop, кроме
        // ponder+infinite после ponderhit: поиск там уже стартовал по
        // ponderhit и завершился по своим лимитам (depth/nodes/время) —
        // ждать stop не надо. Без явных лимитов такой поиск идёт до stop сам.
        // Не-infinite ponder после ponderhit проходит обычные лимиты/время
        // и bestmove печатается сразу ниже, без дополнительного ожидания.
        if (limits.infinite && !(limits.ponder && ponderhit_.load(std::memory_order_acquire))) {
            std::unique_lock<std::mutex> lock(wait_mutex_);
            wait_cv_.wait(lock, [this] { return stop_.load(std::memory_order_acquire); });
        }

        {
            std::lock_guard<std::mutex> lock(bestmove_mutex_);
            if (!suppress_bestmove_) {
                std::string bestmove_line = "bestmove " + move_to_uci(result.best);
                if (result.best != MOVE_NONE && result.ponder != MOVE_NONE) {
                    bestmove_line += " ponder " + move_to_uci(result.ponder);
                }
                send(bestmove_line);
                record_prediction(search_pos, result);
            }
        }
    });
}

void UCI::stop_search(bool emit_bestmove) {
    if (search_thread_.joinable()) {
        if (!emit_bestmove) {
            std::lock_guard<std::mutex> lock(bestmove_mutex_);
            suppress_bestmove_ = true;
        }
        {
            std::lock_guard<std::mutex> lock(wait_mutex_);
            stop_.store(true, std::memory_order_release);
        }
        wait_cv_.notify_all();
        search_thread_.join();
    }
}

void UCI::cmd_go(std::istringstream& is) {
    Limits limits;
    // Предупреждение про mate отправляется только после полного
    // успешного разбора команды: при ошибке валидации (невалидное
    // значение, пустой searchmoves, битый ход) fallback-поиска нет,
    // и предупреждение «mate not supported» было бы ложным.
    bool mate_warning = false;
    bool in_searchmoves = false;
    int searchmoves_segment = 0;
    std::vector<std::string> raw_searchmoves;
    const auto is_go_keyword = [](std::string_view keyword) {
        return keyword == "infinite" || keyword == "ponder" || keyword == "searchmoves" ||
               keyword == "mate" || keyword == "wtime" || keyword == "btime" || keyword == "winc" ||
               keyword == "binc" || keyword == "movetime" || keyword == "movestogo" ||
               keyword == "depth" || keyword == "nodes";
    };
    std::string token;
    while (is >> token) {
        const std::string keyword = lower_ascii(token);
        if (in_searchmoves && !is_go_keyword(keyword)) {
            // Валидация/легальность — после разбора всей go: при настоящем
            // pondering с предсказанным ответом ходы относятся к позиции
            // после R, а не к pos_ (ход соперника).
            raw_searchmoves.push_back(token);
            ++searchmoves_segment;
            continue;
        }
        if (in_searchmoves) {
            // Ключевое слово завершает список ходов.
            if (searchmoves_segment == 0) {
                send("info string searchmoves requires at least one move");
                return;
            }
            in_searchmoves = false;
        }
        if (keyword == "infinite") {
            limits.infinite = true;
        } else if (keyword == "ponder") {
            limits.ponder = true;
        } else if (keyword == "searchmoves") {
            in_searchmoves = true;
            searchmoves_segment = 0;
        } else if (keyword == "mate") {
            std::string raw;
            if (!(is >> raw)) {
                send("info string missing value for mate");
                return;
            }
            long long value = 0;
            if (!parse_int64_strict(raw, value) || value < 1 ||
                value > std::numeric_limits<int>::max()) {
                send("info string invalid value for mate: " + raw);
                return;
            }
            mate_warning = true;
        } else if (keyword == "wtime" || keyword == "btime" || keyword == "winc" ||
                   keyword == "binc" || keyword == "movetime" || keyword == "movestogo" ||
                   keyword == "depth" || keyword == "nodes") {
            std::string raw;
            if (!(is >> raw)) {
                send("info string missing value for " + keyword);
                return;
            }
            long long value = 0;
            if (!parse_int64_strict(raw, value)) {
                send("info string invalid value for " + keyword + ": " + raw);
                return;
            }
            if (keyword == "wtime" || keyword == "btime" || keyword == "winc" ||
                keyword == "binc") {
                if (value < 0) {
                    send("info string invalid value for " + keyword + ": " + raw);
                    return;
                }
                if (keyword == "wtime") {
                    limits.wtime = value;
                } else if (keyword == "btime") {
                    limits.btime = value;
                } else if (keyword == "winc") {
                    limits.winc = value;
                } else {
                    limits.binc = value;
                }
            } else if (keyword == "movetime") {
                if (value < 0) {
                    send("info string invalid value for " + keyword + ": " + raw);
                    return;
                }
                limits.movetime = value;
            } else if (keyword == "movestogo" || keyword == "depth") {
                if (value < 1 || value > std::numeric_limits<int>::max()) {
                    send("info string invalid value for " + keyword + ": " + raw);
                    return;
                }
                if (keyword == "movestogo") {
                    limits.movestogo = static_cast<int>(value);
                } else {
                    limits.depth = static_cast<int>(value);
                }
            } else { // nodes
                if (value < 1) {
                    send("info string invalid value for " + keyword + ": " + raw);
                    return;
                }
                limits.nodes = value;
            }
        } else {
            // Неизвестный токен (будущие расширения) не должен обрывать
            // разбор следующих лимитов.
            continue;
        }
    }

    if (in_searchmoves && searchmoves_segment == 0) {
        send("info string searchmoves requires at least one move");
        return;
    }
    if (!raw_searchmoves.empty()) {
        Position context_pos = pos_;
        if (limits.ponder) {
            Move predicted_reply = MOVE_NONE;
            const PredictionKind kind = prediction_usable(predicted_reply);
            if (kind == PredictionKind::Parent) {
                // Ходы searchmoves относятся к позиции после предсказанного R.
                context_pos.make_move(predicted_reply);
            }
            // Child: pos_ уже после M+R (наш ход), R не применяем; None:
            // fallback-поиск начнётся с pos_ после ponderhit.
        }
        for (const std::string& raw : raw_searchmoves) {
            Position probe = context_pos;
            const Move m = probe.move_from_uci(lower_ascii(raw));
            if (m == MOVE_NONE || !probe.is_legal(m)) {
                send("info string invalid move in searchmoves: " + raw);
                return;
            }
            limits.searchmoves.push_back(m);
        }
    }
    // Команда валидна целиком: ровно одно предупреждение про mate
    // (даже при повторных токенах mate), затем старт поиска.
    if (mate_warning) {
        send("info string mate not supported");
    }
    start_search(limits);
}

void UCI::cmd_perft(std::istringstream& is) {
    int depth = 1;
    std::string token;
    if (is >> token) {
        long long parsed = 0;
        if (!parse_int64_strict(token, parsed) || parsed < 1 || parsed > 6) {
            send("info string perft depth must be 1..6 (full perft — pike_tests --full)");
            return;
        }
        depth = static_cast<int>(parsed);
        std::string extra;
        if (is >> extra) {
            send("info string unexpected token after perft depth: " + extra);
            return;
        }
    }

    stop_search(false);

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

bool UCI::process_line(const std::string& line) {
    std::istringstream is(line);
    std::string token;
    if (!(is >> token)) {
        return true;
    }

    const std::string command = lower_ascii(token);
    if (command == "uci") {
        cmd_uci();
    } else if (command == "isready") {
        send("readyok");
    } else if (command == "position") {
        cmd_position(is);
    } else if (command == "go") {
        // Остановку старого поиска делает только валидный cmd_go через
        // start_search: ошибочный go не должен убивать go infinite.
        cmd_go(is);
    } else if (command == "stop") {
        stop_search(true);
    } else if (command == "quit") {
        stop_search(false);
        return false;
    } else if (command == "perft") {
        if (!fuzz_mode_) {
            cmd_perft(is);
        }
    } else if (command == "bench") {
        if (!fuzz_mode_) {
            cmd_bench();
        }
    } else if (command == "d") {
        cmd_display();
    } else if (command == "setoption") {
        cmd_setoption(is);
    } else if (command == "ucinewgame") {
        stop_search(false);
        tt_.clear();
        search_state_.clear();
        {
            std::lock_guard<std::mutex> lock(bestmove_mutex_);
            last_bestmove_ = MOVE_NONE;
            ponder_reply_ = MOVE_NONE;
            ponder_parent_key_ = 0;
            ponder_child_key_ = 0;
        }
    } else if (command == "ponderhit") {
        {
            std::lock_guard<std::mutex> lock(wait_mutex_);
            ponderhit_.store(true, std::memory_order_release);
        }
        wait_cv_.notify_all();
    } else {
        send("info string unknown command: " + token);
    }
    return true;
}

void UCI::loop() {
    init_bitboards();

    std::string line;
    while (std::getline(std::cin, line)) {
        if (!process_line(line)) {
            break;
        }
    }

    stop_search(false);
}

void UCI::fuzz_input(std::string_view input) {
    fuzz_mode_ = true;
    init_bitboards();
    std::istringstream lines{std::string(input)};
    std::string line;
    while (std::getline(lines, line)) {
        if (!process_line(line)) {
            break;
        }
    }
    stop_search(false);
    fuzz_mode_ = false;
}

} // namespace pike
