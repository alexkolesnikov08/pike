// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include "position.h"

#include <cstdint>
#include <string>
#include <vector>

namespace pike {

// Веса B1 в версионном формате PKBN v1 (см. training/pike_train/export.py).
class Network {
  public:
    enum class Activation : std::uint32_t { Relu = 0, Silu = 1, Gelu = 2 };

    // Загрузить и проверить файл сети. При ошибке loaded() остаётся false,
    // error содержит причину. Уже загруженные веса не меняются до успеха.
    bool load(const std::string& path, std::string& error);

    bool loaded() const { return loaded_; }
    float logit(const Position& pos) const;
    int eval_cp(const Position& pos) const;
    std::uint64_t parameter_count() const;
    std::string describe() const;

  private:
    Activation activation_ = Activation::Silu;
    // dims_: [input, hidden..., output]
    std::vector<std::uint32_t> dims_;
    // Веса слоёв: weights_[l][in * out + out_idx] (транспонировано для axpy по
    // активным входам), biases_[l][out].
    std::vector<std::vector<float>> weights_;
    std::vector<std::vector<float>> biases_;
    // Буферы для промежуточных активаций; вычисление не потокобезопасно.
    mutable std::vector<float> scratch_a_;
    mutable std::vector<float> scratch_b_;
    bool loaded_ = false;
};

} // namespace pike
