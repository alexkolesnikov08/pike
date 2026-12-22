// SPDX-License-Identifier: GPL-3.0-or-later
#include "bitboard.h"
#include "movegen.h"
#include "syzygy.h"
#include "types.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <memory>
#include <string>
#include <string_view>
#include <unordered_map>
#include <utility>
#include <vector>

namespace pike {

namespace {

constexpr int kMaxPieces = 7;
constexpr int kMaxDecompressIters = 200000;

// Таблицы формата Syzygy (геометрия доски и канонические индексы).
constexpr std::uint8_t kTriangle[64] = {
    6, 0, 1, 2, 2, 1, 0, 6, 0, 7, 3, 4, 4, 3, 7, 0, 1, 3, 8, 5, 5, 8, 3, 1, 2, 4, 5, 9, 9, 5, 4, 2,
    2, 4, 5, 9, 9, 5, 4, 2, 1, 3, 8, 5, 5, 8, 3, 1, 0, 7, 3, 4, 4, 3, 7, 0, 6, 0, 1, 2, 2, 1, 0, 6,
};

constexpr std::uint8_t kInvTriangle[10] = {1, 2, 3, 10, 11, 19, 0, 9, 18, 27};

constexpr std::uint8_t kLower[64] = {
    28, 0,  1,  2,  3,  4,  5,  6,  0,  29, 7,  8,  9,  10, 11, 12, 1,  7,  30, 13, 14, 15,
    16, 17, 2,  8,  13, 31, 18, 19, 20, 21, 3,  9,  14, 18, 32, 22, 23, 24, 4,  10, 15, 19,
    22, 33, 25, 26, 5,  11, 16, 20, 23, 25, 34, 27, 6,  12, 17, 21, 24, 26, 27, 35,
};

constexpr std::uint8_t kDiag[64] = {
    0, 0, 0, 0, 0, 0,  0,  8, 0, 1, 0, 0, 0,  0,  9, 0, 0, 0, 2, 0, 0,  10,
    0, 0, 0, 0, 0, 3,  11, 0, 0, 0, 0, 0, 0,  12, 4, 0, 0, 0, 0, 0, 13, 0,
    0, 5, 0, 0, 0, 14, 0,  0, 0, 0, 6, 0, 15, 0,  0, 0, 0, 0, 0, 7,
};

constexpr std::uint8_t kFlap[64] = {
    0,  0,  0,  0, 0,  0,  0,  0,  0,  6,  12, 18, 18, 12, 6,  0,  1, 7, 13, 19, 19, 13,
    7,  1,  2,  8, 14, 20, 20, 14, 8,  2,  3,  9,  15, 21, 21, 15, 9, 3, 4,  10, 16, 22,
    22, 16, 10, 4, 5,  11, 17, 23, 23, 17, 11, 5,  0,  0,  0,  0,  0, 0, 0,  0,
};

constexpr std::uint8_t kPtwist[64] = {
    0,  0,  0,  0,  0,  0,  0,  0,  47, 35, 23, 11, 10, 22, 34, 46, 45, 33, 21, 9,  8,  20,
    32, 44, 43, 31, 19, 7,  6,  18, 30, 42, 41, 29, 17, 5,  4,  16, 28, 40, 39, 27, 15, 3,
    2,  14, 26, 38, 37, 25, 13, 1,  0,  12, 24, 36, 0,  0,  0,  0,  0,  0,  0,  0,
};

constexpr std::uint8_t kInvFlap[24] = {
    8, 16, 24, 32, 40, 48, 9, 17, 25, 33, 41, 49, 10, 18, 26, 34, 42, 50, 11, 19, 27, 35, 43, 51,
};

constexpr std::uint8_t kFileToFile[8] = {0, 1, 2, 3, 3, 2, 1, 0};

constexpr std::uint8_t kMtTwist[64] = {
    15, 63, 55, 47, 40, 48, 56, 12, 62, 11, 39, 31, 24, 32, 8,  57, 54, 38, 7,  23, 16, 4,
    33, 49, 46, 30, 22, 3,  0,  17, 25, 41, 45, 29, 21, 2,  1,  18, 26, 42, 53, 37, 6,  20,
    19, 5,  34, 50, 61, 10, 36, 28, 27, 35, 9,  58, 14, 60, 52, 44, 43, 51, 59, 13,
};

constexpr std::int16_t kKkIdx[10][64] = {
    // KK_IDX
    {-1, -1, -1, 0,  1,  2,  3,  4,  -1, -1, -1, 5,  6,  7,  8,  9,  10, 11, 12, 13, 14, 15,
     16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37,
     38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57},
    {58,  -1,  -1,  -1,  59,  60,  61,  62,  63,  -1,  -1,  -1,  64,  65,  66,  67,
     68,  69,  70,  71,  72,  73,  74,  75,  76,  77,  78,  79,  80,  81,  82,  83,
     84,  85,  86,  87,  88,  89,  90,  91,  92,  93,  94,  95,  96,  97,  98,  99,
     100, 101, 102, 103, 104, 105, 106, 107, 108, 109, 110, 111, 112, 113, 114, 115},
    {116, 117, -1,  -1,  -1,  118, 119, 120, 121, 122, -1,  -1,  -1,  123, 124, 125,
     126, 127, 128, 129, 130, 131, 132, 133, 134, 135, 136, 137, 138, 139, 140, 141,
     142, 143, 144, 145, 146, 147, 148, 149, 150, 151, 152, 153, 154, 155, 156, 157,
     158, 159, 160, 161, 162, 163, 164, 165, 166, 167, 168, 169, 170, 171, 172, 173},
    {174, -1,  -1,  -1,  175, 176, 177, 178, 179, -1,  -1,  -1,  180, 181, 182, 183,
     184, -1,  -1,  -1,  185, 186, 187, 188, 189, 190, 191, 192, 193, 194, 195, 196,
     197, 198, 199, 200, 201, 202, 203, 204, 205, 206, 207, 208, 209, 210, 211, 212,
     213, 214, 215, 216, 217, 218, 219, 220, 221, 222, 223, 224, 225, 226, 227, 228},
    {229, 230, -1,  -1,  -1,  231, 232, 233, 234, 235, -1,  -1,  -1,  236, 237, 238,
     239, 240, -1,  -1,  -1,  241, 242, 243, 244, 245, 246, 247, 248, 249, 250, 251,
     252, 253, 254, 255, 256, 257, 258, 259, 260, 261, 262, 263, 264, 265, 266, 267,
     268, 269, 270, 271, 272, 273, 274, 275, 276, 277, 278, 279, 280, 281, 282, 283},
    {284, 285, 286, 287, 288, 289, 290, 291, 292, 293, -1,  -1,  -1,  294, 295, 296,
     297, 298, -1,  -1,  -1,  299, 300, 301, 302, 303, -1,  -1,  -1,  304, 305, 306,
     307, 308, 309, 310, 311, 312, 313, 314, 315, 316, 317, 318, 319, 320, 321, 322,
     323, 324, 325, 326, 327, 328, 329, 330, 331, 332, 333, 334, 335, 336, 337, 338},
    {-1, -1, 339, 340, 341, 342, 343, 344, -1, -1, 345, 346, 347, 348, 349, 350,
     -1, -1, 441, 351, 352, 353, 354, 355, -1, -1, -1,  442, 356, 357, 358, 359,
     -1, -1, -1,  -1,  443, 360, 361, 362, -1, -1, -1,  -1,  -1,  444, 363, 364,
     -1, -1, -1,  -1,  -1,  -1,  445, 365, -1, -1, -1,  -1,  -1,  -1,  -1,  446},
    {-1, -1, -1, 366, 367, 368, 369, 370, -1, -1, -1, 371, 372, 373, 374, 375,
     -1, -1, -1, 376, 377, 378, 379, 380, -1, -1, -1, 447, 381, 382, 383, 384,
     -1, -1, -1, -1,  448, 385, 386, 387, -1, -1, -1, -1,  -1,  449, 388, 389,
     -1, -1, -1, -1,  -1,  -1,  450, 390, -1, -1, -1, -1,  -1,  -1,  -1,  451},
    {452, 391, 392, 393, 394, 395, 396, 397, -1, -1, -1, -1, 398, 399, 400, 401,
     -1,  -1,  -1,  -1,  402, 403, 404, 405, -1, -1, -1, -1, 406, 407, 408, 409,
     -1,  -1,  -1,  -1,  453, 410, 411, 412, -1, -1, -1, -1, -1,  454, 413, 414,
     -1,  -1,  -1,  -1,  -1,  -1,  455, 415, -1, -1, -1, -1, -1,  -1,  -1,  456},
    {457, 416, 417, 418, 419, 420, 421, 422, -1, 458, 423, 424, 425, 426, 427, 428,
     -1,  -1,  -1,  -1,  -1,  429, 430, 431, -1, -1,  -1,  -1,  -1,  432, 433, 434,
     -1,  -1,  -1,  -1,  -1,  435, 436, 437, -1, -1,  -1,  -1,  -1,  459, 438, 439,
     -1,  -1,  -1,  -1,  -1,  -1,  460, 440, -1, -1,  -1,  -1,  -1,  -1,  -1,  461},
};

std::uint64_t binom(int n, int k) {
    if (n < 0 || k < 0 || k > n) {
        return 0;
    }
    if (k > n - k) {
        k = n - k;
    }
    std::uint64_t result = 1;
    for (int i = 1; i <= k; ++i) {
        result = result * static_cast<std::uint64_t>(n - k + i) / static_cast<std::uint64_t>(i);
    }
    return result;
}

std::uint64_t subfactor(int k, int n) {
    return binom(n, k);
}

int offdiag(Square s) {
    return rank_of(s) - file_of(s);
}

Square flipdiag(Square s) {
    return Square(((s >> 3) | (s << 3)) & 63);
}

struct SyzygyTables {
    int pawn_idx[5][24]{};
    std::uint64_t pawn_factor[5][4]{};
    int multi_idx[5][10]{};
    std::uint64_t multi_factor[5]{};

