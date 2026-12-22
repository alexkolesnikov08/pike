// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include "bitboard.h"
#include "types.h"

#include <string>
#include <string_view>
#include <vector>

namespace pike {

class Position {
  public:
    Position();

    // Возвращает false и оставляет позицию без изменений, если FEN некорректен.
    bool set(std::string_view fen);
    std::string fen() const;

    void make_move(Move m);
    void unmake_move(Move m);
    // Нулевой ход для поиска (null move): меняет сторону, снимает en passant
    // и увеличивает счётчик 50 ходов как тихий полуход, не меняя фигуры.
    void make_null();
    void unmake_null();
    bool is_pseudo_legal(Move m) const;
    bool is_legal(Move m);

    // Атакована ли клетка s фигурами цвета by.
    bool is_attacked(Square s, Bitboard occupied, Color by) const;
    bool in_check() const;

    Color side_to_move() const { return side_; }
    Key key() const { return key_; }
    Key compute_key() const;

    struct HistoryState {
        Key key = 0;
        int castling = 0;
        int rule50 = 0;
    };

    // Ключи всех позиций партии, включая текущую.
    std::vector<Key> key_history() const;
    // История позиций с castling/rule50 — для контекста повторений в поиске.
    std::vector<HistoryState> history_states() const;

    Piece piece_on(Square s) const { return is_ok(s) ? board_[s] : NO_PIECE; }
    Bitboard pieces(PieceType pt) const { return by_type_[pt]; }
    Bitboard pieces(Color c, PieceType pt) const { return by_color_[c] & by_type_[pt]; }
    Bitboard pieces(Color c) const { return by_color_[c]; }
    Bitboard occupied() const { return by_color_[WHITE] | by_color_[BLACK]; }
    Square king_square(Color c) const {
        const Bitboard kings = by_color_[c] & by_type_[KING];
        assert(kings != 0);
        return kings != 0 ? lsb_square(kings) : NO_SQUARE;
    }

    int castling_rights() const { return castling_; }
    Square ep_square() const { return ep_; }
    int rule50() const { return rule50_; }
    int fullmove() const { return fullmove_; }
    // Последний реальный ход, сделанный в позиции (MOVE_NONE в начале партии
    // и после null-хода). Нужен поиску для countermove/continuation history.
    Move last_move() const { return last_move_; }

    // Хэшируется ли текущий en passant: только если пешка соперника может
    // действительно взять на проходе.
    bool ep_is_capturable() const;

    Move move_from_uci(std::string_view text) const;

  private:
    struct StateInfo {
        Key key = 0;
        int castling = 0;
        Square ep = NO_SQUARE;
        int rule50 = 0;
        int fullmove = 1;
        Piece captured = NO_PIECE;
        Move prev_move = MOVE_NONE;
    };

    void clear_board();
    void put_piece(Piece pc, Square s);
    void remove_piece(Square s);
    bool parse_fen(std::string_view fen);

    Piece board_[SQUARE_NB];
    Bitboard by_type_[PIECE_TYPE_NB];
    Bitboard by_color_[COLOR_NB];
    Color side_;
    int castling_;
    Square ep_;
    int rule50_;
    int fullmove_;
    Key key_;
    Move last_move_ = MOVE_NONE;

    // История для unmake. Хранит состояние до хода.
    std::vector<StateInfo> states_;
};

} // namespace pike
