#include "eval.h"
#include "movegen.h"
#include "search.h"
#include "tt.h"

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

Key mix_key(Key x) {
    x += 0x9e3779b97f4a7c15ULL;
    x = (x ^ (x >> 30)) * 0xbf58476d1ce4e5b9ULL;
    x = (x ^ (x >> 27)) * 0x94d049bb133111ebULL;
    return x ^ (x >> 31);
}

class Searcher {
  public:
    Searcher(Position pos, const SearchLimits& limits, const std::atomic<bool>& stop,
             TranspositionTable& tt, const SearchInfoCallback& on_info)
        : pos_(std::move(pos)), limits_(limits), external_stop_(stop), tt_(tt), on_info_(on_info) {
        constexpr long long kMaxTimeoutMs = 24LL * 60 * 60 * 1000; // сатурация 24 ч
        const auto clamp_ms = [&](long long value) {
            return value < 0 ? value : std::min(value, kMaxTimeoutMs);
        };
        if (limits_.infinite) {
            // go infinite: явные movetime/soft/hard игнорируются, поиск
            // ограничивает только внешний stop.
            soft_ms_ = -1;
            hard_ms_ = -1;
        } else if (limits_.movetime >= 0) {
            // Явный movetime: soft-гейт не нужен, работаем до hard=movetime.
            soft_ms_ = -1;
            hard_ms_ = clamp_ms(limits_.movetime);
        } else {
            soft_ms_ = clamp_ms(limits_.soft_time);
            hard_ms_ = clamp_ms(limits_.hard_time);
            if (hard_ms_ < 0) {
                hard_ms_ = soft_ms_;
            }
            if (soft_ms_ < 0) {
                soft_ms_ = hard_ms_;
            }
        }
        start_ = Clock::now();
        if (hard_ms_ >= 0) {
            deadline_ = start_ + std::chrono::milliseconds(hard_ms_);
        }
        repetition_counts_.reserve(512);
        rep_context_stack_.reserve(256);
        const std::vector<Position::HistoryState> history = pos_.history_states();
        for (const Position::HistoryState& state : history) {
            ++repetition_counts_[state.key];
        }
        // Контекст повторений — аддитивный хэш ключей обратимых позиций
        // с теми же сбросами, что и в do_move: rule50==0 или потеря
        // прав рокировки. Сумма не сокращает повторы, в отличие от XOR.
        for (std::size_t i = 0; i < history.size(); ++i) {
            const bool reset =
                i == 0 || history[i].rule50 == 0 || history[i].castling != history[i - 1].castling;
            if (reset) {
                rep_context_ = mix_key(history[i].key);
            } else {
                rep_context_ += mix_key(history[i].key);
            }
        }
    }

