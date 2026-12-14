#include "bitboard.h"
#include "uci.h"

int main() {
    pike::init_bitboards();
    pike::UCI uci;
    uci.loop();
    return 0;
}
