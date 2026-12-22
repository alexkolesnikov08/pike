// SPDX-License-Identifier: GPL-3.0-or-later
#include "movepicker.h"
#include "see.h"

#include <algorithm>
#include <cstddef>

namespace pike {

namespace {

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
    return move_flag(m) == PROMOTION || move_flag(m) == EN_PASSANT ||
           pos.piece_on(to_sq(m)) != NO_PIECE;
}

// Ход присутствует в псевдолегальной генерации текущей позиции. Нужен для
// TT-хода/killer-ов, которые приходят извне и не должны выдаваться, если их
// нет в текущем множестве ходов. position.is_pseudo_legal не проверяет
// легальность рокировки по шаху/битым полям, это добавлено отдельно.
bool is_generated_pseudo_legal(const Position& pos, Move m) {
    if (!pos.is_pseudo_legal(m)) {
        return false;
    }
    if (move_flag(m) == CASTLING) {
        if (pos.in_check()) {
            return false;
        }
        const Square from = from_sq(m);
        const Square to = to_sq(m);
        const Square transit = make_square((file_of(from) + file_of(to)) / 2, rank_of(from));
        const Bitboard occ = pos.occupied();
        const Color them = ~pos.side_to_move();
        if (pos.is_attacked(transit, occ, them) || pos.is_attacked(to, occ, them)) {
            return false;
        }
    }
    return true;
}

int tactical_score(const Position& pos, Move m) {
    const int flag = move_flag(m);
    const Piece victim = flag == EN_PASSANT ? NO_PIECE : pos.piece_on(to_sq(m));
    const Piece attacker = pos.piece_on(from_sq(m));
    const PieceType attacker_type = attacker != NO_PIECE ? type_of(attacker) : NO_PIECE_TYPE;
    int victim_value = 0;
    if (flag == EN_PASSANT) {
        victim_value = piece_value(PAWN);
    } else if (victim != NO_PIECE) {
        victim_value = piece_value(type_of(victim));
    }
    const bool is_capture = flag == EN_PASSANT || victim != NO_PIECE;
    const int mvvlva = 100 * victim_value - piece_value(attacker_type);
    if (flag == PROMOTION) {
        if (is_capture && !see_ge(pos, m, 0)) {
            return -1'000'000 + mvvlva;
        }
        return 8'000'000 + 100 * piece_value(promotion_type(m)) + 100 * victim_value;
    }
    if (is_capture) {
        if (see_ge(pos, m, 0)) {
            return 2'000'000 + mvvlva;
        }
        return -1'000'000 + mvvlva;
    }
    return 0;
}

} // namespace

MovePicker::MovePicker(MovePickerWorkspace& workspace, const Position& pos, Mode mode, Move tt_move,
                       Move killer1, Move killer2, const int (*history)[SQUARE_NB],
                       Move countermove, const int* cont1, const int* cont2)
    : ws_(workspace), pos_(pos), mode_(mode), tt_move_(tt_move), killers_{killer1, killer2},
      countermove_(countermove), history_(history), cont1_(cont1), cont2_(cont2) {}

bool MovePicker::is_valid_killer(Move k) const {
    if (k == MOVE_NONE || k == tt_move_) {
        return false;
    }
    if (!is_generated_pseudo_legal(pos_, k)) {
        return false;
    }
    return !is_capture_or_promotion(pos_, k);
}

bool MovePicker::is_valid_countermove(Move m) const {
    if (m == MOVE_NONE || m == tt_move_ || m == killers_[0] || m == killers_[1]) {
        return false;
    }
    if (!is_generated_pseudo_legal(pos_, m)) {
        return false;
    }
    return !is_capture_or_promotion(pos_, m);
}

