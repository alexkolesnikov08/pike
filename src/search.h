#pragma once

#include "position.h"

#include <atomic>
#include <cstdint>
#include <functional>
#include <vector>

namespace pike {

struct SearchLimits {
    int depth = 0;           // 0 — выбрать по времени/по умолчанию
    long long movetime = -1; // мс, -1 — без ограничения
    long long nodes = 0;     // 0 — без ограничения
    bool infinite = false;
};

struct SearchInfo {
    int depth = 0;
    int score = 0;
    std::uint64_t nodes = 0;
    int time_ms = 0;
    std::vector<Move> pv;
};

struct SearchResult {
    Move best = MOVE_NONE;
    int score = 0;
    int depth = 0;
    std::uint64_t nodes = 0;
};

using SearchInfoCallback = std::function<void(const SearchInfo&)>;

// Поиск работает с копией позиции. stop читается из другого потока.
SearchResult search(Position pos, const SearchLimits& limits, const std::atomic<bool>& stop,
                    const SearchInfoCallback& on_info = {});

} // namespace pike
