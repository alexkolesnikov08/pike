// SPDX-License-Identifier: GPL-3.0-or-later
#include "bitboard.h"
#include "uci.h"

#include <csignal>

int main() {
#ifdef SIGPIPE
    // GUI может закрыть pipe раньше, чем движок допишет bestmove.
    std::signal(SIGPIPE, SIG_IGN);
#endif
    pike::init_bitboards();
    pike::UCI uci;
    uci.loop();
    return 0;
}