    SyzygyTables() {
        for (int i = 0; i < 5; ++i) {
            int j = 0;
            for (int f = 0; f < 4; ++f) {
                int s = 0;
                for (int k = 0; k < 6; ++k) {
                    pawn_idx[i][j] = s;
                    s += i == 0 ? 1 : static_cast<int>(binom(kPtwist[kInvFlap[j]], i));
                    ++j;
                }
                pawn_factor[i][f] = static_cast<std::uint64_t>(s);
            }
        }
        for (int i = 0; i < 5; ++i) {
            int s = 0;
            for (int j = 0; j < 10; ++j) {
                multi_idx[i][j] = s;
                s += i == 0 ? 1 : static_cast<int>(binom(kMtTwist[kInvTriangle[j]], i));
            }
            multi_factor[i] = static_cast<std::uint64_t>(s);
        }
    }
};

const SyzygyTables& syzygy_tables() {
    static const SyzygyTables tables;
    return tables;
}

bool read_bytes(const std::vector<std::uint8_t>& data, std::size_t pos, std::size_t count,
                const std::uint8_t*& out) {
    if (pos > data.size() || count > data.size() - pos) {
        return false;
    }
    out = data.data() + pos;
    return true;
}

bool read_u8(const std::vector<std::uint8_t>& data, std::size_t pos, std::uint8_t& out) {
    if (pos >= data.size()) {
        return false;
    }
    out = data[pos];
    return true;
}

bool read_u16(const std::vector<std::uint8_t>& data, std::size_t pos, std::uint32_t& out) {
    const std::uint8_t* p = nullptr;
    if (!read_bytes(data, pos, 2, p)) {
        return false;
    }
    out = static_cast<std::uint32_t>(p[0]) | (static_cast<std::uint32_t>(p[1]) << 8);
    return true;
}

bool read_u32(const std::vector<std::uint8_t>& data, std::size_t pos, std::uint32_t& out) {
    const std::uint8_t* p = nullptr;
    if (!read_bytes(data, pos, 4, p)) {
        return false;
    }
    out = static_cast<std::uint32_t>(p[0]) | (static_cast<std::uint32_t>(p[1]) << 8) |
          (static_cast<std::uint32_t>(p[2]) << 16) | (static_cast<std::uint32_t>(p[3]) << 24);
    return true;
}

bool read_u32_be(const std::vector<std::uint8_t>& data, std::size_t pos, std::uint32_t& out) {
    const std::uint8_t* p = nullptr;
    if (!read_bytes(data, pos, 4, p)) {
        return false;
    }
    out = (static_cast<std::uint32_t>(p[0]) << 24) | (static_cast<std::uint32_t>(p[1]) << 16) |
          (static_cast<std::uint32_t>(p[2]) << 8) | static_cast<std::uint32_t>(p[3]);
    return true;
}

bool read_u64_be(const std::vector<std::uint8_t>& data, std::size_t pos, std::uint64_t& out) {
    const std::uint8_t* p = nullptr;
    if (!read_bytes(data, pos, 8, p)) {
        return false;
    }
    std::uint64_t value = 0;
    for (int i = 0; i < 8; ++i) {
        value = (value << 8) | static_cast<std::uint64_t>(p[i]);
    }
    out = value;
    return true;
}

bool read_u16_int(const std::vector<std::uint8_t>& data, std::size_t pos, int& out) {
    std::uint32_t value = 0;
    if (!read_u16(data, pos, value)) {
        return false;
    }
    out = static_cast<int>(value);
    return true;
}

bool add_offset(std::size_t& ptr, std::uint64_t amount, std::size_t file_size) {
    if (amount > static_cast<std::uint64_t>(file_size) ||
        ptr > file_size - static_cast<std::size_t>(amount)) {
        return false;
    }
    ptr += static_cast<std::size_t>(amount);
    return true;
}

bool align_even(std::size_t& ptr) {
    if ((ptr & 1U) != 0) {
        ++ptr;
    }
    return true;
}

std::size_t align64(std::size_t ptr) {
    return (ptr + 0x3fU) & ~std::size_t(0x3fU);
}

struct BaseValue {
    std::uint64_t lo = 0;
    bool overflow = false;
};

struct PairsData {
    std::size_t indextable = 0;
    std::size_t sizetable = 0;
    std::size_t data = 0;
    std::size_t offset = 0;
    std::size_t sympat = 0;
    std::vector<std::uint32_t> symlen;
    std::vector<BaseValue> base;
    int blocksize = 0;
    int idxbits = 0;
    int min_len = 0;
    int max_len = 0;
    std::uint32_t num_syms = 0;
    std::uint32_t num_blocks = 0;
    std::uint64_t num_indices = 0;
    std::uint64_t size[3] = {0, 0, 0};
    std::uint8_t flags = 0;
    std::size_t next = 0;
};

struct PieceGroup {
    std::vector<std::uint8_t> pieces;
    std::vector<std::uint8_t> norm;
    std::vector<std::uint64_t> factor;
};

struct PawnFileWdl {
    PieceGroup groups[2];
    PairsData precomp[2];
    std::uint64_t tb_size[2] = {0, 0};
};

struct PawnFileDtz {
    PieceGroup group;
    PairsData precomp;
    std::uint64_t tb_size = 0;
    std::uint8_t flags = 0;
    std::uint32_t map_idx[4] = {0, 0, 0, 0};
};

bool is_piece_char(char c) {
    return c == 'K' || c == 'Q' || c == 'R' || c == 'B' || c == 'N' || c == 'P';
}

int piece_char_index(char c) {
    switch (c) {
    case 'K':
        return 0;
    case 'Q':
        return 1;
    case 'R':
        return 2;
    case 'B':
        return 3;
    case 'N':
        return 4;
    case 'P':
        return 5;
    default:
        return -1;
    }
}

std::string sort_side(std::string side) {
    std::sort(side.begin(), side.end(),
              [](char a, char b) { return piece_char_index(a) < piece_char_index(b); });
    return side;
}

std::string normalize_tablename(const std::string& name, bool mirror) {
    const std::size_t vpos = name.find('v');
    if (vpos == std::string::npos) {
        return {};
    }
    std::string w = sort_side(name.substr(0, vpos));
    std::string b = sort_side(name.substr(vpos + 1));
    std::vector<int> ib;
    std::vector<int> iw;
    ib.reserve(b.size());
    iw.reserve(w.size());
    for (char c : b) {
        ib.push_back(piece_char_index(c));
    }
    for (char c : w) {
        iw.push_back(piece_char_index(c));
    }
    bool less = false;
    if (w.size() != b.size()) {
        less = w.size() < b.size();
    } else {
        less = ib < iw;
    }
    if (mirror != less) {
        return b + "v" + w;
    }
    return w + "v" + b;
}

bool valid_tablename(const std::string& name) {
    const std::size_t vpos = name.find('v');
    if (vpos == std::string::npos || name.find('v', vpos + 1) != std::string::npos) {
        return false;
    }
    const std::string_view left(name.data(), vpos);
    const std::string_view right(name.data() + vpos + 1, name.size() - vpos - 1);
    if (left.empty() || right.empty()) {
        return false;
    }
    int left_kings = 0;
    int right_kings = 0;
    for (char c : left) {
        if (!is_piece_char(c)) {
            return false;
        }
        left_kings += c == 'K' ? 1 : 0;
    }
    for (char c : right) {
        if (!is_piece_char(c)) {
            return false;
        }
        right_kings += c == 'K' ? 1 : 0;
    }
    if (left_kings != 1 || right_kings != 1) {
        return false;
    }
    const int pieces = static_cast<int>(name.size()) - 1;
    return pieces >= 3 && pieces <= kMaxPieces;
}

std::string material_key(const Position& pos) {
    std::string key;
    key.reserve(16);
    constexpr PieceType order[6] = {KING, QUEEN, ROOK, BISHOP, KNIGHT, PAWN};
    constexpr char chars[6] = {'K', 'Q', 'R', 'B', 'N', 'P'};
    for (int color_idx = 0; color_idx < 2; ++color_idx) {
        if (color_idx == 1) {
            key += 'v';
        }
        const Color c = color_idx == 0 ? WHITE : BLACK;
        for (int i = 0; i < 6; ++i) {
            const int count = popcount(pos.pieces(c, order[i]));
            for (int j = 0; j < count; ++j) {
                key += chars[i];
            }
        }
    }
    return key;
}

bool valid_piece_code(std::uint8_t code) {
    const int type = static_cast<int>(code & 0x07U);
    const int color = static_cast<int>((code >> 3) & 1U);
    return type >= 1 && type <= 6 && color <= 1 && code <= 14;
}

bool has_legal_move_pos(Position& pos) {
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

bool mover_king_safe_after_move(const Position& pos) {
    return !pos.is_attacked(pos.king_square(~pos.side_to_move()), pos.occupied(),
                            pos.side_to_move());
}

int dtz_before_zeroing(int wdl) {
    const int sign = (wdl > 0 ? 1 : 0) - (wdl < 0 ? 1 : 0);
    const int mag = std::abs(wdl) == 2 ? 1 : 101;
    return sign * mag;
}

class SyzygyTable {
  public:
    enum class DtzStatus { Ok, ChangeStm };

    SyzygyTable(std::string path, const std::string& tablename, bool wdl)
        : path_(std::move(path)), is_wdl_(wdl) {
        init_name(tablename);
    }

    bool valid() const { return valid_; }
    const std::string& key() const { return key_; }
    const std::string& mirrored_key() const { return mirrored_key_; }

    bool ensure_loaded() const;
    bool probe_wdl_table(const Position& pos, int& wdl) const;
    bool probe_dtz_table(const Position& pos, int wdl, int& dtz, DtzStatus& status) const;

  private:
    struct Orientation {
        bool mirror = false;
        int bside = 0;
    };

    void init_name(const std::string& tablename);
    bool init_wdl() const;
    bool init_dtz() const;

    bool parse_pairs(const std::vector<std::uint8_t>& d, std::size_t ptr, std::uint64_t tb_size,
                     PairsData& out) const;
    bool set_norm_piece(std::vector<std::uint8_t>& norm,
                        const std::vector<std::uint8_t>& pieces) const;
    bool set_norm_pawn(std::vector<std::uint8_t>& norm,
                       const std::vector<std::uint8_t>& pieces) const;
    bool calc_factors_piece(std::vector<std::uint64_t>& factor, int order,
                            const std::vector<std::uint8_t>& norm, std::uint64_t& tb_size) const;
    bool calc_factors_pawn(std::vector<std::uint64_t>& factor, int order, int order2,
                           const std::vector<std::uint8_t>& norm, int file,
                           std::uint64_t& tb_size) const;

    bool setup_pieces_piece_wdl(const std::vector<std::uint8_t>& d, std::size_t ptr) const;
    bool setup_pieces_pawn_wdl(const std::vector<std::uint8_t>& d, std::size_t ptr, int file) const;
    bool setup_pieces_piece_dtz(const std::vector<std::uint8_t>& d, std::size_t ptr) const;
    bool setup_pieces_pawn_dtz(const std::vector<std::uint8_t>& d, std::size_t ptr, int file) const;

    Orientation orientation(const Position& pos, const std::string& board_key) const;
    bool gather_piece(const Position& pos, int code, bool mirror, std::uint8_t* p, int& i) const;
    bool encode_piece(const std::vector<std::uint8_t>& norm,
                      const std::vector<std::uint64_t>& factor, std::uint8_t* pos,
                      std::uint64_t& idx) const;
    bool encode_pawn(const std::vector<std::uint8_t>& norm,
                     const std::vector<std::uint64_t>& factor, std::uint8_t* pos,
                     std::uint64_t& idx) const;
    int pawn_file(std::uint8_t* pos) const;
    bool decompress(const std::vector<std::uint8_t>& d, const PairsData& pd, std::uint64_t idx,
                    bool is_dtz, int& result) const;
    bool apply_dtz_map(const std::vector<std::uint8_t>& d, std::uint8_t flags, std::size_t map_base,
                       const std::uint32_t* map_idx, int wdl, int res, int& out) const;

    std::string path_;
    std::string key_;
    std::string mirrored_key_;
    bool is_wdl_ = false;
    bool valid_ = false;
    bool symmetric_ = false;
    bool has_pawns_ = false;
    int num_ = 0;
    int enc_type_ = 0;
    int pawns_[2] = {0, 0};
    mutable int num_files_ = 1;

    mutable bool loaded_ = false;
    mutable bool failed_ = false;
    mutable std::vector<std::uint8_t> data_;

    mutable PieceGroup wdl_groups_[2];
    mutable PairsData wdl_precomp_[2];
    mutable std::uint64_t wdl_tb_size_[2] = {0, 0};
    mutable PawnFileWdl wdl_files_[4];

    mutable PieceGroup dtz_group_;
    mutable PairsData dtz_precomp_;
    mutable std::uint64_t dtz_tb_size_ = 0;
    mutable std::uint8_t dtz_flags_ = 0;
    mutable std::uint32_t dtz_map_idx_[4] = {0, 0, 0, 0};
    mutable PawnFileDtz dtz_files_[4];
    mutable std::size_t dtz_p_map_ = 0;
};

void SyzygyTable::init_name(const std::string& tablename) {
    valid_ = false;
    if (!valid_tablename(tablename)) {
        return;
    }
    key_ = normalize_tablename(tablename, false);
    mirrored_key_ = normalize_tablename(tablename, true);
    if (key_.empty() || mirrored_key_.empty()) {
        return;
    }
    symmetric_ = key_ == mirrored_key_;
    num_ = static_cast<int>(tablename.size()) - 1;
    has_pawns_ = tablename.find('P') != std::string::npos;
    const std::size_t vpos = tablename.find('v');
    const std::string left = tablename.substr(0, vpos);
    const std::string right = tablename.substr(vpos + 1);
    pawns_[0] = static_cast<int>(std::count(right.begin(), right.end(), 'P'));
    pawns_[1] = static_cast<int>(std::count(left.begin(), left.end(), 'P'));
    if (pawns_[1] > 0 && (pawns_[0] == 0 || pawns_[1] < pawns_[0])) {
        std::swap(pawns_[0], pawns_[1]);
    }
    if (has_pawns_) {
        if (pawns_[0] < 1 || pawns_[0] + pawns_[1] > num_) {
            return;
        }
    } else {
        int j = 0;
        for (char c : {'K', 'Q', 'R', 'B', 'N', 'P'}) {
            if (std::count(left.begin(), left.end(), c) == 1) {
                ++j;
            }
            if (std::count(right.begin(), right.end(), c) == 1) {
                ++j;
            }
        }
        if (j >= 3) {
            enc_type_ = 0;
        } else if (j == 2) {
            enc_type_ = 2;
        } else {
            return;
        }
        if (num_ < (enc_type_ == 0 ? 3 : 2)) {
            return;
        }
    }
    valid_ = true;
}

bool SyzygyTable::set_norm_piece(std::vector<std::uint8_t>& norm,
                                 const std::vector<std::uint8_t>& pieces) const {
    norm.assign(static_cast<std::size_t>(num_), 0);
    const int first = enc_type_ == 0 ? 3 : 2;
    if (num_ < first) {
        return false;
    }
    norm[0] = static_cast<std::uint8_t>(first);
    int i = first;
    while (i < num_) {
        const int j_start = i;
        int j = i;
        while (j < num_ &&
               pieces[static_cast<std::size_t>(j)] == pieces[static_cast<std::size_t>(i)]) {
            norm[static_cast<std::size_t>(i)] =
                static_cast<std::uint8_t>(norm[static_cast<std::size_t>(i)] + 1);
            ++j;
        }
        if (norm[static_cast<std::size_t>(i)] == 0 || j == j_start) {
            return false;
        }
        i += static_cast<int>(norm[static_cast<std::size_t>(i)]);
    }
    return i == num_;
}

bool SyzygyTable::set_norm_pawn(std::vector<std::uint8_t>& norm,
                                const std::vector<std::uint8_t>& pieces) const {
    norm.assign(static_cast<std::size_t>(num_), 0);
    if (pawns_[0] < 1 || pawns_[0] > num_) {
        return false;
    }
    norm[0] = static_cast<std::uint8_t>(pawns_[0]);
    if (pawns_[1] > 0) {
        if (pawns_[0] + pawns_[1] > num_) {
            return false;
        }
        norm[static_cast<std::size_t>(pawns_[0])] = static_cast<std::uint8_t>(pawns_[1]);
    }
    int i = pawns_[0] + pawns_[1];
    while (i < num_) {
        int j = i;
        while (j < num_ &&
               pieces[static_cast<std::size_t>(j)] == pieces[static_cast<std::size_t>(i)]) {
            norm[static_cast<std::size_t>(i)] =
                static_cast<std::uint8_t>(norm[static_cast<std::size_t>(i)] + 1);
            ++j;
        }
        if (norm[static_cast<std::size_t>(i)] == 0) {
            return false;
        }
        i += static_cast<int>(norm[static_cast<std::size_t>(i)]);
    }
    return i == num_;
}

bool SyzygyTable::calc_factors_piece(std::vector<std::uint64_t>& factor, int order,
                                     const std::vector<std::uint8_t>& norm,
                                     std::uint64_t& tb_size) const {
    factor.assign(static_cast<std::size_t>(kMaxPieces), 0);
    constexpr std::uint64_t kPivfac[3] = {31332, 28056, 462};
    if (enc_type_ < 0 || enc_type_ > 2) {
        return false;
    }
    int n = 64 - static_cast<int>(norm[0]);
    std::uint64_t f = 1;
    int i = static_cast<int>(norm[0]);
    int k = 0;
    while (i < num_ || k == order) {
        if (k == order) {
            factor[0] = f;
            if (enc_type_ >= 3) {
                return false;
            }
            f *= kPivfac[static_cast<std::size_t>(enc_type_)];
        } else {
            if (i >= num_ || norm[static_cast<std::size_t>(i)] == 0) {
                return false;
            }
            factor[static_cast<std::size_t>(i)] = f;
            const int cnt = static_cast<int>(norm[static_cast<std::size_t>(i)]);
            f *= subfactor(cnt, n);
            n -= cnt;
            i += cnt;
        }
        ++k;
    }
    tb_size = f;
    return factor[0] != 0;
}

bool SyzygyTable::calc_factors_pawn(std::vector<std::uint64_t>& factor, int order, int order2,
                                    const std::vector<std::uint8_t>& norm, int file,
                                    std::uint64_t& tb_size) const {
    factor.assign(static_cast<std::size_t>(kMaxPieces), 0);
    const auto& tabs = syzygy_tables();
    int i = static_cast<int>(norm[0]);
    if (order2 < 0x0f) {
        if (i >= num_) {
            return false;
        }
        i += static_cast<int>(norm[static_cast<std::size_t>(i)]);
    }
    int n = 64 - i;
    std::uint64_t fac = 1;
    int k = 0;
    while (i < num_ || k == order || k == order2) {
        if (k == order) {
            factor[0] = fac;
            const int pcount = static_cast<int>(norm[0]);
            if (pcount < 1 || pcount > 5 || file < 0 || file > 3) {
                return false;
            }
            fac *= tabs.pawn_factor[static_cast<std::size_t>(pcount - 1)]
                                   [static_cast<std::size_t>(file)];
        } else if (k == order2) {
            const int norm0 = static_cast<int>(norm[0]);
            if (norm0 >= num_) {
                return false;
            }
            factor[static_cast<std::size_t>(norm0)] = fac;
            fac *= subfactor(static_cast<int>(norm[static_cast<std::size_t>(norm0)]), 48 - norm0);
        } else {
            if (i >= num_ || norm[static_cast<std::size_t>(i)] == 0) {
                return false;
            }
            factor[static_cast<std::size_t>(i)] = fac;
            const int cnt = static_cast<int>(norm[static_cast<std::size_t>(i)]);
            fac *= subfactor(cnt, n);
            n -= cnt;
            i += cnt;
        }
        ++k;
    }
    tb_size = fac;
    return factor[0] != 0;
}

bool SyzygyTable::parse_pairs(const std::vector<std::uint8_t>& d, std::size_t ptr,
                              std::uint64_t tb_size, PairsData& out) const {
    out = PairsData{};
    std::uint8_t flags = 0;
    if (!read_u8(d, ptr, flags)) {
        return false;
    }
    out.flags = flags;
    if ((flags & 0x80U) != 0) {
        out.idxbits = 0;
        if (is_wdl_) {
            std::uint8_t min_len = 0;
            if (!read_u8(d, ptr + 1, min_len)) {
                return false;
            }
            out.min_len = static_cast<int>(min_len);
        } else {
            out.min_len = 0;
        }
        out.next = ptr + 2;
        return out.next <= d.size();
    }
    std::uint8_t blocksize = 0;
    std::uint8_t idxbits = 0;
    std::uint8_t extra_blocks = 0;
    std::uint8_t max_len_b = 0;
    std::uint8_t min_len_b = 0;
    std::uint32_t real_blocks = 0;
    if (!read_u8(d, ptr + 1, blocksize) || !read_u8(d, ptr + 2, idxbits) ||
        !read_u8(d, ptr + 3, extra_blocks) || !read_u32(d, ptr + 4, real_blocks) ||
        !read_u8(d, ptr + 8, max_len_b) || !read_u8(d, ptr + 9, min_len_b)) {
        return false;
    }
    if (blocksize > 40 || idxbits > 30 || max_len_b < min_len_b || max_len_b > 64) {
        return false;
    }
    out.blocksize = static_cast<int>(blocksize);
    out.idxbits = static_cast<int>(idxbits);
    out.max_len = static_cast<int>(max_len_b);
    out.min_len = static_cast<int>(min_len_b);
    const int h = out.max_len - out.min_len + 1;
    if (h <= 0 || h > 65) {
        return false;
    }
    const std::uint64_t num_blocks64 =
        static_cast<std::uint64_t>(real_blocks) + static_cast<std::uint64_t>(extra_blocks);
    if (num_blocks64 > 0xffffffffULL) {
        return false;
    }
    out.num_blocks = static_cast<std::uint32_t>(num_blocks64);
    const std::size_t h_sz = static_cast<std::size_t>(h);
    std::uint32_t num_syms = 0;
    const std::size_t ptr_syms = ptr + 10 + 2 * h_sz;
    if (!read_u16(d, ptr_syms, num_syms)) {
        return false;
    }
    out.num_syms = num_syms;
    out.offset = ptr + 10;
    out.sympat = ptr + 12 + 2 * h_sz;
    const std::size_t sym_count = static_cast<std::size_t>(num_syms);
    if (out.sympat > d.size() || 3 * sym_count > d.size() - out.sympat) {
        return false;
    }
    out.next = out.sympat + 3 * sym_count + static_cast<std::size_t>(num_syms & 1U);
    if (out.next > d.size()) {
        return false;
    }
    for (int i = 0; i < h; ++i) {
        int dummy = 0;
        if (!read_u16_int(d, out.offset + 2 * static_cast<std::size_t>(i), dummy)) {
            return false;
        }
    }
    out.symlen.assign(h_sz * 8 + sym_count, 0);
    std::vector<std::uint8_t> state(sym_count, 0);
    struct SymFrame {
        std::uint32_t sym = 0;
        std::uint32_t s1 = 0;
        std::uint32_t s2 = 0;
        std::uint8_t stage = 0;
    };
    std::vector<SymFrame> stack;
    stack.reserve(64);
    for (std::size_t start = 0; start < sym_count; ++start) {
        if (state[start] != 0) {
            continue;
        }
        stack.clear();
        stack.push_back(SymFrame{static_cast<std::uint32_t>(start), 0, 0, 0});
        state[start] = 1;
        while (!stack.empty()) {
            SymFrame& top = stack.back();
            if (top.stage == 0) {
                const std::size_t w = out.sympat + 3 * static_cast<std::size_t>(top.sym);
                const std::uint8_t* tp = nullptr;
                if (!read_bytes(d, w, 3, tp)) {
                    return false;
                }
                const std::uint32_t s1 = (static_cast<std::uint32_t>(tp[1] & 0x0fU) << 8) |
                                         static_cast<std::uint32_t>(tp[0]);
                const std::uint32_t s2 = (static_cast<std::uint32_t>(tp[2]) << 4) |
                                         static_cast<std::uint32_t>(tp[1] >> 4);
                if (s2 == 0x0fffU) {
                    out.symlen[static_cast<std::size_t>(top.sym)] = 0;
                    state[static_cast<std::size_t>(top.sym)] = 2;
                    stack.pop_back();
                    continue;
                }
                if (s1 >= num_syms || s2 >= num_syms) {
                    return false;
                }
                top.s1 = s1;
                top.s2 = s2;
                top.stage = 1;
                if (state[s1] == 1) {
                    return false;
                }
                if (state[s1] == 0) {
                    const std::uint32_t sym_next = s1;
                    state[sym_next] = 1;
                    stack.push_back(SymFrame{sym_next, 0, 0, 0});
                }
                continue;
            }
            if (top.stage == 1) {
                if (state[top.s1] != 2) {
                    return false;
                }
                top.stage = 2;
                if (state[top.s2] == 1) {
                    return false;
                }
                if (state[top.s2] == 0) {
                    const std::uint32_t sym_next = top.s2;
                    state[sym_next] = 1;
                    stack.push_back(SymFrame{sym_next, 0, 0, 0});
                }
                continue;
            }
            const std::uint64_t val =
                static_cast<std::uint64_t>(out.symlen[static_cast<std::size_t>(top.s1)]) +
                static_cast<std::uint64_t>(out.symlen[static_cast<std::size_t>(top.s2)]) + 1ULL;
            if (val > 0xffffffffULL) {
                return false;
            }
            out.symlen[static_cast<std::size_t>(top.sym)] = static_cast<std::uint32_t>(val);
            state[static_cast<std::size_t>(top.sym)] = 2;
            stack.pop_back();
        }
    }
    std::vector<std::int64_t> raw(h_sz, 0);
    raw[h_sz - 1] = 0;
    for (int i = h - 2; i >= 0; --i) {
        int a = 0;
        int b = 0;
        if (!read_u16_int(d, out.offset + 2 * static_cast<std::size_t>(i), a) ||
            !read_u16_int(d, out.offset + 2 * static_cast<std::size_t>(i + 1), b)) {
            return false;
        }
        const std::int64_t num = raw[static_cast<std::size_t>(i + 1)] + a - b;
        const std::int64_t val = num >= 0 ? num / 2 : -((-num + 1) / 2);
        if (val < 0) {
            return false;
        }
        raw[static_cast<std::size_t>(i)] = val;
    }
    out.base.resize(h_sz);
    for (int i = 0; i < h; ++i) {
        const int shift = 64 - (out.min_len + i);
        if (shift < 0 || shift > 64) {
            return false;
        }
        const std::uint64_t v = static_cast<std::uint64_t>(raw[static_cast<std::size_t>(i)]);
        BaseValue bv;
        if (shift == 64) {
            bv.lo = 0;
            bv.overflow = v != 0;
        } else {
            bv.lo = v << shift;
            bv.overflow = shift > 0 && ((v >> (64 - shift)) != 0);
        }
        out.base[static_cast<std::size_t>(i)] = bv;
    }
    std::uint64_t num_indices = 0;
    if (out.idxbits == 0) {
        num_indices = tb_size;
    } else {
        const std::uint64_t mask = (1ULL << out.idxbits) - 1ULL;
        num_indices = (tb_size + mask) >> out.idxbits;
    }
    out.num_indices = num_indices;
    const std::uint64_t size0 = 6ULL * num_indices;
    const std::uint64_t size1 = 2ULL * num_blocks64;
    const std::uint64_t size2 = (1ULL << out.blocksize) * static_cast<std::uint64_t>(real_blocks);
    if (size0 > static_cast<std::uint64_t>(d.size()) ||
        size1 > static_cast<std::uint64_t>(d.size()) ||
        size2 > static_cast<std::uint64_t>(d.size())) {
        return false;
    }
    out.size[0] = size0;
    out.size[1] = size1;
    out.size[2] = size2;
    return true;
}

bool SyzygyTable::setup_pieces_piece_wdl(const std::vector<std::uint8_t>& d,
                                         std::size_t ptr) const {
    if (num_ < 1 || ptr > d.size() || static_cast<std::size_t>(num_) + 1 > d.size() - ptr) {
        return false;
    }
    const std::uint8_t order_byte = d[ptr];
    wdl_groups_[0].pieces.resize(static_cast<std::size_t>(num_));
    wdl_groups_[1].pieces.resize(static_cast<std::size_t>(num_));
    for (int i = 0; i < num_; ++i) {
        const std::uint8_t v = d[ptr + 1 + static_cast<std::size_t>(i)];
        const std::uint8_t c0 = static_cast<std::uint8_t>(v & 0x0fU);
        const std::uint8_t c1 = static_cast<std::uint8_t>(v >> 4);
        if (!valid_piece_code(c0) || !valid_piece_code(c1)) {
            return false;
        }
        wdl_groups_[0].pieces[static_cast<std::size_t>(i)] = c0;
        wdl_groups_[1].pieces[static_cast<std::size_t>(i)] = c1;
    }
    const int order0 = static_cast<int>(order_byte & 0x0fU);
    const int order1 = static_cast<int>(order_byte >> 4);
    for (int side = 0; side < 2; ++side) {
        if (!set_norm_piece(wdl_groups_[side].norm, wdl_groups_[side].pieces)) {
            return false;
        }
        if (!calc_factors_piece(wdl_groups_[side].factor, side == 0 ? order0 : order1,
                                wdl_groups_[side].norm, wdl_tb_size_[side])) {
            return false;
        }
    }
    return true;
}

bool SyzygyTable::setup_pieces_pawn_wdl(const std::vector<std::uint8_t>& d, std::size_t ptr,
                                        int file) const {
    const int j = 1 + (pawns_[1] > 0 ? 1 : 0);
    if (num_ < 1 || ptr > d.size() || static_cast<std::size_t>(num_ + j) > d.size() - ptr) {
        return false;
    }
    const std::uint8_t order_byte = d[ptr];
    const std::uint8_t order2_byte = pawns_[1] > 0 ? d[ptr + 1] : 0x0fU;
    for (int side = 0; side < 2; ++side) {
        PieceGroup& g = wdl_files_[file].groups[side];
        g.pieces.resize(static_cast<std::size_t>(num_));
        for (int i = 0; i < num_; ++i) {
            const std::uint8_t v = d[ptr + static_cast<std::size_t>(j + i)];
            const std::uint8_t code = static_cast<std::uint8_t>(side == 0 ? (v & 0x0fU) : (v >> 4));
            if (!valid_piece_code(code)) {
                return false;
            }
            g.pieces[static_cast<std::size_t>(i)] = code;
        }
        if (!set_norm_pawn(g.norm, g.pieces)) {
            return false;
        }
        const int order = static_cast<int>(side == 0 ? (order_byte & 0x0fU) : (order_byte >> 4));
        const int order2 = static_cast<int>(
            pawns_[1] > 0 ? (side == 0 ? (order2_byte & 0x0fU) : (order2_byte >> 4)) : 0x0fU);
        if (!calc_factors_pawn(g.factor, order, order2, g.norm, file,
                               wdl_files_[file].tb_size[side])) {
            return false;
        }
    }
    return true;
}

bool SyzygyTable::setup_pieces_piece_dtz(const std::vector<std::uint8_t>& d,
                                         std::size_t ptr) const {
    if (num_ < 1 || ptr > d.size() || static_cast<std::size_t>(num_) + 1 > d.size() - ptr) {
        return false;
    }
    const std::uint8_t order_byte = d[ptr];
    dtz_group_.pieces.resize(static_cast<std::size_t>(num_));
    for (int i = 0; i < num_; ++i) {
        const std::uint8_t code =
            static_cast<std::uint8_t>(d[ptr + 1 + static_cast<std::size_t>(i)] & 0x0fU);
        if (!valid_piece_code(code)) {
            return false;
        }
        dtz_group_.pieces[static_cast<std::size_t>(i)] = code;
    }
    if (!set_norm_piece(dtz_group_.norm, dtz_group_.pieces)) {
        return false;
    }
    return calc_factors_piece(dtz_group_.factor, static_cast<int>(order_byte & 0x0fU),
                              dtz_group_.norm, dtz_tb_size_);
}

bool SyzygyTable::setup_pieces_pawn_dtz(const std::vector<std::uint8_t>& d, std::size_t ptr,
                                        int file) const {
    const int j = 1 + (pawns_[1] > 0 ? 1 : 0);
    if (num_ < 1 || ptr > d.size() || static_cast<std::size_t>(num_ + j) > d.size() - ptr) {
        return false;
    }
    const std::uint8_t order_byte = d[ptr];
    const int order2 = pawns_[1] > 0 ? static_cast<int>(d[ptr + 1] & 0x0fU) : 0x0f;
    PieceGroup& g = dtz_files_[file].group;
    g.pieces.resize(static_cast<std::size_t>(num_));
    for (int i = 0; i < num_; ++i) {
        const std::uint8_t code =
            static_cast<std::uint8_t>(d[ptr + static_cast<std::size_t>(j + i)] & 0x0fU);
        if (!valid_piece_code(code)) {
            return false;
        }
        g.pieces[static_cast<std::size_t>(i)] = code;
    }
    if (!set_norm_pawn(g.norm, g.pieces)) {
        return false;
    }
    return calc_factors_pawn(g.factor, static_cast<int>(order_byte & 0x0fU), order2, g.norm, file,
                             dtz_files_[file].tb_size);
}

bool SyzygyTable::init_wdl() const {
    const auto& d = data_;
    if (d.size() < 5) {
        return false;
    }
    constexpr std::uint8_t kMagic[4] = {0x71, 0xe8, 0x23, 0x5d};
    for (int i = 0; i < 4; ++i) {
        if (d[static_cast<std::size_t>(i)] != kMagic[i]) {
            return false;
        }
    }
    const std::uint8_t header = d[4];
    const bool split = (header & 0x01U) != 0;
    num_files_ = (header & 0x02U) != 0 ? 4 : 1;
    std::size_t ptr = 5;
    if (!has_pawns_) {
        if (!setup_pieces_piece_wdl(d, ptr)) {
            return false;
        }
        if (!add_offset(ptr, static_cast<std::uint64_t>(num_ + 1), d.size())) {
            return false;
        }
        align_even(ptr);
        if (ptr > d.size()) {
            return false;
        }
        if (!parse_pairs(d, ptr, wdl_tb_size_[0], wdl_precomp_[0])) {
            return false;
        }
        ptr = wdl_precomp_[0].next;
        if (split) {
            if (!parse_pairs(d, ptr, wdl_tb_size_[1], wdl_precomp_[1])) {
                return false;
            }
            ptr = wdl_precomp_[1].next;
        }
        wdl_precomp_[0].indextable = ptr;
        if (!add_offset(ptr, wdl_precomp_[0].size[0], d.size())) {
            return false;
        }
        if (split) {
            wdl_precomp_[1].indextable = ptr;
            if (!add_offset(ptr, wdl_precomp_[1].size[0], d.size())) {
                return false;
            }
        }
        wdl_precomp_[0].sizetable = ptr;
        if (!add_offset(ptr, wdl_precomp_[0].size[1], d.size())) {
            return false;
        }
        if (split) {
            wdl_precomp_[1].sizetable = ptr;
            if (!add_offset(ptr, wdl_precomp_[1].size[1], d.size())) {
                return false;
            }
        }
        ptr = align64(ptr);
        if (ptr > d.size()) {
            return false;
        }
        wdl_precomp_[0].data = ptr;
        if (!add_offset(ptr, wdl_precomp_[0].size[2], d.size())) {
            return false;
        }
        if (split) {
            ptr = align64(ptr);
            if (ptr > d.size()) {
                return false;
            }
            wdl_precomp_[1].data = ptr;
            if (!add_offset(ptr, wdl_precomp_[1].size[2], d.size())) {
                return false;
            }
        }
        return true;
    }
    const int block_bytes = num_ + 1 + (pawns_[1] > 0 ? 1 : 0);
    for (int f = 0; f < 4; ++f) {
        if (!setup_pieces_pawn_wdl(d, ptr, f)) {
            return false;
        }
        if (!add_offset(ptr, static_cast<std::uint64_t>(block_bytes), d.size())) {
            return false;
        }
    }
    align_even(ptr);
    if (ptr > d.size()) {
        return false;
    }
    for (int f = 0; f < num_files_; ++f) {
        if (!parse_pairs(d, ptr, wdl_files_[f].tb_size[0], wdl_files_[f].precomp[0])) {
            return false;
        }
        ptr = wdl_files_[f].precomp[0].next;
        if (split) {
            if (!parse_pairs(d, ptr, wdl_files_[f].tb_size[1], wdl_files_[f].precomp[1])) {
                return false;
            }
            ptr = wdl_files_[f].precomp[1].next;
        }
    }
    for (int f = 0; f < num_files_; ++f) {
        wdl_files_[f].precomp[0].indextable = ptr;
        if (!add_offset(ptr, wdl_files_[f].precomp[0].size[0], d.size())) {
            return false;
        }
        if (split) {
            wdl_files_[f].precomp[1].indextable = ptr;
            if (!add_offset(ptr, wdl_files_[f].precomp[1].size[0], d.size())) {
                return false;
            }
        }
    }
    for (int f = 0; f < num_files_; ++f) {
        wdl_files_[f].precomp[0].sizetable = ptr;
        if (!add_offset(ptr, wdl_files_[f].precomp[0].size[1], d.size())) {
            return false;
        }
        if (split) {
            wdl_files_[f].precomp[1].sizetable = ptr;
            if (!add_offset(ptr, wdl_files_[f].precomp[1].size[1], d.size())) {
                return false;
            }
        }
    }
    for (int f = 0; f < num_files_; ++f) {
        ptr = align64(ptr);
        if (ptr > d.size()) {
            return false;
        }
        wdl_files_[f].precomp[0].data = ptr;
        if (!add_offset(ptr, wdl_files_[f].precomp[0].size[2], d.size())) {
            return false;
        }
        if (split) {
            ptr = align64(ptr);
            if (ptr > d.size()) {
                return false;
            }
            wdl_files_[f].precomp[1].data = ptr;
            if (!add_offset(ptr, wdl_files_[f].precomp[1].size[2], d.size())) {
                return false;
            }
        }
    }
    return true;
}

bool SyzygyTable::init_dtz() const {
    const auto& d = data_;
    if (d.size() < 5) {
        return false;
    }
    constexpr std::uint8_t kMagic[4] = {0xd7, 0x66, 0x0c, 0xa5};
    for (int i = 0; i < 4; ++i) {
        if (d[static_cast<std::size_t>(i)] != kMagic[i]) {
            return false;
        }
    }
    const std::uint8_t header = d[4];
    num_files_ = (header & 0x02U) != 0 ? 4 : 1;
    std::size_t ptr = 5;
    if (!has_pawns_) {
        if (!setup_pieces_piece_dtz(d, ptr)) {
            return false;
        }
        if (!add_offset(ptr, static_cast<std::uint64_t>(num_ + 1), d.size())) {
            return false;
        }
        align_even(ptr);
        if (ptr > d.size()) {
            return false;
        }
        if (!parse_pairs(d, ptr, dtz_tb_size_, dtz_precomp_)) {
            return false;
        }
        dtz_flags_ = dtz_precomp_.flags;
        ptr = dtz_precomp_.next;
        dtz_p_map_ = ptr;
        if ((dtz_flags_ & 2U) != 0) {
            if ((dtz_flags_ & 16U) == 0) {
                for (int i = 0; i < 4; ++i) {
                    if (ptr > d.size() || ptr + 1 > d.size()) {
                        return false;
                    }
                    const std::uint8_t len = d[ptr];
                    dtz_map_idx_[static_cast<std::size_t>(i)] =
                        static_cast<std::uint32_t>(ptr + 1 - dtz_p_map_);
                    if (!add_offset(ptr, static_cast<std::uint64_t>(1U + len), d.size())) {
                        return false;
                    }
                }
            } else {
                for (int i = 0; i < 4; ++i) {
                    if (ptr + 2 > d.size()) {
                        return false;
                    }
                    std::uint32_t count = 0;
                    if (!read_u16(d, ptr, count)) {
                        return false;
                    }
                    dtz_map_idx_[static_cast<std::size_t>(i)] =
                        static_cast<std::uint32_t>((ptr + 2 - dtz_p_map_) / 2);
                    if (!add_offset(ptr, 2ULL + 2ULL * count, d.size())) {
                        return false;
                    }
                }
            }
        }
        align_even(ptr);
        if (ptr > d.size()) {
            return false;
        }
        dtz_precomp_.indextable = ptr;
        if (!add_offset(ptr, dtz_precomp_.size[0], d.size())) {
            return false;
        }
        dtz_precomp_.sizetable = ptr;
        if (!add_offset(ptr, dtz_precomp_.size[1], d.size())) {
            return false;
        }
        ptr = align64(ptr);
        if (ptr > d.size()) {
            return false;
        }
        dtz_precomp_.data = ptr;
        if (!add_offset(ptr, dtz_precomp_.size[2], d.size())) {
            return false;
        }
        return true;
    }
    const int block_bytes = num_ + 1 + (pawns_[1] > 0 ? 1 : 0);
    for (int f = 0; f < 4; ++f) {
        if (!setup_pieces_pawn_dtz(d, ptr, f)) {
            return false;
        }
        if (!add_offset(ptr, static_cast<std::uint64_t>(block_bytes), d.size())) {
            return false;
        }
    }
    align_even(ptr);
    if (ptr > d.size()) {
        return false;
    }
    for (int f = 0; f < num_files_; ++f) {
        if (!parse_pairs(d, ptr, dtz_files_[f].tb_size, dtz_files_[f].precomp)) {
            return false;
        }
        dtz_files_[f].flags = dtz_files_[f].precomp.flags;
        ptr = dtz_files_[f].precomp.next;
    }
    dtz_p_map_ = ptr;
    for (int f = 0; f < num_files_; ++f) {
        if ((dtz_files_[f].flags & 2U) != 0) {
            if ((dtz_files_[f].flags & 16U) == 0) {
                for (int i = 0; i < 4; ++i) {
                    if (ptr + 1 > d.size()) {
                        return false;
                    }
                    const std::uint8_t len = d[ptr];
                    dtz_files_[f].map_idx[static_cast<std::size_t>(i)] =
                        static_cast<std::uint32_t>(ptr + 1 - dtz_p_map_);
                    if (!add_offset(ptr, static_cast<std::uint64_t>(1U + len), d.size())) {
                        return false;
                    }
                }
            } else {
                align_even(ptr);
                for (int i = 0; i < 4; ++i) {
                    if (ptr + 2 > d.size()) {
                        return false;
                    }
                    std::uint32_t count = 0;
                    if (!read_u16(d, ptr, count)) {
                        return false;
                    }
                    dtz_files_[f].map_idx[static_cast<std::size_t>(i)] =
                        static_cast<std::uint32_t>((ptr + 2 - dtz_p_map_) / 2);
                    if (!add_offset(ptr, 2ULL + 2ULL * count, d.size())) {
                        return false;
                    }
                }
            }
        }
    }
    align_even(ptr);
    if (ptr > d.size()) {
        return false;
    }
    for (int f = 0; f < num_files_; ++f) {
        dtz_files_[f].precomp.indextable = ptr;
        if (!add_offset(ptr, dtz_files_[f].precomp.size[0], d.size())) {
            return false;
        }
    }
    for (int f = 0; f < num_files_; ++f) {
        dtz_files_[f].precomp.sizetable = ptr;
        if (!add_offset(ptr, dtz_files_[f].precomp.size[1], d.size())) {
            return false;
        }
    }
    for (int f = 0; f < num_files_; ++f) {
        ptr = align64(ptr);
        if (ptr > d.size()) {
            return false;
        }
        dtz_files_[f].precomp.data = ptr;
        if (!add_offset(ptr, dtz_files_[f].precomp.size[2], d.size())) {
            return false;
        }
    }
    return true;
}

bool SyzygyTable::ensure_loaded() const {
    if (loaded_) {
        return true;
    }
    if (failed_) {
        return false;
    }
    std::ifstream in(path_, std::ios::binary);
    if (!in) {
        failed_ = true;
        return false;
    }
    in.seekg(0, std::ios::end);
    const std::streamoff sz = in.tellg();
    if (sz < 5 || (static_cast<std::uint64_t>(sz) % 64ULL) != 16ULL) {
        failed_ = true;
        return false;
    }
    in.seekg(0, std::ios::beg);
    data_.resize(static_cast<std::size_t>(sz));
    if (!in.read(reinterpret_cast<char*>(data_.data()), sz)) {
        data_.clear();
        failed_ = true;
        return false;
    }
    const bool ok = is_wdl_ ? init_wdl() : init_dtz();
    if (!ok) {
        data_.clear();
        failed_ = true;
        return false;
    }
    loaded_ = true;
    return true;
}

SyzygyTable::Orientation SyzygyTable::orientation(const Position& pos,
                                                  const std::string& board_key) const {
    Orientation o;
    if (!symmetric_) {
        if (board_key != key_) {
            o.mirror = true;
            o.bside = pos.side_to_move() == WHITE ? 1 : 0;
        } else {
            o.mirror = false;
            o.bside = pos.side_to_move() == BLACK ? 1 : 0;
        }
    } else {
        o.mirror = pos.side_to_move() == BLACK;
        o.bside = 0;
    }
    return o;
}

bool SyzygyTable::gather_piece(const Position& pos, int code, bool mirror, std::uint8_t* p,
                               int& i) const {
    if (code < 0 || code > 14 || i >= num_) {
        return false;
    }
    const int color = ((code ^ (mirror ? 8 : 0)) >> 3) & 1;
    const int type = code & 7;
    if (type < 1 || type > 6) {
        return false;
    }
    const Bitboard bb = pos.pieces(color == 0 ? WHITE : BLACK, static_cast<PieceType>(type - 1));
    if (bb == 0) {
        return false;
    }
    Bitboard copy = bb;
    const int rank_xor = mirror ? 0x38 : 0;
    while (copy != 0) {
        if (i >= num_) {
            return false;
        }
        const Square sq = pop_lsb(copy);
        p[i++] = static_cast<std::uint8_t>(sq ^ rank_xor);
    }
    return true;
}

int SyzygyTable::pawn_file(std::uint8_t* pos) const {
    for (int i = 1; i < pawns_[0]; ++i) {
        if (kFlap[pos[0]] > kFlap[pos[i]]) {
            std::swap(pos[0], pos[i]);
        }
    }
    return static_cast<int>(kFileToFile[pos[0] & 7U]);
}

bool SyzygyTable::encode_piece(const std::vector<std::uint8_t>& norm,
                               const std::vector<std::uint64_t>& factor, std::uint8_t* pos,
                               std::uint64_t& idx_out) const {
    const int n = num_;
    if (n < 2 || n > kMaxPieces) {
        return false;
    }
    if (enc_type_ < 3) {
        if ((pos[0] & 0x04U) != 0) {
            for (int i = 0; i < n; ++i) {
                pos[i] = static_cast<std::uint8_t>(pos[i] ^ 0x07U);
            }
        }
        if ((pos[0] & 0x20U) != 0) {
            for (int i = 0; i < n; ++i) {
                pos[i] = static_cast<std::uint8_t>(pos[i] ^ 0x38U);
            }
        }
        int first_off = 0;
        while (first_off < n && offdiag(static_cast<Square>(pos[first_off])) == 0) {
            ++first_off;
        }
        const int limit = enc_type_ == 0 ? 3 : 2;
        if (first_off < limit && first_off < n &&
            offdiag(static_cast<Square>(pos[first_off])) > 0) {
            for (int i = 0; i < n; ++i) {
                pos[i] = static_cast<std::uint8_t>(flipdiag(static_cast<Square>(pos[i])));
            }
        }
    }
    std::uint64_t idx = 0;
    int i = 0;
    if (enc_type_ == 0) {
        if (n < 3) {
            return false;
        }
        const int i1 = pos[1] > pos[0] ? 1 : 0;
        const int j2 = (pos[2] > pos[0] ? 1 : 0) + (pos[2] > pos[1] ? 1 : 0);
        if (offdiag(pos[0]) != 0) {
            idx = static_cast<std::uint64_t>(kTriangle[pos[0]]) * 63ULL * 62ULL +
                  static_cast<std::uint64_t>(static_cast<int>(pos[1]) - i1) * 62ULL +
                  static_cast<std::uint64_t>(static_cast<int>(pos[2]) - j2);
        } else if (offdiag(pos[1]) != 0) {
            idx = 6ULL * 63ULL * 62ULL + static_cast<std::uint64_t>(kDiag[pos[0]]) * 28ULL * 62ULL +
                  static_cast<std::uint64_t>(kLower[pos[1]]) * 62ULL +
                  static_cast<std::uint64_t>(static_cast<int>(pos[2]) - j2);
        } else if (offdiag(pos[2]) != 0) {
            idx = 6ULL * 63ULL * 62ULL + 4ULL * 28ULL * 62ULL +
                  static_cast<std::uint64_t>(kDiag[pos[0]]) * 7ULL * 28ULL +
                  static_cast<std::uint64_t>(static_cast<int>(kDiag[pos[1]]) - i1) * 28ULL +
                  static_cast<std::uint64_t>(kLower[pos[2]]);
        } else {
            idx = 6ULL * 63ULL * 62ULL + 4ULL * 28ULL * 62ULL + 4ULL * 7ULL * 28ULL +
                  static_cast<std::uint64_t>(kDiag[pos[0]]) * 7ULL * 6ULL +
                  static_cast<std::uint64_t>(static_cast<int>(kDiag[pos[1]]) - i1) * 6ULL +
                  static_cast<std::uint64_t>(static_cast<int>(kDiag[pos[2]]) - j2);
        }
        i = 3;
    } else if (enc_type_ == 2) {
        if (n < 2) {
            return false;
        }
        const int kk = static_cast<int>(kKkIdx[kTriangle[pos[0]]][pos[1]]);
        if (kk < 0) {
            return false;
        }
        idx = static_cast<std::uint64_t>(kk);
        i = 2;
    } else {
        return false;
    }
    if (factor.empty() || factor[0] == 0) {
        return false;
    }
    idx *= factor[0];
    while (i < n) {
        if (static_cast<std::size_t>(i) >= norm.size()) {
            return false;
        }
        const int t = static_cast<int>(norm[static_cast<std::size_t>(i)]);
        if (t <= 0 || i + t > n) {
            return false;
        }
        std::sort(pos + i, pos + i + t);
        std::uint64_t s = 0;
        for (int m = i; m < i + t; ++m) {
            const int p = static_cast<int>(pos[m]);
            int j = 0;
            for (int l = 0; l < i; ++l) {
                j += p > static_cast<int>(pos[l]) ? 1 : 0;
            }
            s += binom(p - j, m - i + 1);
        }
        if (static_cast<std::size_t>(i) >= factor.size()) {
            return false;
        }
        idx += s * factor[static_cast<std::size_t>(i)];
        i += t;
    }
    idx_out = idx;
    return true;
}

bool SyzygyTable::encode_pawn(const std::vector<std::uint8_t>& norm,
                              const std::vector<std::uint64_t>& factor, std::uint8_t* pos,
                              std::uint64_t& idx) const {
    const int n = num_;
    if (n < 2 || n > kMaxPieces || pawns_[0] < 1 || pawns_[0] > n) {
        return false;
    }
    if ((pos[0] & 0x04U) != 0) {
        for (int i = 0; i < n; ++i) {
            pos[i] = static_cast<std::uint8_t>(pos[i] ^ 0x07U);
        }
    }
    for (int i = 1; i < pawns_[0]; ++i) {
        for (int j = i + 1; j < pawns_[0]; ++j) {
            if (kPtwist[pos[i]] < kPtwist[pos[j]]) {
                std::swap(pos[i], pos[j]);
            }
        }
    }
    const int t = pawns_[0] - 1;
    const auto& tabs = syzygy_tables();
    if (t < 0 || t >= 5) {
        return false;
    }
    idx = static_cast<std::uint64_t>(tabs.pawn_idx[t][kFlap[pos[0]]]);
    for (int i = t; i >= 1; --i) {
        idx += binom(static_cast<int>(kPtwist[pos[i]]), t - i + 1);
    }
    if (factor.empty() || factor[0] == 0) {
        return false;
    }
    idx *= factor[0];
    int i = pawns_[0];
    int t2 = i + pawns_[1];
    if (t2 > i) {
        std::sort(pos + i, pos + t2);
        std::uint64_t s = 0;
        for (int m = i; m < t2; ++m) {
            const int p = static_cast<int>(pos[m]);
            int j = 0;
            for (int k = 0; k < i; ++k) {
                j += p > static_cast<int>(pos[k]) ? 1 : 0;
            }
            s += binom(p - j - 8, m - i + 1);
        }
        if (static_cast<std::size_t>(i) >= factor.size()) {
            return false;
        }
        idx += s * factor[static_cast<std::size_t>(i)];
        i = t2;
    }
    while (i < n) {
        if (static_cast<std::size_t>(i) >= norm.size()) {
            return false;
        }
        const int t3 = static_cast<int>(norm[static_cast<std::size_t>(i)]);
        if (t3 <= 0 || i + t3 > n) {
            return false;
        }
        std::sort(pos + i, pos + i + t3);
        std::uint64_t s = 0;
        for (int m = i; m < i + t3; ++m) {
            const int p = static_cast<int>(pos[m]);
            int j = 0;
            for (int k = 0; k < i; ++k) {
                j += p > static_cast<int>(pos[k]) ? 1 : 0;
            }
            s += binom(p - j, m - i + 1);
        }
        if (static_cast<std::size_t>(i) >= factor.size()) {
            return false;
        }
        idx += s * factor[static_cast<std::size_t>(i)];
        i += t3;
    }
    return true;
}

bool SyzygyTable::decompress(const std::vector<std::uint8_t>& d, const PairsData& pd,
                             std::uint64_t idx, bool is_dtz, int& result) const {
    if (pd.idxbits == 0) {
        result = pd.min_len;
        return true;
    }
    if (pd.idxbits < 1 || pd.idxbits > 30 || pd.min_len > pd.max_len) {
        return false;
    }
    const std::uint64_t mainidx = idx >> static_cast<unsigned>(pd.idxbits);
    if (mainidx >= pd.num_indices) {
        return false;
    }
    const std::uint64_t low_mask = (1ULL << static_cast<unsigned>(pd.idxbits)) - 1ULL;
    std::int64_t litidx = static_cast<std::int64_t>(idx & low_mask) -
                          (static_cast<std::int64_t>(1) << static_cast<unsigned>(pd.idxbits - 1));
    const std::size_t index_pos = pd.indextable + 6 * static_cast<std::size_t>(mainidx);
    std::uint32_t block = 0;
    std::uint32_t idx_offset = 0;
    if (!read_u32(d, index_pos, block) || !read_u16(d, index_pos + 4, idx_offset)) {
        return false;
    }
    litidx += static_cast<std::int64_t>(idx_offset);
    if (litidx < 0) {
        while (litidx < 0) {
            if (block == 0 || block > pd.num_blocks) {
                return false;
            }
            --block;
            int size_entry = 0;
            if (!read_u16_int(d, pd.sizetable + 2 * static_cast<std::size_t>(block), size_entry)) {
                return false;
            }
            litidx += static_cast<std::int64_t>(size_entry) + 1;
        }
    } else {
        while (true) {
            if (block >= pd.num_blocks) {
                return false;
            }
            int size_entry = 0;
            if (!read_u16_int(d, pd.sizetable + 2 * static_cast<std::size_t>(block), size_entry)) {
                return false;
            }
            if (litidx <= size_entry) {
                break;
            }
            litidx -= static_cast<std::int64_t>(size_entry) + 1;
            ++block;
        }
    }
    const std::uint64_t block_offset = static_cast<std::uint64_t>(block)
                                       << static_cast<unsigned>(pd.blocksize);
    if (pd.data > d.size() || block_offset > static_cast<std::uint64_t>(d.size() - pd.data)) {
        return false;
    }
    std::size_t ptr = pd.data + static_cast<std::size_t>(block_offset);
    std::uint64_t code = 0;
    if (!read_u64_be(d, ptr, code)) {
        return false;
    }
    ptr += 8;
    int bitcnt = 0;
    std::uint32_t sym = 0;
    const int h = pd.max_len - pd.min_len + 1;
    int iterations = 0;
    while (true) {
        if (++iterations > kMaxDecompressIters) {
            return false;
        }
        int l = pd.min_len;
        while (true) {
            if (l > pd.max_len) {
                return false;
            }
            const std::size_t bi = static_cast<std::size_t>(l - pd.min_len);
            if (bi >= pd.base.size() || bi >= static_cast<std::size_t>(h)) {
                return false;
            }
            const BaseValue& bv = pd.base[bi];
            if (!(bv.overflow || code < bv.lo)) {
                break;
            }
            ++l;
        }
        const std::size_t bi = static_cast<std::size_t>(l - pd.min_len);
        std::uint32_t sym_base = 0;
        const std::size_t sym_pos = pd.offset + 2 * static_cast<std::size_t>(l - pd.min_len);
        if (!read_u16(d, sym_pos, sym_base)) {
            return false;
        }
        const std::uint64_t delta = code - pd.base[bi].lo;
        const int shift = 64 - l;
        const std::uint64_t delta_shift =
            shift >= 64 ? 0ULL : (shift < 0 ? 0ULL : (delta >> static_cast<unsigned>(shift)));
        const std::uint64_t sym64 = static_cast<std::uint64_t>(sym_base) + delta_shift;
        if (sym64 >= pd.num_syms) {
            return false;
        }
        sym = static_cast<std::uint32_t>(sym64);
        if (sym >= pd.symlen.size()) {
            return false;
        }
        const std::uint64_t symlen = pd.symlen[sym];
        if (static_cast<std::uint64_t>(litidx) < symlen + 1ULL) {
            break;
        }
        litidx -= static_cast<std::int64_t>(symlen + 1ULL);
        if (l >= 64) {
            code = 0;
        } else {
            code <<= static_cast<unsigned>(l);
        }
        bitcnt += l;
        if (bitcnt >= 32) {
            bitcnt -= 32;
            std::uint32_t next = 0;
            if (!read_u32_be(d, ptr, next)) {
                return false;
            }
            ptr += 4;
            if (bitcnt < 64) {
                code |= static_cast<std::uint64_t>(next) << static_cast<unsigned>(bitcnt);
            }
        }
    }
    int pattern_iters = 0;
    while (sym < pd.symlen.size() && pd.symlen[sym] != 0) {
        if (++pattern_iters > kMaxDecompressIters) {
            return false;
        }
        const std::size_t w = pd.sympat + 3 * static_cast<std::size_t>(sym);
        const std::uint8_t* tp = nullptr;
        if (!read_bytes(d, w, 3, tp)) {
            return false;
        }
        const std::uint32_t s1 =
            (static_cast<std::uint32_t>(tp[1] & 0x0fU) << 8) | static_cast<std::uint32_t>(tp[0]);
        const std::uint32_t s2 =
            (static_cast<std::uint32_t>(tp[2]) << 4) | static_cast<std::uint32_t>(tp[1] >> 4);
        if (s1 >= pd.num_syms || s2 >= pd.num_syms || s1 >= pd.symlen.size() ||
            s2 >= pd.symlen.size()) {
            return false;
        }
        if (static_cast<std::uint64_t>(litidx) < static_cast<std::uint64_t>(pd.symlen[s1]) + 1ULL) {
            sym = s1;
        } else {
            litidx -= static_cast<std::int64_t>(pd.symlen[s1]) + 1;
            sym = s2;
        }
    }
    const std::size_t w = pd.sympat + 3 * static_cast<std::size_t>(sym);
    const std::uint8_t* tp = nullptr;
    if (!read_bytes(d, w, is_dtz ? 2 : 1, tp)) {
        return false;
    }
    if (is_dtz) {
        result = (static_cast<int>(tp[1] & 0x0fU) << 8) | static_cast<int>(tp[0]);
    } else {
        result = static_cast<int>(tp[0]);
    }
    return true;
}

bool SyzygyTable::apply_dtz_map(const std::vector<std::uint8_t>& d, std::uint8_t flags,
                                std::size_t map_base, const std::uint32_t* map_idx, int wdl,
                                int res, int& out) const {
    constexpr int kMap[5] = {1, 3, 0, 2, 0};
    constexpr std::uint8_t kPaFlags[5] = {8, 0, 0, 0, 4};
    if (wdl < -2 || wdl > 2) {
        return false;
    }
    int value = res;
    if ((flags & 2U) != 0) {
        const int entry = kMap[static_cast<std::size_t>(wdl + 2)];
        if (entry < 0 || entry > 3) {
            return false;
        }
        if ((flags & 16U) == 0) {
            const std::size_t pos = map_base + map_idx[entry] + static_cast<std::size_t>(res);
            std::uint8_t byte = 0;
            if (!read_u8(d, pos, byte)) {
                return false;
            }
            value = static_cast<int>(byte);
        } else {
            const std::size_t pos = map_base + 2ULL * (static_cast<std::size_t>(map_idx[entry]) +
                                                       static_cast<std::size_t>(res));
            std::uint32_t word = 0;
            if (!read_u16(d, pos, word)) {
                return false;
            }
            value = static_cast<int>(word);
        }
    }
    if ((flags & kPaFlags[static_cast<std::size_t>(wdl + 2)]) == 0 || (wdl % 2 != 0)) {
        value *= 2;
    }
    out = value;
    return true;
}

bool SyzygyTable::probe_wdl_table(const Position& pos, int& wdl) const {
    const std::string board_key = material_key(pos);
    const Orientation orient = orientation(pos, board_key);
    std::uint8_t p[kMaxPieces] = {};
    int i = 0;
    int raw = 0;
    if (!has_pawns_) {
        const PieceGroup& g = wdl_groups_[orient.bside];
        if (g.pieces.empty() || g.norm.empty() || g.factor.empty()) {
            return false;
        }
        while (i < num_) {
            if (static_cast<std::size_t>(i) >= g.pieces.size()) {
                return false;
            }
            if (!gather_piece(pos, static_cast<int>(g.pieces[static_cast<std::size_t>(i)]),
                              orient.mirror, p, i)) {
                return false;
            }
        }
        if (i != num_) {
            return false;
        }
        std::uint64_t idx = 0;
        if (!encode_piece(g.norm, g.factor, p, idx)) {
            return false;
        }
        if (!decompress(data_, wdl_precomp_[orient.bside], idx, false, raw)) {
            return false;
        }
    } else {
        if (wdl_files_[0].groups[0].pieces.empty()) {
            return false;
        }
        const int primary_code = static_cast<int>(wdl_files_[0].groups[0].pieces[0]);
        if (!gather_piece(pos, primary_code, orient.mirror, p, i) || i != pawns_[0]) {
            return false;
        }
        const int f = pawn_file(p);
        if (f < 0 || f >= num_files_ || f >= 4) {
            return false;
        }
        const PieceGroup& g = wdl_files_[f].groups[orient.bside];
        if (g.pieces.empty()) {
            return false;
        }
        while (i < num_) {
            if (static_cast<std::size_t>(i) >= g.pieces.size()) {
                return false;
            }
            if (!gather_piece(pos, static_cast<int>(g.pieces[static_cast<std::size_t>(i)]),
                              orient.mirror, p, i)) {
                return false;
            }
        }
        if (i != num_) {
            return false;
        }
        std::uint64_t idx = 0;
        if (!encode_pawn(g.norm, g.factor, p, idx)) {
            return false;
        }
        if (!decompress(data_, wdl_files_[f].precomp[orient.bside], idx, false, raw)) {
            return false;
        }
    }
    if (raw < 0 || raw > 4) {
        return false;
    }
    wdl = raw - 2;
    return true;
}

bool SyzygyTable::probe_dtz_table(const Position& pos, int wdl, int& dtz, DtzStatus& status) const {
    const std::string board_key = material_key(pos);
    const Orientation orient = orientation(pos, board_key);
    std::uint8_t p[kMaxPieces] = {};
    int i = 0;
    int raw = 0;
    int mapped = 0;
    if (!has_pawns_) {
        if (!symmetric_ && ((dtz_flags_ & 1U) != static_cast<std::uint8_t>(orient.bside))) {
            dtz = 0;
            status = DtzStatus::ChangeStm;
            return true;
        }
        const PieceGroup& g = dtz_group_;
        if (g.pieces.empty()) {
            return false;
        }
        while (i < num_) {
            if (static_cast<std::size_t>(i) >= g.pieces.size()) {
                return false;
            }
            if (!gather_piece(pos, static_cast<int>(g.pieces[static_cast<std::size_t>(i)]),
                              orient.mirror, p, i)) {
                return false;
            }
        }
        if (i != num_) {
            return false;
        }
        std::uint64_t idx = 0;
        if (!encode_piece(g.norm, g.factor, p, idx)) {
            return false;
        }
        if (!decompress(data_, dtz_precomp_, idx, true, raw)) {
            return false;
        }
        if (!apply_dtz_map(data_, dtz_flags_, dtz_p_map_, dtz_map_idx_, wdl, raw, mapped)) {
            return false;
        }
    } else {
        if (dtz_files_[0].group.pieces.empty()) {
            return false;
        }
        const int primary_code = static_cast<int>(dtz_files_[0].group.pieces[0]);
        if (!gather_piece(pos, primary_code, orient.mirror, p, i) || i != pawns_[0]) {
            return false;
        }
        const int f = pawn_file(p);
        if (f < 0 || f >= num_files_ || f >= 4) {
            return false;
        }
        if (!symmetric_ &&
            ((dtz_files_[f].flags & 1U) != static_cast<std::uint8_t>(orient.bside))) {
            dtz = 0;
            status = DtzStatus::ChangeStm;
            return true;
        }
        const PieceGroup& g = dtz_files_[f].group;
        while (i < num_) {
            if (static_cast<std::size_t>(i) >= g.pieces.size()) {
                return false;
            }
            if (!gather_piece(pos, static_cast<int>(g.pieces[static_cast<std::size_t>(i)]),
                              orient.mirror, p, i)) {
                return false;
            }
        }
        if (i != num_) {
            return false;
        }
        std::uint64_t idx = 0;
        if (!encode_pawn(g.norm, g.factor, p, idx)) {
            return false;
        }
        if (!decompress(data_, dtz_files_[f].precomp, idx, true, raw)) {
            return false;
        }
        if (!apply_dtz_map(data_, dtz_files_[f].flags, dtz_p_map_, dtz_files_[f].map_idx, wdl, raw,
                           mapped)) {
            return false;
        }
    }
    dtz = mapped;
    status = DtzStatus::Ok;
    return true;
}

} // namespace

struct SyzygyTablebase::Impl {
    std::vector<std::unique_ptr<SyzygyTable>> tables;
    std::unordered_map<std::string, SyzygyTable*> wdl_tables;
    std::unordered_map<std::string, SyzygyTable*> dtz_tables;
    int wdl_count = 0;
    int dtz_count = 0;

