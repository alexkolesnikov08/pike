// SPDX-License-Identifier: GPL-3.0-or-later
#include "tt.h"

#include <algorithm>

namespace pike {

TranspositionTable::TranspositionTable(std::size_t megabytes) {
    resize(megabytes);
}

void TranspositionTable::resize(std::size_t megabytes) {
    const std::size_t bytes = std::max<std::size_t>(1, megabytes) * 1024 * 1024;
    std::size_t count = std::max<std::size_t>(1024, bytes / sizeof(TTEntry));

    // Размер таблицы — степень двойки, чтобы индекс был key & mask.
    std::size_t power = 1;
    while (power <= count / 2) {
        power <<= 1;
    }
    std::vector<TTEntry> fresh(power);
    entries_.swap(fresh); // старый буфер освобождается сразу, в т.ч. при уменьшении
    mask_ = power - 1;
}

void TranspositionTable::swap(TranspositionTable& other) noexcept {
    entries_.swap(other.entries_);
    std::swap(mask_, other.mask_);
}

void TranspositionTable::clear() {
    std::fill(entries_.begin(), entries_.end(), TTEntry{});
}

const TTEntry* TranspositionTable::probe(Key key) const {
    if (entries_.empty()) {
        return nullptr;
    }
    const TTEntry& entry = entries_[key & mask_];
    // Пустая запись (после clear/resize) имеет key=0 и depth=-1; валидные
    // store пишут depth >= 0 (search — только >= 1), поэтому ключ 0 по
    // пустой записи попаданием не считается.
    return entry.key == key && entry.depth >= 0 ? &entry : nullptr;
}

void TranspositionTable::store(Key key, Key history, int depth, int score, int flag, Move best,
                               int rule50) {
    if (entries_.empty()) {
        return;
    }
    TTEntry& entry = entries_[key & mask_];
    // Глубинный приоритет: более глубокая запись не вытесняется мелкой
    // коллизией или повторным мелким поиском. Одинаковая глубина обновляет
    // запись (свежий результат).
    if (depth < entry.depth) {
        return;
    }
    entry.key = key;
    entry.history = history;
    entry.depth = depth;
    entry.score = score;
    entry.flag = static_cast<std::uint8_t>(flag);
    entry.best = best;
    // rule50 — неотрицательный int (<= INT_MAX), поэтому uint32_t хранит его
    // без потерь; отрицательные значения (вне контракта) зажимаем в 0.
    entry.rule50 = static_cast<std::uint32_t>(std::max(rule50, 0));
}

} // namespace pike
