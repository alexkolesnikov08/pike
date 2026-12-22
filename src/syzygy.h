// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include "position.h"

#include <memory>
#include <string_view>

namespace pike {

// Минимальная собственная поддержка Syzygy WDL/DTZ таблиц (формат .rtbw/.rtbz).
// Ядро без внешних зависимостей: файлы читаются стандартной библиотекой,
// разбор и индексация формата — в syzygy.cpp. Поддерживаются таблицы до 4
// фигур (безпешечные enc_type 0 и пешечные; 5–7 фигур пропускаются). Файл
// читается целиком в память при первой пробе, размер ограничен 1 ГиБ; битые
// файлы/тела проб не роняют и не вешают движок. Таблицы загружаются лениво;
// путь может содержать несколько каталогов через ':' (Unix) или ';' (Windows).
// Рокировка в таблицах не поддержана: позиции с castling rights не пробуются.
// En passant обрабатывается точно.
class SyzygyTablebase {
  public:
    struct LoadStats {
        int wdl = 0;
        int dtz = 0;
        int skipped = 0;
    };

    SyzygyTablebase();
    ~SyzygyTablebase();
    SyzygyTablebase(SyzygyTablebase&&) noexcept;
    SyzygyTablebase& operator=(SyzygyTablebase&&) noexcept;
    SyzygyTablebase(const SyzygyTablebase&) = delete;
    SyzygyTablebase& operator=(const SyzygyTablebase&) = delete;

    // Загружает (находит и проверяет заголовки) таблицы из списка каталогов.
    // Особые файлы просто пропускаются; ошибки не бросаются.
    LoadStats load(std::string_view paths);
    void clear();

    bool empty() const noexcept;
    int wdl_table_count() const noexcept;
    int dtz_table_count() const noexcept;

    // WDL с точки зрения стороны, которой ходить: -2..2
    // (+2 победа по 50-ходовому правилу, +1 cursed win, 0 ничья,
    //  -1 blessed loss, -2 поражение). Считается как при rule50 == 0;
    // взятия разрешаются рекурсивно, en passant учитывается точно.
    // false — таблица/зависимость недоступна или позиция с рокировкой.
    bool probe_wdl(Position& pos, int& wdl) const;

    // DTZ с точки зрения стороны, которой ходить (см. семантику Syzygy):
    // win: >0 (1..100 при 50-move win, >100 cursed), loss: <0, draw: 0.
    // false — DTZ/зависимость недоступна или позиция с рокировкой.
    bool probe_dtz(Position& pos, int& dtz) const;

  private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

// Классификация сырого Syzygy WDL (-2..2) с учётом текущего rule50 и
// Syzygy50MoveRule: outcome = -1/0/+1. При fifty_move_rule=true:
// ±1 (cursed win / blessed loss) -> 0; ±2 при rule50>0 требуют DTZ
// (has_dtz=true, знак dtz совпадает со знаком raw_wdl): победа/поражение
// подтверждаются при rule50+|dtz| <= 99, при >= 101 позиция — ничья по
// 50-ходовому правилу; на границе 100 возвращается false (нужен fallback).
// При fifty_move_rule=false ±1 и ±2 дают знак raw_wdl, dtz не нужен.
bool classify_syzygy_wdl(int raw_wdl, int rule50, bool fifty_move_rule, int dtz, bool has_dtz,
                         int& outcome);

} // namespace pike