    void clear() {
        tables.clear();
        wdl_tables.clear();
        dtz_tables.clear();
        wdl_count = 0;
        dtz_count = 0;
    }

    bool probe_wdl_table(Position& pos, int& wdl) const {
        if (popcount(pos.occupied()) == 2) {
            wdl = 0;
            return true;
        }
        const std::string key = material_key(pos);
        const auto it = wdl_tables.find(key);
        if (it == wdl_tables.end()) {
            return false;
        }
        SyzygyTable* table = it->second;
        if (!table->ensure_loaded()) {
            return false;
        }
        return table->probe_wdl_table(pos, wdl);
    }

    bool probe_ab(Position& pos, int alpha, int beta, int& value, int& success) const {
        MoveList list;
        generate_pseudo_legal(pos, list);
        for (int idx = 0; idx < list.size; ++idx) {
            const Move m = list.moves[idx];
            if (pos.piece_on(to_sq(m)) == NO_PIECE) {
                continue;
            }
            pos.make_move(m);
            if (!mover_king_safe_after_move(pos)) {
                pos.unmake_move(m);
                continue;
            }
            int child_value = 0;
            int child_success = 0;
            const bool ok = probe_ab(pos, -beta, -alpha, child_value, child_success);
            pos.unmake_move(m);
            if (!ok) {
                return false;
            }
            const int v = -child_value;
            if (v > alpha) {
                if (v >= beta) {
                    value = v;
                    success = 2;
                    return true;
                }
                alpha = v;
            }
        }
        int table_value = 0;
        if (!probe_wdl_table(pos, table_value)) {
            return false;
        }
        if (alpha >= table_value) {
            value = alpha;
            success = 1 + (alpha > 0 ? 1 : 0);
        } else {
            value = table_value;
            success = 1;
        }
        return true;
    }

