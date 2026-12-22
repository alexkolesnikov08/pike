// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include "position.h"
#include "search.h"
#include "syzygy.h"
#include "tt.h"

#include <atomic>
#include <condition_variable>
#include <cstddef>
#include <mutex>
#include <sstream>
#include <string_view>
#include <thread>
#include <vector>

namespace pike {

class UCI {
  public:
    explicit UCI(std::size_t hash_mb = 32);
    void loop();
    // Fuzz-вход: разбирает команды как loop(), но без запуска поиска,
    // без аллокации Hash и без perft/bench; вывод подавлен.
    void fuzz_input(std::string_view input);

  private:
    struct Limits {
        long long wtime = -1;
        long long btime = -1;
        long long winc = 0;
        long long binc = 0;
        long long movetime = -1;
        int movestogo = 0;
        int depth = 0;
        long long nodes = 0;
        bool infinite = false;
        bool ponder = false;
        std::vector<Move> searchmoves;
    };

    void send(std::string_view line);

    void cmd_uci();
    bool process_line(const std::string& line);
    void cmd_position(std::istringstream& is);
    void cmd_go(std::istringstream& is);
    void cmd_perft(std::istringstream& is);
    void cmd_bench();
    void cmd_display();
    void cmd_setoption(std::istringstream& is);

    void start_search(const Limits& limits);
    // emit_bestmove=false используют quit/EOF и синхронные команды: GUI уже не
    // ждёт ход, лишний bestmove только ломает протокол.
    void stop_search(bool emit_bestmove = true);
    // Применимость сохранённого предсказания (last bestmove + ponder reply) к
    // текущей pos_. Три состояния:
    // - None: предсказание неприменимо (fallback);
    // - Parent: pos_ — после нашего хода M (нестандартный поток position ...
    //   moves M), нужно применить R к копии;
    // - Child: pos_ уже после M+R (стандартный поток position ... moves M R),
    //   применять R не нужно.
    // Читает состояние предсказания под bestmove_mutex_ (пишется из потока
    // поиска при выдаче bestmove). При Parent/Child возвращает R в reply_out.
    enum class PredictionKind { None, Parent, Child };
    PredictionKind prediction_usable(Move& reply_out);
    // Сохранить last bestmove и предсказанный ответ для следующего go ponder.
    // Вызывается под удерживаемым bestmove_mutex_.
    void record_prediction(const Position& searched, const SearchResult& result);

    Position pos_;
    std::thread search_thread_;
    std::atomic<bool> stop_{false};
    std::atomic<bool> ponderhit_{false};
    // Событийное ожидание ponderhit/stop в поисковом потоке. Изменение
    // флагов и notify выполняются под wait_mutex_, чтобы не потерять wakeup
    // между проверкой предиката и засыпанием.
    std::mutex wait_mutex_;
    std::condition_variable wait_cv_;
    // Решение «печатать ли bestmove» и установка suppress в stop_search(false)
    // сериализуются отдельным мьютексом; во время join он не удерживается.
    bool suppress_bestmove_ = false;
    bool fuzz_mode_ = false;
    std::mutex bestmove_mutex_;
    std::mutex output_mutex_;
    TranspositionTable tt_;
    // Move Overhead (UCI-опция): запас на оверхед интерфейса, 0..5000 мс.
    // ucinewgame значение не сбрасывает.
    int move_overhead_ms_ = kDefaultMoveOverheadMs;
    // Переносимое между ходами состояние эвристик поиска; сбрасывается на
    // ucinewgame, сохраняется между position/go без ucinewgame.
    SearchState search_state_;
    // Предсказание ответа для настоящего pondering: последний напечатанный
    // bestmove, ключи позиций после M и после M+R и предсказанный ответ
    // соперника. Переживает position ... moves M (Parent) и position ...
    // moves M R (Child); сбрасывается на ucinewgame и проверяется на
    // last_move/ключ/легальность перед go ponder.
    Move last_bestmove_ = MOVE_NONE;
    Move ponder_reply_ = MOVE_NONE;
    Key ponder_parent_key_ = 0;
    Key ponder_child_key_ = 0;
    // UCI-опция Ponder (check, default false): GUI включает pondering.
    // Значение сохраняется через ucinewgame; на поиск/вывод ponder не влияет.
    bool ponder_option_ = false;
    // Syzygy: загруженные таблицы и опции; ucinewgame их не сбрасывает.
    SyzygyTablebase syzygy_;
    std::string syzygy_path_;
    int syzygy_probe_depth_ = 1;
    int syzygy_probe_limit_ = 7;
    bool syzygy_50_move_rule_ = true;
};

} // namespace pike