    SearchResult run() {
        start_ = Clock::now();
        const int max_depth =
            limits_.infinite
                ? 64
                : (limits_.depth > 0 ? limits_.depth
                                     : (limits_.movetime >= 0 || limits_.soft_time >= 0 ||
                                                limits_.hard_time >= 0 || limits_.nodes > 0
                                            ? 64
                                            : 6));
        const Move fallback = first_legal_move();
        SearchResult result;
        result.best = fallback;

        int prev_score = 0;
        for (int depth = 1; depth <= max_depth; ++depth) {
            if (check_limits()) {
                break;
            }
            // Новую итерацию не начинаем, если прошло больше 50% soft.
            // Если прошлая итерация была нестабильной (fail-low на корне или
            // смена лучшего хода), следующий шаг идёт до hard.
            if (depth > 1 && soft_ms_ >= 0 && !unstable_last_) {
                const long long elapsed = elapsed_ms();
                if (elapsed > soft_ms_ / 2) {
                    break;
                }
            }

            root_depth_ = depth;
            const bool use_aspiration = depth >= 5 && std::abs(prev_score) < MATE - MAX_PLY;
            int window = 25; // стартовое окно aspiration ±25 cp
            int search_alpha = use_aspiration ? std::max(-INF, prev_score - window) : -INF;
            int search_beta = use_aspiration ? std::min(INF, prev_score + window) : INF;
            bool root_fail_low = false;
            int score = 0;

            while (true) {
                bool root_rep = false;
                score = negamax(depth, search_alpha, search_beta, 0, root_rep);
                if (stopped_) {
                    break;
                }
                if (!use_aspiration) {
                    break;
                }
                if ((score <= search_alpha && search_alpha > -INF) ||
                    (score >= search_beta && search_beta < INF)) {
                    if (score <= search_alpha) {
                        root_fail_low = true;
                    }
                    if (std::abs(score) > MATE - MAX_PLY) {
                        search_alpha = -INF;
                        search_beta = INF;
                        continue;
                    }
                    // Центрируем новое окно на fail-soft оценке, а не на
                    // старом prev_score: при скачке оценки меньше re-search.
                    window = std::min(window * 2, INF);
                    const int center = std::clamp(score, -INF + window, INF - window);
                    search_alpha = std::max(-INF, center - window);
                    search_beta = std::min(INF, center + window);
                    if (window >= INF) {
                        search_alpha = -INF;
                        search_beta = INF;
                    }
                    continue;
                }
                break;
            }
            if (stopped_) {
                break;
            }

            const Move best = pv_length_[0] > 0 ? pv_table_[0][0] : result.best;
            const bool best_changed = depth > 1 && result.best != MOVE_NONE && best != result.best;
            result.best = best;
            result.score = score;
            result.depth = depth;
            prev_score = score;
            unstable_last_ = best_changed || root_fail_low;

            if (on_info_) {
                SearchInfo info;
                info.depth = depth;
                info.score = score;
                info.nodes = nodes_;
                info.time_ms = static_cast<int>(
                    std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now() - start_)
                        .count());
                for (int i = 0; i < pv_length_[0]; ++i) {
                    info.pv.push_back(pv_table_[0][i]);
                }
                on_info_(info);
            }

            if (!limits_.infinite && std::abs(score) > MATE - MAX_PLY) {
                break;
            }
        }