void MovePicker::ensure_tactical() {
    if (tactical_ready_) {
        return;
    }
    tactical_ready_ = true;
    generate_pseudo_legal_tactical(pos_, ws_.tactical_);
    const int count = ws_.tactical_.size;
    for (int i = 0; i < count; ++i) {
        const Move m = ws_.tactical_.moves[i];
        ws_.scored_[static_cast<std::size_t>(i)] = {
            tactical_score(pos_, m), static_cast<std::uint16_t>(m), static_cast<std::uint16_t>(i)};
    }
    std::sort(
        ws_.scored_.begin(), ws_.scored_.begin() + count,
        [](const MovePickerWorkspace::ScoredMove& a, const MovePickerWorkspace::ScoredMove& b) {
            if (a.score != b.score) {
                return a.score > b.score;
            }
            return a.index < b.index;
        });
    tactical_bad_ = count;
    for (int i = 0; i < count; ++i) {
        const MovePickerWorkspace::ScoredMove& sm = ws_.scored_[static_cast<std::size_t>(i)];
        ws_.tactical_.moves[i] = sm.move;
        if (tactical_bad_ == count && sm.score < 0) {
            tactical_bad_ = i;
        }
    }
    tactical_pos_ = 0;
}

void MovePicker::ensure_quiet() {
    if (quiet_ready_) {
        return;
    }
    quiet_ready_ = true;
    generate_pseudo_legal_quiet(pos_, ws_.quiet_);
    const int count = ws_.quiet_.size;
    for (int i = 0; i < count; ++i) {
        const Move m = ws_.quiet_.moves[i];
        int score = history_ != nullptr ? history_[from_sq(m)][to_sq(m)] : 0;
        if (cont1_ != nullptr || cont2_ != nullptr) {
            const Piece pc = pos_.piece_on(from_sq(m));
            if (pc != NO_PIECE) {
                const int idx = int(type_of(pc)) * SQUARE_NB + to_sq(m);
                if (cont1_ != nullptr) {
                    score += cont1_[idx];
                }
                if (cont2_ != nullptr) {
                    score += cont2_[idx];
                }
            }
        }
        ws_.scored_[static_cast<std::size_t>(i)] = {score, static_cast<std::uint16_t>(m),
                                                    static_cast<std::uint16_t>(i)};
    }
    std::sort(
        ws_.scored_.begin(), ws_.scored_.begin() + count,
        [](const MovePickerWorkspace::ScoredMove& a, const MovePickerWorkspace::ScoredMove& b) {
            if (a.score != b.score) {
                return a.score > b.score;
            }
            return a.index < b.index;
        });
    for (int i = 0; i < count; ++i) {
        ws_.quiet_.moves[i] = ws_.scored_[static_cast<std::size_t>(i)].move;
    }
    quiet_pos_ = 0;
}

Move MovePicker::next() {
    while (true) {
        switch (stage_) {
        case Stage::Tt:
            stage_ = Stage::GoodTactical;
            if (tt_move_ != MOVE_NONE && is_generated_pseudo_legal(pos_, tt_move_)) {
                return tt_move_;
            }
            break;
        case Stage::GoodTactical:
            ensure_tactical();
            while (tactical_pos_ < tactical_bad_) {
                const Move m = ws_.tactical_.moves[tactical_pos_++];
                if (m != tt_move_) {
                    return m;
                }
            }
            stage_ = mode_ == Mode::CapturesOnly ? Stage::BadTactical : Stage::Killer1;
            break;
        case Stage::Killer1:
            stage_ = Stage::Killer2;
            if (is_valid_killer(killers_[0])) {
                return killers_[0];
            }
            break;
        case Stage::Killer2:
            stage_ = Stage::Countermove;
            if (killers_[1] != killers_[0] && is_valid_killer(killers_[1])) {
                return killers_[1];
            }
            break;
        case Stage::Countermove:
            stage_ = Stage::Quiets;
            if (is_valid_countermove(countermove_)) {
                return countermove_;
            }
            break;
        case Stage::Quiets:
            ensure_quiet();
            while (quiet_pos_ < ws_.quiet_.size) {
                const Move m = ws_.quiet_.moves[quiet_pos_++];
                if (m == tt_move_ || m == killers_[0] || m == killers_[1] || m == countermove_) {
                    continue;
                }
                return m;
            }
            stage_ = Stage::BadTactical;
            break;
        case Stage::BadTactical:
            ensure_tactical();
            while (tactical_pos_ < ws_.tactical_.size) {
                const Move m = ws_.tactical_.moves[tactical_pos_++];
                if (m != tt_move_) {
                    return m;
                }
            }
            stage_ = Stage::Done;
            break;
        case Stage::Done:
            return MOVE_NONE;
        }
    }
}

} // namespace pike
