// SPDX-License-Identifier: GPL-3.0-or-later
#include "bitboard.h"
#include "movegen.h"
#include "syzygy.h"
#include "types.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <limits>
#include <memory>
#include <string>
#include <string_view>
#include <unordered_map>
#include <utility>
#include <vector>

namespace pike {

namespace {

// Поддерживаемый объём: таблицы до 4 фигур (без пешек — только раскладка
// enc_type 0). Этого достаточно для фикстур KQvK/KRvK/KBvK/KNvK/KPvK/
// KBvKB/KNvKN; более крупные файлы пропускаются при загрузке.
constexpr int kSupportedPieces = 4;

// Весь файл читается в память. Ограничение защищает от исчерпания памяти и
// от арифметики по смещениям на гигантских/злонамеренных файлах.
constexpr std::uint64_t kMaxTableFileBytes = std::uint64_t{1} << 30; // 1 ГиБ

// Жёсткие пределы для декодирования данных из файла: любой цикл по данным
// таблицы завершается отказом, а не зависанием.
constexpr std::uint64_t kMaxBlockWalkSteps = std::uint64_t{1} << 16;
constexpr std::uint64_t kMaxDecodeSteps = std::uint64_t{1} << 16;
constexpr int kMaxProbeDepth = 128;

// Геометрия канонических индексов Syzygy (константы формата).
constexpr std::uint8_t kTriKey[64] = {
    6, 0, 1, 2, 2, 1, 0, 6, 0, 7, 3, 4, 4, 3, 7, 0, 1, 3, 8, 5, 5, 8, 3, 1, 2, 4, 5, 9, 9, 5, 4, 2,
    2, 4, 5, 9, 9, 5, 4, 2, 1, 3, 8, 5, 5, 8, 3, 1, 0, 7, 3, 4, 4, 3, 7, 0, 6, 0, 1, 2, 2, 1, 0, 6,
};

constexpr std::uint8_t kDiagKey[64] = {
    0, 0, 0, 0, 0, 0,  0,  8, 0, 1, 0, 0, 0,  0,  9, 0, 0, 0, 2, 0, 0,  10,
    0, 0, 0, 0, 0, 3,  11, 0, 0, 0, 0, 0, 0,  12, 4, 0, 0, 0, 0, 0, 13, 0,
    0, 5, 0, 0, 0, 14, 0,  0, 0, 0, 6, 0, 15, 0,  0, 0, 0, 0, 0, 7,
};

constexpr std::uint8_t kBelowDiagKey[64] = {
    28, 0,  1,  2,  3,  4,  5,  6,  0,  29, 7,  8,  9,  10, 11, 12, 1,  7,  30, 13, 14, 15,
    16, 17, 2,  8,  13, 31, 18, 19, 20, 21, 3,  9,  14, 18, 32, 22, 23, 24, 4,  10, 15, 19,
    22, 33, 25, 26, 5,  11, 16, 20, 23, 25, 34, 27, 6,  12, 17, 21, 24, 26, 27, 35,
};

constexpr std::uint8_t kPawnAdvance[64] = {
    0,  0,  0,  0, 0,  0,  0,  0,  0,  6,  12, 18, 18, 12, 6,  0,  1, 7, 13, 19, 19, 13,
    7,  1,  2,  8, 14, 20, 20, 14, 8,  2,  3,  9,  15, 21, 21, 15, 9, 3, 4,  10, 16, 22,
    22, 16, 10, 4, 5,  11, 17, 23, 23, 17, 11, 5,  0,  0,  0,  0,  0, 0, 0,  0,
};

constexpr std::uint8_t kPawnRankCode[64] = {
    0,  0,  0,  0,  0,  0,  0,  0,  47, 35, 23, 11, 10, 22, 34, 46, 45, 33, 21, 9,  8,  20,
    32, 44, 43, 31, 19, 7,  6,  18, 30, 42, 41, 29, 17, 5,  4,  16, 28, 40, 39, 27, 15, 3,
    2,  14, 26, 38, 37, 25, 13, 1,  0,  12, 24, 36, 0,  0,  0,  0,  0,  0,  0,  0,
};

constexpr std::uint8_t kPawnAdvanceSquare[24] = {
    8, 16, 24, 32, 40, 48, 9, 17, 25, 33, 41, 49, 10, 18, 26, 34, 42, 50, 11, 19, 27, 35, 43, 51,
};

constexpr std::uint8_t kPawnFileMirror[8] = {0, 1, 2, 3, 3, 2, 1, 0};

constexpr std::uint8_t kWdlMagicBytes[4] = {0x71, 0xe8, 0x23, 0x5d};
constexpr std::uint8_t kDtzMagicBytes[4] = {0xd7, 0x66, 0x0c, 0xa5};

std::uint64_t binomial(int n, int k) {
    if (n < 0 || k < 0 || k > n) {
        return 0;
    }
    if (k > n - k) {
        k = n - k;
    }
    std::uint64_t value = 1;
    for (int i = 1; i <= k; ++i) {
        value = value * static_cast<std::uint64_t>(n - k + i) / static_cast<std::uint64_t>(i);
    }
    return value;
}

int square_rank_minus_file(int sq) {
    return rank_of(sq) - file_of(sq);
}

int transpose_square(int sq) {
    return ((sq >> 3) | (sq << 3)) & 63;
}

// Сортировка среза из 2–4 клеток без std::sort: GCC 13 на -O3 ложно ругается
// -Warray-bounds на std::sort по маленькому std::array с runtime-границами.
void sort_square_slice(std::array<std::uint8_t, kSupportedPieces>& squares, int begin, int end) {
    for (int i = begin; i < end; ++i) {
        for (int j = i + 1; j < end; ++j) {
            const std::size_t left = static_cast<std::size_t>(i);
            const std::size_t right = static_cast<std::size_t>(j);
            if (squares[right] < squares[left]) {
                std::swap(squares[left], squares[right]);
            }
        }
    }
}

struct FormatData {
    int pawn_rank_offsets[5][24]{};
    std::uint64_t pawn_rank_sizes[5][4]{};

    FormatData() {
        for (int extra = 0; extra < 5; ++extra) {
            int slot = 0;
            for (int file = 0; file < 4; ++file) {
                int sum = 0;
                for (int rank_slot = 0; rank_slot < 6; ++rank_slot) {
                    pawn_rank_offsets[extra][slot] = sum;
                    if (extra == 0) {
                        ++sum;
                    } else {
                        const int code = static_cast<int>(kPawnRankCode[kPawnAdvanceSquare[slot]]);
                        sum += static_cast<int>(binomial(code, extra));
                    }
                    ++slot;
                }
                pawn_rank_sizes[extra][file] = static_cast<std::uint64_t>(sum);
            }
        }
    }
};

const FormatData& format_data() {
    static const FormatData data;
    return data;
}

// Безопасный доступ к прочитанному файлу без выхода за границы.
class ByteView {
  public:
    ByteView() = default;
    explicit ByteView(const std::vector<std::uint8_t>& bytes)
        : data_(bytes.data()), size_(bytes.size()) {}

    std::size_t size() const { return size_; }

    bool read_u8(std::size_t pos, std::uint8_t& out) const {
        if (pos >= size_) {
            return false;
        }
        out = data_[pos];
        return true;
    }

    bool read_u16(std::size_t pos, std::uint32_t& out) const {
        if (pos > size_ || size_ - pos < 2) {
            return false;
        }
        out = static_cast<std::uint32_t>(data_[pos]) |
              (static_cast<std::uint32_t>(data_[pos + 1]) << 8);
        return true;
    }

    bool read_u32(std::size_t pos, std::uint32_t& out) const {
        if (pos > size_ || size_ - pos < 4) {
            return false;
        }
        out = static_cast<std::uint32_t>(data_[pos]) |
              (static_cast<std::uint32_t>(data_[pos + 1]) << 8) |
              (static_cast<std::uint32_t>(data_[pos + 2]) << 16) |
              (static_cast<std::uint32_t>(data_[pos + 3]) << 24);
        return true;
    }

    bool slice(std::size_t pos, std::size_t count, const std::uint8_t*& out) const {
        if (pos > size_ || count > size_ - pos) {
            return false;
        }
        out = data_ + pos;
        return true;
    }

