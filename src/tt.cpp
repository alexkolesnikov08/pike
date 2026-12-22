// SPDX-License-Identifier: GPL-3.0-or-later
#include "tt.h"

#include <algorithm>

namespace pike {

namespace {

// Диапазон int16, представимый в TTEntry::eval; NO_EVAL зарезервирован под
// «нет оценки», поэтому верхняя граница на единицу меньше.
constexpr int kTTEvalMin = -32768;
constexpr int kTTEvalMax = NO_EVAL - 1;

std::int16_t encode_eval(int eval) noexcept {
    if (eval < kTTEvalMin || eval > kTTEvalMax) {
        return static_cast<std::int16_t>(NO_EVAL);
    }
    return static_cast<std::int16_t>(eval);
}

std::int16_t encode_depth(int depth) noexcept {
    return static_cast<std::int16_t>(std::clamp(depth, -32768, 32767));
}

} // namespace

TranspositionTable::TranspositionTable(std::size_t megabytes) {
    resize(megabytes);
}

void TranspositionTable::resize(std::size_t megabytes) {
    const std::size_t bytes = std::max<std::size_t>(1, megabytes) * 1024 * 1024;
    std::size_t count = std::max<std::size_t>(1024, bytes / sizeof(TTCluster));

    // Размер таблицы — степень двойки, чтобы индекс был key & mask.
    std::size_t power = 1;
    while (power <= count / 2) {
        power <<= 1;
    }
    std::vector<TTCluster> fresh(power);
    clusters_.swap(fresh); // старый буфер освобождается сразу, в т.ч. при уменьшении
    mask_ = power - 1;
    new_generation();
}

void TranspositionTable::swap(TranspositionTable& other) noexcept {
    clusters_.swap(other.clusters_);
    std::swap(mask_, other.mask_);
    std::swap(generation_, other.generation_);
}

void TranspositionTable::clear() {
    std::fill(clusters_.begin(), clusters_.end(), TTCluster{});
    new_generation();
}

void TranspositionTable::new_generation() noexcept {
    generation_ = static_cast<std::uint8_t>(generation_ + 1U);
}

const TTEntry* TranspositionTable::probe(Key key) const {
    if (clusters_.empty()) {
        return nullptr;
    }
    const TTCluster& cluster = clusters_[key & mask_];
    for (const TTEntry& entry : cluster.entries) {
        // Пустая запись (после clear/resize) имеет key=0 и depth=-1; валидные
        // store пишут depth >= 0 (search — только >= 1), поэтому ключ 0 по
        // пустой записи попаданием не считается.
        if (entry.key == key && entry.depth >= 0) {
            return &entry;
        }
    }
    return nullptr;
}

void TranspositionTable::store(Key key, Key history, int depth, int score, int flag, Move best,
                               int rule50, int eval) {
    if (clusters_.empty()) {
        return;
    }
    TTCluster& cluster = clusters_[key & mask_];
    const std::int16_t stored_depth = encode_depth(depth);
    TTEntry* target = nullptr;

    // 1. Обновление существующей записи с тем же ключом. Запись старого
    // поколения заменяется даже более мелкой новой; в пределах одного
    // поколения мелкая запись не затирает глубокую.
    for (TTEntry& entry : cluster.entries) {
        if (entry.depth >= 0 && entry.key == key) {
            if (entry.generation == generation_ && stored_depth < entry.depth) {
                return;
            }
            target = &entry;
            break;
        }
    }

    if (target == nullptr) {
        // 2. Пустой слот.
        for (TTEntry& entry : cluster.entries) {
            if (entry.depth < 0) {
                target = &entry;
                break;
            }
        }
    }
    if (target == nullptr) {
        // 3. Устаревшее поколение: вытесняется первым, даже если запись
        // глубже новой; из двух старых выбираем более мелкую.
        for (TTEntry& entry : cluster.entries) {
            if (entry.generation != generation_) {
                if (target == nullptr || entry.depth < target->depth) {
                    target = &entry;
                }
            }
        }
    }
    if (target == nullptr) {
        // 4. Оба слота текущего поколения: жертва — более мелкая запись;
        // при равной глубине обновляется первый слот. Если новая запись
        // мельче обеих, она не сохраняется (глубинный приоритет).
        target = &cluster.entries[0];
        for (std::size_t i = 1; i < kTTClusterSize; ++i) {
            if (cluster.entries[i].depth < target->depth) {
                target = &cluster.entries[i];
            }
        }
        if (stored_depth < target->depth) {
            return;
        }
    }

    const bool same_key = target->depth >= 0 && target->key == key;
    const std::int16_t encoded_eval = encode_eval(eval);
    // Не теряем уже известную static eval позиции, если новый store пришёл
    // без неё (эвристики/ветка не вызывали evaluate()).
    const std::int16_t kept_eval = same_key && encoded_eval == NO_EVAL && target->eval != NO_EVAL
                                       ? target->eval
                                       : encoded_eval;
    target->key = key;
    target->history = history;
    target->depth = stored_depth;
    target->score = score;
    target->flag = static_cast<std::uint8_t>(flag);
    target->best = best;
    // rule50 — неотрицательный int (<= INT_MAX), поэтому uint32_t хранит его
    // без потерь; отрицательные значения (вне контракта) зажимаем в 0.
    target->rule50 = static_cast<std::uint32_t>(std::max(rule50, 0));
    target->eval = kept_eval;
    target->generation = generation_;
}

} // namespace pike
