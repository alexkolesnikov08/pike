// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include "movegen.h"
#include "position.h"
#include "types.h"

#include <array>

namespace pike {

// Переиспользуемый буфер MovePicker (по одному на ply поиска): хранит
// сгенерированные стадии тактических и тихих ходов, чтобы MovePicker на стеке
// занимал несколько десятков байт и не раздувал кадр рекурсии.
class MovePickerWorkspace {
  public:
    MovePickerWorkspace() = default;

  private:
    friend class MovePicker;

    struct ScoredMove {
        int score;
        std::uint16_t move;
        std::uint16_t index;
    };

    MoveList tactical_;
    MoveList quiet_;
    std::array<ScoredMove, MoveList::kMaxMoves> scored_{};
};

// Пошаговая выдача псевдолегальных ходов стадиями:
//   TT-ход -> хорошие тактические ходы (промоушены и взятия с SEE >= 0)
//   -> killers -> тихие ходы (по history) -> плохие взятия.
// Внутри стадии порядок детерминирован: оценка по убыванию, при равенстве —
// индекс в порядке генерации. В режиме CapturesOnly тихие ходы и killers не
// генерируются (нужно для qsearch вне шаха).
class MovePicker {
  public:
    enum class Mode { All, CapturesOnly };

    MovePicker(MovePickerWorkspace& workspace, const Position& pos, Mode mode, Move tt_move,
               Move killer1, Move killer2, const int (*history)[SQUARE_NB]);

    Move next();

  private:
    enum class Stage { Tt, GoodTactical, Killer1, Killer2, Quiets, BadTactical, Done };

    void ensure_tactical();
    void ensure_quiet();
    bool is_valid_killer(Move k) const;

    MovePickerWorkspace& ws_;
    const Position& pos_;
    Mode mode_;
    Move tt_move_;
    Move killers_[2];
    const int (*history_)[SQUARE_NB];
    Stage stage_ = Stage::Tt;
    bool tactical_ready_ = false;
    bool quiet_ready_ = false;
    int tactical_pos_ = 0;
    int tactical_bad_ = 0;
    int quiet_pos_ = 0;
};

} // namespace pike