    bool all_legal_moves_are_ep(Position& pos) const {
        MoveList list;
        generate_pseudo_legal(pos, list);
        for (int idx = 0; idx < list.size; ++idx) {
            const Move m = list.moves[idx];
            pos.make_move(m);
            const bool legal = mover_king_safe_after_move(pos);
            pos.unmake_move(m);
            if (legal && move_flag(m) != EN_PASSANT) {
                return false;
            }
        }
        return true;
    }

    bool probe_wdl(Position& pos, int& wdl) const {
        if (pos.castling_rights() != 0) {
            return false;
        }
        int v = 0;
        int success = 0;
        if (!probe_ab(pos, -2, 2, v, success)) {
            return false;
        }
        if (pos.ep_square() == NO_SQUARE || !pos.ep_is_capturable()) {
            wdl = v;
            return true;
        }
        int v1 = -3;
        MoveList list;
        generate_pseudo_legal(pos, list);
        for (int idx = 0; idx < list.size; ++idx) {
            const Move m = list.moves[idx];
            if (move_flag(m) != EN_PASSANT) {
                continue;
            }
            pos.make_move(m);
            if (!mover_king_safe_after_move(pos)) {
                pos.unmake_move(m);
                continue;
            }
            int child_value = 0;
            int child_success = 0;
            const bool ok = probe_ab(pos, -2, 2, child_value, child_success);
            pos.unmake_move(m);
            if (!ok) {
                return false;
            }
            const int v0 = -child_value;
            if (v0 > v1) {
                v1 = v0;
            }
        }
        if (v1 > -3) {
            if (v1 >= v) {
                v = v1;
            } else if (v == 0) {
                if (all_legal_moves_are_ep(pos)) {
                    v = v1;
                }
            }
        }
        wdl = v;
        return true;
    }

