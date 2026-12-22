// SPDX-License-Identifier: GPL-3.0-or-later
#include "eval.h"
#include "movegen.h"
#include "movepicker.h"
#include "search.h"
#include "see.h"
#include "syzygy.h"
#include "tt.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <limits>
#include <unordered_map>
#include <utility>

namespace pike {

namespace {

constexpr int INF = 32000;
constexpr int MATE = 31000;
constexpr int MAX_PLY = kMaxSearchPly;
// Максимум легальных ходов в шахматной позиции — 218, поэтому 256 с запасом
// покрывает все испробованные тихие ходы узла (нужно для history-обновлений).
constexpr int kMaxTriedQuiets = 256;

// ln(n) * 65536, округлённо, для n = 0..256 (0 при n <= 1). Целочисленная
// таблица вместо логарифма из libm в LMR: результат не зависит от libm
// (libc++/libstdc++ на macOS/CI). Проверка скриптом: для всех
// depth 3..128 и legal 2..256 формула ниже даёт те же reduction, что
// старая double-формула 1 + int(ln(depth) * ln(legal) / 2).
constexpr std::int32_t kLnQ16[257] = {
    0,      0,      45426,  71999,  90852,  105476, 117425, 127527, 136278, 143997, 150902, 157148,
    162851, 168097, 172953, 177475, 181704, 185677, 189423, 192967, 196328, 199526, 202575, 205488,
    208277, 210952, 213523, 215996, 218379, 220679, 222901, 225050, 227130, 229147, 231104, 233003,
    234849, 236645, 238393, 240095, 241754, 243373, 244952, 246494, 248001, 249473, 250914, 252323,
    253703, 255054, 256378, 257676, 258949, 260197, 261422, 262625, 263805, 264965, 266105, 267225,
    268327, 269410, 270476, 271524, 272557, 273573, 274573, 275559, 276530, 277486, 278429, 279359,
    280276, 281180, 282071, 282951, 283819, 284676, 285521, 286356, 287180, 287995, 288799, 289593,
    290378, 291154, 291920, 292678, 293427, 294167, 294900, 295624, 296340, 297048, 297749, 298443,
    299129, 299808, 300480, 301146, 301804, 302457, 303102, 303742, 304375, 305002, 305623, 306239,
    306848, 307452, 308051, 308644, 309232, 309814, 310392, 310964, 311531, 312094, 312652, 313205,
    313753, 314297, 314836, 315371, 315902, 316428, 316951, 317469, 317983, 318493, 318999, 319501,
    319999, 320494, 320985, 321472, 321956, 322436, 322912, 323386, 323855, 324322, 324785, 325245,
    325702, 326155, 326606, 327053, 327497, 327939, 328377, 328812, 329245, 329675, 330102, 330526,
    330947, 331366, 331782, 332196, 332607, 333015, 333421, 333824, 334225, 334623, 335019, 335413,
    335804, 336193, 336580, 336964, 337346, 337726, 338104, 338479, 338853, 339224, 339593, 339961,
    340326, 340689, 341050, 341409, 341766, 342121, 342475, 342826, 343175, 343523, 343869, 344213,
    344555, 344896, 345234, 345571, 345907, 346240, 346572, 346902, 347231, 347557, 347883, 348206,
    348528, 348849, 349168, 349485, 349801, 350115, 350428, 350739, 351049, 351358, 351665, 351970,
    352274, 352577, 352878, 353178, 353477, 353774, 354070, 354364, 354658, 354950, 355240, 355530,
    355818, 356104, 356390, 356674, 356957, 357239, 357520, 357799, 358078, 358355, 358631, 358906,
    359179, 359452, 359723, 359993, 360262, 360530, 360797, 361063, 361328, 361592, 361854, 362116,
    362377, 362636, 362895, 363152, 363409,
};

using Clock = std::chrono::steady_clock;

bool is_capture_or_promotion(const Position& pos, Move m) {
    return move_flag(m) == PROMOTION || pos.piece_on(to_sq(m)) != NO_PIECE ||
           move_flag(m) == EN_PASSANT;
}

Key mix_key(Key x) {
    x += std::uint64_t{0x9e3779b97f4a7c15};
    x = (x ^ (x >> 30)) * std::uint64_t{0xbf58476d1ce4e5b9};
    x = (x ^ (x >> 27)) * std::uint64_t{0x94d049bb133111eb};
    return x ^ (x >> 31);
}

// Ключ continuation history для уже сделанного хода: фигура на клетке
// назначения (для обычных/рокировки/взятий это перемещённая фигура) и to.
int continuation_key_after(const Position& pos, Move m) {
    if (m == MOVE_NONE) {
        return -1;
    }
    const Square to = to_sq(m);
    const Piece pc = pos.piece_on(to);
    if (pc == NO_PIECE) {
        return -1;
    }
    return int(type_of(pc)) * SQUARE_NB + to;
}

// Ключ continuation history для хода-кандидата до do_move.
int continuation_key_of_move(const Position& pos, Move m) {
    const Piece pc = pos.piece_on(from_sq(m));
    if (pc == NO_PIECE) {
        return -1;
    }
    return int(type_of(pc)) * SQUARE_NB + to_sq(m);
}

// Есть ли у стороны хода легальный ход (позиция восстанавливается).
bool has_legal_move_in(Position& pos) {
    MoveList list;
    generate_pseudo_legal(pos, list);
    for (int i = 0; i < list.size; ++i) {
        const Move m = list.moves[i];
        pos.make_move(m);
        const bool legal = !pos.is_attacked(pos.king_square(~pos.side_to_move()), pos.occupied(),
                                            pos.side_to_move());
        pos.unmake_move(m);
        if (legal) {
            return true;
        }
    }
    return false;
}

int tb_dtz_before_zeroing(int wdl) {
    const int sign = (wdl > 0 ? 1 : 0) - (wdl < 0 ? 1 : 0);
    const int mag = std::abs(wdl) == 2 ? 1 : 101;
    return sign * mag;
}

constexpr int kTbPvMaxPlies = 20;

class Searcher {
  public:
    Searcher(Position pos, const SearchLimits& limits, const std::atomic<bool>& stop,
             TranspositionTable& tt, const SearchInfoCallback& on_info,
             const SearchElapsedCallback& elapsed_ms_fn, SearchState& search_state,
             const std::atomic<bool>* ponderhit, const SearchTablebaseConfig* tablebase)
        : pos_(std::move(pos)), limits_(limits), external_stop_(stop), tt_(tt), on_info_(on_info),
          elapsed_fn_(elapsed_ms_fn), ponderhit_(ponderhit),
          pondering_(ponderhit != nullptr && !ponderhit->load(std::memory_order_acquire)),
          state_(search_state), tried_quiets_(static_cast<std::size_t>(MAX_PLY)),
          picker_workspaces_(static_cast<std::size_t>(MAX_PLY)) {
        if (tablebase != nullptr && tablebase->tb != nullptr && tablebase->probe_limit > 0) {
            tb_config_ = *tablebase;
            tb_config_.probe_limit = std::clamp(tb_config_.probe_limit, 0, 7);
            tb_config_.probe_depth = std::max(1, tb_config_.probe_depth);
            tb_ = tb_config_.tb;
            tb_active_ = tb_ != nullptr && !tb_->empty() && tb_config_.probe_limit > 0;
        }
        const auto clamp_ms = [&](long long value) {
            return value < 0 ? value : std::min(value, kMaxTimeBudgetMs);
        };
        if (limits_.movetime >= 0) {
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
        origin_ = start_;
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
        // Затухание переносимого состояния — ровно один раз на новый поиск,
        // до первой итерации. Внутри поиска (между итерациями ID) свежие
        // обновления не затухают. path_key_[0] — ключ предыдущего хода партии
        // (для countermove/continuation на корне); меняется только вместе с
        // позицией, копия pos_ в Searcher уже содержит историю ходов.
        // Новое поколение TT: записи прошлых поисков уступают свежим даже
        // при меньшей глубине; внутри одного поиска действует глубинный
        // приоритет.
        tt_.new_generation();
        std::fill(std::begin(path_key_), std::end(path_key_), -1);
        path_key_[0] = continuation_key_after(pos_, pos_.last_move());
        state_.decay();
        start_ = Clock::now();
        origin_ = start_;
        hit_base_ms_ = 0;
        iter_start_ms_ = 0;
        // ponderhit мог прийти между конструктором и стартом run().
        refresh_ponder_state();
        // Явный depth действует и в комбинации с infinite; без него infinite
        // по-прежнему означает полный поиск до внешнего stop.
        int max_depth =
            limits_.depth > 0
                ? limits_.depth
                : (limits_.infinite ? 64
                                    : (limits_.movetime >= 0 || limits_.soft_time >= 0 ||
                                               limits_.hard_time >= 0 || limits_.nodes > 0
                                           ? 64
                                           : 6));
        // Явный предел глубины итераций: входы 50000/INT_MAX (go depth
        // 2147483647) зажимаются до kMaxSearchDepth. Инкремент ++depth в
        // заголовке цикла переполниться не может, итераций не больше 128.
        max_depth = std::min(max_depth, kMaxSearchDepth);
        RootMoves root_moves = first_legal_moves();
        Move fallback = root_moves.first;
        // Терминальный корень (мат/пат) и известная корневая ничья глубже
        // не ищутся: negamax на каждой глубине вернул бы тот же результат.
        // В infinite это особенно важно — выход по мату ниже отключён, а
        // UCI-обёртка после возврата поиска сама ждёт внешний stop.
        // Мат приоритетнее ничьей: заматованный корень при draw_kind —
        // мат, а не ничья (его и так ловит root_terminal, score выставит
        // negamax/resolve_draw).
        // Терминальность корня — по фактическим легальным ходам позиции
        // (без фильтра searchmoves): при непустом searchmoves без единого
        // разрешённого легального хода fallback пуст, но позиция не
        // терминальна, и мат выдумывать нельзя. has_legal_move работает
        // через make/unmake напрямую и не трогает repetition_counts_.
        const bool actual_has_legal = has_legal_move();
        const bool root_terminal = !actual_has_legal;
        const bool root_mated = root_terminal && pos_.in_check();
        const bool root_known_draw = !root_mated && draw_kind(0) != DrawKind::None;
        // Нет разрешённых ходов при непустой позиции: одна итерация
        // (negamax на корне вернёт нейтральный 0), без flood по глубинам.
        bool root_no_allowed = fallback == MOVE_NONE && actual_has_legal;
        bool root_single_iteration = root_terminal || root_known_draw || root_no_allowed;
        // Одиночный легальный корневой ход (с учётом searchmoves): не тратим
        // бюджет времени на итеративное углубление, но всё равно считаем
        // честную оценку depth 1 (включая мат/терминал и quiescence), а не
        // выдуманный cp 0. Терминальные корни (0 ходов) и известные ничейные
        // корни с одним ходом идут тем же путём с одной итерацией.
        bool single_root_move = root_moves.count == 1;
        if (tb_active_ && !root_terminal && !root_known_draw && !root_no_allowed) {
            setup_root_tablebase();
            if (root_tb_active_) {
                const Move chosen = first_tb_root_move();
                if (chosen == MOVE_NONE) {
                    root_tb_active_ = false;
                    root_tb_filter_.clear();
                    root_tb_best_ = MOVE_NONE;
                } else {
                    root_tb_best_ = chosen;
                }
            }
            if (!root_tb_filter_.empty()) {
                root_moves = first_legal_moves();
                fallback = root_moves.first;
                root_no_allowed = fallback == MOVE_NONE && actual_has_legal;
                root_single_iteration = root_terminal || root_known_draw || root_no_allowed;
                single_root_move = root_moves.count == 1;
            }
        }
        if (root_single_iteration || single_root_move) {
            max_depth = std::min(max_depth, 1);
        }
        SearchResult result;
        result.best = fallback;

        int prev_score = 0;
        bool have_prev_iter = false;
        for (int depth = 1; depth <= max_depth; ++depth) {
            if (check_limits()) {
                break;
            }
            const long long now_ms = own_elapsed_ms();
            long long last_iter_duration_ms = 0;
            if (depth > 1 && have_prev_iter) {
                last_iter_duration_ms = std::max(0LL, now_ms - iter_start_ms_);
            }
            // Новую итерацию не начинаем, если прошло больше 50% soft или
            // прогноз следующей итерации (2x времени прошлой) не укладывается
            // в soft. Нестабильная прошлая итерация (fail-low/fail-high на
            // корне, смена лучшего хода, скачок оценки) идёт дальше до hard,
            // но не стартует, если прогноз не укладывается и в hard.
            if (!should_start_next_iteration(depth, now_ms, soft_ms_, unstable_last_,
                                             last_iter_duration_ms, hard_ms_)) {
                break;
            }
            iter_start_ms_ = now_ms;
            have_prev_iter = true;

            root_depth_ = depth;
            const bool use_aspiration = depth >= 5 && std::abs(prev_score) < MATE - MAX_PLY;
            int window = 25; // стартовое окно aspiration ±25 cp
            int search_alpha = use_aspiration ? std::max(-INF, prev_score - window) : -INF;
            int search_beta = use_aspiration ? std::min(INF, prev_score + window) : INF;
            bool root_fail_low = false;
            bool root_fail_high = false;
            int score = 0;

            while (true) {
                bool root_rep = false;
                score = negamax(depth, search_alpha, search_beta, 0, root_rep, true);
                if (stopped_) {
                    break;
                }
                if (!use_aspiration) {
                    break;
                }
                if ((score <= search_alpha && search_alpha > -INF) ||
                    (score >= search_beta && search_beta < INF)) {
                    if (score <= search_alpha && search_alpha > -INF) {
                        root_fail_low = true;
                    }
                    if (score >= search_beta && search_beta < INF) {
                        root_fail_high = true;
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
            const bool score_jump = depth > 1 && is_score_jump(prev_score, score);
            result.best = best;
            result.score = score;
            result.depth = depth;
            prev_score = score;
            unstable_last_ = best_changed || root_fail_low || root_fail_high || score_jump;

            std::vector<Move> iter_pv;
            iter_pv.reserve(static_cast<std::size_t>(pv_length_[0]));
            for (int i = 0; i < pv_length_[0]; ++i) {
                iter_pv.push_back(pv_table_[0][i]);
            }
            // Пустой PV при непустом best: известная ничейная корневая
            // позиция (rule50>=100, недостаточный материал и т.п.) —
            // negamax возвращает 0 до заполнения PV, best остаётся
            // fallback/предыдущий лучший ход. Инвариант pv[0]==bestmove
            // требует показать этот ход в info; терминальный корень и
            // root_no_allowed сюда не попадают (best == MOVE_NONE),
            // а searchmoves учитывает root_move_allowed.
            if (iter_pv.empty() && result.best != MOVE_NONE && root_move_allowed(result.best)) {
                Position root_copy = pos_;
                if (root_copy.is_legal(result.best)) {
                    iter_pv.push_back(result.best);
                }
            }
            if (tb_active_) {
                extend_tb_pv(iter_pv, result.best);
            }
            last_pv_ = iter_pv;
            if (on_info_) {
                SearchInfo info;
                info.depth = depth;
                info.score = score;
                info.nodes = nodes_;
                info.time_ms = static_cast<int>(raw_elapsed_ms());
                info.pv = std::move(iter_pv);
                on_info_(info);
            }

            if (root_single_iteration) {
                break;
            }
            if (!limits_.infinite && std::abs(score) > MATE - MAX_PLY) {
                break;
            }
        }

        result.nodes = nodes_;
        result.ponder = predict_ponder_reply(result.best);
        return result;
    }

  private:
    enum class DrawKind { None, Repetition, Fifty, Material };

    long long raw_elapsed_ms() const {
        if (elapsed_fn_) {
            return elapsed_fn_();
        }
        return std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now() - start_).count();
    }

    // Наше время для TM: пока идёт pondering, оно равно 0 (бюджет не
    // расходуется); после ponderhit отсчёт начинается с момента hit.
    long long own_elapsed_ms() const {
        if (pondering_) {
            return 0;
        }
        if (elapsed_fn_) {
            const long long value = elapsed_fn_() - hit_base_ms_;
            return value > 0 ? value : 0;
        }
        const long long value =
            std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now() - origin_).count();
        return value > 0 ? value : 0;
    }

    // Переключение pondering -> обычный режим по ponderhit: таймер нашего
    // бюджета стартует заново от момента hit. Итерация, пересекающая hit,
    // измеряется только своей частью после hit (iter_start_ms_ = 0).
    void refresh_ponder_state() {
        if (!pondering_ || ponderhit_ == nullptr || !ponderhit_->load(std::memory_order_acquire)) {
            return;
        }
        pondering_ = false;
        origin_ = Clock::now();
        hit_base_ms_ = raw_elapsed_ms();
        iter_start_ms_ = 0;
    }

    // Предсказанный ответ соперника после best: PV[1], если легален после
    // best, иначе TT-ход дочерней позиции (проверка легальности через копию
    // Position до do_move).
    Move predict_ponder_reply(Move best) {
        if (best == MOVE_NONE) {
            return MOVE_NONE;
        }
        Position child = pos_;
        if (!child.is_legal(best)) {
            return MOVE_NONE;
        }
        child.make_move(best);
        const auto legal_reply = [&child](Move candidate) {
            if (candidate == MOVE_NONE) {
                return false;
            }
            Position probe = child;
            return probe.is_legal(candidate);
        };
        if (last_pv_.size() >= 2 && last_pv_[0] == best && legal_reply(last_pv_[1])) {
            return last_pv_[1];
        }
        const TTEntry* entry = tt_.probe(child.key());
        if (entry != nullptr && legal_reply(entry->best)) {
            return entry->best;
        }
        return MOVE_NONE;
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
        // Только слоны (без коней, пешек и тяжёлых фигур — гард выше):
        // если все слоны стоят на клетках одного цвета (один цветовой
        // комплекс), мат недостижим — недостаточный материал при любом
        // числе слонов >= 1 (minors <= 1 выше покрывает 0/1 слонов).
        // K+B vs K+B одноцветные и три+ одноцветных слона — ничья;
        // слоны разных цветов (и любая позиция с конями, напр. KNN vs K)
        // ничьей не договорены.
        if (knights == 0 && bishops != 0) {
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

    bool searchmove_allowed(Move m) const {
        if (limits_.searchmoves.empty()) {
            return true;
        }
        return std::find(limits_.searchmoves.begin(), limits_.searchmoves.end(), m) !=
               limits_.searchmoves.end();
    }

    bool root_move_allowed(Move m) const {
        if (!searchmove_allowed(m)) {
            return false;
        }
        if (!root_tb_filter_.empty()) {
            return std::find(root_tb_filter_.begin(), root_tb_filter_.end(), m) !=
                   root_tb_filter_.end();
        }
        return true;
    }

    struct TbMoveEval {
        Move move = MOVE_NONE;
        int category = 0; // -1 поражение, 0 ничья, +1 победа для сделавшей ход стороны
        int dtz = 0;
        bool has_dtz = false;
    };

    bool tb_node_applicable(int depth) const {
        if (!tb_active_ || tb_ == nullptr) {
            return false;
        }
        if (depth < tb_config_.probe_depth) {
            return false;
        }
        if (popcount(pos_.occupied()) > tb_config_.probe_limit) {
            return false;
        }
        if (pos_.castling_rights() != 0) {
            return false;
        }
        if (pos_.ep_square() != NO_SQUARE && pos_.ep_is_capturable()) {
            return false;
        }
        return true;
    }

    // Исход позиции с точки зрения стороны хода с учётом 50-ходового правила:
    // -1/0/+1. При Syzygy50MoveRule=true и rule50>0 для безусловных ±2
    // требуется подтверждение по DTZ (r+dtz<=99), иначе проба откладывается
    // (возврат false — безопасный fallback без ложной win-оценки).
    bool probe_tb_outcome_raw(Position& p, int& raw_wdl, int& outcome) const {
        raw_wdl = 0;
        outcome = 0;
        if (tb_ == nullptr) {
            return false;
        }
        int raw = 0;
        if (!tb_->probe_wdl(p, raw)) {
            return false;
        }
        raw_wdl = raw;
        int classified = 0;
        if (classify_syzygy_wdl(raw, p.rule50(), tb_config_.fifty_move_rule, 0, false,
                                classified)) {
            outcome = classified;
            return true;
        }
        int dtz = 0;
        if (!tb_->probe_dtz(p, dtz)) {
            return false;
        }
        if (!classify_syzygy_wdl(raw, p.rule50(), tb_config_.fifty_move_rule, dtz, true,
                                 classified)) {
            return false;
        }
        outcome = classified;
        return true;
    }

    bool evaluate_tb_move(Position& pos, Move m, TbMoveEval& ev) const {
        if (tb_ == nullptr || m == MOVE_NONE) {
            return false;
        }
        ev = TbMoveEval{};
        ev.move = m;
        pos.make_move(m);
        if (pos.is_attacked(pos.king_square(~pos.side_to_move()), pos.occupied(),
                            pos.side_to_move())) {
            pos.unmake_move(m);
            return false;
        }
        const bool child_has_move = has_legal_move_in(pos);
        if (!child_has_move) {
            const bool child_mated = pos.in_check();
            ev.category = child_mated ? 1 : 0;
            ev.dtz = child_mated ? 1 : 0;
            ev.has_dtz = true;
            pos.unmake_move(m);
            return true;
        }
        if (pos.rule50() >= 100) {
            ev.category = 0;
            ev.dtz = 0;
            ev.has_dtz = true;
            pos.unmake_move(m);
            return true;
        }
        int raw_child = 0;
        int child_outcome = 0;
        if (!probe_tb_outcome_raw(pos, raw_child, child_outcome)) {
            pos.unmake_move(m);
            return false;
        }
        ev.category = -child_outcome;
        if (pos.rule50() == 0) {
            ev.dtz = tb_dtz_before_zeroing(-raw_child);
            ev.has_dtz = true;
        } else {
            int child_dtz = 0;
            if (tb_->probe_dtz(pos, child_dtz)) {
                const int d = -child_dtz;
                ev.dtz = d > 0 ? d + 1 : (d < 0 ? d - 1 : 0);
                ev.has_dtz = true;
            }
        }
        pos.unmake_move(m);
        return true;
    }

    void setup_root_tablebase() {
        root_tb_active_ = false;
        root_tb_filter_.clear();
        root_tb_best_ = MOVE_NONE;
        root_tb_score_ = 0;
        if (!tb_active_ || tb_ == nullptr) {
            return;
        }
        if (popcount(pos_.occupied()) > tb_config_.probe_limit) {
            return;
        }
        if (pos_.castling_rights() != 0) {
            return;
        }
        if (pos_.ep_square() != NO_SQUARE && pos_.ep_is_capturable()) {
            return;
        }
        int raw_root = 0;
        int root_outcome = 0;
        if (!probe_tb_outcome_raw(pos_, raw_root, root_outcome)) {
            return;
        }
        std::vector<Move> moves;
        {
            MoveList list;
            generate_pseudo_legal(pos_, list);
            for (int i = 0; i < list.size; ++i) {
                const Move m = list.moves[i];
                if (!searchmove_allowed(m)) {
                    continue;
                }
                pos_.make_move(m);
                const bool legal = mover_king_safe();
                pos_.unmake_move(m);
                if (legal) {
                    moves.push_back(m);
                }
            }
        }
        if (moves.empty()) {
            return;
        }
        std::vector<TbMoveEval> evals;
        evals.reserve(moves.size());
        bool all_dtz = true;
        for (const Move m : moves) {
            TbMoveEval ev;
            if (!evaluate_tb_move(pos_, m, ev)) {
                return;
            }
            if (!ev.has_dtz) {
                all_dtz = false;
            }
            evals.push_back(ev);
        }
        int best_cat = evals[0].category;
        for (const TbMoveEval& ev : evals) {
            best_cat = std::max(best_cat, ev.category);
        }
        if (best_cat != root_outcome) {
            return;
        }
        std::vector<Move> filtered;
        if (all_dtz) {
            if (best_cat > 0) {
                int best = std::numeric_limits<int>::max();
                for (const TbMoveEval& ev : evals) {
                    if (ev.category == best_cat && ev.dtz > 0) {
                        best = std::min(best, ev.dtz);
                    }
                }
                if (best != std::numeric_limits<int>::max()) {
                    for (const TbMoveEval& ev : evals) {
                        if (ev.category == best_cat && ev.dtz == best) {
                            filtered.push_back(ev.move);
                        }
                    }
                }
            } else if (best_cat < 0) {
                int best = -1;
                for (const TbMoveEval& ev : evals) {
                    if (ev.category == best_cat) {
                        best = std::max(best, std::abs(ev.dtz));
                    }
                }
                for (const TbMoveEval& ev : evals) {
                    if (ev.category == best_cat && std::abs(ev.dtz) == best) {
                        filtered.push_back(ev.move);
                    }
                }
            } else {
                int best = std::numeric_limits<int>::max();
                for (const TbMoveEval& ev : evals) {
                    if (ev.category == best_cat) {
                        best = std::min(best, std::abs(ev.dtz));
                    }
                }
                for (const TbMoveEval& ev : evals) {
                    if (ev.category == best_cat && std::abs(ev.dtz) == best) {
                        filtered.push_back(ev.move);
                    }
                }
            }
        } else {
            for (const TbMoveEval& ev : evals) {
                if (ev.category == best_cat) {
                    filtered.push_back(ev.move);
                }
            }
        }
        if (filtered.empty()) {
            return;
        }
        root_tb_filter_ = filtered;
        root_tb_best_ = filtered.front();
        root_tb_score_ = best_cat > 0 ? kTbWin : (best_cat < 0 ? -kTbWin : 0);
        root_tb_active_ = true;
    }

    Move first_tb_root_move() {
        MoveList list;
        generate_pseudo_legal(pos_, list);
        for (int i = 0; i < list.size; ++i) {
            const Move m = list.moves[i];
            if (!root_move_allowed(m)) {
                continue;
            }
            pos_.make_move(m);
            const bool legal = mover_king_safe();
            pos_.unmake_move(m);
            if (legal) {
                return m;
            }
        }
        return MOVE_NONE;
    }

    bool choose_tb_pv_move(Position& p, Move& best_out) const {
        best_out = MOVE_NONE;
        if (tb_ == nullptr || tb_config_.probe_limit <= 0) {
            return false;
        }
        if (p.rule50() >= 100 || p.castling_rights() != 0) {
            return false;
        }
        if (popcount(p.occupied()) > tb_config_.probe_limit) {
            return false;
        }
        if (p.ep_square() != NO_SQUARE && p.ep_is_capturable()) {
            return false;
        }
        MoveList list;
        generate_pseudo_legal(p, list);
        std::vector<TbMoveEval> evals;
        evals.reserve(static_cast<std::size_t>(list.size));
        for (int i = 0; i < list.size; ++i) {
            const Move m = list.moves[i];
            p.make_move(m);
            const bool legal =
                !p.is_attacked(p.king_square(~p.side_to_move()), p.occupied(), p.side_to_move());
            p.unmake_move(m);
            if (!legal) {
                continue;
            }
            TbMoveEval ev;
            if (!evaluate_tb_move(p, m, ev)) {
                return false;
            }
            evals.push_back(ev);
        }
        if (evals.empty()) {
            return false;
        }
        int best_cat = evals[0].category;
        for (const TbMoveEval& ev : evals) {
            best_cat = std::max(best_cat, ev.category);
        }
        bool all_dtz = true;
        for (const TbMoveEval& ev : evals) {
            if (ev.category == best_cat && !ev.has_dtz) {
                all_dtz = false;
            }
        }
        int best_metric = std::numeric_limits<int>::max();
        if (best_cat > 0) {
            best_metric = std::numeric_limits<int>::max();
            if (all_dtz) {
                for (const TbMoveEval& ev : evals) {
                    if (ev.category == best_cat && ev.dtz > 0) {
                        best_metric = std::min(best_metric, ev.dtz);
                    }
                }
            }
        } else if (best_cat < 0) {
            best_metric = -1;
            if (all_dtz) {
                for (const TbMoveEval& ev : evals) {
                    if (ev.category == best_cat) {
                        best_metric = std::max(best_metric, std::abs(ev.dtz));
                    }
                }
            }
        } else {
            best_metric = std::numeric_limits<int>::max();
            if (all_dtz) {
                for (const TbMoveEval& ev : evals) {
                    if (ev.category == best_cat) {
                        best_metric = std::min(best_metric, std::abs(ev.dtz));
                    }
                }
            }
        }
        for (const TbMoveEval& ev : evals) {
            if (ev.category != best_cat) {
                continue;
            }
            if (all_dtz) {
                const int metric = best_cat > 0
                                       ? (ev.dtz > 0 ? ev.dtz : std::numeric_limits<int>::max())
                                   : best_cat < 0 ? std::abs(ev.dtz)
                                                  : std::abs(ev.dtz);
                if (metric != best_metric) {
                    continue;
                }
            }
            best_out = ev.move;
            return true;
        }
        return false;
    }

    void extend_tb_pv(std::vector<Move>& pv, Move best) {
        if (!tb_active_ || tb_ == nullptr) {
            return;
        }
        if (pv.empty() || best == MOVE_NONE || pv[0] != best) {
            return;
        }
        Position p = pos_;
        std::vector<Key> seen;
        seen.reserve(static_cast<std::size_t>(kTbPvMaxPlies + 1));
        seen.push_back(p.key());
        for (const Move m : pv) {
            if (m == MOVE_NONE || !p.is_legal(m)) {
                return;
            }
            p.make_move(m);
            seen.push_back(p.key());
        }
        while (static_cast<int>(pv.size()) < kTbPvMaxPlies) {
            if (p.rule50() >= 100 || p.castling_rights() != 0) {
                break;
            }
            Move next = MOVE_NONE;
            if (!choose_tb_pv_move(p, next) || next == MOVE_NONE) {
                break;
            }
            if (!p.is_legal(next)) {
                break;
            }
            p.make_move(next);
            const Key child_key = p.key();
            p.unmake_move(next);
            if (std::find(seen.begin(), seen.end(), child_key) != seen.end()) {
                break;
            }
            pv.push_back(next);
            p.make_move(next);
            seen.push_back(child_key);
        }
    }

    // Первый легальный корневой ход и счётчик легальных ходов с
    // насыщением на 2: для shortcut достаточно различать 0/1/2+.
    struct RootMoves {
        Move first = MOVE_NONE;
        int count = 0; // 0, 1 или 2 (2 означает «2 или больше»)
    };

    RootMoves first_legal_moves() {
        RootMoves result;
        if (!limits_.searchmoves.empty()) {
            for (const Move m : limits_.searchmoves) {
                if (m == MOVE_NONE) {
                    continue;
                }
                // Дубли разрешённого хода не считаются отдельными ходами.
                // Проверяем по уже найденному единственному: второй
                // различный легальный ход насыщает счётчик.
                if (result.count == 1 && m == result.first) {
                    continue;
                }
                // Полная легальность на копии: mover_king_safe после do_move
                // не проверяет рокировку (шах, битые транзитное поле/пункт
                // назначения), а is_legal не const и работает через
                // make/unmake — на копии основной pos_/история не мутируются.
                Position copy = pos_;
                if (copy.is_legal(m)) {
                    if (result.first == MOVE_NONE) {
                        result.first = m;
                    }
                    if (++result.count >= 2) {
                        return result;
                    }
                }
            }
            return result;
        }
        MoveList list;
        generate_pseudo_legal(pos_, list);
        for (int i = 0; i < list.size; ++i) {
            const Move m = list.moves[i];
            do_move(m);
            const bool legal = mover_king_safe();
            undo_move(m);
            if (legal) {
                if (result.first == MOVE_NONE) {
                    result.first = m;
                }
                if (++result.count >= 2) {
                    return result;
                }
            }
        }
        return result;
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
        refresh_ponder_state();
        if (stopped_) {
            return true;
        }
        if (external_stop_.load(std::memory_order_acquire)) {
            stopped_ = true;
            return true;
        }
        // Во время pondering наш TM-дедлайн не действует: время соперника.
        if (pondering_) {
            return false;
        }
        if (elapsed_fn_) {
            // Фейковые часы: дедлайн сравниваем с тем же elapsed, что и
            // soft-гейт, а не с реальным wall-clock.
            if (hard_ms_ >= 0 && own_elapsed_ms() >= hard_ms_) {
                stopped_ = true;
                return true;
            }
        } else if (hard_ms_ >= 0 && Clock::now() >= origin_ + std::chrono::milliseconds(hard_ms_)) {
            stopped_ = true;
            return true;
        }
        return false;
    }

    bool node_limit_before_increment() {
        if (stopped_) {
            return true;
        }
        if (limits_.nodes > 0 && nodes_ >= static_cast<std::uint64_t>(limits_.nodes)) {
            stopped_ = true;
            return true;
        }
        return false;
    }

    int qsearch(int alpha, int beta, int ply, bool& rep_dependent, bool already_counted = false) {
        rep_dependent = false;
        // Узел считается до draw/terminal/MAX_PLY-выходов, иначе корневая
        // ничья обходила бы лимит узлов. already_counted — узел уже посчитан
        // вызвавшим negamax (горизонтная делегированная ветка).
        if (!already_counted) {
            if (node_limit_before_increment()) {
                return 0;
            }
            ++nodes_;
            if ((nodes_ & 1023U) == 0 && check_limits()) {
                return 0;
            }
        }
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
        // Вне шаха qsearch перебирает только тактические ходы: тихие не
        // генерируются. В шахе нужны все ответы, поэтому полный набор стадий.
        MovePicker picker(picker_workspaces_[static_cast<std::size_t>(ply)], pos_,
                          in_check ? MovePicker::Mode::All : MovePicker::Mode::CapturesOnly,
                          MOVE_NONE, state_.killer(ply, 0), state_.killer(ply, 1),
                          state_.history_slice(pos_.side_to_move()));

        int legal = 0;
        for (Move m = picker.next(); m != MOVE_NONE; m = picker.next()) {
            if (!in_check && !is_capture_or_promotion(pos_, m)) {
                continue;
            }
            // В шахе все взятия-защиты обязательны; вне шаха плохие по SEE
            // реальные взятия на горизонте не ищем. Тихие превращения и ходы,
            // дающие шах, не отсекаем. SEE считается до do_move, на исходной
            // позиции.
            const bool is_capture =
                move_flag(m) == EN_PASSANT || pos_.piece_on(to_sq(m)) != NO_PIECE;
            const bool see_good = in_check || !is_capture || see_ge(pos_, m, 0);
            do_move(m);
            if (!mover_king_safe()) {
                undo_move(m);
                continue;
            }
            if (!see_good && !pos_.in_check()) {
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

    int negamax(int depth, int alpha, int beta, int ply, bool& rep_dependent, bool allow_null) {
        rep_dependent = false;
        // Узел считается до draw/terminal/MAX_PLY-выходов, иначе корневая
        // ничья обходила бы лимит узлов. Горизонтная ветка depth<=0 ниже
        // делегирует в qsearch с already_counted=true — без второго инкремента.
        if (node_limit_before_increment()) {
            return 0;
        }
        ++nodes_;
        if ((nodes_ & 1023U) == 0 && check_limits()) {
            return 0;
        }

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

        if (ply == 0 && root_tb_active_) {
            pv_length_[0] = 1;
            pv_table_[0][0] = root_tb_best_;
            return root_tb_score_;
        }

        const bool in_check = pos_.in_check();
        bool horizon_evasion = false;
        if (depth <= 0) {
            if (!in_check) {
                return qsearch(alpha, beta, ply, rep_dependent, true);
            }
            depth = 1; // в шахе ищем все ответы, а не только взятия
            horizon_evasion = true;
        }
        // Check extension +1, только для узлов с глубиной >= 1 и в пределах
        // разумной глубины дерева; горизонтный шах уже получил depth=1.
        if (in_check && !horizon_evasion && check_extension_allowed(depth, ply, root_depth_)) {
            ++depth;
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

        // Syzygy TB: после терминальных/draw/TT-проверок и до эвристик-
        // отсечений (RFP/razoring/NMP/futility/LMP/SEE), чтобы не отсечь
        // TB-win/loss. Мат/пат проверяются до пробы и сохраняют матовую
        // оценку; в TT TB-cutoff не пишется.
        if (ply > 0 && tb_node_applicable(depth)) {
            if (!has_legal_move()) {
                return in_check ? -MATE + ply : 0;
            }
            int tb_raw = 0;
            int tb_outcome = 0;
            if (probe_tb_outcome_raw(pos_, tb_raw, tb_outcome)) {
                return tb_outcome > 0 ? kTbWin - ply : (tb_outcome < 0 ? -kTbWin + ply : 0);
            }
        }

        // IIR: на не-PV узле без TT-хода при достаточной глубине уменьшаем
        // фактическую глубину на 1 до всех эвристик/отсечений и MovePicker.
        // Все последующие гарды (razoring/RFP/NMP/futility/LMP/SEE/LMR) и
        // запись в TT видят уже уменьшенную глубину; ровно один раз на входе
        // в узел. Гарды: не корень, не PV, не шах, rule50 < 90, depth >= 4,
        // tt_move == MOVE_NONE (TT-cutoff выше уже отработал; отсутствие хода
        // в совпавшей записи означает именно MOVE_NONE). Терминал/ничья и
        // depth<=0 обработаны до этой точки.
        depth = iir_depth(depth, ply, pv_node, in_check, pos_.rule50(), tt_move != MOVE_NONE);

        int static_eval_value = 0;
        bool static_eval_ready = false;
        // Static eval из TT: evaluate() зависит только от позиции (ключ),
        // а не от history/rule50, поэтому совпавшая запись годится даже без
        // TT-cutoff (другая история/глубина). Отсутствие/NO_EVAL — считаем.
        if (tt_entry != nullptr && tt_entry->has_eval()) {
            static_eval_value = tt_entry->eval;
            static_eval_ready = true;
        }
        const auto get_static_eval = [&]() {
            if (!static_eval_ready) {
                static_eval_value = evaluate(pos_);
                static_eval_ready = true;
            }
            return static_eval_value;
        };

        // Razoring: на малых не-PV узлах вне шаха, если статическая оценка
        // сильно ниже alpha, пробуем сразу qsearch. Узел уже посчитан в
        // negamax, поэтому qsearch вызывается с already_counted=true (без
        // двойного инкремента; его потомки учитываются и проверяют лимиты).
        // Если qsearch <= alpha, это корректная fail-soft верхняя граница —
        // возвращаем её; если qsearch > alpha, тактический ресурс найден и
        // продолжаем обычный поиск без подмены alpha/beta. rep_dependent от
        // qsearch пробрасывается (для NMP/TT). В TT эвристика не пишется:
        // ранний return идёт до записи. RFP и futility не конфликтуют:
        // RFP требует eval >= beta + margin (при alpha < beta несовместимо с
        // eval < alpha - margin), futility на d1 имеет порог 300 < 400.
        if (razor_applicable(depth, ply, pv_node, in_check, pos_.rule50(), alpha)) {
            const int razor_eval = get_static_eval();
            if (razor_margin_ok(razor_eval, alpha, depth)) {
                bool razor_rep = false;
                const int razor_score = qsearch(alpha, beta, ply, razor_rep, true);
                if (stopped_) {
                    return 0;
                }
                if (razor_score <= alpha) {
                    rep_dependent = rep_dependent || razor_rep;
                    return razor_score;
                }
            }
        }

        // Reverse futility pruning (RFP): не-PV узел вне шаха; если статическая
        // оценка выше beta на margin*depth, сразу fail-soft возврат оценки.
        // Гарды: ply > 0 (не корень), depth 1..8, rule50 < 90, beta не матовая
        // оценка, не шах, не PV (см. rfp_*). Пат не даёт ложный cutoff:
        // has_legal_move() проверяется только при срабатывании порога, иначе
        // узел идёт обычным поиском и вернёт 0 при отсутствии ходов.
        // Оценка эвристическая, в TT не пишется (ранний return до записи).
        if (rfp_applicable(depth, ply, pv_node, in_check, pos_.rule50(), beta)) {
            const int rfp_eval = get_static_eval();
            if (rfp_margin_ok(rfp_eval, beta, depth) &&
                rfp_cutoff(rfp_eval, beta, depth, has_legal_move())) {
                return rfp_eval;
            }
        }

        // Null move pruning: R=2, d>=3, не в шахе, есть не пешечный материал,
        // вдали от 50-ходовой ничьей и только если есть хотя бы один легальный
        // ход (иначе пат можно было бы отсечь ненулевой оценкой).
        // Инвариант: не более одного null подряд — узел после do_null()
        // получает allow_null=false; его настоящие дочерние узлы снова
        // получают true, т.к. между null-ходами был реальный ход.
        if (allow_null && !in_check && ply > 0 && depth >= 3 && beta < MATE - MAX_PLY &&
            pos_.rule50() < 90 && has_non_pawn_material(pos_.side_to_move()) &&
            get_static_eval() >= beta) {
            if (!has_legal_move()) {
                return 0;
            }
            constexpr int kNullReduction = 2;
            do_null();
            // Если соперник после null-хода остался без легальных ходов и
            // не под шахом (пат после null-хода), дочерний negamax вернёт
            // 0 с rep_dependent=false; при beta<=0 это ложно выглядело бы
            // как NMP-cutoff, хотя реальные ходы могут быть хуже 0.
            // Такой null-поиск не применяем: откатываем null и идём в
            // обычный поиск реальных ходов ниже.
            const bool opponent_has_move = has_legal_move();
            // null_rep включает зависимость от повторения, 50-ходового правила
            // и недостаточного материала: null-ход увеличивает rule50, поэтому
            // null-поиск может сам дойти до rule50 >= 100 и вернуть 0. Такой
            // результат нельзя принимать за NMP-cutoff. Выбран флаг зависимости
            // (в resolve_draw), а не грубый гард по глубине, чтобы не отключать
            // обычный NMP вдали от rule50.
            bool null_rep = false;
            int null_score = -INF;
            if (opponent_has_move) {
                // Null — не реальный ход: continuation-цепочка через него
                // прерывается (prev_key ребёнка = -1).
                path_key_[ply + 1] = -1;
                null_score = -negamax(depth - 1 - kNullReduction, -beta, -beta + 1, ply + 1,
                                      null_rep, false);
            }
            undo_null();
            if (stopped_) {
                return 0;
            }
            if (opponent_has_move && !null_rep && null_score >= beta &&
                null_score < MATE - MAX_PLY) {
                return null_score;
            }
        }

        // Futility только на не-PV узлах; перед пропуском тихого хода
        // проверяем, что он не ведёт в повторение, 50-ходовую ничью или пат.
        // Эвристическую оценку такого узла не кэшируем в TT.
        const bool futility_candidate = depth == 1 && !in_check && !pv_node;
        const int futility_base = futility_candidate ? get_static_eval() : 0;
        const bool futility = futility_candidate && futility_base + 300 <= alpha;
        // rule50 текущего узла (до хода), как у RFP/razoring/NMP; иначе
        // тихий ход не-пешки проверял бы rule50+1 и отключал LMP на 89
        // раньше объявленного порога.
        const int node_rule50 = pos_.rule50();
        bool futility_pruned = false;
        bool lmp_pruned = false;

        // Ходы выдаются по стадиям: TT -> хорошие тактические -> killers ->
        // countermove -> тихие по history/continuation history -> плохие
        // взятия; внутри стадий при равных оценках сохраняется индекс
        // генерации (детерминизм node-counts).
        const Color us = pos_.side_to_move();
        const Move prev_move = pos_.last_move();
        const int prev1_key = path_key_[ply];
        const int prev2_key = ply > 0 ? path_key_[ply - 1] : -1;
        Move countermove = MOVE_NONE;
        if (prev_move != MOVE_NONE) {
            countermove = state_.countermove(~us, from_sq(prev_move), to_sq(prev_move));
        }
        MovePicker picker(
            picker_workspaces_[static_cast<std::size_t>(ply)], pos_, MovePicker::Mode::All, tt_move,
            state_.killer(ply, 0), state_.killer(ply, 1), state_.history_slice(us), countermove,
            state_.continuation_slice(0, prev1_key), state_.continuation_slice(1, prev2_key));
        const int original_alpha = alpha;
        int legal = 0;
        int best = -INF;
        Move best_move = MOVE_NONE;
        bool first_legal = true;
        pv_length_[ply] = ply;
        auto& tried_quiets = tried_quiets_[static_cast<std::size_t>(ply)];
        int tried_quiet_count = 0;

        for (Move m = picker.next(); m != MOVE_NONE; m = picker.next()) {
            // searchmoves ограничивает только корень, до do_move.
            if (ply == 0 && !root_move_allowed(m)) {
                continue;
            }
            const bool quiet = !is_capture_or_promotion(pos_, m);
            const int move_cont_key = quiet ? continuation_key_of_move(pos_, m) : -1;
            // Настоящее взятие (обычное или e.p.), в отличие от тихого
            // превращения; для SEE-отсечений считаем только его.
            const bool is_capture =
                move_flag(m) == EN_PASSANT || pos_.piece_on(to_sq(m)) != NO_PIECE;
            // SEE-отсечения на малых глубинах: только не-PV, не корень, не в
            // шахе, не для ходов, дающих шах, и не для первого легального
            // хода. SEE считается до do_move на исходной позиции: после хода
            // see() не находит перемещённую фигуру (from пуст) и возвращает 0.
            const bool see_candidate = !pv_node && ply > 0 && !in_check && legal >= 1 &&
                                       ((is_capture && depth <= 6) || (quiet && depth <= 4));
            const int see_value = see_candidate ? see(pos_, m) : 0;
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

            // Late move pruning (LMP): только не-PV, не корень, вне шаха,
            // малые глубины; пропускаем тихие ходы без шаха сверх порога
            // ходов. Взятия, e.p. и все превращения отсекаются quiet-проверкой;
            // ходы с шахом — gives_check. Узел уже имеет легальные ходы
            // (legal > limit >= kLmpBase), поэтому ложный мат/пат невозможен.
            // На futility-узле LMP не применяется: futility уже отсекает все
            // допустимые тихие ходы, а защищённые его draw-гардами ходы
            // (повторение, пат, rule50>=100) резать нельзя — иначе верхняя
            // граница futility_base + 300 нарушается. Поэтому lmp_pruned и
            // futility_pruned взаимоисключающи. Оценка эвристическая: при
            // lmp_pruned TT не пишем.
            if (!futility &&
                lmp_prune(legal, depth, ply, pv_node, in_check, node_rule50, quiet, gives_check)) {
                lmp_pruned = true;
                undo_move(m);
                continue;
            }

            // SEE-отсечения на малых глубинах: только не-PV, не корень, не в
            // шахе и не для ходов, дающих шах. Первый легальный ход не режем,
            // чтобы у узла была настоящая оценка (кроме futility-ветки).
            const bool see_prune_ok = !pv_node && ply > 0 && !in_check && !gives_check && legal > 1;
            if (see_prune_ok && is_capture && depth <= 6 && see_value < 0) {
                undo_move(m);
                continue;
            }
            if (see_prune_ok && quiet && depth <= 4 && see_value < -100 * depth) {
                undo_move(m);
                continue;
            }

            // Тихие ходы, реально дошедшие до поиска, получат history-бонус
            // после цикла: положительный лучшему/cutoff-ходу, отрицательный
            // остальным (fail-low). Заранее запоминаем ключ continuation.
            if (quiet && move_cont_key >= 0 && tried_quiet_count < kMaxTriedQuiets) {
                tried_quiets[static_cast<std::size_t>(tried_quiet_count)] = {m, move_cont_key};
                ++tried_quiet_count;
            }
            path_key_[ply + 1] = move_cont_key;

            int new_depth = depth - 1;
            int reduction = 0;
            if (quiet && depth >= 3 && legal > 1 && !in_check && !gives_check) {
                reduction = lmr_reduction(depth, legal);
                new_depth -= reduction;
            }

            int score = 0;
            if (first_legal) {
                bool child_rep = false;
                score = -negamax(new_depth, -beta, -alpha, ply + 1, child_rep, true);
                if (stopped_) {
                    undo_move(m);
                    return 0;
                }
                rep_dependent = rep_dependent || child_rep;
                first_legal = false;
            } else {
                bool child_rep = false;
                score = -negamax(new_depth, -alpha - 1, -alpha, ply + 1, child_rep, true);
                if (stopped_) {
                    undo_move(m);
                    return 0;
                }
                rep_dependent = rep_dependent || child_rep;
                if (reduction > 0 && score > alpha) {
                    child_rep = false;
                    score = -negamax(depth - 1, -alpha - 1, -alpha, ply + 1, child_rep, true);
                    if (stopped_) {
                        undo_move(m);
                        return 0;
                    }
                    rep_dependent = rep_dependent || child_rep;
                }
                if (score > alpha && score < beta) {
                    child_rep = false;
                    score = -negamax(depth - 1, -beta, -alpha, ply + 1, child_rep, true);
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
                    state_.record_killer(ply, m);
                    // Countermove: m — хороший ответ на предыдущий ход
                    // соперника (prev_move), ключ по цвету предыдущего хода и
                    // его from/to. На корне без предыдущего хода не пишем.
                    if (prev_move != MOVE_NONE) {
                        state_.set_countermove(~us, from_sq(prev_move), to_sq(prev_move), m);
                    }
                }
                break;
            }
        }

        // History gravity: положительный бонус лучшему тихому ходу узла
        // (включая cutoff-ход), отрицательный — остальным испробованным тихим
        // ходам (fail-low). Main history и continuation history (1-2
        // предыдущих хода) обновляются по одной формуле; взятия/превращения
        // не затрагиваются. depth >= 1 здесь; бонус depth*depth в 64 битах и
        // зажат потолком kHistoryMax.
        if (tried_quiet_count > 0) {
            const long long raw_bonus =
                static_cast<long long>(depth) * static_cast<long long>(depth);
            const int bonus = static_cast<int>(
                std::min<long long>(std::max<long long>(raw_bonus, 0LL), kHistoryMax));
            if (bonus > 0) {
                for (int i = 0; i < tried_quiet_count; ++i) {
                    const QuietTry& qt = tried_quiets[static_cast<std::size_t>(i)];
                    const int update = qt.move == best_move ? bonus : -bonus;
                    state_.update_history(us, from_sq(qt.move), to_sq(qt.move), update);
                    if (prev1_key >= 0) {
                        state_.update_continuation(0, prev1_key, qt.key, update);
                    }
                    if (prev2_key >= 0) {
                        state_.update_continuation(1, prev2_key, qt.key, update);
                    }
                }
            }
        }

        if (legal == 0) {
            // Корень с непустым searchmoves без единого разрешённого
            // легального хода: если в позиции реальные легальные ходы
            // есть, это не мат/пат — нейтральный 0. Фактически
            // терминальный корень (мат/пат) — как раньше.
            if (ply == 0 && !limits_.searchmoves.empty() && has_legal_move()) {
                return 0;
            }
            return in_check ? -MATE + ply : 0;
        }
        if (best == -INF && !futility_pruned) {
            // Защитный путь: при !futility первый легальный ход не режется
            // LMP/SEE и получает оценку, поэтому best == -INF недостижим.
            return futility_base;
        }
        if (futility_pruned) {
            // Отсечённые тихие ходы ограничены сверху futility_base + 300;
            // возвращаем согласованную fail-soft верхнюю границу, не ниже
            // оценки уже просмотренных ходов. TT при futility_pruned не пишем.
            const int upper = std::min(alpha, futility_base + 300);
            return std::max(best, upper);
        }

        // Корневая запись при searchmoves хранит оценку подмножества ходов;
        // на не-корневом узле (ply > 0, где TT-cutoff и работает) она
        // загрязнила бы TT. Поддерево (ply > 0) сохранять можно.
        const bool tb_score_band =
            std::abs(best) >= kTbWin - MAX_PLY && std::abs(best) <= kTbWin + MAX_PLY;
        if (!rep_dependent && !lmp_pruned && !(ply == 0 && !limits_.searchmoves.empty()) &&
            (!tb_active_ || !tb_score_band)) {
            const int flag =
                best <= original_alpha ? TT_UPPER : (best >= beta ? TT_LOWER : TT_EXACT);
            const int store_eval = static_eval_ready ? static_eval_value : NO_EVAL;
            tt_.store(key, rep_context_, depth, score_to_tt(best, ply), flag, best_move,
                      pos_.rule50(), store_eval);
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
    SearchTablebaseConfig tb_config_{};
    const SyzygyTablebase* tb_ = nullptr;
    bool tb_active_ = false;
    bool root_tb_active_ = false;
    int root_tb_score_ = 0;
    Move root_tb_best_ = MOVE_NONE;
    std::vector<Move> root_tb_filter_;
    const std::atomic<bool>& external_stop_;
    TranspositionTable& tt_;
    const SearchInfoCallback& on_info_;
    SearchElapsedCallback elapsed_fn_;
    Clock::time_point start_ = Clock::now();
    Clock::time_point origin_ = Clock::now();
    long long hit_base_ms_ = 0;
    long long iter_start_ms_ = 0;
    const std::atomic<bool>* ponderhit_ = nullptr;
    bool pondering_ = false;
    long long soft_ms_ = -1;
    long long hard_ms_ = -1;
    int root_depth_ = 1;
    std::uint64_t nodes_ = 0;
    bool stopped_ = false;
    bool unstable_last_ = false;
    std::vector<Move> last_pv_;
    Key rep_context_ = 0;
    std::vector<Key> rep_context_stack_;
    std::unordered_map<Key, int> repetition_counts_;
    SearchState& state_;
    struct QuietTry {
        Move move = MOVE_NONE;
        int key = -1;
    };
    std::vector<std::array<QuietTry, kMaxTriedQuiets>> tried_quiets_;
    int path_key_[MAX_PLY]{};
    Move pv_table_[MAX_PLY][MAX_PLY]{};
    int pv_length_[MAX_PLY]{};
    std::vector<MovePickerWorkspace> picker_workspaces_;
};

} // namespace

SearchResult search(Position pos, const SearchLimits& limits, const std::atomic<bool>& stop,
                    TranspositionTable& tt, const SearchInfoCallback& on_info,
                    const SearchElapsedCallback& elapsed_ms_fn, SearchState* state,
                    const std::atomic<bool>* ponderhit, const SearchTablebaseConfig* tablebase) {
    SearchState local_state;
    SearchState& heuristics = state != nullptr ? *state : local_state;
    Searcher searcher(std::move(pos), limits, stop, tt, on_info, elapsed_ms_fn, heuristics,
                      ponderhit, tablebase);
    return searcher.run();
}

int history_gravity_update(int entry, int bonus) noexcept {
    // 64-битная арифметика и явные клампы: INT_MIN/INT_MAX на входе не дают
    // UB при взятии модуля и не переполняют произведение.
    const long long v = std::clamp<long long>(entry, -kHistoryMax, kHistoryMax);
    const long long b = std::clamp<long long>(bonus, -kHistoryMax, kHistoryMax);
    const long long mag = b < 0 ? -b : b;
    const long long next = v + b - (v * mag) / kHistoryMax;
    return static_cast<int>(std::clamp<long long>(next, -kHistoryMax, kHistoryMax));
}

int history_decay(int value) noexcept {
    return value / 2;
}

SearchState::SearchState()
    : continuation_(static_cast<std::size_t>(2 * kContKeyCount * kContKeyCount), 0) {
    for (auto& slot : killers_) {
        slot = {MOVE_NONE, MOVE_NONE};
    }
}

void SearchState::clear() noexcept {
    static_assert(MOVE_NONE == 0, "memset countermove_ рассчитан на MOVE_NONE == 0");
    std::memset(history_, 0, sizeof(history_));
    std::memset(countermove_, 0, sizeof(countermove_));
    for (auto& slot : killers_) {
        slot = {MOVE_NONE, MOVE_NONE};
    }
    std::fill(continuation_.begin(), continuation_.end(), 0);
}

void SearchState::decay() noexcept {
    for (int c = 0; c < COLOR_NB; ++c) {
        for (int from = 0; from < SQUARE_NB; ++from) {
            for (int to = 0; to < SQUARE_NB; ++to) {
                history_[c][from][to] = history_decay(history_[c][from][to]);
            }
        }
    }
    for (int& value : continuation_) {
        value = history_decay(value);
    }
    // Killers затухают ослаблением: остаётся только свежий первый слот,
    // второй (более старый) очищается. MovePicker всё равно проверяет
    // псевдолегальность перед выдачей.
    for (auto& slot : killers_) {
        slot[1] = MOVE_NONE;
    }
}

Move SearchState::killer(int ply, int slot) const noexcept {
    if (ply < 0 || ply >= kMaxSearchPly || slot < 0 || slot > 1) {
        return MOVE_NONE;
    }
    return killers_[static_cast<std::size_t>(ply)][static_cast<std::size_t>(slot)];
}

void SearchState::record_killer(int ply, Move m) noexcept {
    if (ply < 0 || ply >= kMaxSearchPly || m == MOVE_NONE) {
        return;
    }
    auto& slot = killers_[static_cast<std::size_t>(ply)];
    if (slot[0] != m) {
        slot[1] = slot[0];
        slot[0] = m;
    }
}

int SearchState::history(Color c, Square from, Square to) const noexcept {
    if (int(c) < 0 || int(c) >= COLOR_NB || !is_ok(from) || !is_ok(to)) {
        return 0;
    }
    return history_[int(c)][from][to];
}

void SearchState::update_history(Color c, Square from, Square to, int bonus) noexcept {
    if (int(c) < 0 || int(c) >= COLOR_NB || !is_ok(from) || !is_ok(to)) {
        return;
    }
    int& entry = history_[int(c)][from][to];
    entry = history_gravity_update(entry, bonus);
}

const int (*SearchState::history_slice(Color c) const noexcept)[SQUARE_NB] {
    if (int(c) < 0 || int(c) >= COLOR_NB) {
        return nullptr;
    }
    return history_[int(c)];
}

Move SearchState::countermove(Color prev_mover, Square from, Square to) const noexcept {
    if (int(prev_mover) < 0 || int(prev_mover) >= COLOR_NB || !is_ok(from) || !is_ok(to)) {
        return MOVE_NONE;
    }
    return countermove_[int(prev_mover)][from][to];
}

void SearchState::set_countermove(Color prev_mover, Square from, Square to, Move reply) noexcept {
    if (int(prev_mover) < 0 || int(prev_mover) >= COLOR_NB || !is_ok(from) || !is_ok(to)) {
        return;
    }
    countermove_[int(prev_mover)][from][to] = reply;
}

int SearchState::continuation(int slot, int prev_key, int cur_key) const noexcept {
    if (slot < 0 || slot > 1 || prev_key < 0 || prev_key >= kContKeyCount || cur_key < 0 ||
        cur_key >= kContKeyCount) {
        return 0;
    }
    const std::size_t base =
        (static_cast<std::size_t>(slot) * kContKeyCount + static_cast<std::size_t>(prev_key)) *
        kContKeyCount;
    return continuation_[base + static_cast<std::size_t>(cur_key)];
}

void SearchState::update_continuation(int slot, int prev_key, int cur_key, int bonus) noexcept {
    if (slot < 0 || slot > 1 || prev_key < 0 || prev_key >= kContKeyCount || cur_key < 0 ||
        cur_key >= kContKeyCount) {
        return;
    }
    const std::size_t index =
        (static_cast<std::size_t>(slot) * kContKeyCount + static_cast<std::size_t>(prev_key)) *
            kContKeyCount +
        static_cast<std::size_t>(cur_key);
    int& entry = continuation_[index];
    entry = history_gravity_update(entry, bonus);
}

const int* SearchState::continuation_slice(int slot, int prev_key) const noexcept {
    if (slot < 0 || slot > 1 || prev_key < 0 || prev_key >= kContKeyCount) {
        return nullptr;
    }
    const std::size_t base =
        (static_cast<std::size_t>(slot) * kContKeyCount + static_cast<std::size_t>(prev_key)) *
        kContKeyCount;
    return continuation_.data() + base;
}

bool SearchState::has_any_history() const noexcept {
    for (int c = 0; c < COLOR_NB; ++c) {
        for (int from = 0; from < SQUARE_NB; ++from) {
            for (int to = 0; to < SQUARE_NB; ++to) {
                if (history_[c][from][to] != 0) {
                    return true;
                }
            }
        }
    }
    return false;
}

bool SearchState::has_any_countermove() const noexcept {
    for (int c = 0; c < COLOR_NB; ++c) {
        for (int from = 0; from < SQUARE_NB; ++from) {
            for (int to = 0; to < SQUARE_NB; ++to) {
                if (countermove_[c][from][to] != MOVE_NONE) {
                    return true;
                }
            }
        }
    }
    return false;
}

bool SearchState::has_any_continuation() const noexcept {
    for (const int value : continuation_) {
        if (value != 0) {
            return true;
        }
    }
    return false;
}

long long forecast_next_iteration_ms(long long last_iter_duration_ms) noexcept {
    if (last_iter_duration_ms <= 0) {
        return 0;
    }
    if (last_iter_duration_ms > kMaxTimeBudgetMs / kNextIterFactor) {
        return kMaxTimeBudgetMs;
    }
    return last_iter_duration_ms * kNextIterFactor;
}

bool is_score_jump(int prev_score, int score) noexcept {
    const long long diff = static_cast<long long>(score) - static_cast<long long>(prev_score);
    const long long magnitude = diff < 0 ? -diff : diff;
    return magnitude > kScoreJumpCp;
}

bool should_stop_for_soft_budget(long long elapsed_ms, long long soft_ms, bool unstable_last,
                                 long long last_iter_duration_ms, long long hard_ms) noexcept {
    if (soft_ms < 0) {
        return false;
    }
    const long long elapsed = std::max(0LL, elapsed_ms);
    const long long forecast = forecast_next_iteration_ms(last_iter_duration_ms);
    const auto exceeds_after_forecast = [&](long long budget_ms) {
        if (budget_ms < 0) {
            return false;
        }
        if (elapsed > budget_ms) {
            return true;
        }
        return forecast > budget_ms - elapsed;
    };
    if (unstable_last) {
        // Нестабильная итерация идёт до hard, но не начинаем следующую,
        // если прогноз заведомо не укладывается в жёсткий дедлайн.
        return exceeds_after_forecast(hard_ms);
    }
    if (elapsed > soft_ms / 2) {
        return true;
    }
    return exceeds_after_forecast(soft_ms);
}

bool should_start_next_iteration(int depth, long long elapsed_ms, long long soft_ms,
                                 bool unstable_last, long long last_iter_duration_ms,
                                 long long hard_ms) noexcept {
    return depth <= 1 || !should_stop_for_soft_budget(elapsed_ms, soft_ms, unstable_last,
                                                      last_iter_duration_ms, hard_ms);
}

int lmr_reduction(int depth, int legal) {
    // depth < 3: кап depth-2 неположителен, редукция всегда 0. Ранний
    // выход до любого depth-2: при depth == INT_MIN вычитание переполнило
    // бы int (UB, ловится UBSan на прямом вызове хелпера).
    if (depth < 3) {
        return 0;
    }
    // Детерминированный аналог 1 + int(ln(depth)*ln(legal)/2):
    // (lnQ16(d)/2^16)*(lnQ16(l)/2^16)/2 = произведение >> 33.
    // Оба сомножителя неотрицательны, сдвиг = усечение int().
    // depth <= kMaxSearchDepth (128) по построению; legal ограничен
    // числом ходов, но оба индекса зажимаем в таблицу. legal < 2 даёт
    // ln == 0 по таблице, сырая редукция 1 (прежнее поведение для краёв).
    const std::int64_t ln_depth = kLnQ16[std::clamp(depth, 0, 256)];
    const std::int64_t ln_legal = kLnQ16[std::clamp(legal, 0, 256)];
    int reduction = 1 + static_cast<int>((ln_depth * ln_legal) >> 33);
    // depth >= 3 здесь, но вычитание всё равно в 64 битах: кап не overflow-ит
    // ни при каких depth/legal.
    const long long cap = static_cast<long long>(depth) - 2;
    reduction = static_cast<int>(std::min(static_cast<long long>(reduction), cap));
    return reduction;
}

bool check_extension_allowed(int depth, int ply, int root_depth) noexcept {
    return depth < 64 && static_cast<long long>(ply) < 2LL * static_cast<long long>(root_depth);
}

bool iir_applicable(int depth, int ply, bool pv_node, bool in_check, int rule50,
                    bool has_tt_move) noexcept {
    if (pv_node || in_check || ply <= 0 || has_tt_move) {
        return false;
    }
    if (depth < kIirMinDepth) {
        return false;
    }
    return rule50 < kIirRule50Limit;
}

int iir_depth(int depth, int ply, bool pv_node, bool in_check, int rule50,
              bool has_tt_move) noexcept {
    if (!iir_applicable(depth, ply, pv_node, in_check, rule50, has_tt_move)) {
        return depth;
    }
    return depth - kIirReduction;
}

bool rfp_applicable(int depth, int ply, bool pv_node, bool in_check, int rule50,
                    int beta) noexcept {
    if (pv_node || in_check || ply <= 0) {
        return false;
    }
    if (depth < 1 || depth > kRfpMaxDepth) {
        return false;
    }
    if (rule50 >= kRfpRule50Limit) {
        return false;
    }
    // Матовые/бесконечные границы окна: не путать cp-оценку с MATE/INF.
    return beta > -MATE + MAX_PLY && beta < MATE - MAX_PLY;
}

bool rfp_margin_ok(int static_eval, int beta, int depth) noexcept {
    if (depth < 1 || depth > kRfpMaxDepth) {
        return false;
    }
    const long long threshold =
        static_cast<long long>(beta) + static_cast<long long>(kRfpMargin) * depth;
    return static_cast<long long>(static_eval) >= threshold;
}

bool rfp_cutoff(int static_eval, int beta, int depth, bool has_legal_move) noexcept {
    return has_legal_move && rfp_margin_ok(static_eval, beta, depth);
}

bool razor_applicable(int depth, int ply, bool pv_node, bool in_check, int rule50,
                      int alpha) noexcept {
    if (pv_node || in_check || ply <= 0) {
        return false;
    }
    if (depth < 1 || depth > kRazorMaxDepth) {
        return false;
    }
    if (rule50 >= kRazorRule50Limit) {
        return false;
    }
    // Матовые/бесконечные границы окна: не путать cp-оценку с MATE/INF.
    return alpha > -MATE + MAX_PLY && alpha < MATE - MAX_PLY;
}

bool razor_margin_ok(int static_eval, int alpha, int depth) noexcept {
    if (depth < 1 || depth > kRazorMaxDepth) {
        return false;
    }
    const long long margin =
        static_cast<long long>(kRazorMarginBase) +
        static_cast<long long>(kRazorMarginPerDepth) * static_cast<long long>(depth);
    const long long threshold = static_cast<long long>(alpha) - margin;
    return static_cast<long long>(static_eval) < threshold;
}

bool lmp_applicable(int depth, int ply, bool pv_node, bool in_check, int rule50) noexcept {
    if (pv_node || in_check || ply <= 0) {
        return false;
    }
    if (rule50 >= kLmpRule50Limit) {
        return false;
    }
    return depth >= 1 && depth <= kLmpMaxDepth;
}

int lmp_move_limit(int depth) noexcept {
    if (depth < 1 || depth > kLmpMaxDepth) {
        return 0;
    }
    return kLmpBase + depth * depth;
}

bool lmp_prune(int legal, int depth, int ply, bool pv_node, bool in_check, int rule50, bool quiet,
               bool gives_check) noexcept {
    if (!lmp_applicable(depth, ply, pv_node, in_check, rule50) || !quiet || gives_check) {
        return false;
    }
    return legal > lmp_move_limit(depth);
}

TimeBudget compute_time_budget(long long remaining_ms, long long increment_ms, int movestogo,
                               long long move_overhead_ms, long long opponent_remaining_ms) {
    if (remaining_ms < 0) {
        return {-1, -1};
    }
    constexpr long long kMinThink = 20;
    const long long remaining = std::min(std::max(remaining_ms, 0LL), kMaxTimeBudgetMs);
    const long long increment = std::clamp(increment_ms, 0LL, kMaxTimeBudgetMs);
    // Move Overhead: отрицательный/огромный вход зажимается, чтобы
    // отрицательный overhead не увеличивал usable сверх remaining.
    const long long overhead = std::clamp(move_overhead_ms, 0LL, kMaxTimeBudgetMs);
    const long long usable = std::max(0LL, remaining - overhead);
    const int div = movestogo > 0 ? std::max(1, movestogo) : 20;
    const long long base = std::min(usable / div + increment / 2, kMaxTimeBudgetMs);
    const long long hard_cap = (81 * usable) / 100;
    // Минимум kMinThink действует и при base==0 (большой movestogo):
    // hard поднимается до kMinThink, но не выше hard-cap.
    long long hard = std::min(std::max(3 * base, kMinThink), hard_cap);
    long long soft = base;
    // Лёгкий учёт часов соперника: только при известном (>= 0) и
    // существенном запасе — остаток соперника не больше половины нашего
    // (у нас минимум 2x времени). Увеличиваем soft на 20% (×6/5) с жёстким
    // капом по hard: hard и hard_cap не меняются, таймфорфейт-риск прежний.
    // Без данных о сопернике (opponent_remaining_ms < 0) — прежнее поведение.
    if (opponent_remaining_ms >= 0 && remaining > 0) {
        const long long opponent = std::min(opponent_remaining_ms, kMaxTimeBudgetMs);
        if (opponent * 2 <= remaining) {
            soft = std::min(hard, (base * 6) / 5);
        }
    }
    if (hard < soft) {
        soft = hard;
    }
    if (usable <= 2) {
        soft = 0;
        hard = 0;
    } else if (soft < kMinThink) {
        soft = std::min(hard, kMinThink);
    }
    return {std::max(0LL, soft), std::max(0LL, hard)};
}

} // namespace pike
