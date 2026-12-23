// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include "position.h"

#include <cstdint>
#include <string>

namespace pike {

// Оценка в сантипешках с точки зрения стороны, которая ходит.
// Если загружена сеть (EvalFile) — используется она, иначе PeSTO.
int evaluate(const Position& pos);

// Рантайм-загрузка сети B1 для evaluate(); пустой путь / ошибка → PeSTO.
bool load_eval_network(const std::string& path, std::string& error);
void unload_eval_network();
bool has_eval_network();
std::uint64_t eval_network_parameters();
std::string eval_network_info();
// Сырой логит сети (для парити-тестов); требует has_eval_network().
float eval_network_logit(const Position& pos);

} // namespace pike