  private:
    const std::uint8_t* data_ = nullptr;
    std::size_t size_ = 0;
};

bool advance_pos(std::size_t& pos, std::uint64_t amount, std::size_t limit) {
    if (amount > static_cast<std::uint64_t>(limit)) {
        return false;
    }
    const std::size_t step = static_cast<std::size_t>(amount);
    if (pos > limit || step > limit - pos) {
        return false;
    }
    pos += step;
    return true;
}

bool align_even_pos(std::size_t& pos, std::size_t limit) {
    if (pos > limit) {
        return false;
    }
    if ((pos & 1U) != 0) {
        if (pos == limit) {
            return false;
        }
        ++pos;
    }
    return true;
}

bool align_64_pos(std::size_t& pos, std::size_t limit) {
    if (pos > limit) {
        return false;
    }
    const std::size_t aligned = (pos + 63U) & ~std::size_t(63U);
    if (aligned < pos || aligned > limit) {
        return false;
    }
    pos = aligned;
    return true;
}

bool is_valid_piece_code(std::uint8_t code) {
    const int type = static_cast<int>(code & 7U);
    return code <= 14 && type >= 1 && type <= 6;
}

int piece_order_index(char c) {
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

std::string sorted_side(std::string side) {
    std::sort(side.begin(), side.end(),
              [](char a, char b) { return piece_order_index(a) < piece_order_index(b); });
    return side;
}

std::string ordered_material_name(const std::string& left, const std::string& right, bool reverse) {
    const std::string w = sorted_side(left);
    const std::string b = sorted_side(right);
    std::vector<int> wb;
    std::vector<int> bb;
    wb.reserve(w.size());
    bb.reserve(b.size());
    for (char c : w) {
        wb.push_back(piece_order_index(c));
    }
    for (char c : b) {
        bb.push_back(piece_order_index(c));
    }
    bool swap_sides = false;
    if (w.size() != b.size()) {
        swap_sides = w.size() < b.size();
    } else {
        swap_sides = bb < wb;
    }
    if (reverse != swap_sides) {
        return b + "v" + w;
    }
    return w + "v" + b;
}

struct MaterialSpec {
    bool valid = false;
    bool pawnful = false;
    int piece_count = 0;
    int pawns[2] = {0, 0};
    std::string key;
    std::string reverse_key;
    bool symmetric = false;
};

MaterialSpec parse_material_name(const std::string& name) {
    MaterialSpec spec;
    const std::size_t vpos = name.find('v');
    if (vpos == std::string::npos || name.find('v', vpos + 1) != std::string::npos) {
        return spec;
    }
    const std::string left = name.substr(0, vpos);
    const std::string right = name.substr(vpos + 1);
    if (left.empty() || right.empty()) {
        return spec;
    }
    int left_kings = 0;
    int right_kings = 0;
    for (char c : left) {
        if (piece_order_index(c) < 0) {
            return spec;
        }
        left_kings += c == 'K' ? 1 : 0;
    }
    for (char c : right) {
        if (piece_order_index(c) < 0) {
            return spec;
        }
        right_kings += c == 'K' ? 1 : 0;
    }
    if (left_kings != 1 || right_kings != 1) {
        return spec;
    }
    const int total = static_cast<int>(left.size() + right.size());
    if (total < 3 || total > kSupportedPieces) {
        return spec;
    }
    spec.piece_count = total;
    spec.pawnful = name.find('P') != std::string::npos;
    if (spec.pawnful) {
        spec.pawns[0] = static_cast<int>(std::count(right.begin(), right.end(), 'P'));
        spec.pawns[1] = static_cast<int>(std::count(left.begin(), left.end(), 'P'));
        if (spec.pawns[1] > 0 && (spec.pawns[0] == 0 || spec.pawns[1] < spec.pawns[0])) {
            std::swap(spec.pawns[0], spec.pawns[1]);
        }
        if (spec.pawns[0] < 1 || spec.pawns[0] + spec.pawns[1] > total) {
            return spec;
        }
    } else {
        int distinct_slots = 0;
        for (char c : {'K', 'Q', 'R', 'B', 'N', 'P'}) {
            if (std::count(left.begin(), left.end(), c) == 1) {
                ++distinct_slots;
            }
            if (std::count(right.begin(), right.end(), c) == 1) {
                ++distinct_slots;
            }
        }
        // Раскладка enc_type 0 требует не менее трёх одиночных слотов.
        if (distinct_slots < 3) {
            return spec;
        }
    }
    spec.key = ordered_material_name(left, right, false);
    spec.reverse_key = ordered_material_name(left, right, true);
    if (spec.key.empty() || spec.reverse_key.empty()) {
        return spec;
    }
    spec.symmetric = spec.key == spec.reverse_key;
    spec.valid = true;
    return spec;
}

std::string position_material_key(const Position& pos) {
    std::string key;
    key.reserve(16);
    constexpr PieceType order[6] = {KING, QUEEN, ROOK, BISHOP, KNIGHT, PAWN};
    constexpr char letters[6] = {'K', 'Q', 'R', 'B', 'N', 'P'};
    for (int color_index = 0; color_index < 2; ++color_index) {
        if (color_index == 1) {
            key += 'v';
        }
        const Color color = color_index == 0 ? WHITE : BLACK;
        for (int i = 0; i < 6; ++i) {
            const int count = popcount(pos.pieces(color, order[i]));
            for (int j = 0; j < count; ++j) {
                key += letters[i];
            }
        }
    }
    return key;
}

std::string key_from_piece_codes(const std::vector<std::uint8_t>& codes, bool mirror) {
    constexpr char type_letters[7] = {'?', 'P', 'N', 'B', 'R', 'Q', 'K'};
    constexpr int type_order[6] = {6, 5, 4, 3, 2, 1};
    std::string key;
    key.reserve(codes.size() + 1);
    for (int side = 0; side < 2; ++side) {
        if (side == 1) {
            key += 'v';
        }
        const int wanted_color = side == 0 ? (mirror ? 1 : 0) : (mirror ? 0 : 1);
        for (int type : type_order) {
            for (std::uint8_t code : codes) {
                if (static_cast<int>(code & 7U) != type) {
                    continue;
                }
                if (static_cast<int>((code >> 3) & 1U) == wanted_color) {
                    key += type_letters[type];
                }
            }
        }
    }
    return key;
}

struct PieceLayout {
    std::vector<std::uint8_t> codes;
    std::vector<std::uint8_t> runs;
    std::vector<std::uint64_t> weights;
    std::uint64_t cells = 0;
};

struct ThresholdValue {
    std::uint64_t value = 0;
    bool overflow = false;
};

struct StreamLayout {
    std::size_t index_offset = 0;
    std::size_t size_offset = 0;
    std::size_t data_offset = 0;
    std::size_t rank_offsets_offset = 0;
    std::size_t pattern_offset = 0;
    std::size_t end_offset = 0;
    std::vector<std::uint32_t> spans;
    std::vector<ThresholdValue> thresholds;
    std::uint64_t cells = 0;
    std::uint64_t index_slots = 0;
    std::uint64_t block_total = 0;
    std::uint64_t real_blocks = 0;
    std::uint64_t index_bytes = 0;
    std::uint64_t size_bytes = 0;
    std::uint64_t data_bytes = 0;
    int block_width = 0;
    int index_width = 0;
    int min_bits = 0;
    int max_bits = 0;
    std::uint32_t symbol_total = 0;
    std::uint8_t flags = 0;
};

bool build_pawnless_layout(const std::vector<std::uint8_t>& codes, int order, PieceLayout& out) {
    const int n = static_cast<int>(codes.size());
    if (n < 3 || n > kSupportedPieces || order < 0 || order > 15) {
        return false;
    }
    out = PieceLayout{};
    out.codes = codes;
    out.runs.assign(static_cast<std::size_t>(n), 0);
    out.runs[0] = 3;
    int i = 3;
    while (i < n) {
        const int start = i;
        int run = 0;
        while (i < n &&
               codes[static_cast<std::size_t>(i)] == codes[static_cast<std::size_t>(start)]) {
            ++run;
            ++i;
        }
        if (run <= 0) {
            return false;
        }
        out.runs[static_cast<std::size_t>(start)] = static_cast<std::uint8_t>(run);
    }
    out.weights.assign(static_cast<std::size_t>(kSupportedPieces), 0);
    int remaining = 64 - static_cast<int>(out.runs[0]);
    std::uint64_t factor = 1;
    int cursor = static_cast<int>(out.runs[0]);
    int step = 0;
    while (cursor < n || step == order) {
        if (step == order) {
            out.weights[0] = factor;
            constexpr std::uint64_t kPivotFactor = std::uint64_t{31332};
            if (factor > std::numeric_limits<std::uint64_t>::max() / kPivotFactor) {
                return false;
            }
            factor *= kPivotFactor;
        } else {
            if (cursor >= n) {
                return false;
            }
            const int count = static_cast<int>(out.runs[static_cast<std::size_t>(cursor)]);
            if (count <= 0 || cursor + count > n) {
                return false;
            }
            out.weights[static_cast<std::size_t>(cursor)] = factor;
            const std::uint64_t sub = binomial(remaining, count);
            if (sub == 0 || factor > std::numeric_limits<std::uint64_t>::max() / sub) {
                return false;
            }
            factor *= sub;
            remaining -= count;
            cursor += count;
        }
        ++step;
        if (step > 32) {
            return false;
        }
    }
    out.cells = factor;
    return out.cells > 0 && out.weights[0] != 0;
}

bool build_pawn_layout(const std::vector<std::uint8_t>& codes, int order, int order2, int file,
                       int pawns0, int pawns1, PieceLayout& out) {
    const int n = static_cast<int>(codes.size());
    if (n < 2 || n > kSupportedPieces || pawns0 < 1 || pawns1 < 0 || pawns0 + pawns1 > n ||
        file < 0 || file > 3 || order < 0 || order > 15 || order2 < 0 || order2 > 15) {
        return false;
    }
    if (order2 < 0x0f && order2 == order) {
        return false;
    }
    out = PieceLayout{};
    out.codes = codes;
    out.runs.assign(static_cast<std::size_t>(n), 0);
    out.runs[0] = static_cast<std::uint8_t>(pawns0);
    if (pawns1 > 0) {
        if (pawns0 >= n) {
            return false;
        }
        out.runs[static_cast<std::size_t>(pawns0)] = static_cast<std::uint8_t>(pawns1);
    }
    int i = pawns0 + pawns1;
    while (i < n) {
        const int start = i;
        int run = 0;
        while (i < n &&
               codes[static_cast<std::size_t>(i)] == codes[static_cast<std::size_t>(start)]) {
            ++run;
            ++i;
        }
        if (run <= 0) {
            return false;
        }
        out.runs[static_cast<std::size_t>(start)] = static_cast<std::uint8_t>(run);
    }
    out.weights.assign(static_cast<std::size_t>(kSupportedPieces), 0);
    int cursor = static_cast<int>(out.runs[0]);
    if (order2 < 0x0f) {
        if (cursor >= n) {
            return false;
        }
        cursor += static_cast<int>(out.runs[static_cast<std::size_t>(cursor)]);
    }
    int remaining = 64 - cursor;
    std::uint64_t factor = 1;
    const FormatData& formats = format_data();
    int step = 0;
    while (cursor < n || step == order || step == order2) {
        if (step == order) {
            out.weights[0] = factor;
            const int pawn_count = static_cast<int>(out.runs[0]);
            if (pawn_count < 1 || pawn_count > 5) {
                return false;
            }
            const std::uint64_t mult =
                formats.pawn_rank_sizes[static_cast<std::size_t>(pawn_count - 1)]
                                       [static_cast<std::size_t>(file)];
            if (mult == 0 || factor > std::numeric_limits<std::uint64_t>::max() / mult) {
                return false;
            }
            factor *= mult;
        } else if (step == order2) {
            const int norm0 = static_cast<int>(out.runs[0]);
            if (norm0 >= n) {
                return false;
            }
            const int count = static_cast<int>(out.runs[static_cast<std::size_t>(norm0)]);
            if (count <= 0 || norm0 + count > n) {
                return false;
            }
            out.weights[static_cast<std::size_t>(norm0)] = factor;
            const std::uint64_t sub = binomial(48 - norm0, count);
            if (sub == 0 || factor > std::numeric_limits<std::uint64_t>::max() / sub) {
                return false;
            }
            factor *= sub;
        } else {
            if (cursor >= n) {
                return false;
            }
            const int count = static_cast<int>(out.runs[static_cast<std::size_t>(cursor)]);
            if (count <= 0 || cursor + count > n) {
                return false;
            }
            out.weights[static_cast<std::size_t>(cursor)] = factor;
            const std::uint64_t sub = binomial(remaining, count);
            if (sub == 0 || factor > std::numeric_limits<std::uint64_t>::max() / sub) {
                return false;
            }
            factor *= sub;
            remaining -= count;
            cursor += count;
        }
        ++step;
        if (step > 40) {
            return false;
        }
    }
    out.cells = factor;
    return out.cells > 0 && out.weights[0] != 0;
}

bool parse_stream_layout(const ByteView& view, std::size_t start, std::uint64_t cells,
                         bool wdl_kind, StreamLayout& out) {
    out = StreamLayout{};
    out.cells = cells;
    if (start > view.size() || view.size() - start < 2) {
        return false;
    }
    std::uint8_t flags = 0;
    if (!view.read_u8(start, flags)) {
        return false;
    }
    out.flags = flags;
    if ((flags & 0x80U) != 0) {
        out.index_width = 0;
        if (wdl_kind) {
            std::uint8_t min_len = 0;
            if (!view.read_u8(start + 1, min_len)) {
                return false;
            }
            out.min_bits = static_cast<int>(min_len);
        } else {
            out.min_bits = 0;
        }
        out.end_offset = start + 2;
        return out.end_offset <= view.size();
    }
    if (start > view.size() || view.size() - start < 10) {
        return false;
    }
    std::uint8_t block_width = 0;
    std::uint8_t index_width = 0;
    std::uint8_t extra_blocks = 0;
    std::uint32_t real_blocks = 0;
    std::uint8_t max_bits_byte = 0;
    std::uint8_t min_bits_byte = 0;
    if (!view.read_u8(start + 1, block_width) || !view.read_u8(start + 2, index_width) ||
        !view.read_u8(start + 3, extra_blocks) || !view.read_u32(start + 4, real_blocks) ||
        !view.read_u8(start + 8, max_bits_byte) || !view.read_u8(start + 9, min_bits_byte)) {
        return false;
    }
    const int max_bits = static_cast<int>(max_bits_byte);
    const int min_bits = static_cast<int>(min_bits_byte);
    if (block_width > 40 || index_width > 30 || max_bits < min_bits || max_bits > 64) {
        return false;
    }
    const int height = max_bits - min_bits + 1;
    if (height <= 0 || height > 65) {
        return false;
    }
    const std::uint64_t blocks =
        static_cast<std::uint64_t>(real_blocks) + static_cast<std::uint64_t>(extra_blocks);
    if (blocks > std::uint64_t{0xffffffff}) {
        return false;
    }
    const std::uint64_t size_bytes = std::uint64_t{2} * blocks;
    if (size_bytes > static_cast<std::uint64_t>(view.size())) {
        return false;
    }
    const std::size_t rank_offsets = start + 10;
    const std::size_t count_pos = rank_offsets + 2U * static_cast<std::size_t>(height);
    if (count_pos < rank_offsets || count_pos > view.size() || view.size() - count_pos < 2) {
        return false;
    }
    std::uint32_t symbol_count = 0;
    if (!view.read_u16(count_pos, symbol_count)) {
        return false;
    }
    const std::size_t pattern_pos = count_pos + 2;
    const std::uint64_t pattern_bytes =
        std::uint64_t{3} * static_cast<std::uint64_t>(symbol_count) + (symbol_count & 1U);
    if (pattern_pos > view.size() || pattern_bytes > view.size() - pattern_pos) {
        return false;
    }
    const std::size_t end_pos = pattern_pos + static_cast<std::size_t>(pattern_bytes);
    if (end_pos < pattern_pos || end_pos > view.size()) {
        return false;
    }
    if (index_width > 0 && symbol_count == 0) {
        return false;
    }
    out.block_width = static_cast<int>(block_width);
    out.index_width = static_cast<int>(index_width);
    out.min_bits = min_bits;
    out.max_bits = max_bits;
    out.block_total = blocks;
    out.real_blocks = static_cast<std::uint64_t>(real_blocks);
    out.size_bytes = size_bytes;
    out.rank_offsets_offset = rank_offsets;
    out.pattern_offset = pattern_pos;
    out.symbol_total = symbol_count;
    out.end_offset = end_pos;

    out.spans.assign(static_cast<std::size_t>(symbol_count), 0);
    std::vector<std::uint8_t> state(static_cast<std::size_t>(symbol_count), 0);
    struct Frame {
        std::uint32_t symbol = 0;
        std::uint32_t left = 0;
        std::uint32_t right = 0;
        std::uint8_t phase = 0;
    };
    std::vector<Frame> stack;
    stack.reserve(64);
    for (std::size_t root = 0; root < static_cast<std::size_t>(symbol_count); ++root) {
        if (state[root] != 0) {
            continue;
        }
        stack.clear();
        stack.push_back(Frame{static_cast<std::uint32_t>(root), 0, 0, 0});
        state[root] = 1;
        while (!stack.empty()) {
            Frame& top = stack.back();
            if (top.phase == 0) {
                const std::size_t at = pattern_pos + 3U * static_cast<std::size_t>(top.symbol);
                const std::uint8_t* bytes = nullptr;
                if (!view.slice(at, 3, bytes)) {
                    return false;
                }
                const std::uint32_t s1 = (static_cast<std::uint32_t>(bytes[1] & 0x0fU) << 8) |
                                         static_cast<std::uint32_t>(bytes[0]);
                const std::uint32_t s2 = (static_cast<std::uint32_t>(bytes[2]) << 4) |
                                         static_cast<std::uint32_t>(bytes[1] >> 4);
                if (s2 == 0x0fffU) {
                    out.spans[static_cast<std::size_t>(top.symbol)] = 0;
                    state[static_cast<std::size_t>(top.symbol)] = 2;
                    stack.pop_back();
                    continue;
                }
                if (s1 >= symbol_count || s2 >= symbol_count) {
                    return false;
                }
                top.left = s1;
                top.right = s2;
                top.phase = 1;
                if (state[s1] == 1) {
                    return false;
                }
                if (state[s1] == 0) {
                    state[s1] = 1;
                    const std::uint32_t next = s1;
                    stack.push_back(Frame{next, 0, 0, 0});
                }
                continue;
            }
            if (top.phase == 1) {
                if (state[top.left] != 2) {
                    return false;
                }
                top.phase = 2;
                if (state[top.right] == 1) {
                    return false;
                }
                if (state[top.right] == 0) {
                    state[top.right] = 1;
                    const std::uint32_t next = top.right;
                    stack.push_back(Frame{next, 0, 0, 0});
                }
                continue;
            }
            const std::uint64_t span =
                static_cast<std::uint64_t>(out.spans[static_cast<std::size_t>(top.left)]) +
                static_cast<std::uint64_t>(out.spans[static_cast<std::size_t>(top.right)]) +
                std::uint64_t{1};
            if (span > std::uint64_t{0xffffffff}) {
                return false;
            }
            out.spans[static_cast<std::size_t>(top.symbol)] = static_cast<std::uint32_t>(span);
            state[static_cast<std::size_t>(top.symbol)] = 2;
            stack.pop_back();
        }
    }

    std::vector<std::int64_t> raw(static_cast<std::size_t>(height), 0);
    for (int i = height - 2; i >= 0; --i) {
        std::uint32_t a = 0;
        std::uint32_t b = 0;
        if (!view.read_u16(rank_offsets + 2U * static_cast<std::size_t>(i), a) ||
            !view.read_u16(rank_offsets + 2U * static_cast<std::size_t>(i + 1), b)) {
            return false;
        }
        const std::int64_t numerator = raw[static_cast<std::size_t>(i + 1)] +
                                       static_cast<std::int64_t>(a) - static_cast<std::int64_t>(b);
        const std::int64_t value = numerator >= 0 ? numerator / 2 : -((-numerator + 1) / 2);
        if (value < 0) {
            return false;
        }
        raw[static_cast<std::size_t>(i)] = value;
    }
    out.thresholds.resize(static_cast<std::size_t>(height));
    for (int i = 0; i < height; ++i) {
        const int bits = min_bits + i;
        const std::uint64_t value = static_cast<std::uint64_t>(raw[static_cast<std::size_t>(i)]);
        bool overflow = false;
        if (bits == 0) {
            overflow = value != 0;
        } else if (bits < 64) {
            overflow = (value >> static_cast<unsigned>(bits)) != 0;
        }
        out.thresholds[static_cast<std::size_t>(i)] = ThresholdValue{value, overflow};
    }

    if (index_width == 0) {
        if (cells > static_cast<std::uint64_t>(view.size()) / std::uint64_t{6}) {
            return false;
        }
        out.index_slots = cells;
        out.index_bytes = std::uint64_t{6} * cells;
    } else {
        const std::uint64_t unit = std::uint64_t{1} << static_cast<unsigned>(index_width);
        const std::uint64_t mask = unit - std::uint64_t{1};
        if (cells > std::numeric_limits<std::uint64_t>::max() - mask) {
            return false;
        }
        out.index_slots = (cells + mask) >> static_cast<unsigned>(index_width);
        if (out.index_slots > static_cast<std::uint64_t>(view.size()) / std::uint64_t{6}) {
            return false;
        }
        out.index_bytes = std::uint64_t{6} * out.index_slots;
    }
    const std::uint64_t block_unit = std::uint64_t{1} << static_cast<unsigned>(block_width);
    if (out.real_blocks != 0) {
        if (block_unit > static_cast<std::uint64_t>(view.size()) / out.real_blocks) {
            return false;
        }
    }
    out.data_bytes = block_unit * out.real_blocks;
    if (out.data_bytes > static_cast<std::uint64_t>(view.size())) {
        return false;
    }
    return true;
}

class PrefixBitReader {
  public:
    PrefixBitReader(const ByteView& view, std::size_t start, std::size_t limit)
        : view_(view), pos_(start), limit_(limit) {}

    bool ensure(int need) {
        if (need < 0 || need > 64) {
            return false;
        }
        while (available_ < need) {
            if (!load_bits(64 - available_)) {
                break;
            }
        }
        return available_ >= need;
    }

    bool peek(int count, std::uint64_t& out) const {
        if (count < 0 || count > 64 || count > available_) {
            return false;
        }
        if (count == 0) {
            out = 0;
            return true;
        }
        out = buffer_ >> static_cast<unsigned>(64 - count);
        return true;
    }

    void consume(int count) {
        if (count <= 0) {
            return;
        }
        if (count >= 64) {
            buffer_ = 0;
            available_ = 0;
            return;
        }
        buffer_ <<= static_cast<unsigned>(count);
        available_ -= count;
    }

  private:
    bool load_bits(int free_bits) {
        if (free_bits <= 0) {
            return false;
        }
        int loaded = 0;
        while (loaded < free_bits) {
            if (pending_count_ == 0) {
                if (pos_ >= limit_) {
                    break;
                }
                std::uint8_t byte = 0;
                if (!view_.read_u8(pos_, byte)) {
                    break;
                }
                ++pos_;
                pending_ = byte;
                pending_count_ = 8;
            }
            const int room = free_bits - loaded;
            const int take = std::min(room, pending_count_);
            const int shift_in_pending = pending_count_ - take;
            const std::uint64_t top =
                (static_cast<std::uint64_t>(pending_) >> static_cast<unsigned>(shift_in_pending)) &
                ((std::uint64_t{1} << static_cast<unsigned>(take)) - std::uint64_t{1});
            const int shift_in_buffer = 64 - available_ - take;
            buffer_ |= top << static_cast<unsigned>(shift_in_buffer);
            available_ += take;
            loaded += take;
            pending_count_ -= take;
            if (pending_count_ > 0) {
                pending_ =
                    static_cast<std::uint8_t>(static_cast<std::uint32_t>(pending_) &
                                              ((1U << static_cast<unsigned>(pending_count_)) - 1U));
            }
        }
        return loaded > 0;
    }

    const ByteView& view_;
    std::size_t pos_ = 0;
    std::size_t limit_ = 0;
    std::uint64_t buffer_ = 0;
    int available_ = 0;
    std::uint8_t pending_ = 0;
    int pending_count_ = 0;
};

bool decode_stream_value(const ByteView& view, const StreamLayout& layout, std::uint64_t index,
                         bool dtz_value, int& out) {
    if (layout.index_width == 0) {
        out = layout.min_bits;
        return true;
    }
    if (layout.index_width < 1 || layout.index_width > 30) {
        return false;
    }
    if (index >= layout.cells || layout.cells == 0) {
        return false;
    }
    const std::uint64_t main_index = index >> static_cast<unsigned>(layout.index_width);
    if (main_index >= layout.index_slots) {
        return false;
    }
    const std::uint64_t low_mask =
        (std::uint64_t{1} << static_cast<unsigned>(layout.index_width)) - std::uint64_t{1};
    std::int64_t lit_index =
        static_cast<std::int64_t>(index & low_mask) -
        (static_cast<std::int64_t>(1) << static_cast<unsigned>(layout.index_width - 1));
    const std::size_t entry_pos = layout.index_offset + 6U * static_cast<std::size_t>(main_index);
    std::uint32_t block = 0;
    std::uint32_t entry_offset = 0;
    if (!view.read_u32(entry_pos, block) || !view.read_u16(entry_pos + 4, entry_offset)) {
        return false;
    }
    if (block >= layout.block_total) {
        return false;
    }
    lit_index += static_cast<std::int64_t>(entry_offset);
    if (lit_index < 0) {
        std::uint64_t steps = 0;
        while (lit_index < 0) {
            if (block == 0 || block >= layout.block_total) {
                return false;
            }
            --block;
            std::uint32_t block_size = 0;
            if (!view.read_u16(layout.size_offset + 2U * static_cast<std::size_t>(block),
                               block_size)) {
                return false;
            }
            lit_index += static_cast<std::int64_t>(block_size) + 1;
            if (++steps > kMaxBlockWalkSteps || steps > layout.block_total) {
                return false;
            }
        }
    } else {
        std::uint64_t steps = 0;
        while (true) {
            if (block >= layout.block_total) {
                return false;
            }
            std::uint32_t block_size = 0;
            if (!view.read_u16(layout.size_offset + 2U * static_cast<std::size_t>(block),
                               block_size)) {
                return false;
            }
            if (lit_index <= static_cast<std::int64_t>(block_size)) {
                break;
            }
            lit_index -= static_cast<std::int64_t>(block_size) + 1;
            ++block;
            if (++steps > kMaxBlockWalkSteps || steps > layout.block_total) {
                return false;
            }
        }
    }
    if (block >= layout.real_blocks) {
        return false;
    }
    const std::uint64_t block_unit = std::uint64_t{1} << static_cast<unsigned>(layout.block_width);
    const std::uint64_t block_offset = static_cast<std::uint64_t>(block) * block_unit;
    if (layout.data_offset > view.size() ||
        block_offset > static_cast<std::uint64_t>(view.size() - layout.data_offset)) {
        return false;
    }
    const std::size_t block_pos = layout.data_offset + static_cast<std::size_t>(block_offset);
    PrefixBitReader reader(view, block_pos, view.size());
    const int min_bits = layout.min_bits;
    const int max_bits = layout.max_bits;
    std::uint64_t symbol = 0;
    std::uint64_t steps = 0;
    while (true) {
        if (++steps > kMaxDecodeSteps) {
            return false;
        }
        if (!reader.ensure(max_bits)) {
            return false;
        }
        std::uint64_t top = 0;
        if (!reader.peek(max_bits, top)) {
            return false;
        }
        int chosen_bits = -1;
        std::uint32_t symbol_base = 0;
        std::uint64_t delta = 0;
        for (int bits = min_bits; bits <= max_bits; ++bits) {
            const std::uint64_t candidate =
                bits == max_bits ? top : (top >> static_cast<unsigned>(max_bits - bits));
            const ThresholdValue& threshold =
                layout.thresholds[static_cast<std::size_t>(bits - min_bits)];
            if (threshold.overflow || candidate < threshold.value) {
                continue;
            }
            const std::size_t base_pos =
                layout.rank_offsets_offset + 2U * static_cast<std::size_t>(bits - min_bits);
            if (!view.read_u16(base_pos, symbol_base)) {
                return false;
            }
            chosen_bits = bits;
            delta = candidate - threshold.value;
            break;
        }
        if (chosen_bits < 0) {
            return false;
        }
        const std::uint64_t symbol64 = static_cast<std::uint64_t>(symbol_base) + delta;
        if (symbol64 >= layout.symbol_total || symbol64 >= layout.spans.size()) {
            return false;
        }
        symbol = symbol64;
        const std::uint64_t span = layout.spans[static_cast<std::size_t>(symbol)];
        if (static_cast<std::uint64_t>(lit_index) < span + std::uint64_t{1}) {
            break;
        }
        lit_index -= static_cast<std::int64_t>(span + std::uint64_t{1});
        reader.consume(chosen_bits);
    }
    std::uint64_t pattern_steps = 0;
    while (symbol < layout.spans.size() && layout.spans[static_cast<std::size_t>(symbol)] != 0) {
        if (++pattern_steps > kMaxDecodeSteps) {
            return false;
        }
        const std::size_t at = layout.pattern_offset + 3U * static_cast<std::size_t>(symbol);
        const std::uint8_t* bytes = nullptr;
        if (!view.slice(at, 3, bytes)) {
            return false;
        }
        const std::uint32_t s1 = (static_cast<std::uint32_t>(bytes[1] & 0x0fU) << 8) |
                                 static_cast<std::uint32_t>(bytes[0]);
        const std::uint32_t s2 =
            (static_cast<std::uint32_t>(bytes[2]) << 4) | static_cast<std::uint32_t>(bytes[1] >> 4);
        if (s1 >= layout.symbol_total || s2 >= layout.symbol_total || s1 >= layout.spans.size() ||
            s2 >= layout.spans.size()) {
            return false;
        }
        const std::uint64_t left_span = layout.spans[static_cast<std::size_t>(s1)];
        if (static_cast<std::uint64_t>(lit_index) < left_span + std::uint64_t{1}) {
            symbol = s1;
        } else {
            lit_index -= static_cast<std::int64_t>(left_span + std::uint64_t{1});
            symbol = s2;
        }
    }
    const std::size_t leaf = layout.pattern_offset + 3U * static_cast<std::size_t>(symbol);
    const std::uint8_t* bytes = nullptr;
    if (!view.slice(leaf, dtz_value ? 2U : 1U, bytes)) {
        return false;
    }
    if (dtz_value) {
        out = (static_cast<int>(bytes[1] & 0x0fU) << 8) | static_cast<int>(bytes[0]);
    } else {
        out = static_cast<int>(bytes[0]);
    }
    return true;
}

class TableFile {
  public:
    TableFile(std::string path, const std::string& name, bool wdl_kind)
        : path_(std::move(path)), wdl_kind_(wdl_kind), material_(parse_material_name(name)) {
        if (!material_.valid) {
            return;
        }
        key_ = material_.key;
        reverse_key_ = material_.reverse_key;
        symmetric_ = material_.symmetric;
        piece_count_ = material_.piece_count;
        valid_ = true;
    }

    bool valid() const { return valid_; }
    const std::string& key() const { return key_; }
    const std::string& reverse_key() const { return reverse_key_; }

    bool ensure_loaded() const;
    bool probe_wdl_position(const Position& pos, int& wdl) const;
    bool probe_dtz_position(const Position& pos, int wdl, int& dtz, bool& switch_side) const;

  private:
    struct Orientation {
        bool mirror = false;
        int side = 0;
    };

    struct PawnWdlSlice {
        PieceLayout layouts[2];
        StreamLayout streams[2];
        std::uint64_t cells[2] = {0, 0};
    };

    struct PawnDtzSlice {
        PieceLayout layout;
        StreamLayout stream;
        std::uint64_t cells = 0;
        std::uint8_t flags = 0;
        std::uint64_t map_slots[4] = {0, 0, 0, 0};
    };

    bool parse_wdl_file() const;
    bool parse_dtz_file() const;
    bool parse_wdl_pawnless(const ByteView& view, std::size_t& pos) const;
    bool parse_wdl_pawns(const ByteView& view, std::size_t& pos) const;
    bool parse_dtz_pawnless(const ByteView& view, std::size_t& pos) const;
    bool parse_dtz_pawns(const ByteView& view, std::size_t& pos) const;
    bool load_wdl_piece_layouts(const ByteView& view, std::size_t pos) const;
    bool load_dtz_piece_layout(const ByteView& view, std::size_t pos) const;
    bool load_wdl_pawn_slices(const ByteView& view, std::size_t pos) const;
    bool load_dtz_pawn_slices(const ByteView& view, std::size_t pos) const;

    Orientation choose_orientation(const Position& pos, const std::string& board_key) const;
    bool append_piece_squares(const Position& pos, std::uint8_t code, bool mirror,
                              std::array<std::uint8_t, kSupportedPieces>& squares,
                              int& count) const;
    bool encode_piece_index(const PieceLayout& layout,
                            std::array<std::uint8_t, kSupportedPieces> squares,
                            std::uint64_t& index) const;
    bool encode_pawn_index(const PieceLayout& layout,
                           std::array<std::uint8_t, kSupportedPieces> squares,
                           std::uint64_t& index) const;
    int pawn_file_index(std::array<std::uint8_t, kSupportedPieces>& squares) const;
    bool map_dtz_value(const ByteView& view, std::uint8_t flags, std::uint64_t map_base,
                       const std::uint64_t* map_slots, int wdl, int raw, int& out) const;

    std::string path_;
    bool wdl_kind_ = false;
    MaterialSpec material_;
    bool valid_ = false;
    mutable bool symmetric_ = false;
    mutable std::string key_;
    mutable std::string reverse_key_;
    int piece_count_ = 0;

    mutable bool loaded_ = false;
    mutable bool failed_ = false;
    mutable std::vector<std::uint8_t> bytes_;

    mutable PieceLayout wdl_layouts_[2];
    mutable StreamLayout wdl_streams_[2];
    mutable std::uint64_t wdl_cells_[2] = {0, 0};
    mutable bool wdl_split_ = false;
    mutable int file_count_ = 1;

    mutable PawnWdlSlice wdl_pawn_slices_[4];

    mutable PieceLayout dtz_layout_;
    mutable StreamLayout dtz_stream_;
    mutable std::uint64_t dtz_cells_ = 0;
    mutable std::uint8_t dtz_flags_ = 0;
    mutable std::uint64_t dtz_map_slots_[4] = {0, 0, 0, 0};
    mutable std::uint64_t dtz_map_base_ = 0;

    mutable PawnDtzSlice dtz_pawn_slices_[4];
};

bool TableFile::ensure_loaded() const {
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
    const std::streamoff end_pos = in.tellg();
    if (end_pos < 5) {
        failed_ = true;
        return false;
    }
    const std::uint64_t size = static_cast<std::uint64_t>(end_pos);
    if (size > kMaxTableFileBytes ||
        size > static_cast<std::uint64_t>(std::numeric_limits<std::size_t>::max()) ||
        (size % std::uint64_t{64}) != std::uint64_t{16}) {
        failed_ = true;
        return false;
    }
    in.seekg(0, std::ios::beg);
    bytes_.resize(static_cast<std::size_t>(size));
    if (!in.read(reinterpret_cast<char*>(bytes_.data()), static_cast<std::streamsize>(size))) {
        bytes_.clear();
        failed_ = true;
        return false;
    }
    const bool ok = wdl_kind_ ? parse_wdl_file() : parse_dtz_file();
    if (!ok) {
        bytes_.clear();
        failed_ = true;
        return false;
    }
    loaded_ = true;
    return true;
}

bool TableFile::load_wdl_piece_layouts(const ByteView& view, std::size_t pos) const {
    std::uint8_t order_byte = 0;
    if (!view.read_u8(pos, order_byte)) {
        return false;
    }
    const std::size_t code_start = pos + 1;
    if (code_start > view.size() ||
        static_cast<std::size_t>(piece_count_) > view.size() - code_start) {
        return false;
    }
    std::vector<std::uint8_t> codes[2];
    codes[0].resize(static_cast<std::size_t>(piece_count_));
    codes[1].resize(static_cast<std::size_t>(piece_count_));
    for (int i = 0; i < piece_count_; ++i) {
        const std::size_t at = code_start + static_cast<std::size_t>(i);
        const std::uint8_t packed = bytes_[at];
        const std::uint8_t low = static_cast<std::uint8_t>(packed & 0x0fU);
        const std::uint8_t high = static_cast<std::uint8_t>(packed >> 4);
        if (!is_valid_piece_code(low) || !is_valid_piece_code(high)) {
            return false;
        }
        codes[0][static_cast<std::size_t>(i)] = low;
        codes[1][static_cast<std::size_t>(i)] = high;
    }
    const int order0 = static_cast<int>(order_byte & 0x0fU);
    const int order1 = static_cast<int>(order_byte >> 4);
    for (int side = 0; side < 2; ++side) {
        if (!build_pawnless_layout(codes[side], side == 0 ? order0 : order1, wdl_layouts_[side])) {
            return false;
        }
        wdl_cells_[side] = wdl_layouts_[side].cells;
    }
    return true;
}

bool TableFile::load_dtz_piece_layout(const ByteView& view, std::size_t pos) const {
    std::uint8_t order_byte = 0;
    if (!view.read_u8(pos, order_byte)) {
        return false;
    }
    const std::size_t code_start = pos + 1;
    if (code_start > view.size() ||
        static_cast<std::size_t>(piece_count_) > view.size() - code_start) {
        return false;
    }
    std::vector<std::uint8_t> codes(static_cast<std::size_t>(piece_count_));
    for (int i = 0; i < piece_count_; ++i) {
        const std::uint8_t packed = bytes_[code_start + static_cast<std::size_t>(i)];
        const std::uint8_t code = static_cast<std::uint8_t>(packed & 0x0fU);
        if (!is_valid_piece_code(code)) {
            return false;
        }
        codes[static_cast<std::size_t>(i)] = code;
    }
    if (!build_pawnless_layout(codes, static_cast<int>(order_byte & 0x0fU), dtz_layout_)) {
        return false;
    }
    dtz_cells_ = dtz_layout_.cells;
    return true;
}

bool TableFile::load_wdl_pawn_slices(const ByteView& view, std::size_t pos) const {
    const int pawns0 = material_.pawns[0];
    const int pawns1 = material_.pawns[1];
    const int block_bytes = piece_count_ + 1 + (pawns1 > 0 ? 1 : 0);
    for (int file = 0; file < 4; ++file) {
        if (pos > view.size() || static_cast<std::size_t>(block_bytes) > view.size() - pos) {
            return false;
        }
        std::uint8_t order_byte = 0;
        std::uint8_t order2_byte = 0x0f;
        if (!view.read_u8(pos, order_byte)) {
            return false;
        }
        if (pawns1 > 0 && !view.read_u8(pos + 1, order2_byte)) {
            return false;
        }
        const std::size_t code_offset = pos + 1U + (pawns1 > 0 ? 1U : 0U);
        std::vector<std::uint8_t> codes[2];
        codes[0].resize(static_cast<std::size_t>(piece_count_));
        codes[1].resize(static_cast<std::size_t>(piece_count_));
        for (int i = 0; i < piece_count_; ++i) {
            const std::uint8_t packed = bytes_[code_offset + static_cast<std::size_t>(i)];
            const std::uint8_t low = static_cast<std::uint8_t>(packed & 0x0fU);
            const std::uint8_t high = static_cast<std::uint8_t>(packed >> 4);
            if (!is_valid_piece_code(low) || !is_valid_piece_code(high)) {
                return false;
            }
            codes[0][static_cast<std::size_t>(i)] = low;
            codes[1][static_cast<std::size_t>(i)] = high;
        }
        for (int side = 0; side < 2; ++side) {
            if ((codes[side][0] & 7U) != 1U) {
                return false;
            }
            const int order =
                static_cast<int>(side == 0 ? (order_byte & 0x0fU) : (order_byte >> 4));
            const int order2 = pawns1 > 0 ? static_cast<int>(side == 0 ? (order2_byte & 0x0fU)
                                                                       : (order2_byte >> 4))
                                          : 0x0f;
            PawnWdlSlice& slice = wdl_pawn_slices_[file];
            if (!build_pawn_layout(codes[side], order, order2, file, pawns0, pawns1,
                                   slice.layouts[side])) {
                return false;
            }
            slice.cells[side] = slice.layouts[side].cells;
        }
        pos += static_cast<std::size_t>(block_bytes);
    }
    return true;
}

bool TableFile::load_dtz_pawn_slices(const ByteView& view, std::size_t pos) const {
    const int pawns0 = material_.pawns[0];
    const int pawns1 = material_.pawns[1];
    const int block_bytes = piece_count_ + 1 + (pawns1 > 0 ? 1 : 0);
    for (int file = 0; file < 4; ++file) {
        if (pos > view.size() || static_cast<std::size_t>(block_bytes) > view.size() - pos) {
            return false;
        }
        std::uint8_t order_byte = 0;
        std::uint8_t order2_byte = 0x0f;
        if (!view.read_u8(pos, order_byte)) {
            return false;
        }
        if (pawns1 > 0 && !view.read_u8(pos + 1, order2_byte)) {
            return false;
        }
        const std::size_t code_offset = pos + 1U + (pawns1 > 0 ? 1U : 0U);
        std::vector<std::uint8_t> codes(static_cast<std::size_t>(piece_count_));
        for (int i = 0; i < piece_count_; ++i) {
            const std::uint8_t packed = bytes_[code_offset + static_cast<std::size_t>(i)];
            const std::uint8_t code = static_cast<std::uint8_t>(packed & 0x0fU);
            if (!is_valid_piece_code(code)) {
                return false;
            }
            codes[static_cast<std::size_t>(i)] = code;
        }
        if ((codes[0] & 7U) != 1U) {
            return false;
        }
        const int order = static_cast<int>(order_byte & 0x0fU);
        const int order2 = pawns1 > 0 ? static_cast<int>(order2_byte & 0x0fU) : 0x0f;
        PawnDtzSlice& slice = dtz_pawn_slices_[file];
        if (!build_pawn_layout(codes, order, order2, file, pawns0, pawns1, slice.layout)) {
            return false;
        }
        slice.cells = slice.layout.cells;
        pos += static_cast<std::size_t>(block_bytes);
    }
    return true;
}

bool TableFile::parse_wdl_pawnless(const ByteView& view, std::size_t& pos) const {
    if (!load_wdl_piece_layouts(view, pos)) {
        return false;
    }
    if (!advance_pos(pos, static_cast<std::uint64_t>(piece_count_) + std::uint64_t{1},
                     view.size()) ||
        !align_even_pos(pos, view.size())) {
        return false;
    }
    if (!parse_stream_layout(view, pos, wdl_cells_[0], true, wdl_streams_[0])) {
        return false;
    }
    pos = wdl_streams_[0].end_offset;
    if (wdl_split_) {
        if (!parse_stream_layout(view, pos, wdl_cells_[1], true, wdl_streams_[1])) {
            return false;
        }
        pos = wdl_streams_[1].end_offset;
    }
    for (int side = 0; side < (wdl_split_ ? 2 : 1); ++side) {
        wdl_streams_[side].index_offset = pos;
        if (!advance_pos(pos, wdl_streams_[side].index_bytes, view.size())) {
            return false;
        }
    }
    for (int side = 0; side < (wdl_split_ ? 2 : 1); ++side) {
        wdl_streams_[side].size_offset = pos;
        if (!advance_pos(pos, wdl_streams_[side].size_bytes, view.size())) {
            return false;
        }
    }
    for (int side = 0; side < (wdl_split_ ? 2 : 1); ++side) {
        if (!align_64_pos(pos, view.size())) {
            return false;
        }
        wdl_streams_[side].data_offset = pos;
        if (!advance_pos(pos, wdl_streams_[side].data_bytes, view.size())) {
            return false;
        }
    }
    return true;
}

bool TableFile::parse_wdl_pawns(const ByteView& view, std::size_t& pos) const {
    if (!load_wdl_pawn_slices(view, pos)) {
        return false;
    }
    if (!advance_pos(
            pos,
            static_cast<std::uint64_t>(4 * (piece_count_ + 1 + (material_.pawns[1] > 0 ? 1 : 0))),
            view.size()) ||
        !align_even_pos(pos, view.size())) {
        return false;
    }
    for (int file = 0; file < file_count_; ++file) {
        PawnWdlSlice& slice = wdl_pawn_slices_[file];
        if (!parse_stream_layout(view, pos, slice.cells[0], true, slice.streams[0])) {
            return false;
        }
        pos = slice.streams[0].end_offset;
        if (wdl_split_) {
            if (!parse_stream_layout(view, pos, slice.cells[1], true, slice.streams[1])) {
                return false;
            }
            pos = slice.streams[1].end_offset;
        }
    }
    for (int file = 0; file < file_count_; ++file) {
        PawnWdlSlice& slice = wdl_pawn_slices_[file];
        slice.streams[0].index_offset = pos;
        if (!advance_pos(pos, slice.streams[0].index_bytes, view.size())) {
            return false;
        }
        if (wdl_split_) {
            slice.streams[1].index_offset = pos;
            if (!advance_pos(pos, slice.streams[1].index_bytes, view.size())) {
                return false;
            }
        }
    }
    for (int file = 0; file < file_count_; ++file) {
        PawnWdlSlice& slice = wdl_pawn_slices_[file];
        slice.streams[0].size_offset = pos;
        if (!advance_pos(pos, slice.streams[0].size_bytes, view.size())) {
            return false;
        }
        if (wdl_split_) {
            slice.streams[1].size_offset = pos;
            if (!advance_pos(pos, slice.streams[1].size_bytes, view.size())) {
                return false;
            }
        }
    }
    for (int file = 0; file < file_count_; ++file) {
        PawnWdlSlice& slice = wdl_pawn_slices_[file];
        if (!align_64_pos(pos, view.size())) {
            return false;
        }
        slice.streams[0].data_offset = pos;
        if (!advance_pos(pos, slice.streams[0].data_bytes, view.size())) {
            return false;
        }
        if (wdl_split_) {
            if (!align_64_pos(pos, view.size())) {
                return false;
            }
            slice.streams[1].data_offset = pos;
            if (!advance_pos(pos, slice.streams[1].data_bytes, view.size())) {
                return false;
            }
        }
    }
    return true;
}

bool TableFile::parse_wdl_file() const {
    const ByteView view(bytes_);
    if (view.size() < 5) {
        return false;
    }
    const std::uint8_t* magic = nullptr;
    if (!view.slice(0, 4, magic)) {
        return false;
    }
    for (int i = 0; i < 4; ++i) {
        if (magic[i] != kWdlMagicBytes[i]) {
            return false;
        }
    }
    const std::uint8_t header = bytes_[4];
    wdl_split_ = (header & 0x01U) != 0;
    file_count_ = (header & 0x02U) != 0 ? 4 : 1;
    std::size_t pos = 5;
    if (!material_.pawnful) {
        if (!parse_wdl_pawnless(view, pos)) {
            return false;
        }
        const std::string header_key = key_from_piece_codes(wdl_layouts_[0].codes, false);
        const std::string header_reverse = key_from_piece_codes(wdl_layouts_[0].codes, true);
        if (header_key != material_.key && header_key != material_.reverse_key) {
            return false;
        }
        key_ = header_key;
        reverse_key_ = header_reverse;
        symmetric_ = key_ == reverse_key_;
        if (!wdl_split_ && !symmetric_) {
            return false;
        }
        return true;
    }
    if (!parse_wdl_pawns(view, pos)) {
        return false;
    }
    return true;
}

bool TableFile::parse_dtz_pawnless(const ByteView& view, std::size_t& pos) const {
    if (!load_dtz_piece_layout(view, pos)) {
        return false;
    }
    if (!advance_pos(pos, static_cast<std::uint64_t>(piece_count_) + std::uint64_t{1},
                     view.size()) ||
        !align_even_pos(pos, view.size())) {
        return false;
    }
    if (!parse_stream_layout(view, pos, dtz_cells_, false, dtz_stream_)) {
        return false;
    }
    dtz_flags_ = dtz_stream_.flags;
    pos = dtz_stream_.end_offset;
    dtz_map_base_ = pos;
    if ((dtz_flags_ & 2U) != 0) {
        if ((dtz_flags_ & 16U) == 0) {
            for (int i = 0; i < 4; ++i) {
                std::uint8_t length = 0;
                if (!view.read_u8(pos, length)) {
                    return false;
                }
                if (pos + 1U < pos) {
                    return false;
                }
                dtz_map_slots_[i] = static_cast<std::uint64_t>(pos + 1U) - dtz_map_base_;
                if (!advance_pos(pos, std::uint64_t{1} + static_cast<std::uint64_t>(length),
                                 view.size())) {
                    return false;
                }
            }
        } else {
            for (int i = 0; i < 4; ++i) {
                std::uint32_t count = 0;
                if (!view.read_u16(pos, count)) {
                    return false;
                }
                if (pos + 2U < pos) {
                    return false;
                }
                dtz_map_slots_[i] =
                    (static_cast<std::uint64_t>(pos + 2U) - dtz_map_base_) / std::uint64_t{2};
                if (!advance_pos(pos,
                                 std::uint64_t{2} +
                                     std::uint64_t{2} * static_cast<std::uint64_t>(count),
                                 view.size())) {
                    return false;
                }
            }
        }
    }
    if (!align_even_pos(pos, view.size())) {
        return false;
    }
    dtz_stream_.index_offset = pos;
    if (!advance_pos(pos, dtz_stream_.index_bytes, view.size())) {
        return false;
    }
    dtz_stream_.size_offset = pos;
    if (!advance_pos(pos, dtz_stream_.size_bytes, view.size())) {
        return false;
    }
    if (!align_64_pos(pos, view.size())) {
        return false;
    }
    dtz_stream_.data_offset = pos;
    if (!advance_pos(pos, dtz_stream_.data_bytes, view.size())) {
        return false;
    }
    return true;
}

bool TableFile::parse_dtz_pawns(const ByteView& view, std::size_t& pos) const {
    if (!load_dtz_pawn_slices(view, pos)) {
        return false;
    }
    if (!advance_pos(
            pos,
            static_cast<std::uint64_t>(4 * (piece_count_ + 1 + (material_.pawns[1] > 0 ? 1 : 0))),
            view.size()) ||
        !align_even_pos(pos, view.size())) {
        return false;
    }
    for (int file = 0; file < file_count_; ++file) {
        PawnDtzSlice& slice = dtz_pawn_slices_[file];
        if (!parse_stream_layout(view, pos, slice.cells, false, slice.stream)) {
            return false;
        }
        slice.flags = slice.stream.flags;
        pos = slice.stream.end_offset;
    }
    dtz_map_base_ = pos;
    for (int file = 0; file < file_count_; ++file) {
        PawnDtzSlice& slice = dtz_pawn_slices_[file];
        if ((slice.flags & 2U) != 0) {
            if ((slice.flags & 16U) == 0) {
                for (int i = 0; i < 4; ++i) {
                    std::uint8_t length = 0;
                    if (!view.read_u8(pos, length)) {
                        return false;
                    }
                    if (pos + 1U < pos) {
                        return false;
                    }
                    slice.map_slots[i] = static_cast<std::uint64_t>(pos + 1U) - dtz_map_base_;
                    if (!advance_pos(pos, std::uint64_t{1} + static_cast<std::uint64_t>(length),
                                     view.size())) {
                        return false;
                    }
                }
            } else {
                if (!align_even_pos(pos, view.size())) {
                    return false;
                }
                for (int i = 0; i < 4; ++i) {
                    std::uint32_t count = 0;
                    if (!view.read_u16(pos, count)) {
                        return false;
                    }
                    if (pos + 2U < pos) {
                        return false;
                    }
                    slice.map_slots[i] =
                        (static_cast<std::uint64_t>(pos + 2U) - dtz_map_base_) / std::uint64_t{2};
                    if (!advance_pos(pos,
                                     std::uint64_t{2} +
                                         std::uint64_t{2} * static_cast<std::uint64_t>(count),
                                     view.size())) {
                        return false;
                    }
                }
            }
        }
    }
    if (!align_even_pos(pos, view.size())) {
        return false;
    }
    for (int file = 0; file < file_count_; ++file) {
        PawnDtzSlice& slice = dtz_pawn_slices_[file];
        slice.stream.index_offset = pos;
        if (!advance_pos(pos, slice.stream.index_bytes, view.size())) {
            return false;
        }
    }
    for (int file = 0; file < file_count_; ++file) {
        PawnDtzSlice& slice = dtz_pawn_slices_[file];
        slice.stream.size_offset = pos;
        if (!advance_pos(pos, slice.stream.size_bytes, view.size())) {
            return false;
        }
    }
    for (int file = 0; file < file_count_; ++file) {
        PawnDtzSlice& slice = dtz_pawn_slices_[file];
        if (!align_64_pos(pos, view.size())) {
            return false;
        }
        slice.stream.data_offset = pos;
        if (!advance_pos(pos, slice.stream.data_bytes, view.size())) {
            return false;
        }
    }
    return true;
}

bool TableFile::parse_dtz_file() const {
    const ByteView view(bytes_);
    if (view.size() < 5) {
        return false;
    }
    const std::uint8_t* magic = nullptr;
    if (!view.slice(0, 4, magic)) {
        return false;
    }
    for (int i = 0; i < 4; ++i) {
        if (magic[i] != kDtzMagicBytes[i]) {
            return false;
        }
    }
    const std::uint8_t header = bytes_[4];
    file_count_ = (header & 0x02U) != 0 ? 4 : 1;
    std::size_t pos = 5;
    if (!material_.pawnful) {
        if (!parse_dtz_pawnless(view, pos)) {
            return false;
        }
        const std::string header_key = key_from_piece_codes(dtz_layout_.codes, false);
        const std::string header_reverse = key_from_piece_codes(dtz_layout_.codes, true);
        if (header_key != material_.key && header_key != material_.reverse_key) {
            return false;
        }
        key_ = header_key;
        reverse_key_ = header_reverse;
        symmetric_ = key_ == reverse_key_;
        return true;
    }
    return parse_dtz_pawns(view, pos);
}

TableFile::Orientation TableFile::choose_orientation(const Position& pos,
                                                     const std::string& board_key) const {
    Orientation orientation;
    if (!symmetric_) {
        if (board_key != key_) {
            orientation.mirror = true;
            orientation.side = pos.side_to_move() == WHITE ? 1 : 0;
        } else {
            orientation.mirror = false;
            orientation.side = pos.side_to_move() == BLACK ? 1 : 0;
        }
    } else {
        orientation.mirror = pos.side_to_move() == BLACK;
        orientation.side = 0;
    }
    return orientation;
}

bool TableFile::append_piece_squares(const Position& pos, std::uint8_t code, bool mirror,
                                     std::array<std::uint8_t, kSupportedPieces>& squares,
                                     int& count) const {
    const int type = static_cast<int>(code & 7U);
    if (type < 1 || type > 6) {
        return false;
    }
    const int color_bit = static_cast<int>((code ^ (mirror ? 8U : 0U)) >> 3) & 1;
    const Color color = color_bit == 0 ? WHITE : BLACK;
    const PieceType piece_type = static_cast<PieceType>(type - 1);
    Bitboard bb = pos.pieces(color, piece_type);
    if (bb == 0) {
        return false;
    }
    const int rank_xor = mirror ? 0x38 : 0;
    while (bb != 0) {
        if (count >= kSupportedPieces) {
            return false;
        }
        const Square sq = pop_lsb(bb);
        squares[static_cast<std::size_t>(count)] = static_cast<std::uint8_t>(sq ^ rank_xor);
        ++count;
    }
    return true;
}

bool TableFile::encode_piece_index(const PieceLayout& layout,
                                   std::array<std::uint8_t, kSupportedPieces> squares,
                                   std::uint64_t& index) const {
    const int n = static_cast<int>(layout.codes.size());
    if (n < 3 || n > kSupportedPieces || layout.weights.empty() || layout.weights[0] == 0 ||
        layout.runs.size() != static_cast<std::size_t>(n)) {
        return false;
    }
    if ((squares[0] & 0x04U) != 0) {
        for (int i = 0; i < n; ++i) {
            squares[static_cast<std::size_t>(i)] =
                static_cast<std::uint8_t>(squares[static_cast<std::size_t>(i)] ^ 0x07U);
        }
    }
    if ((squares[0] & 0x20U) != 0) {
        for (int i = 0; i < n; ++i) {
            squares[static_cast<std::size_t>(i)] =
                static_cast<std::uint8_t>(squares[static_cast<std::size_t>(i)] ^ 0x38U);
        }
    }
    int first_off_diagonal = 0;
    while (first_off_diagonal < n &&
           square_rank_minus_file(squares[static_cast<std::size_t>(first_off_diagonal)]) == 0) {
        ++first_off_diagonal;
    }
    if (first_off_diagonal < 3 && first_off_diagonal < n &&
        square_rank_minus_file(squares[static_cast<std::size_t>(first_off_diagonal)]) > 0) {
        for (int i = 0; i < n; ++i) {
            squares[static_cast<std::size_t>(i)] =
                static_cast<std::uint8_t>(transpose_square(squares[static_cast<std::size_t>(i)]));
        }
    }
    const int p0 = squares[0];
    const int p1 = squares[1];
    const int p2 = squares[2];
    const int i1 = p1 > p0 ? 1 : 0;
    const int j2 = (p2 > p0 ? 1 : 0) + (p2 > p1 ? 1 : 0);
    std::uint64_t base = 0;
    if (square_rank_minus_file(p0) != 0) {
        base = static_cast<std::uint64_t>(kTriKey[p0]) * std::uint64_t{63} * std::uint64_t{62} +
               static_cast<std::uint64_t>(p1 - i1) * std::uint64_t{62} +
               static_cast<std::uint64_t>(p2 - j2);
    } else if (square_rank_minus_file(p1) != 0) {
        base = std::uint64_t{6} * std::uint64_t{63} * std::uint64_t{62} +
               static_cast<std::uint64_t>(kDiagKey[p0]) * std::uint64_t{28} * std::uint64_t{62} +
               static_cast<std::uint64_t>(kBelowDiagKey[p1]) * std::uint64_t{62} +
               static_cast<std::uint64_t>(p2 - j2);
    } else if (square_rank_minus_file(p2) != 0) {
        base = std::uint64_t{6} * std::uint64_t{63} * std::uint64_t{62} +
               std::uint64_t{4} * std::uint64_t{28} * std::uint64_t{62} +
               static_cast<std::uint64_t>(kDiagKey[p0]) * std::uint64_t{7} * std::uint64_t{28} +
               static_cast<std::uint64_t>(kDiagKey[p1] - i1) * std::uint64_t{28} +
               static_cast<std::uint64_t>(kBelowDiagKey[p2]);
    } else {
        base = std::uint64_t{6} * std::uint64_t{63} * std::uint64_t{62} +
               std::uint64_t{4} * std::uint64_t{28} * std::uint64_t{62} +
               std::uint64_t{4} * std::uint64_t{7} * std::uint64_t{28} +
               static_cast<std::uint64_t>(kDiagKey[p0]) * std::uint64_t{7} * std::uint64_t{6} +
               static_cast<std::uint64_t>(kDiagKey[p1] - i1) * std::uint64_t{6} +
               static_cast<std::uint64_t>(kDiagKey[p2] - j2);
    }
    if (layout.weights[0] != 0 &&
        base > std::numeric_limits<std::uint64_t>::max() / layout.weights[0]) {
        return false;
    }
    std::uint64_t idx = base * layout.weights[0];
    int cursor = 3;
    while (cursor < n) {
        const int run = static_cast<int>(layout.runs[static_cast<std::size_t>(cursor)]);
        if (run <= 0 || cursor + run > n) {
            return false;
        }
        sort_square_slice(squares, cursor, cursor + run);
        std::uint64_t sum = 0;
        for (int m = cursor; m < cursor + run; ++m) {
            const int sq = squares[static_cast<std::size_t>(m)];
            int smaller = 0;
            for (int l = 0; l < cursor; ++l) {
                smaller += sq > squares[static_cast<std::size_t>(l)] ? 1 : 0;
            }
            sum += binomial(sq - smaller, m - cursor + 1);
        }
        const std::uint64_t weight = layout.weights[static_cast<std::size_t>(cursor)];
        if (weight == 0 || (sum != 0 && weight > std::numeric_limits<std::uint64_t>::max() / sum)) {
            return false;
        }
        const std::uint64_t add = sum * weight;
        if (idx > std::numeric_limits<std::uint64_t>::max() - add) {
            return false;
        }
        idx += add;
        cursor += run;
    }
    if (idx >= layout.cells) {
        return false;
    }
    index = idx;
    return true;
}

int TableFile::pawn_file_index(std::array<std::uint8_t, kSupportedPieces>& squares) const {
    const int pawns0 = material_.pawns[0];
    for (int i = 1; i < pawns0; ++i) {
        if (kPawnAdvance[squares[0]] > kPawnAdvance[squares[static_cast<std::size_t>(i)]]) {
            std::swap(squares[0], squares[static_cast<std::size_t>(i)]);
        }
    }
    return static_cast<int>(kPawnFileMirror[squares[0] & 7U]);
}

bool TableFile::encode_pawn_index(const PieceLayout& layout,
                                  std::array<std::uint8_t, kSupportedPieces> squares,
                                  std::uint64_t& index) const {
    const int n = static_cast<int>(layout.codes.size());
    const int pawns0 = material_.pawns[0];
    const int pawns1 = material_.pawns[1];
    if (n < 2 || n > kSupportedPieces || pawns0 < 1 || pawns0 > n || pawns1 < 0 ||
        pawns0 + pawns1 > n || layout.weights.empty() || layout.weights[0] == 0 ||
        layout.runs.size() != static_cast<std::size_t>(n)) {
        return false;
    }
    if ((squares[0] & 0x04U) != 0) {
        for (int i = 0; i < n; ++i) {
            squares[static_cast<std::size_t>(i)] =
                static_cast<std::uint8_t>(squares[static_cast<std::size_t>(i)] ^ 0x07U);
        }
    }
    for (int i = 1; i < pawns0; ++i) {
        for (int j = i + 1; j < pawns0; ++j) {
            if (kPawnRankCode[squares[static_cast<std::size_t>(i)]] <
                kPawnRankCode[squares[static_cast<std::size_t>(j)]]) {
                std::swap(squares[static_cast<std::size_t>(i)],
                          squares[static_cast<std::size_t>(j)]);
            }
        }
    }
    const int extra = pawns0 - 1;
    if (extra < 0 || extra >= 5) {
        return false;
    }
    const FormatData& formats = format_data();
    std::uint64_t idx =
        static_cast<std::uint64_t>(formats.pawn_rank_offsets[extra][kPawnAdvance[squares[0]]]);
    for (int i = extra; i >= 1; --i) {
        idx += binomial(static_cast<int>(kPawnRankCode[squares[static_cast<std::size_t>(i)]]),
                        extra - i + 1);
    }
    if (layout.weights[0] != 0 &&
        idx > std::numeric_limits<std::uint64_t>::max() / layout.weights[0]) {
        return false;
    }
    idx *= layout.weights[0];
    int cursor = pawns0;
    const int second_end = pawns0 + pawns1;
    if (second_end > cursor) {
        sort_square_slice(squares, cursor, second_end);
        std::uint64_t sum = 0;
        for (int m = cursor; m < second_end; ++m) {
            const int sq = squares[static_cast<std::size_t>(m)];
            int smaller = 0;
            for (int l = 0; l < cursor; ++l) {
                smaller += sq > squares[static_cast<std::size_t>(l)] ? 1 : 0;
            }
            sum += binomial(sq - smaller - 8, m - cursor + 1);
        }
        const std::uint64_t weight = layout.weights[static_cast<std::size_t>(cursor)];
        if (weight == 0 || (sum != 0 && weight > std::numeric_limits<std::uint64_t>::max() / sum)) {
            return false;
        }
        const std::uint64_t add = sum * weight;
        if (idx > std::numeric_limits<std::uint64_t>::max() - add) {
            return false;
        }
        idx += add;
        cursor = second_end;
    }
    while (cursor < n) {
        const int run = static_cast<int>(layout.runs[static_cast<std::size_t>(cursor)]);
        if (run <= 0 || cursor + run > n) {
            return false;
        }
        sort_square_slice(squares, cursor, cursor + run);
        std::uint64_t sum = 0;
        for (int m = cursor; m < cursor + run; ++m) {
            const int sq = squares[static_cast<std::size_t>(m)];
            int smaller = 0;
            for (int l = 0; l < cursor; ++l) {
                smaller += sq > squares[static_cast<std::size_t>(l)] ? 1 : 0;
            }
            sum += binomial(sq - smaller, m - cursor + 1);
        }
        const std::uint64_t weight = layout.weights[static_cast<std::size_t>(cursor)];
        if (weight == 0 || (sum != 0 && weight > std::numeric_limits<std::uint64_t>::max() / sum)) {
            return false;
        }
        const std::uint64_t add = sum * weight;
        if (idx > std::numeric_limits<std::uint64_t>::max() - add) {
            return false;
        }
        idx += add;
        cursor += run;
    }
    if (idx >= layout.cells) {
        return false;
    }
    index = idx;
    return true;
}

bool TableFile::map_dtz_value(const ByteView& view, std::uint8_t flags, std::uint64_t map_base,
                              const std::uint64_t* map_slots, int wdl, int raw, int& out) const {
    if (wdl < -2 || wdl > 2) {
        return false;
    }
    constexpr int kMapSlot[5] = {1, 3, 0, 2, 0};
    constexpr std::uint8_t kKeepDoubledFlags[5] = {8, 0, 0, 0, 4};
    int value = raw;
    if ((flags & 2U) != 0) {
        const int slot = kMapSlot[wdl + 2];
        if (slot < 0 || slot > 3) {
            return false;
        }
        if ((flags & 16U) == 0) {
            const std::uint64_t offset =
                map_base + map_slots[slot] + static_cast<std::uint64_t>(raw);
            if (offset < map_base) {
                return false;
            }
            std::uint8_t byte = 0;
            if (!view.read_u8(static_cast<std::size_t>(offset), byte)) {
                return false;
            }
            value = static_cast<int>(byte);
        } else {
            const std::uint64_t slot_offset = map_slots[slot] + static_cast<std::uint64_t>(raw);
            if (slot_offset > std::numeric_limits<std::uint64_t>::max() / std::uint64_t{2}) {
                return false;
            }
            const std::uint64_t offset = map_base + std::uint64_t{2} * slot_offset;
            if (offset < map_base || offset > static_cast<std::uint64_t>(view.size())) {
                return false;
            }
            std::uint32_t word = 0;
            if (!view.read_u16(static_cast<std::size_t>(offset), word)) {
                return false;
            }
            value = static_cast<int>(word);
        }
    }
    if ((flags & kKeepDoubledFlags[wdl + 2]) == 0 || (wdl % 2 != 0)) {
        value *= 2;
    }
    out = value;
    return true;
}

bool TableFile::probe_wdl_position(const Position& pos, int& wdl) const {
    const ByteView view(bytes_);
    const std::string board_key = position_material_key(pos);
    const Orientation orientation = choose_orientation(pos, board_key);
    std::array<std::uint8_t, kSupportedPieces> squares{};
    int count = 0;
    int raw = 0;
    if (!material_.pawnful) {
        const PieceLayout& layout = wdl_layouts_[orientation.side];
        const StreamLayout& stream = wdl_streams_[orientation.side];
        if (layout.codes.empty() || layout.cells == 0 || stream.cells == 0) {
            return false;
        }
        for (std::uint8_t code : layout.codes) {
            if (!append_piece_squares(pos, code, orientation.mirror, squares, count)) {
                return false;
            }
        }
        if (count != piece_count_) {
            return false;
        }
        std::uint64_t index = 0;
        if (!encode_piece_index(layout, squares, index)) {
            return false;
        }
        if (!decode_stream_value(view, stream, index, false, raw)) {
            return false;
        }
    } else {
        const PieceLayout& first_layout = wdl_pawn_slices_[0].layouts[0];
        if (first_layout.codes.empty()) {
            return false;
        }
        const std::uint8_t primary_code = first_layout.codes[0];
        if (!append_piece_squares(pos, primary_code, orientation.mirror, squares, count)) {
            return false;
        }
        if (count != material_.pawns[0]) {
            return false;
        }
        const int file = pawn_file_index(squares);
        if (file < 0 || file >= file_count_ || file >= 4) {
            return false;
        }
        const PawnWdlSlice& slice = wdl_pawn_slices_[file];
        const PieceLayout& layout = slice.layouts[orientation.side];
        const StreamLayout& stream = slice.streams[orientation.side];
        if (layout.codes.empty() || layout.cells == 0 || stream.cells == 0) {
            return false;
        }
        for (int i = count; i < piece_count_; ++i) {
            if (static_cast<std::size_t>(i) >= layout.codes.size()) {
                return false;
            }
            if (!append_piece_squares(pos, layout.codes[static_cast<std::size_t>(i)],
                                      orientation.mirror, squares, count)) {
                return false;
            }
        }
        if (count != piece_count_) {
            return false;
        }
        std::uint64_t index = 0;
        if (!encode_pawn_index(layout, squares, index)) {
            return false;
        }
        if (!decode_stream_value(view, stream, index, false, raw)) {
            return false;
        }
    }
    if (raw < 0 || raw > 4) {
        return false;
    }
    wdl = raw - 2;
    return true;
}

bool TableFile::probe_dtz_position(const Position& pos, int wdl, int& dtz,
                                   bool& switch_side) const {
    switch_side = false;
    dtz = 0;
    const ByteView view(bytes_);
    const std::string board_key = position_material_key(pos);
    const Orientation orientation = choose_orientation(pos, board_key);
    std::array<std::uint8_t, kSupportedPieces> squares{};
    int count = 0;
    int raw = 0;
    const PieceLayout* layout = nullptr;
    const StreamLayout* stream = nullptr;
    std::uint8_t flags = 0;
    std::uint64_t map_base = 0;
    const std::uint64_t* map_slots = nullptr;
    if (!material_.pawnful) {
        if (!symmetric_ && ((dtz_flags_ & 1U) != static_cast<std::uint8_t>(orientation.side))) {
            switch_side = true;
            return true;
        }
        layout = &dtz_layout_;
        stream = &dtz_stream_;
        flags = dtz_flags_;
        map_base = dtz_map_base_;
        map_slots = dtz_map_slots_;
        if (layout->codes.empty() || layout->cells == 0 || stream->cells == 0) {
            return false;
        }
        for (std::uint8_t code : layout->codes) {
            if (!append_piece_squares(pos, code, orientation.mirror, squares, count)) {
                return false;
            }
        }
        if (count != piece_count_) {
            return false;
        }
        std::uint64_t index = 0;
        if (!encode_piece_index(*layout, squares, index)) {
            return false;
        }
        if (!decode_stream_value(view, *stream, index, true, raw)) {
            return false;
        }
    } else {
        const PieceLayout& first_layout = dtz_pawn_slices_[0].layout;
        if (first_layout.codes.empty()) {
            return false;
        }
        const std::uint8_t primary_code = first_layout.codes[0];
        if (!append_piece_squares(pos, primary_code, orientation.mirror, squares, count)) {
            return false;
        }
        if (count != material_.pawns[0]) {
            return false;
        }
        const int file = pawn_file_index(squares);
        if (file < 0 || file >= file_count_ || file >= 4) {
            return false;
        }
        const PawnDtzSlice& slice = dtz_pawn_slices_[file];
        if (!symmetric_ && ((slice.flags & 1U) != static_cast<std::uint8_t>(orientation.side))) {
            switch_side = true;
            return true;
        }
        layout = &slice.layout;
        stream = &slice.stream;
        flags = slice.flags;
        map_base = dtz_map_base_;
        map_slots = slice.map_slots;
        if (layout->codes.empty() || layout->cells == 0 || stream->cells == 0) {
            return false;
        }
        for (int i = count; i < piece_count_; ++i) {
            if (static_cast<std::size_t>(i) >= layout->codes.size()) {
                return false;
            }
            if (!append_piece_squares(pos, layout->codes[static_cast<std::size_t>(i)],
                                      orientation.mirror, squares, count)) {
                return false;
            }
        }
        if (count != piece_count_) {
            return false;
        }
        std::uint64_t index = 0;
        if (!encode_pawn_index(*layout, squares, index)) {
            return false;
        }
        if (!decode_stream_value(view, *stream, index, true, raw)) {
            return false;
        }
    }
    int mapped = 0;
    if (!map_dtz_value(view, flags, map_base, map_slots, wdl, raw, mapped)) {
        return false;
    }
    dtz = mapped;
    return true;
}

bool mover_king_safe(const Position& pos) {
    return !pos.is_attacked(pos.king_square(~pos.side_to_move()), pos.occupied(),
                            pos.side_to_move());
}

bool has_any_legal_move(Position& pos) {
    MoveList list;
    generate_pseudo_legal(pos, list);
    for (int i = 0; i < list.size; ++i) {
        const Move move = list.moves[i];
        pos.make_move(move);
        const bool legal = mover_king_safe(pos);
        pos.unmake_move(move);
        if (legal) {
            return true;
        }
    }
    return false;
}

bool all_legal_moves_are_en_passant(Position& pos) {
    MoveList list;
    generate_pseudo_legal(pos, list);
    for (int i = 0; i < list.size; ++i) {
        const Move move = list.moves[i];
        pos.make_move(move);
        const bool legal = mover_king_safe(pos);
        pos.unmake_move(move);
        if (legal && move_flag(move) != EN_PASSANT) {
            return false;
        }
    }
    return true;
}

int dtz_before_zeroing(int wdl) {
    const int sign = (wdl > 0 ? 1 : 0) - (wdl < 0 ? 1 : 0);
    const int magnitude = (wdl == 2 || wdl == -2) ? 1 : 101;
    return sign * magnitude;
}

bool has_valid_file_header(const std::string& path, bool wdl_kind) {
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        return false;
    }
    in.seekg(0, std::ios::end);
    const std::streamoff end_pos = in.tellg();
    if (end_pos < 5) {
        return false;
    }
    const std::uint64_t size = static_cast<std::uint64_t>(end_pos);
    if (size > kMaxTableFileBytes || (size % std::uint64_t{64}) != std::uint64_t{16}) {
        return false;
    }
    in.seekg(0, std::ios::beg);
    std::uint8_t magic[4] = {};
    if (!in.read(reinterpret_cast<char*>(magic), 4)) {
        return false;
    }
    const std::uint8_t* expected = wdl_kind ? kWdlMagicBytes : kDtzMagicBytes;
    for (int i = 0; i < 4; ++i) {
        if (magic[i] != expected[i]) {
            return false;
        }
    }
    return true;
}

} // namespace

struct SyzygyTablebase::Impl {
    std::vector<std::unique_ptr<TableFile>> files;
    std::unordered_map<std::string, TableFile*> wdl_by_key;
    std::unordered_map<std::string, TableFile*> dtz_by_key;
    int wdl_count = 0;
    int dtz_count = 0;