    bool probe_dtz_table(Position& pos, int wdl, int& dtz, SyzygyTable::DtzStatus& status) const {
        if (popcount(pos.occupied()) == 2) {
            dtz = 0;
            status = SyzygyTable::DtzStatus::Ok;
            return true;
        }
        const std::string key = material_key(pos);
        const auto it = dtz_tables.find(key);
        if (it == dtz_tables.end()) {
            return false;
        }
        SyzygyTable* table = it->second;
        if (!table->ensure_loaded()) {
            return false;
        }
        return table->probe_dtz_table(pos, wdl, dtz, status);
    }

    bool probe_dtz_no_ep(Position& pos, int& out) const {
        int wdl = 0;
        int success = 0;
        if (!probe_ab(pos, -2, 2, wdl, success)) {
            return false;
        }
        if (wdl == 0) {
            out = 0;
            return true;
        }
        const Color us = pos.side_to_move();
        if (success == 2 || (pos.pieces(us) & ~pos.pieces(PAWN)) == 0) {
            out = dtz_before_zeroing(wdl);
            return true;
        }
        if (wdl > 0) {
            if (success == 3) {
                out = wdl == 2 ? 2 : 102;
                return true;
            }
            MoveList list;
            generate_pseudo_legal(pos, list);
            for (int idx = 0; idx < list.size; ++idx) {
                const Move m = list.moves[idx];
                const Piece pc = pos.piece_on(from_sq(m));
                if (pc == NO_PIECE || type_of(pc) != PAWN) {
                    continue;
                }
                if (move_flag(m) == EN_PASSANT || pos.piece_on(to_sq(m)) != NO_PIECE) {
                    continue;
                }
                pos.make_move(m);
                if (!mover_king_safe_after_move(pos)) {
                    pos.unmake_move(m);
                    continue;
                }
                int child_wdl = 0;
                const bool ok = probe_wdl(pos, child_wdl);
                pos.unmake_move(m);
                if (!ok) {
                    return false;
                }
                const int v = -child_wdl;
                if (v == wdl) {
                    out = v == 2 ? 1 : 101;
                    return true;
                }
            }
            int raw_dtz = 0;
            SyzygyTable::DtzStatus status = SyzygyTable::DtzStatus::Ok;
            if (!probe_dtz_table(pos, wdl, raw_dtz, status)) {
                return false;
            }
            if (status == SyzygyTable::DtzStatus::Ok) {
                out = dtz_before_zeroing(wdl) + (wdl > 0 ? raw_dtz : -raw_dtz);
                return true;
            }
            int best = 0xffff;
            generate_pseudo_legal(pos, list);
            for (int idx = 0; idx < list.size; ++idx) {
                const Move m = list.moves[idx];
                const Piece pc = pos.piece_on(from_sq(m));
                if (pc == NO_PIECE || type_of(pc) == PAWN || pos.piece_on(to_sq(m)) != NO_PIECE) {
                    continue;
                }
                pos.make_move(m);
                if (!mover_king_safe_after_move(pos)) {
                    pos.unmake_move(m);
                    continue;
                }
                int child_dtz = 0;
                const bool ok = probe_dtz(pos, child_dtz);
                const bool child_mate = ok && pos.in_check() && !has_legal_move_pos(pos);
                pos.unmake_move(m);
                if (!ok) {
                    return false;
                }
                const int v = -child_dtz;
                if (v == 1 && child_mate) {
                    best = 1;
                } else if (v > 0 && v + 1 < best) {
                    best = v + 1;
                }
            }
            out = best;
            return true;
        }
        int best = -1;
        MoveList list;
        generate_pseudo_legal(pos, list);
        for (int idx = 0; idx < list.size; ++idx) {
            const Move m = list.moves[idx];
            pos.make_move(m);
            if (!mover_king_safe_after_move(pos)) {
                pos.unmake_move(m);
                continue;
            }
            int v = 0;
            if (pos.rule50() == 0) {
                if (wdl == -2) {
                    v = -1;
                } else {
                    int vp = 0;
                    int succ = 0;
                    const bool ok = probe_ab(pos, 1, 2, vp, succ);
                    if (!ok) {
                        pos.unmake_move(m);
                        return false;
                    }
                    v = vp == 2 ? 0 : -101;
                }
            } else {
                int child_dtz = 0;
                const bool ok = probe_dtz(pos, child_dtz);
                if (!ok) {
                    pos.unmake_move(m);
                    return false;
                }
                v = -child_dtz - 1;
            }
            pos.unmake_move(m);
            if (v < best) {
                best = v;
            }
        }
        out = best;
        return true;
    }

