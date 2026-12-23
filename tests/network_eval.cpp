// SPDX-License-Identifier: GPL-3.0-or-later
// Вспомогательный бинарник для парити-проверки Python↔C:
// pike_network_eval <network.pkbn> <fens.txt>
// Печатает строки "<logit>\t<cp>\t<fen>" для каждого FEN из файла.

#include "bitboard.h"
#include "eval.h"
#include "position.h"

#include <fstream>
#include <iomanip>
#include <iostream>
#include <string>

using namespace pike;

int main(int argc, char** argv) {
    if (argc != 3) {
        std::cerr << "usage: pike_network_eval <network.pkbn> <fens.txt>\n";
        return 2;
    }
    init_bitboards();
    std::string error;
    if (!load_eval_network(argv[1], error)) {
        std::cerr << "network load failed: " << error << '\n';
        return 3;
    }
    std::ifstream input(argv[2]);
    if (!input) {
        std::cerr << "cannot open fens file\n";
        return 4;
    }
    std::string fen;
    while (std::getline(input, fen)) {
        if (!fen.empty() && fen.back() == '\r') {
            fen.pop_back();
        }
        if (fen.empty()) {
            continue;
        }
        Position pos;
        if (!pos.set(fen)) {
            std::cerr << "bad fen: " << fen << '\n';
            return 5;
        }
        const float logit = eval_network_logit(pos);
        const int cp = evaluate(pos);
        std::cout << std::setprecision(9) << logit << '\t' << cp << '\t' << fen << '\n';
    }
    return 0;
}