    void clear() {
        files.clear();
        wdl_by_key.clear();
        dtz_by_key.clear();
        wdl_count = 0;
        dtz_count = 0;
    }

    bool lookup_wdl(Position& pos, int& wdl) const {
        if (popcount(pos.occupied()) == 2) {
            wdl = 0;
            return true;
        }
        const std::string key = position_material_key(pos);
        const auto it = wdl_by_key.find(key);
        if (it == wdl_by_key.end()) {
            return false;
        }
        TableFile* table = it->second;
        if (!table->ensure_loaded()) {
            return false;
        }
        return table->probe_wdl_position(pos, wdl);
    }

    bool lookup_dtz(Position& pos, int wdl, int& dtz, bool& switch_side) const {
        if (popcount(pos.occupied()) == 2) {
            dtz = 0;
            switch_side = false;
            return true;
        }
        const std::string key = position_material_key(pos);
        const auto it = dtz_by_key.find(key);
        if (it == dtz_by_key.end()) {
            return false;
        }
        TableFile* table = it->second;
        if (!table->ensure_loaded()) {
            return false;
        }
        return table->probe_dtz_position(pos, wdl, dtz, switch_side);
    }

    bool search_captures(Position& pos, int alpha, int beta, int& value, int& bound,
                         int depth) const {
        if (depth > kMaxProbeDepth) {
            return false;
        }
        MoveList list;
        generate_pseudo_legal(pos, list);
        for (int i = 0; i < list.size; ++i) {
            const Move move = list.moves[i];
            if (pos.piece_on(to_sq(move)) == NO_PIECE) {
                continue;
            }
            pos.make_move(move);
            if (!mover_king_safe(pos)) {
                pos.unmake_move(move);
                continue;
            }
            int child_value = 0;
            int child_bound = 0;
            const bool ok =
                search_captures(pos, -beta, -alpha, child_value, child_bound, depth + 1);
            pos.unmake_move(move);
            if (!ok) {
                return false;
            }
            const int candidate = -child_value;
            if (candidate > alpha) {
                if (candidate >= beta) {
                    value = candidate;
                    bound = 2;
                    return true;
                }
                alpha = candidate;
            }
        }
        int table_value = 0;
        if (!lookup_wdl(pos, table_value)) {
            return false;
        }
        if (alpha >= table_value) {
            value = alpha;
            bound = 1 + (alpha > 0 ? 1 : 0);
        } else {
            value = table_value;
            bound = 1;
        }
        return true;
    }