    bool probe_dtz(Position& pos, int& dtz) const {
        if (pos.castling_rights() != 0) {
            return false;
        }
        int v = 0;
        if (!probe_dtz_no_ep(pos, v)) {
            return false;
        }
        if (pos.ep_square() == NO_SQUARE || !pos.ep_is_capturable()) {
            dtz = v;
            return true;
        }
        int v1 = -3;
        MoveList list;
        generate_pseudo_legal(pos, list);
        for (int idx = 0; idx < list.size; ++idx) {
            const Move m = list.moves[idx];
            if (move_flag(m) != EN_PASSANT) {
                continue;
            }
            pos.make_move(m);
            if (!mover_king_safe_after_move(pos)) {
                pos.unmake_move(m);
                continue;
            }
            int child_value = 0;
            int child_success = 0;
            const bool ok = probe_ab(pos, -2, 2, child_value, child_success);
            pos.unmake_move(m);
            if (!ok) {
                return false;
            }
            const int v0 = -child_value;
            if (v0 > v1) {
                v1 = v0;
            }
        }
        if (v1 > -3) {
            constexpr int kWdlToDtz[5] = {-1, -101, 0, 101, 1};
            if (v1 < -2 || v1 > 2) {
                return false;
            }
            const int mapped = kWdlToDtz[static_cast<std::size_t>(v1 + 2)];
            if (v < -100) {
                if (mapped >= 0) {
                    v = mapped;
                }
            } else if (v < 0) {
                if (mapped >= 0 || mapped < -100) {
                    v = mapped;
                }
            } else if (v > 100) {
                if (mapped > 0) {
                    v = mapped;
                }
            } else if (v > 0) {
                if (mapped == 1) {
                    v = mapped;
                }
            } else if (mapped >= 0) {
                v = mapped;
            } else if (all_legal_moves_are_ep(pos)) {
                v = mapped;
            }
        }
        dtz = v;
        return true;
    }