        result.nodes = nodes_;
        return result;
    }

  private:
    enum class DrawKind { None, Repetition, Fifty, Material };

    long long elapsed_ms() const {
        return std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now() - start_).count();
    }

    void remove_key(Key key) {
        auto it = repetition_counts_.find(key);
        if (it != repetition_counts_.end()) {
            if (--it->second == 0) {
                repetition_counts_.erase(it);
            }
        }
    }

    void do_move(Move m) {
        const int old_castling = pos_.castling_rights();
        rep_context_stack_.push_back(rep_context_);
        pos_.make_move(m);
        // Необратимое изменение (пешка/взятие) или потеря прав рокировки
        // обнуляет множество позиций, которые ещё могут повториться.
        if (pos_.rule50() == 0 || pos_.castling_rights() != old_castling) {
            rep_context_ = mix_key(pos_.key());
        } else {
            rep_context_ += mix_key(pos_.key());
        }
        ++repetition_counts_[pos_.key()];
    }

    void undo_move(Move m) {
        remove_key(pos_.key());
        pos_.unmake_move(m);
        rep_context_ = rep_context_stack_.back();
        rep_context_stack_.pop_back();
    }

    void do_null() {
        // Null move не является реальной позицией партии: не добавляем его
        // ключ в историю повторений и не меняем контекст повторений.
        pos_.make_null();
    }

    void undo_null() { pos_.unmake_null(); }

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

    // TT3: по соглашению движка rule50 >= 100 — автоматическая ничья
    // (FIDE-claimable 50-move не реализуем), но мат имеет приоритет: вызывающий
    // код проверяет мат до возврата 0. Историческое повторение на корне
    // (ply == 0) ничьей не считается; глубже корня повторения ловятся.
    DrawKind draw_kind(int ply) const {
        if (pos_.rule50() >= 100) {
            return DrawKind::Fifty;
        }
        if (insufficient_material()) {
            return DrawKind::Material;
        }
        if (ply > 0) {
            const auto it = repetition_counts_.find(pos_.key());
            if (it != repetition_counts_.end() && it->second >= 2) {
                return DrawKind::Repetition;
            }
        }
        return DrawKind::None;
    }

    // Возвращает true, если узел ничейный/терминальный по draw_kind.
    // Мат приоритетнее любой ничьей (в т.ч. rule50 >= 100).
    bool resolve_draw(DrawKind kind, int ply, bool& rep_dependent, int& value) {
        if (kind == DrawKind::None) {
            return false;
        }
        if (pos_.in_check() && !has_legal_move()) {
            value = -MATE + ply;
            return true;
        }
        // Для NMP важно, что результат зависит не только от повторения, но и
        // от 50-ходовой/материальной ничьей: null-поиск увеличивает rule50.
        rep_dependent = true;
        value = 0;
        return true;
    }

    bool has_non_pawn_material(Color c) const {
        return (pos_.pieces(c) & ~pos_.pieces(c, KING) & ~pos_.pieces(c, PAWN)) != 0;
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

    // Не меняет repetition_counts_/rep_context_: используется в т.ч. для
    // проверки мата/пата до обработки ничьих и в futility-гардах.
    bool has_legal_move() {
        MoveList list;
        generate_pseudo_legal(pos_, list);
        for (int i = 0; i < list.size; ++i) {
            const Move m = list.moves[i];
            pos_.make_move(m);
            const bool legal = mover_king_safe();
            pos_.unmake_move(m);
            if (legal) {
                return true;
            }
        }
        return false;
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

    bool node_limit_before_increment() {
        if (stopped_) {
            return true;
        }
        if (!limits_.infinite && limits_.nodes > 0 &&
            nodes_ >= static_cast<std::uint64_t>(limits_.nodes)) {
            stopped_ = true;
            return true;
        }
        return false;
    }

    int move_score(Move m, Move tt_move, int ply) const {
        if (m == tt_move) {
            return 10'000'000;
        }
        if (move_flag(m) == PROMOTION) {
            const Piece victim = pos_.piece_on(to_sq(m));
            int score = 8'000'000 + 100 * piece_value(promotion_type(m));
            if (victim != NO_PIECE) {
                score += 100 * piece_value(type_of(victim));
            }
            return score;
        }
        if (move_flag(m) == EN_PASSANT) {
            const Piece attacker = pos_.piece_on(from_sq(m));
            return 1'000'000 + 100 * piece_value(PAWN) - piece_value(type_of(attacker));
        }
        const Piece victim = pos_.piece_on(to_sq(m));
        if (victim != NO_PIECE) {
            const Piece attacker = pos_.piece_on(from_sq(m));
            return 1'000'000 + 100 * piece_value(type_of(victim)) - piece_value(type_of(attacker));
        }
        if (m == killers_[0][ply]) {
            return 900'000;
        }
        if (m == killers_[1][ply]) {
            return 800'000;
        }
        return history_[int(pos_.side_to_move())][from_sq(m)][to_sq(m)];
    }

    void order_moves(MoveList& list, Move tt_move, int ply) {
        std::sort(list.moves, list.moves + list.size, [this, tt_move, ply](Move a, Move b) {
            return move_score(a, tt_move, ply) > move_score(b, tt_move, ply);
        });
    }

    int qsearch(int alpha, int beta, int ply, bool& rep_dependent) {
        rep_dependent = false;
        if (ply >= MAX_PLY - 1) {
            if (ply < MAX_PLY) {
                pv_length_[ply] = ply;
            }
            int value = 0;
            if (resolve_draw(draw_kind(ply), ply, rep_dependent, value)) {
                return value;
            }
            const bool in_check = pos_.in_check();
            if (!has_legal_move()) {
                return in_check ? -MATE + ply : 0;
            }
            return evaluate(pos_);
        }

        pv_length_[ply] = ply;

        int draw_value = 0;
        if (resolve_draw(draw_kind(ply), ply, rep_dependent, draw_value)) {
            return draw_value;
        }

        if (node_limit_before_increment()) {
            return 0;
        }
        ++nodes_;
        if ((nodes_ & 1023U) == 0 && check_limits()) {
            return 0;
        }

        const bool in_check = pos_.in_check();
        if (!in_check) {
            const int stand_pat = evaluate(pos_);
            if (stand_pat >= beta) {
                // Патовая позиция не может дать stand-pat/beta cutoff.
                if (!has_legal_move()) {
                    return 0;
                }
                return beta;
            }
            if (stand_pat > alpha) {
                alpha = stand_pat;
            }
        }
        MoveList list;
        generate_pseudo_legal(pos_, list);
        order_moves(list, MOVE_NONE, ply);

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
            bool child_rep = false;
            const int score = -qsearch(-beta, -alpha, ply + 1, child_rep);
            undo_move(m);
            if (stopped_) {
                return 0;
            }
            rep_dependent = rep_dependent || child_rep;
            if (score >= beta) {
                return beta;
            }
            if (score > alpha) {
                alpha = score;
            }
        }

        if (in_check) {
            if (legal == 0) {
                return -MATE + ply;
            }
        } else if (legal == 0 && !has_legal_move()) {
            // Ни взятий, ни тихих легальных ходов — пат, оценка 0.
            return 0;
        }
        return alpha;
    }

    int negamax(int depth, int alpha, int beta, int ply, bool& rep_dependent) {
        rep_dependent = false;

        if (ply >= MAX_PLY - 1) {
            if (ply < MAX_PLY) {
                pv_length_[ply] = ply;
            }
            int value = 0;
            if (resolve_draw(draw_kind(ply), ply, rep_dependent, value)) {
                return value;
            }
            const bool in_check = pos_.in_check();
            if (!has_legal_move()) {
                return in_check ? -MATE + ply : 0;
            }
            return evaluate(pos_);
        }

        pv_length_[ply] = ply;

        int draw_value = 0;
        if (resolve_draw(draw_kind(ply), ply, rep_dependent, draw_value)) {
            return draw_value;
        }

        const bool in_check = pos_.in_check();
        bool horizon_evasion = false;
        if (depth <= 0) {
            if (!in_check) {
                return qsearch(alpha, beta, ply, rep_dependent);
            }
            depth = 1; // в шахе ищем все ответы, а не только взятия
            horizon_evasion = true;
        }
        // Check extension +1, только для узлов с глубиной >= 1 и в пределах
        // разумной глубины дерева; горизонтный шах уже получил depth=1.
        if (in_check && !horizon_evasion && depth < 64 && ply < 2 * root_depth_) {
            ++depth;
        }

        if (node_limit_before_increment()) {
            return 0;
        }
        ++nodes_;
        if ((nodes_ & 1023U) == 0 && check_limits()) {
            return 0;
        }

        const Key key = pos_.key();
        const TTEntry* tt_entry = tt_.probe(key);
        const Move tt_move = tt_entry != nullptr ? tt_entry->best : MOVE_NONE;
        const bool pv_node = (beta - alpha) > 1;
        // history — сознательно строгий контекст: транспозиции с другим
        // множеством обратимых позиций не используют cutoff, зато нет
        // ложных оценок из чужой истории повторений.
        if (tt_entry != nullptr && ply > 0 && !pv_node && tt_entry->depth >= depth &&
            tt_entry->history == rep_context_ &&
            static_cast<int>(tt_entry->rule50) == pos_.rule50()) {
            const int tt_score = score_from_tt(tt_entry->score, ply);
            if (tt_entry->flag == TT_EXACT) {
                return tt_score;
            }
            if (tt_entry->flag == TT_LOWER && tt_score >= beta) {
                return tt_score;
            }
            if (tt_entry->flag == TT_UPPER && tt_score <= alpha) {
                return tt_score;
            }
        }

        int static_eval_value = 0;
        bool static_eval_ready = false;
        const auto get_static_eval = [&]() {
            if (!static_eval_ready) {
                static_eval_value = evaluate(pos_);
                static_eval_ready = true;
            }
            return static_eval_value;
        };

        // Null move pruning: R=2, d>=3, не в шахе, есть не пешечный материал,
        // вдали от 50-ходовой ничьей и только если есть хотя бы один легальный
        // ход (иначе пат можно было бы отсечь ненулевой оценкой).
        if (!in_check && ply > 0 && depth >= 3 && beta < MATE - MAX_PLY && pos_.rule50() < 90 &&
            has_non_pawn_material(pos_.side_to_move()) && get_static_eval() >= beta) {
            if (!has_legal_move()) {
                return 0;
            }
            constexpr int kNullReduction = 2;
            do_null();
            // null_rep включает зависимость от повторения, 50-ходового правила
            // и недостаточного материала: null-ход увеличивает rule50, поэтому
            // null-поиск может сам дойти до rule50 >= 100 и вернуть 0. Такой
            // результат нельзя принимать за NMP-cutoff. Выбран флаг зависимости
            // (в resolve_draw), а не грубый гард по глубине, чтобы не отключать
            // обычный NMP вдали от rule50.
            bool null_rep = false;
            const int null_score =
                -negamax(depth - 1 - kNullReduction, -beta, -beta + 1, ply + 1, null_rep);
            undo_null();
            if (stopped_) {
                return 0;
            }
            if (!null_rep && null_score >= beta && null_score < MATE - MAX_PLY) {
                return null_score;
            }
        }

        // Futility только на не-PV узлах; перед пропуском тихого хода
        // проверяем, что он не ведёт в повторение, 50-ходовую ничью или пат.
        // Эвристическую оценку такого узла не кэшируем в TT.
        const bool futility_candidate = depth == 1 && !in_check && !pv_node;
        const int futility_base = futility_candidate ? get_static_eval() : 0;
        const bool futility = futility_candidate && futility_base + 300 <= alpha;
        bool futility_pruned = false;

        MoveList list;
        generate_pseudo_legal(pos_, list);
        order_moves(list, tt_move, ply);

        const int original_alpha = alpha;
        int legal = 0;
        int best = -INF;
        Move best_move = MOVE_NONE;
        bool first_legal = true;
        pv_length_[ply] = ply;

        for (int i = 0; i < list.size; ++i) {
            const Move m = list.moves[i];
            const bool quiet = !is_capture_or_promotion(pos_, m);
            do_move(m);
            if (!mover_king_safe()) {
                undo_move(m);
                continue;
            }

            ++legal;
            const bool gives_check = pos_.in_check();
            if (futility && quiet && !gives_check) {
                bool can_skip = pos_.rule50() < 100;
                if (can_skip) {
                    const auto rep_it = repetition_counts_.find(pos_.key());
                    if (rep_it != repetition_counts_.end() && rep_it->second >= 2) {
                        can_skip = false; // ход возвращает позицию из истории
                    }
                }
                if (can_skip && !has_legal_move()) {
                    can_skip = false; // ход ставит пат сопернику (ничья 0)
                }
                if (can_skip) {
                    futility_pruned = true;
                    undo_move(m);
                    continue;
                }
            }

            int new_depth = depth - 1;
            int reduction = 0;
            if (quiet && depth >= 3 && legal > 1 && !in_check && !gives_check) {
                reduction = 1 + static_cast<int>(std::log(static_cast<double>(depth)) *
                                                 std::log(static_cast<double>(legal)) / 2.0);
                reduction = std::min(reduction, std::max(0, depth - 2));
                new_depth -= reduction;
            }

            int score = 0;
            if (first_legal) {
                bool child_rep = false;
                score = -negamax(new_depth, -beta, -alpha, ply + 1, child_rep);
                if (stopped_) {
                    undo_move(m);
                    return 0;
                }
                rep_dependent = rep_dependent || child_rep;
                first_legal = false;
            } else {
                bool child_rep = false;
                score = -negamax(new_depth, -alpha - 1, -alpha, ply + 1, child_rep);
                if (stopped_) {
                    undo_move(m);
                    return 0;
                }
                rep_dependent = rep_dependent || child_rep;
                if (reduction > 0 && score > alpha) {
                    child_rep = false;
                    score = -negamax(depth - 1, -alpha - 1, -alpha, ply + 1, child_rep);
                    if (stopped_) {
                        undo_move(m);
                        return 0;
                    }
                    rep_dependent = rep_dependent || child_rep;
                }
                if (score > alpha && score < beta) {
                    child_rep = false;
                    score = -negamax(depth - 1, -beta, -alpha, ply + 1, child_rep);
                    if (stopped_) {
                        undo_move(m);
                        return 0;
                    }
                    rep_dependent = rep_dependent || child_rep;
                }
            }
            undo_move(m);
            if (stopped_) {
                return 0;
            }
            if (score > best) {
                best = score;
                best_move = m;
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
                if (quiet) {
                    if (killers_[0][ply] != m) {
                        killers_[1][ply] = killers_[0][ply];
                        killers_[0][ply] = m;
                    }
                    int& hist = history_[int(pos_.side_to_move())][from_sq(m)][to_sq(m)];
                    hist = std::min(hist + depth * depth, 500'000);
                }
                break;
            }
        }

        if (legal == 0) {
            return in_check ? -MATE + ply : 0;
        }
        if (best == -INF && !futility_pruned) {
            // Защитный путь: без futility все легальные ходы должны были
            // получить оценку.
            return futility_base;
        }
        if (futility_pruned) {
            // Отсечённые тихие ходы ограничены сверху futility_base + 300;
            // возвращаем согласованную fail-soft верхнюю границу, не ниже
            // оценки уже просмотренных ходов. TT при futility_pruned не пишем.
            const int upper = std::min(alpha, futility_base + 300);
            return std::max(best, upper);
        }

        if (!rep_dependent) {
            const int flag =
                best <= original_alpha ? TT_UPPER : (best >= beta ? TT_LOWER : TT_EXACT);
            tt_.store(key, rep_context_, depth, score_to_tt(best, ply), flag, best_move,
                      pos_.rule50());
        }
        return best;
    }

    int score_to_tt(int score, int ply) const {
        if (score > MATE - 1000) {
            return score + ply;
        }
        if (score < -MATE + 1000) {
            return score - ply;
        }
        return score;
    }

    int score_from_tt(int score, int ply) const {
        if (score > MATE - 1000) {
            return score - ply;
        }
        if (score < -MATE + 1000) {
            return score + ply;
        }
        return score;
    }

    Position pos_;
    SearchLimits limits_;
    const std::atomic<bool>& external_stop_;
    TranspositionTable& tt_;
    const SearchInfoCallback& on_info_;
    Clock::time_point start_ = Clock::now();
    Clock::time_point deadline_ = Clock::time_point::max();
    long long soft_ms_ = -1;
    long long hard_ms_ = -1;
    int root_depth_ = 1;
    std::uint64_t nodes_ = 0;
    bool stopped_ = false;
    bool unstable_last_ = false;
    Key rep_context_ = 0;
    std::vector<Key> rep_context_stack_;
    std::unordered_map<Key, int> repetition_counts_;
    Move killers_[2][MAX_PLY]{};
    int history_[COLOR_NB][SQUARE_NB][SQUARE_NB]{};
    Move pv_table_[MAX_PLY][MAX_PLY]{};
    int pv_length_[MAX_PLY]{};
};

} // namespace

SearchResult search(Position pos, const SearchLimits& limits, const std::atomic<bool>& stop,
                    TranspositionTable& tt, const SearchInfoCallback& on_info) {
    Searcher searcher(std::move(pos), limits, stop, tt, on_info);
    return searcher.run();
}

} // namespace pike