    bool probe_wdl_recursive(Position& pos, int& wdl, int depth) const {
        if (depth > kMaxProbeDepth) {
            return false;
        }
        if (pos.castling_rights() != 0) {
            return false;
        }
        int value = 0;
        int bound = 0;
        if (!search_captures(pos, -2, 2, value, bound, depth)) {
            return false;
        }
        if (pos.ep_square() == NO_SQUARE || !pos.ep_is_capturable()) {
            wdl = value;
            return true;
        }
        int best_ep = -3;
        MoveList list;
        generate_pseudo_legal(pos, list);
        for (int i = 0; i < list.size; ++i) {
            const Move move = list.moves[i];
            if (move_flag(move) != EN_PASSANT) {
                continue;
            }
            pos.make_move(move);
            if (!mover_king_safe(pos)) {
                pos.unmake_move(move);
                continue;
            }
            int child_value = 0;
            int child_bound = 0;
            const bool ok = search_captures(pos, -2, 2, child_value, child_bound, depth + 1);
            pos.unmake_move(move);
            if (!ok) {
                return false;
            }
            const int ep_value = -child_value;
            if (ep_value > best_ep) {
                best_ep = ep_value;
            }
        }
        if (best_ep > -3) {
            if (best_ep >= value) {
                value = best_ep;
            } else if (value == 0 && all_legal_moves_are_en_passant(pos)) {
                value = best_ep;
            }
        }
        wdl = value;
        return true;
    }

