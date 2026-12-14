#include "eval.h"
#include "movegen.h"
#include "search.h"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <unordered_map>
#include <utility>

namespace pike {

namespace {

constexpr int INF = 32000;
constexpr int MATE = 31000;
constexpr int MAX_PLY = 128;

using Clock = std::chrono::steady_clock;

int piece_value(PieceType pt) {
    switch (pt) {
    case PAWN:
        return 100;
    case KNIGHT:
        return 320;
    case BISHOP:
        return 330;
    case ROOK:
        return 500;
    case QUEEN:
        return 900;
    case KING:
        return 20000;
    default:
        return 0;
    }
}

bool is_capture_or_promotion(const Position& pos, Move m) {
    return move_flag(m) == PROMOTION || pos.piece_on(to_sq(m)) != NO_PIECE ||
           move_flag(m) == EN_PASSANT;
}

class Searcher {
  public:
    Searcher(Position pos, const SearchLimits& limits, const std::atomic<bool>& stop,
             const SearchInfoCallback& on_info)
        : pos_(std::move(pos)), limits_(limits), external_stop_(stop), on_info_(on_info) {
        if (limits_.movetime >= 0) {
            deadline_ = Clock::now() + std::chrono::milliseconds(limits_.movetime);
        }
        repetition_counts_.reserve(512);
        for (const Key key : pos_.key_history()) {
            ++repetition_counts_[key];
        }
    }

    SearchResult run() {
        const auto start = Clock::now();

        const int max_depth = limits_.depth > 0
                                  ? limits_.depth
                                  : (limits_.movetime >= 0 || limits_.infinite ? 64 : 6);
        Move fallback = first_legal_move();
        SearchResult result;
        result.best = fallback;

        for (int depth = 1; depth <= max_depth; ++depth) {
            if (check_limits()) {
                break;
            }

            const int score = negamax(depth, -INF, INF, 0);
            if (stopped_) {
                break;
            }

            if (pv_length_[0] > 0) {
                result.best = pv_table_[0][0];
            }
            result.score = score;
            result.depth = depth;

            if (on_info_) {
                SearchInfo info;
                info.depth = depth;
                info.score = score;
                info.nodes = nodes_;
                info.time_ms =
                    int(std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now() - start)
                            .count());
                for (int i = 0; i < pv_length_[0]; ++i) {
                    info.pv.push_back(pv_table_[0][i]);
                }
                on_info_(info);
            }

            if (std::abs(score) > MATE - MAX_PLY) {
                break;
            }
        }

        result.nodes = nodes_;
        return result;
    }

  private:
    void do_move(Move m) {
        pos_.make_move(m);
        ++repetition_counts_[pos_.key()];
    }

    void undo_move(Move m) {
        auto it = repetition_counts_.find(pos_.key());
        if (it != repetition_counts_.end()) {
            if (--it->second == 0) {
                repetition_counts_.erase(it);
            }
        }
        pos_.unmake_move(m);
    }

    bool insufficient_material() const {
        if ((pos_.pieces(PAWN) | pos_.pieces(ROOK) | pos_.pieces(QUEEN)) != 0) {
            return false;
        }
        const Bitboard knights = pos_.pieces(KNIGHT);
        const Bitboard bishops = pos_.pieces(BISHOP);
        const int minors = popcount(knights) + popcount(bishops);
        if (minors <= 1) {
            return true;
        }
        // K+B против K+B с одноцветными слонами.
        if (knights == 0 && popcount(bishops) == 2) {
            Square first = NO_SQUARE;
            Bitboard bb = bishops;
            bool same_color = true;
            while (bb != 0) {
                const Square sq = pop_lsb(bb);
                if (first == NO_SQUARE) {
                    first = sq;
                } else if (((file_of(sq) + rank_of(sq)) & 1) !=
                           ((file_of(first) + rank_of(first)) & 1)) {
                    same_color = false;
                }
            }
            return same_color;
        }
        return false;
    }

    bool is_draw() const {
        if (pos_.rule50() >= 100) {
            return true;
        }
        if (insufficient_material()) {
            return true;
        }
        const auto it = repetition_counts_.find(pos_.key());
        return it != repetition_counts_.end() && it->second >= 2;
    }

    Move first_legal_move() {
        MoveList list;
        generate_pseudo_legal(pos_, list);
        for (int i = 0; i < list.size; ++i) {
            const Move m = list.moves[i];
            do_move(m);
            const bool legal = mover_king_safe();
            undo_move(m);
            if (legal) {
                return m;
            }
        }
        return MOVE_NONE;
    }

    bool mover_king_safe() const {
        return !pos_.is_attacked(pos_.king_square(~pos_.side_to_move()), pos_.occupied(),
                                 pos_.side_to_move());
    }

    bool check_limits() {
        if (stopped_) {
            return true;
        }
        if (external_stop_.load(std::memory_order_acquire)) {
            stopped_ = true;
            return true;
        }
        if (deadline_ != Clock::time_point::max() && Clock::now() >= deadline_) {
            stopped_ = true;
            return true;
        }
        return false;
    }