    void add_directory(const std::string& dir_path, SyzygyTablebase::LoadStats& stats) {
        namespace fs = std::filesystem;
        std::error_code ec;
        fs::directory_iterator it(fs::path(dir_path), fs::directory_options::skip_permission_denied,
                                  ec);
        if (ec) {
            return;
        }
        const fs::directory_iterator end;
        while (!ec && it != end) {
            const fs::directory_entry& entry = *it;
            std::error_code entry_ec;
            const bool is_regular = entry.is_regular_file(entry_ec);
            if (is_regular && !entry_ec) {
                const std::string filename = entry.path().filename().string();
                bool is_wdl = false;
                bool recognized = false;
                if (filename.ends_with(".rtbw")) {
                    is_wdl = true;
                    recognized = true;
                } else if (filename.ends_with(".rtbz")) {
                    is_wdl = false;
                    recognized = true;
                }
                if (recognized) {
                    const std::string tablename = filename.substr(0, filename.size() - 5);
                    const std::string path = entry.path().string();
                    if (!valid_file_header(path, is_wdl)) {
                        ++stats.skipped;
                    } else {
                        auto table = std::make_unique<SyzygyTable>(path, tablename, is_wdl);
                        if (!table->valid()) {
                            ++stats.skipped;
                        } else {
                            auto& map = is_wdl ? wdl_tables : dtz_tables;
                            if (map.find(table->key()) != map.end() ||
                                map.find(table->mirrored_key()) != map.end()) {
                                ++stats.skipped;
                            } else {
                                SyzygyTable* raw = table.get();
                                tables.push_back(std::move(table));
                                map.emplace(raw->key(), raw);
                                if (raw->mirrored_key() != raw->key()) {
                                    map.emplace(raw->mirrored_key(), raw);
                                }
                                if (is_wdl) {
                                    ++wdl_count;
                                    ++stats.wdl;
                                } else {
                                    ++dtz_count;
                                    ++stats.dtz;
                                }
                            }
                        }
                    }
                }
            }
            it.increment(ec);
        }
    }

