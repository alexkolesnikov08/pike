#pragma once

#include "position.h"

#include <atomic>
#include <mutex>
#include <random>
#include <sstream>
#include <string_view>
#include <thread>

namespace pike {

class UCI {
  public:
    UCI();
    void loop();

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
    };

    void send(std::string_view line);

    void cmd_uci();
    void cmd_position(std::istringstream& is);
    void cmd_go(std::istringstream& is);
    void cmd_perft(std::istringstream& is);
    void cmd_bench();
    void cmd_display();

    void start_search(const Limits& limits);
    // emit_bestmove=false используют quit/EOF и синхронные команды: GUI уже не
    // ждёт ход, лишний bestmove только ломает протокол.
    void stop_search(bool emit_bestmove = true);
    static Move pick_random_legal_move(Position& pos, std::mt19937_64& rng);

    Position pos_;
    std::thread search_thread_;
    std::atomic<bool> stop_{false};
    std::atomic<bool> suppress_bestmove_{false};
    std::mutex output_mutex_;
    std::mt19937_64 fallback_rng_;
};

} // namespace pike