    bool node_limit_hit() {
        if (limits_.nodes > 0 && nodes_ >= static_cast<std::uint64_t>(limits_.nodes)) {
            stopped_ = true;
            return true;
        }
        return false;
    }

    int move_score(Move m) const {
        if (move_flag(m) == PROMOTION) {
            return 90000 + piece_value(promotion_type(m));
        }
        if (move_flag(m) == EN_PASSANT) {
            const Piece attacker = pos_.piece_on(from_sq(m));
            return 10000 + 10 * piece_value(PAWN) - piece_value(type_of(attacker));
        }
        const Piece victim = pos_.piece_on(to_sq(m));
        if (victim != NO_PIECE) {
            const Piece attacker = pos_.piece_on(from_sq(m));
            return 10000 + 10 * piece_value(type_of(victim)) - piece_value(type_of(attacker));
        }
        return 0;
    }

    void order_moves(MoveList& list) const {
        std::sort(list.moves, list.moves + list.size,
                  [this](Move a, Move b) { return move_score(a) > move_score(b); });
    }

    int qsearch(int alpha, int beta, int ply) {
        if (ply >= MAX_PLY - 1) {
            pv_length_[ply] = ply;
            return evaluate(pos_);
        }

        pv_length_[ply] = ply;

        if (is_draw()) {
            return 0;
        }

        ++nodes_;
        if (node_limit_hit()) {
            return 0;
        }
        if ((nodes_ & 255U) == 0 && check_limits()) {
            return 0;
        }

        const bool in_check = pos_.in_check();
        if (!in_check) {
            const int stand_pat = evaluate(pos_);
            if (stand_pat >= beta) {
                return beta;
            }
            if (stand_pat > alpha) {
                alpha = stand_pat;
            }
        }
        MoveList list;
        generate_pseudo_legal(pos_, list);
        order_moves(list);

        int legal = 0;
        for (int i = 0; i < list.size; ++i) {
            const Move m = list.moves[i];
            if (!in_check && !is_capture_or_promotion(pos_, m)) {
                continue;
            }
            do_move(m);
            if (!mover_king_safe()) {
                undo_move(m);
                continue;
            }
            ++legal;
            const int score = -qsearch(-beta, -alpha, ply + 1);
            undo_move(m);
            if (stopped_) {
                return 0;
            }
            if (score >= beta) {
                return beta;
            }
            if (score > alpha) {
                alpha = score;
            }
        }

        if (in_check && legal == 0) {
            return -MATE + ply;
        }
        return alpha;
    }

    int negamax(int depth, int alpha, int beta, int ply) {
        pv_length_[ply] = ply;

        if (ply >= MAX_PLY - 1) {
            return evaluate(pos_);
        }

        if (is_draw()) {
            return 0;
        }

        if (depth <= 0) {
            if (!pos_.in_check()) {
                return qsearch(alpha, beta, ply);
            }
            depth = 1; // в шахе ищем все ответы, а не только взятия
        }

        ++nodes_;
        if (node_limit_hit()) {
            return 0;
        }
        if ((nodes_ & 255U) == 0 && check_limits()) {
            return 0;
        }

        const bool in_check = pos_.in_check();
        MoveList list;
        generate_pseudo_legal(pos_, list);
        order_moves(list);

        int legal = 0;
        int best = -INF;
        pv_length_[ply] = ply;

        for (int i = 0; i < list.size; ++i) {
            const Move m = list.moves[i];
            do_move(m);
            if (!mover_king_safe()) {
                undo_move(m);
                continue;
            }

            ++legal;
            const int score = -negamax(depth - 1, -beta, -alpha, ply + 1);
            undo_move(m);

            if (stopped_) {
                return 0;
            }
            if (score > best) {
                best = score;
                pv_table_[ply][ply] = m;
                for (int j = ply + 1; j < pv_length_[ply + 1]; ++j) {
                    pv_table_[ply][j] = pv_table_[ply + 1][j];
                }
                pv_length_[ply] = pv_length_[ply + 1];
            }
            if (score > alpha) {
                alpha = score;
            }
            if (alpha >= beta) {
                break;
            }
        }

        if (legal == 0) {
            return in_check ? -MATE + ply : 0;
        }
        return best;
    }

    Position pos_;
    SearchLimits limits_;
    const std::atomic<bool>& external_stop_;
    const SearchInfoCallback& on_info_;
    Clock::time_point deadline_ = Clock::time_point::max();
    std::uint64_t nodes_ = 0;
    bool stopped_ = false;
    std::unordered_map<Key, int> repetition_counts_;
    Move pv_table_[MAX_PLY][MAX_PLY]{};
    int pv_length_[MAX_PLY]{};
};

} // namespace

SearchResult search(Position pos, const SearchLimits& limits, const std::atomic<bool>& stop,
                    const SearchInfoCallback& on_info) {
    Searcher searcher(std::move(pos), limits, stop, on_info);
    return searcher.run();
}

} // namespace pike
