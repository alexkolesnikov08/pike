// SPDX-License-Identifier: GPL-3.0-or-later
#include "position.h"
#include "zobrist.h"

#include <algorithm>
#include <array>
#include <cassert>
#include <charconv>
#include <limits>
#include <sstream>

namespace pike {

namespace {

const std::array<int, SQUARE_NB> CastlingMask = [] {
    std::array<int, SQUARE_NB> mask{};
    mask.fill(ANY_CASTLING);
    mask[SQ_E1] = ANY_CASTLING & ~(WHITE_OO | WHITE_OOO);
    mask[SQ_A1] = ANY_CASTLING & ~WHITE_OOO;
    mask[SQ_H1] = ANY_CASTLING & ~WHITE_OO;
    mask[SQ_E8] = ANY_CASTLING & ~(BLACK_OO | BLACK_OOO);
    mask[SQ_A8] = ANY_CASTLING & ~BLACK_OOO;
    mask[SQ_H8] = ANY_CASTLING & ~BLACK_OO;
    return mask;
}();

Piece piece_from_char(char c) {
    switch (c) {
    case 'P':
        return W_PAWN;
    case 'N':
        return W_KNIGHT;
    case 'B':
        return W_BISHOP;
    case 'R':
        return W_ROOK;
    case 'Q':
        return W_QUEEN;
    case 'K':
        return W_KING;
    case 'p':
        return B_PAWN;
    case 'n':
        return B_KNIGHT;
    case 'b':
        return B_BISHOP;
    case 'r':
        return B_ROOK;
    case 'q':
        return B_QUEEN;
    case 'k':
        return B_KING;
    default:
        return NO_PIECE;
    }
}

bool parse_int(std::string_view text, int min_value, int& out) {
    if (text.empty()) {
        return false;
    }
    int value = 0;
    const auto result = std::from_chars(text.data(), text.data() + text.size(), value);
    // Значения > INT_MAX дают result_out_of_range и отвергаются.
    if (result.ec != std::errc{} || result.ptr != text.data() + text.size() || value < min_value) {
        return false;
    }
    out = value;
    return true;
}

// Счётчики FEN имеют тип int. Инкремент насыщается на INT_MAX вместо
// переполнения: это исключает UB, сохраняет представимость граничных позиций
// и делает round-trip FEN предсказуемым (INT_MAX остаётся INT_MAX).
void saturating_increment(int& value) {
    if (value < std::numeric_limits<int>::max()) {
        ++value;
    }
}

} // namespace

Position::Position() {
    init_bitboards();
    Zobrist::init();
    clear_board();
    states_.reserve(1024);
    const bool ok = set(START_FEN);
    assert(ok);
    (void)ok;
}

void Position::clear_board() {
    for (Piece& pc : board_) {
        pc = NO_PIECE;
    }
    for (Bitboard& bb : by_type_) {
        bb = 0;
    }
    for (Bitboard& bb : by_color_) {
        bb = 0;
    }
    side_ = WHITE;
    castling_ = NO_CASTLING;
    ep_ = NO_SQUARE;
    rule50_ = 0;
    fullmove_ = 1;
    key_ = 0;
    last_move_ = MOVE_NONE;
    states_.clear();
}

void Position::put_piece(Piece pc, Square s) {
    board_[s] = pc;
    by_type_[int(type_of(pc))] |= square_bb(s);
    by_color_[int(color_of(pc))] |= square_bb(s);
    key_ ^= Zobrist::psq[int(pc)][s];
}

void Position::remove_piece(Square s) {
    const Piece pc = board_[s];
    by_type_[int(type_of(pc))] &= ~square_bb(s);
    by_color_[int(color_of(pc))] &= ~square_bb(s);
    key_ ^= Zobrist::psq[int(pc)][s];
    board_[s] = NO_PIECE;
}

bool Position::set(std::string_view fen) {
    const Position backup = *this;
    clear_board();

    if (!parse_fen(fen)) {
        *this = backup;
        return false;
    }

    key_ = compute_key();
    return true;
}

bool Position::parse_fen(std::string_view fen) {
    std::string text(fen);
    std::istringstream in(text);

    std::string placement;
    std::string side_text;
    std::string castling_text;
    std::string ep_text;
    std::string halfmove_text;
    std::string fullmove_text;

    if (!(in >> placement >> side_text >> castling_text >> ep_text >> halfmove_text >>
          fullmove_text)) {
        return false;
    }

    std::string extra;
    if (in >> extra) {
        return false;
    }
    if (!parse_int(halfmove_text, 0, rule50_)) {
        return false;
    }
    if (!parse_int(fullmove_text, 1, fullmove_)) {
        return false;
    }

    int rank = RANK_8;
    int file = FILE_A;
    int slashes = 0;
    bool prev_digit = false;
    for (const char c : placement) {
        if (c == '/') {
            if (file != 8 || rank == 0) {
                return false;
            }
            --rank;
            file = 0;
            ++slashes;
            prev_digit = false;
        } else if (c >= '1' && c <= '8') {
            // Соседние цифры пустых клеток запрещены: канонический FEN
            // записывает каждую серию пустых клеток одной цифрой.
            if (prev_digit) {
                return false;
            }
            prev_digit = true;
            file += c - '0';
            if (file > 8) {
                return false;
            }
        } else {
            prev_digit = false;
            const Piece pc = piece_from_char(c);
            if (!is_ok(pc) || file > 7 || rank < 0) {
                return false;
            }
            board_[make_square(file, rank)] = pc;
            ++file;
        }
    }
    if (rank != RANK_1 || file != 8 || slashes != 7) {
        return false;
    }

    for (Square s = SQ_A1; s <= SQ_H8; ++s) {
        const Piece pc = board_[s];
        if (pc != NO_PIECE) {
            by_type_[int(type_of(pc))] |= square_bb(s);
            by_color_[int(color_of(pc))] |= square_bb(s);
        }
    }

    if (popcount(pieces(WHITE, KING)) != 1 || popcount(pieces(BLACK, KING)) != 1) {
        return false;
    }
    if (pieces(PAWN) & (Rank1BB | Rank8BB)) {
        return false;
    }
    // Невозможный материал: не больше 8 пешек и 16 фигур на сторону.
    // Каждая лишняя фигура сверх исходного комплекта требует превращения.
    for (const Color c : {WHITE, BLACK}) {
        const int pawns = popcount(pieces(c, PAWN));
        if (pawns > 8 || popcount(pieces(c)) > 16) {
            return false;
        }
        const int extra_pieces = std::max(0, popcount(pieces(c, QUEEN)) - 1) +
                                 std::max(0, popcount(pieces(c, ROOK)) - 2) +
                                 std::max(0, popcount(pieces(c, BISHOP)) - 2) +
                                 std::max(0, popcount(pieces(c, KNIGHT)) - 2);
        if (extra_pieces > 8 - pawns) {
            return false;
        }
    }

    if (side_text == "w") {
        side_ = WHITE;
    } else if (side_text == "b") {
        side_ = BLACK;
    } else {
        return false;
    }

    if (castling_text != "-") {
        for (const char c : castling_text) {
            int right = NO_CASTLING;
            switch (c) {
            case 'K':
                right = WHITE_OO;
                break;
            case 'Q':
                right = WHITE_OOO;
                break;
            case 'k':
                right = BLACK_OO;
                break;
            case 'q':
                right = BLACK_OOO;
                break;
            default:
                return false;
            }
            if ((castling_ & right) != 0) {
                return false; // повтор символа права (KK, KQK) не нормализуем
            }
            castling_ |= right;
        }
    }

    const auto rights_ok = [this](int right, Square king_sq, Square rook_sq, Piece king,
                                  Piece rook) {
        return !(castling_ & right) || (board_[king_sq] == king && board_[rook_sq] == rook);
    };
    if (!rights_ok(WHITE_OO, SQ_E1, SQ_H1, W_KING, W_ROOK) ||
        !rights_ok(WHITE_OOO, SQ_E1, SQ_A1, W_KING, W_ROOK) ||
        !rights_ok(BLACK_OO, SQ_E8, SQ_H8, B_KING, B_ROOK) ||
        !rights_ok(BLACK_OOO, SQ_E8, SQ_A8, B_KING, B_ROOK)) {
        return false;
    }

    if (ep_text != "-") {
        const Square ep = square_from_string(ep_text);
        if (!is_ok(ep)) {
            return false;
        }
        const int expected_rank = side_ == WHITE ? RANK_6 : RANK_3;
        if (rank_of(ep) != expected_rank || board_[ep] != NO_PIECE) {
            return false;
        }
        const int pawn_sq = ep - pawn_push(side_);
        if (!is_ok(pawn_sq) || board_[pawn_sq] != make_piece(~side_, PAWN)) {
            return false;
        }
        // Клетка, с которой пешка пришла двойным ходом, должна быть пустой.
        const int start_sq = ep + pawn_push(side_);
        if (!is_ok(start_sq) || board_[start_sq] != NO_PIECE) {
            return false;
        }
        ep_ = ep;
    }

    // Невозможная позиция: соперник уже под боем, хотя очередь хода не его.
    if (is_attacked(king_square(~side_), occupied(), side_)) {
        return false;
    }

    return true;
}

std::string Position::fen() const {
    std::string out;
    out.reserve(100);

    for (int rank = RANK_8; rank >= RANK_1; --rank) {
        int empty = 0;
        for (int file = FILE_A; file <= FILE_H; ++file) {
            const Piece pc = board_[make_square(file, rank)];
            if (pc == NO_PIECE) {
                ++empty;
            } else {
                if (empty > 0) {
                    out += char('0' + empty);
                    empty = 0;
                }
                out += piece_char(pc);
            }
        }
        if (empty > 0) {
            out += char('0' + empty);
        }
        if (rank > RANK_1) {
            out += '/';
        }
    }

    out += side_ == WHITE ? " w " : " b ";

    if (castling_ == NO_CASTLING) {
        out += '-';
    } else {
        if (castling_ & WHITE_OO) {
            out += 'K';
        }
        if (castling_ & WHITE_OOO) {
            out += 'Q';
        }
        if (castling_ & BLACK_OO) {
            out += 'k';
        }
        if (castling_ & BLACK_OOO) {
            out += 'q';
        }
    }

    out += ' ';
    if (ep_ == NO_SQUARE) {
        out += '-';
    } else {
        out += char('a' + file_of(ep_));
        out += char('1' + rank_of(ep_));
    }

    out += ' ';
    out += std::to_string(rule50_);
    out += ' ';
    out += std::to_string(fullmove_);
    return out;
}

std::vector<Position::HistoryState> Position::history_states() const {
    std::vector<HistoryState> states;
    states.reserve(states_.size() + 1);
    for (const StateInfo& state : states_) {
        states.push_back({state.key, state.castling, state.rule50});
    }
    states.push_back({key_, castling_, rule50_});
    return states;
}

std::vector<Key> Position::key_history() const {
    std::vector<Key> keys;
    keys.reserve(states_.size() + 1);
    for (const StateInfo& state : states_) {
        keys.push_back(state.key);
    }
    keys.push_back(key_);
    return keys;
}

Key Position::compute_key() const {
    Key k = 0;
    for (Square s = SQ_A1; s <= SQ_H8; ++s) {
        const Piece pc = board_[s];
        if (pc != NO_PIECE) {
            k ^= Zobrist::psq[int(pc)][s];
        }
    }
    k ^= Zobrist::castling[castling_];
    if (ep_ != NO_SQUARE && ep_is_capturable()) {
        k ^= Zobrist::en_passant[file_of(ep_)];
    }
    if (side_ == BLACK) {
        k ^= Zobrist::side;
    }
    return k;
}

bool Position::ep_is_capturable() const {
    if (ep_ == NO_SQUARE) {
        return false;
    }

    const Color us = side_;
    const Color them = ~us;
    Bitboard candidates = PawnAttacks[int(them)][ep_] & pieces(us, PAWN);
    if (candidates == 0) {
        return false;
    }

    // En passant хэшируется, только если существует хотя бы одно легальное
    // взятие. Иначе связанная пешка даёт разный ключ у позиций с одинаковым
    // множеством ходов (важно для TT и повторений).
    const Square captured_sq = ep_ - pawn_push(us);
    const Square king_sq = king_square(us);
    const Bitboard enemy_knights = pieces(them, KNIGHT);
    const Bitboard enemy_bishops = pieces(them, BISHOP) | pieces(them, QUEEN);
    const Bitboard enemy_rooks = pieces(them, ROOK) | pieces(them, QUEEN);
    const Bitboard enemy_king = pieces(them, KING);

    while (candidates != 0) {
        const Square from = pop_lsb(candidates);
        const Bitboard occ =
            (occupied() & ~(square_bb(from) | square_bb(captured_sq))) | square_bb(ep_);
        const Bitboard enemy_pawns = pieces(them, PAWN) & ~square_bb(captured_sq);

        const bool pawn_check = (PawnAttacks[int(us)][king_sq] & enemy_pawns) != 0;
        const bool knight_check = (KnightAttacks[king_sq] & enemy_knights) != 0;
        const bool king_check = (KingAttacks[king_sq] & enemy_king) != 0;
        const bool bishop_check = (bishop_attacks(king_sq, occ) & enemy_bishops) != 0;
        const bool rook_check = (rook_attacks(king_sq, occ) & enemy_rooks) != 0;

        if (!pawn_check && !knight_check && !king_check && !bishop_check && !rook_check) {
            return true;
        }
    }
    return false;
}

bool Position::is_attacked(Square s, Bitboard occupied, Color by) const {
    assert(is_ok(s));

    // Пешка цвета by бьёт s с клетки из PawnAttacks[~by][s].
    if ((PawnAttacks[int(~by)][s] & pieces(by, PAWN)) != 0) {
        return true;
    }
    if ((KnightAttacks[s] & pieces(by, KNIGHT)) != 0) {
        return true;
    }
    if ((KingAttacks[s] & pieces(by, KING)) != 0) {
        return true;
    }

    const Bitboard bishops_and_queens = pieces(by, BISHOP) | pieces(by, QUEEN);
    if ((bishop_attacks(s, occupied) & bishops_and_queens) != 0) {
        return true;
    }

    const Bitboard rooks_and_queens = pieces(by, ROOK) | pieces(by, QUEEN);
    return (rook_attacks(s, occupied) & rooks_and_queens) != 0;
}

bool Position::in_check() const {
    return is_attacked(king_square(side_), occupied(), ~side_);
}

void Position::make_move(Move m) {
    assert(is_ok(m));
    const Square from = from_sq(m);
    const Square to = to_sq(m);
    const Piece pc = board_[from];
    assert(pc != NO_PIECE);

    const Color us = side_;
    const Color them = ~us;
    const PieceType pt = type_of(pc);
    const int flag = move_flag(m);

    StateInfo state;
    state.key = key_;
    state.castling = castling_;
    state.ep = ep_;
    state.rule50 = rule50_;
    state.fullmove = fullmove_;
    state.captured = NO_PIECE;
    state.prev_move = last_move_;
    states_.push_back(state);
    last_move_ = m;

    // Старый en passant и старые права уходят из ключа.
    if (ep_ != NO_SQUARE && ep_is_capturable()) {
        key_ ^= Zobrist::en_passant[file_of(ep_)];
    }
    key_ ^= Zobrist::castling[castling_];

    Square capture_sq = to;
    Piece captured = NO_PIECE;
    if (flag == EN_PASSANT) {
        capture_sq = to - pawn_push(us);
        captured = board_[capture_sq];
        assert(captured == make_piece(them, PAWN));
    } else if (board_[to] != NO_PIECE) {
        captured = board_[to];
    }

    if (captured != NO_PIECE) {
        states_.back().captured = captured;
        remove_piece(capture_sq);
    }

    remove_piece(from);
    if (flag == PROMOTION) {
        put_piece(make_piece(us, promotion_type(m)), to);
    } else {
        put_piece(pc, to);
    }

    if (flag == CASTLING) {
        const bool king_side = file_of(to) == FILE_G;
        const Square rook_from = relative_square(us, king_side ? SQ_H1 : SQ_A1);
        const Square rook_to = relative_square(us, king_side ? SQ_F1 : SQ_D1);
        const Piece rook = make_piece(us, ROOK);
        assert(board_[rook_from] == rook);
        remove_piece(rook_from);
        put_piece(rook, rook_to);
    }

    castling_ &=
        CastlingMask[static_cast<std::size_t>(from)] & CastlingMask[static_cast<std::size_t>(to)];

    ep_ = NO_SQUARE;
    if (pt == PAWN && to - from == 2 * pawn_push(us)) {
        ep_ = Square((from + to) / 2);
    }

    if (pt == PAWN || captured != NO_PIECE) {
        rule50_ = 0;
    } else {
        saturating_increment(rule50_);
    }

    side_ = them;
    key_ ^= Zobrist::side;
    key_ ^= Zobrist::castling[castling_];
    if (ep_ != NO_SQUARE && ep_is_capturable()) {
        key_ ^= Zobrist::en_passant[file_of(ep_)];
    }
    if (us == BLACK) {
        saturating_increment(fullmove_);
    }

#ifdef PIKE_VERIFY
    assert(key_ == compute_key());
#endif
}

void Position::unmake_move(Move m) {
    assert(!states_.empty());
    const StateInfo state = states_.back();
    states_.pop_back();

    const Square from = from_sq(m);
    const Square to = to_sq(m);
    const int flag = move_flag(m);

    const Color them = side_;
    const Color us = ~them;
    side_ = us;

    const Piece moved = board_[to];
    assert(moved != NO_PIECE);

    if (flag == PROMOTION) {
        remove_piece(to);
        put_piece(make_piece(us, PAWN), from);
    } else {
        remove_piece(to);
        put_piece(moved, from);
    }

    if (flag == CASTLING) {
        const bool king_side = file_of(to) == FILE_G;
        const Square rook_from = relative_square(us, king_side ? SQ_H1 : SQ_A1);
        const Square rook_to = relative_square(us, king_side ? SQ_F1 : SQ_D1);
        const Piece rook = make_piece(us, ROOK);
        assert(board_[rook_to] == rook);
        remove_piece(rook_to);
        put_piece(rook, rook_from);
    }

    if (state.captured != NO_PIECE) {
        const Square capture_sq = (flag == EN_PASSANT) ? to - pawn_push(us) : to;
        put_piece(state.captured, capture_sq);
    }

    castling_ = state.castling;
    ep_ = state.ep;
    rule50_ = state.rule50;
    fullmove_ = state.fullmove;
    key_ = state.key;
    last_move_ = state.prev_move;

#ifdef PIKE_VERIFY
    assert(key_ == compute_key());
#endif
}

void Position::make_null() {
    StateInfo state;
    state.key = key_;
    state.castling = castling_;
    state.ep = ep_;
    state.rule50 = rule50_;
    state.fullmove = fullmove_;
    state.captured = NO_PIECE;
    state.prev_move = last_move_;
    states_.push_back(state);
    last_move_ = MOVE_NONE;

    if (ep_ != NO_SQUARE && ep_is_capturable()) {
        key_ ^= Zobrist::en_passant[file_of(ep_)];
    }
    ep_ = NO_SQUARE;
    side_ = ~side_;
    key_ ^= Zobrist::side;
    // null move — тихий полуход, приближает 50-ходовую ничью
    saturating_increment(rule50_);
    if (side_ == WHITE) {
        // полноценный номер хода вырос после хода чёрных
        saturating_increment(fullmove_);
    }

#ifdef PIKE_VERIFY
    assert(key_ == compute_key());
#endif
}

void Position::unmake_null() {
    assert(!states_.empty());
    const StateInfo state = states_.back();
    states_.pop_back();
    side_ = ~side_;
    castling_ = state.castling;
    ep_ = state.ep;
    rule50_ = state.rule50;
    fullmove_ = state.fullmove;
    key_ = state.key;
    last_move_ = state.prev_move;

#ifdef PIKE_VERIFY
    assert(key_ == compute_key());
#endif
}

bool Position::is_pseudo_legal(Move m) const {
    if (!is_ok(m)) {
        return false;
    }
    const Square from = from_sq(m);
    const Square to = to_sq(m);
    const Piece pc = board_[from];
    if (pc == NO_PIECE || color_of(pc) != side_) {
        return false;
    }
    if (board_[to] != NO_PIECE && color_of(board_[to]) == side_) {
        return false;
    }
    if (board_[to] != NO_PIECE && type_of(board_[to]) == KING) {
        return false; // короля не бьём
    }

    const PieceType pt = type_of(pc);
    const int flag = move_flag(m);
    const Bitboard occ = occupied();
    const Square push_to = Square(from + pawn_push(side_));
    const bool promo_rank = relative_rank_of(side_, to) == RANK_8;

    if (flag == PROMOTION) {
        if (pt != PAWN || !promo_rank) {
            return false;
        }
        if (to == push_to && board_[to] == NO_PIECE) {
            return true;
        }
        return board_[to] != NO_PIECE && (PawnAttacks[int(side_)][from] & square_bb(to)) != 0;
    }

    if (flag == EN_PASSANT) {
        return pt == PAWN && to == ep_ && (PawnAttacks[int(side_)][from] & square_bb(to)) != 0;
    }

    if (flag == CASTLING) {
        if (pt != KING || from != relative_square(side_, SQ_E1)) {
            return false;
        }
        const bool king_side = to == relative_square(side_, SQ_G1);
        const bool queen_side = to == relative_square(side_, SQ_C1);
        if (!king_side && !queen_side) {
            return false;
        }
        const int right = side_ == WHITE ? (king_side ? WHITE_OO : WHITE_OOO)
                                         : (king_side ? BLACK_OO : BLACK_OOO);
        if ((castling_ & right) == 0) {
            return false;
        }
        const Piece rook = make_piece(side_, ROOK);
        if (king_side) {
            return board_[relative_square(side_, SQ_H1)] == rook &&
                   board_[relative_square(side_, SQ_F1)] == NO_PIECE &&
                   board_[relative_square(side_, SQ_G1)] == NO_PIECE;
        }
        return board_[relative_square(side_, SQ_A1)] == rook &&
               board_[relative_square(side_, SQ_B1)] == NO_PIECE &&
               board_[relative_square(side_, SQ_C1)] == NO_PIECE &&
               board_[relative_square(side_, SQ_D1)] == NO_PIECE;
    }

    switch (pt) {
    case PAWN:
        if (to == push_to) {
            return board_[to] == NO_PIECE && !promo_rank;
        }
        if (to == from + 2 * pawn_push(side_)) {
            return relative_rank_of(side_, from) == RANK_2 && board_[to] == NO_PIECE &&
                   board_[push_to] == NO_PIECE;
        }
        return !promo_rank && board_[to] != NO_PIECE &&
               (PawnAttacks[int(side_)][from] & square_bb(to)) != 0;
    case KNIGHT:
        return (KnightAttacks[from] & square_bb(to)) != 0;
    case BISHOP:
        return (bishop_attacks(from, occ) & square_bb(to)) != 0;
    case ROOK:
        return (rook_attacks(from, occ) & square_bb(to)) != 0;
    case QUEEN:
        return (queen_attacks(from, occ) & square_bb(to)) != 0;
    case KING:
        return (KingAttacks[from] & square_bb(to)) != 0;
    default:
        return false;
    }
}

bool Position::is_legal(Move m) {
    if (!is_pseudo_legal(m)) {
        return false;
    }

    if (move_flag(m) == CASTLING) {
        if (in_check()) {
            return false;
        }
        const Square transit =
            make_square((file_of(from_sq(m)) + file_of(to_sq(m))) / 2, rank_of(from_sq(m)));
        if (is_attacked(transit, occupied(), ~side_)) {
            return false;
        }
    }

    make_move(m);
    const bool legal = !is_attacked(king_square(~side_), occupied(), side_);
    unmake_move(m);
    return legal;
}

Move Position::move_from_uci(std::string_view text) const {
    if (text.size() != 4 && text.size() != 5) {
        return MOVE_NONE;
    }
    const bool has_promotion = text.size() == 5;

    const Square from = square_from_string(text.substr(0, 2));
    const Square to = square_from_string(text.substr(2, 2));
    if (!is_ok(from) || !is_ok(to)) {
        return MOVE_NONE;
    }

    const Piece pc = board_[from];
    if (pc == NO_PIECE || color_of(pc) != side_) {
        return MOVE_NONE;
    }

    const PieceType pt = type_of(pc);

    if (pt == KING && from == relative_square(side_, SQ_E1) &&
        (to == relative_square(side_, SQ_G1) || to == relative_square(side_, SQ_C1))) {
        return has_promotion ? MOVE_NONE : make_castling(from, to);
    }

    if (pt == PAWN) {
        if (to == ep_ && (PawnAttacks[int(side_)][from] & square_bb(to)) != 0) {
            return has_promotion ? MOVE_NONE : make_en_passant(from, to);
        }
        if (rank_of(to) == RANK_1 || rank_of(to) == RANK_8) {
            if (!has_promotion) {
                return MOVE_NONE;
            }
            PieceType promo = QUEEN;
            switch (text[4]) {
            case 'n':
                promo = KNIGHT;
                break;
            case 'b':
                promo = BISHOP;
                break;
            case 'r':
                promo = ROOK;
                break;
            case 'q':
                promo = QUEEN;
                break;
            default:
                return MOVE_NONE;
            }
            return make_promotion(from, to, promo);
        }
    }

    return has_promotion ? MOVE_NONE : pike::make_move(from, to);
}

} // namespace pike