    bool probe_dtz_without_ep(Position& pos, int& out, int depth) const {
        if (depth > kMaxProbeDepth) {
            return false;
        }
        int wdl = 0;
        int bound = 0;
        if (!search_captures(pos, -2, 2, wdl, bound, depth)) {
            return false;
        }
        if (wdl == 0) {
            out = 0;
            return true;
        }
        const Color us = pos.side_to_move();
        if (bound == 2 || (pos.pieces(us) & ~pos.pieces(PAWN)) == 0) {
            out = dtz_before_zeroing(wdl);
            return true;
        }
        if (wdl > 0) {
            MoveList list;
            generate_pseudo_legal(pos, list);
            for (int i = 0; i < list.size; ++i) {
                const Move move = list.moves[i];
                const Piece piece = pos.piece_on(from_sq(move));
                if (piece == NO_PIECE || type_of(piece) != PAWN) {
                    continue;
                }
                if (move_flag(move) == EN_PASSANT || pos.piece_on(to_sq(move)) != NO_PIECE) {
                    continue;
                }
                pos.make_move(move);
                if (!mover_king_safe(pos)) {
                    pos.unmake_move(move);
                    continue;
                }
                int child_wdl = 0;
                const bool ok = probe_wdl_recursive(pos, child_wdl, depth + 1);
                pos.unmake_move(move);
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
            bool switch_side = false;
            if (!lookup_dtz(pos, wdl, raw_dtz, switch_side)) {
                return false;
            }
            if (!switch_side) {
                out = dtz_before_zeroing(wdl) + (wdl > 0 ? raw_dtz : -raw_dtz);
                return true;
            }
            int best = 0xffff;
            generate_pseudo_legal(pos, list);
            for (int i = 0; i < list.size; ++i) {
                const Move move = list.moves[i];
                const Piece piece = pos.piece_on(from_sq(move));
                if (piece == NO_PIECE || type_of(piece) == PAWN ||
                    pos.piece_on(to_sq(move)) != NO_PIECE) {
                    continue;
                }
                pos.make_move(move);
                if (!mover_king_safe(pos)) {
                    pos.unmake_move(move);
                    continue;
                }
                int child_dtz = 0;
                const bool ok = probe_dtz_recursive(pos, child_dtz, depth + 1);
                const bool child_mate = ok && pos.in_check() && !has_any_legal_move(pos);
                pos.unmake_move(move);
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
            if (best == 0xffff) {
                return false;
            }
            out = best;
            return true;
        }
        int best = -1;
        MoveList list;
        generate_pseudo_legal(pos, list);
        for (int i = 0; i < list.size; ++i) {
            const Move move = list.moves[i];
            pos.make_move(move);
            if (!mover_king_safe(pos)) {
                pos.unmake_move(move);
                continue;
            }
            int v = 0;
            if (pos.rule50() == 0) {
                if (wdl == -2) {
                    v = -1;
                } else {
                    int child_value = 0;
                    int child_bound = 0;
                    const bool ok = search_captures(pos, 1, 2, child_value, child_bound, depth + 1);
                    if (!ok) {
                        pos.unmake_move(move);
                        return false;
                    }
                    v = child_value == 2 ? 0 : -101;
                }
            } else {
                int child_dtz = 0;
                const bool ok = probe_dtz_recursive(pos, child_dtz, depth + 1);
                if (!ok) {
                    pos.unmake_move(move);
                    return false;
                }
                v = -child_dtz - 1;
            }
            pos.unmake_move(move);
            if (v < best) {
                best = v;
            }
        }
        out = best;
        return true;
    }

    bool probe_dtz_recursive(Position& pos, int& dtz, int depth) const {
        if (depth > kMaxProbeDepth) {
            return false;
        }
        if (pos.castling_rights() != 0) {
            return false;
        }
        int value = 0;
        if (!probe_dtz_without_ep(pos, value, depth)) {
            return false;
        }
        if (pos.ep_square() == NO_SQUARE || !pos.ep_is_capturable()) {
            dtz = value;
            return true;
        }
        int best_ep = -3;
        MoveList list;
        generate_pseudo_legal(pos, list);
        for (int i = 0; i < list.size; ++i) {
            const Move move = list.moves[i];
            if (move_flag(move) != EN_PASSANT) {
                continue;
            }
            pos.make_move(move);
            if (!mover_king_safe(pos)) {
                pos.unmake_move(move);
                continue;
            }
            int child_value = 0;
            int child_bound = 0;
            const bool ok = search_captures(pos, -2, 2, child_value, child_bound, depth + 1);
            pos.unmake_move(move);
            if (!ok) {
                return false;
            }
            const int ep_value = -child_value;
            if (ep_value > best_ep) {
                best_ep = ep_value;
            }
        }
        if (best_ep > -3) {
            constexpr int kWdlToDtz[5] = {-1, -101, 0, 101, 1};
            if (best_ep < -2 || best_ep > 2) {
                return false;
            }
            const int mapped = kWdlToDtz[best_ep + 2];
            if (value < -100) {
                if (mapped >= 0) {
                    value = mapped;
                }
            } else if (value < 0) {
                if (mapped >= 0 || mapped < -100) {
                    value = mapped;
                }
            } else if (value > 100) {
                if (mapped > 0) {
                    value = mapped;
                }
            } else if (value > 0) {
                if (mapped == 1) {
                    value = mapped;
                }
            } else if (mapped >= 0) {
                value = mapped;
            } else if (all_legal_moves_are_en_passant(pos)) {
                value = mapped;
            }
        }
        dtz = value;
        return true;
    }

    void add_directory(const std::string& directory, SyzygyTablebase::LoadStats& stats) {
        namespace fs = std::filesystem;
        std::error_code ec;
        fs::directory_iterator it(fs::path(directory),
                                  fs::directory_options::skip_permission_denied, ec);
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
                bool wdl_kind = false;
                bool recognized = false;
                if (filename.ends_with(".rtbw")) {
                    wdl_kind = true;
                    recognized = true;
                } else if (filename.ends_with(".rtbz")) {
                    wdl_kind = false;
                    recognized = true;
                }
                if (recognized) {
                    const std::string name = filename.substr(0, filename.size() - 5);
                    const std::string path = entry.path().string();
                    if (!has_valid_file_header(path, wdl_kind)) {
                        ++stats.skipped;
                    } else {
                        auto table = std::make_unique<TableFile>(path, name, wdl_kind);
                        if (!table->valid()) {
                            ++stats.skipped;
                        } else {
                            auto& index = wdl_kind ? wdl_by_key : dtz_by_key;
                            if (index.find(table->key()) != index.end() ||
                                index.find(table->reverse_key()) != index.end()) {
                                ++stats.skipped;
                            } else {
                                TableFile* raw = table.get();
                                files.push_back(std::move(table));
                                index.emplace(raw->key(), raw);
                                if (raw->reverse_key() != raw->key()) {
                                    index.emplace(raw->reverse_key(), raw);
                                }
                                if (wdl_kind) {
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
};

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
    return impl_->files.empty();
}

int SyzygyTablebase::wdl_table_count() const noexcept {
    return impl_->wdl_count;
}

int SyzygyTablebase::dtz_table_count() const noexcept {
    return impl_->dtz_count;
}

bool SyzygyTablebase::probe_wdl(Position& pos, int& wdl) const {
    int value = 0;
    if (!impl_->probe_wdl_recursive(pos, value, 0)) {
        return false;
    }
    wdl = value;
    return true;
}

bool SyzygyTablebase::probe_dtz(Position& pos, int& dtz) const {
    int value = 0;
    if (!impl_->probe_dtz_recursive(pos, value, 0)) {
        return false;
    }
    dtz = value;
    return true;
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
    if (raw_wdl == 1 || raw_wdl == -1) {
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
    const long long magnitude =
        dtz >= 0 ? static_cast<long long>(dtz) : -static_cast<long long>(dtz);
    const long long total = static_cast<long long>(rule50) + magnitude;
    if (total <= 99) {
        outcome = raw_wdl > 0 ? 1 : -1;
        return true;
    }
    if (total >= 101) {
        outcome = 0;
        return true;
    }
    return false;
}

} // namespace pike
