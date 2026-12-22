// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include "types.h"

#include <cstddef>
#include <cstdint>
#include <type_traits>
#include <vector>

namespace pike {

enum TTFlag : int {
    TT_EXACT = 0,
    TT_LOWER = 1,
    TT_UPPER = 2,
};

// Сентинел «static eval не вычислен». Реальные оценки evaluate() для
// легальных позиций далеко внутри int16 (максимум порядка 17000 cp), а
// значения вне представимого диапазона (включая сам сентинел) хранятся как
// NO_EVAL — «нет оценки».
constexpr int NO_EVAL = 32767;

struct TTEntry {
    Key key = 0;
    // Хэш множества ключей обратимых позиций текущего контекста.
    // Консервативно: транспозиция с другим множеством промежуточных позиций
    // не использует cutoff, зато исключены ложные оценки из чужой истории.
    Key history = 0;
    int score = 0;
    // Точное значение счётчика 50 ходов (0..INT_MAX): uint32_t, чтобы
    // значения >= 255 не сливались с 255.
    std::uint32_t rule50 = 0;
    // Static eval позиции (от стороны хода) или NO_EVAL. Оценка зависит
    // только от позиции (ключ), не от history/rule50, поэтому её можно
    // переиспользовать при любом совпавшем key.
    std::int16_t eval = static_cast<std::int16_t>(NO_EVAL);
    // Глубина записи; -1 — пустой слот. Поиск ограничен kMaxSearchDepth=128,
    // поэтому int16 достаточно; depth=-1 отличает пустой слот от валидного.
    std::int16_t depth = -1;
    Move best = MOVE_NONE;
    std::uint8_t flag = TT_EXACT;
    // Поколение поиска: записи другой generation считаются устаревшими и
    // уступают новым даже при меньшей глубине.
    std::uint8_t generation = 0;

    bool has_eval() const noexcept { return eval != NO_EVAL; }
};

static_assert(sizeof(TTEntry) == 32, "TTEntry должен занимать 32 байта");
static_assert(alignof(TTEntry) == 8, "TTEntry должен быть выровнен на 8 байт");
static_assert(std::is_trivially_copyable_v<TTEntry>, "TTEntry должен быть trivially copyable");

// Кластер из двух записей — ровно одна 64-байтовая кэш-линия. Две позиции с
// одинаковым индексом кластера могут сосуществовать, пока одна не вытеснена
// по generation/глубине.
constexpr std::size_t kTTClusterSize = 2;

struct alignas(64) TTCluster {
    TTEntry entries[kTTClusterSize];
};

static_assert(sizeof(TTCluster) == 64, "TTCluster должен занимать 64 байта");
static_assert(alignof(TTCluster) == 64, "TTCluster должен быть выровнен на 64 байта");
static_assert(std::is_trivially_copyable_v<TTCluster>, "TTCluster должен быть trivially copyable");

// Размер таблицы — наибольшая степень двойки, не превышающая запрошенный
// объём в мегабайтах: индекс кластера считается как key & mask. Фактический
// объём поэтому не больше запрошенного (для некратных размеров может быть
// меньше почти вдвое; для 1/2/4/8/16/32/64/128/256/512 МБ при
// sizeof(TTCluster)=64 выделяется ровно запрошенное).
class TranspositionTable {
  public:
    explicit TranspositionTable(std::size_t megabytes = 16);
    void resize(std::size_t megabytes);
    // Атомарная подмена содержимого (оба буфера уже выделены): после неё
    // старый буфер остаётся в other и освобождается его деструктором.
    void swap(TranspositionTable& other) noexcept;
    // Очистка и переход к новому поколению: старые записи удаляются, а
    // generation увеличивается (uint8_t, переполнение по модулю 256 безопасно).
    void clear();
    // Новое поколение поиска (вызывается в начале каждого search()):
    // записи прошлых поисков становятся устаревшими и вытесняются первыми.
    void new_generation() noexcept;

    const TTEntry* probe(Key key) const;
    // eval — static eval позиции или NO_EVAL. При обновлении той же записи
    // без новой оценки (NO_EVAL) прежняя сохранённая eval не теряется.
    void store(Key key, Key history, int depth, int score, int flag, Move best, int rule50,
               int eval = NO_EVAL);

    std::uint8_t generation() const noexcept { return generation_; }
    std::size_t cluster_count() const noexcept { return clusters_.size(); }
    std::size_t entry_count() const noexcept { return clusters_.size() * kTTClusterSize; }

  private:
    std::vector<TTCluster> clusters_;
    std::size_t mask_ = 0;
    std::uint8_t generation_ = 0;
};

} // namespace pike