    static bool valid_file_header(const std::string& path, bool is_wdl) {
        std::ifstream in(path, std::ios::binary);
        if (!in) {
            return false;
        }
        in.seekg(0, std::ios::end);
        const std::streamoff sz = in.tellg();
        if (sz < 5 || (static_cast<std::uint64_t>(sz) % 64ULL) != 16ULL) {
            return false;
        }
        in.seekg(0, std::ios::beg);
        std::uint8_t magic[4] = {};
        if (!in.read(reinterpret_cast<char*>(magic), 4)) {
            return false;
        }
        constexpr std::uint8_t kWdlMagic[4] = {0x71, 0xe8, 0x23, 0x5d};
        constexpr std::uint8_t kDtzMagic[4] = {0xd7, 0x66, 0x0c, 0xa5};
        const std::uint8_t* expected = is_wdl ? kWdlMagic : kDtzMagic;
        for (int i = 0; i < 4; ++i) {
            if (magic[static_cast<std::size_t>(i)] != expected[i]) {
                return false;
            }
        }
        return true;
    }
};

// Статические методы с загрузкой путей объявлены до Impl::valid_file_header
// внутри Impl (см. выше).

SyzygyTablebase::SyzygyTablebase() : impl_(std::make_unique<Impl>()) {}
SyzygyTablebase::~SyzygyTablebase() = default;
SyzygyTablebase::SyzygyTablebase(SyzygyTablebase&&) noexcept = default;
SyzygyTablebase& SyzygyTablebase::operator=(SyzygyTablebase&&) noexcept = default;

void SyzygyTablebase::clear() {
    if (impl_) {
        impl_->clear();
    }
}

SyzygyTablebase::LoadStats SyzygyTablebase::load(std::string_view paths) {
    LoadStats stats;
    impl_->clear();
    if (paths.empty()) {
        return stats;
    }
#ifdef _WIN32
    constexpr char kSeparator = ';';
#else
    constexpr char kSeparator = ':';
#endif
    std::size_t start = 0;
    while (start <= paths.size()) {
        const std::size_t end = paths.find(kSeparator, start);
        const std::size_t stop = end == std::string_view::npos ? paths.size() : end;
        if (stop > start) {
            impl_->add_directory(std::string(paths.substr(start, stop - start)), stats);
        }
        if (end == std::string_view::npos) {
            break;
        }
        start = end + 1;
    }
    return stats;
}

bool SyzygyTablebase::empty() const noexcept {
    return impl_->tables.empty();
}

int SyzygyTablebase::wdl_table_count() const noexcept {
    return impl_->wdl_count;
}

int SyzygyTablebase::dtz_table_count() const noexcept {
    return impl_->dtz_count;
}

bool classify_syzygy_wdl(int raw_wdl, int rule50, bool fifty_move_rule, int dtz, bool has_dtz,
                         int& outcome) {
    outcome = 0;
    if (raw_wdl < -2 || raw_wdl > 2) {
        return false;
    }
    if (raw_wdl == 0) {
        outcome = 0;
        return true;
    }
    if (!fifty_move_rule) {
        outcome = raw_wdl > 0 ? 1 : -1;
        return true;
    }
    if (std::abs(raw_wdl) == 1) {
        outcome = 0;
        return true;
    }
    if (rule50 == 0) {
        outcome = raw_wdl > 0 ? 1 : -1;
        return true;
    }
    if (!has_dtz || (raw_wdl > 0 && dtz <= 0) || (raw_wdl < 0 && dtz >= 0)) {
        return false;
    }
    const long long sum =
        static_cast<long long>(rule50) + static_cast<long long>(dtz > 0 ? dtz : -dtz);
    if (sum <= 99) {
        outcome = raw_wdl > 0 ? 1 : -1;
        return true;
    }
    if (sum >= 101) {
        outcome = 0;
        return true;
    }
    return false;
}

bool SyzygyTablebase::probe_wdl(Position& pos, int& wdl) const {
    return impl_->probe_wdl(pos, wdl);
}

bool SyzygyTablebase::probe_dtz(Position& pos, int& dtz) const {
    return impl_->probe_dtz(pos, dtz);
}

} // namespace pike
