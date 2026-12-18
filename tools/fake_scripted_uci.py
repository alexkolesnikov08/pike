#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Скриптованный UCI-движок для калибровки измерительного стенда.

Не играет в шахматы: по очереди выдаёт заранее известные легальные ходы
(fool's mate для чёрных, мат ферзём для белых), поэтому исход каждой партии
и каждой пары предопределён. Нужен только для проверки того, что fastchess
и tools/measure.py считают Elo и пары правильно.

Роли A и B задаются аргументами. Пары считаются по два `ucinewgame` подряд;
при concurrency=1 и restart=off процессы A и B видят одинаковый номер партии.

Шаблоны (10 пар на период):
  p65 — 3 пары A выигрывает оба цвета, 7 пар делятся (белые выигрывают):
        счёт A = 13/20 = 65%, Elo = +107.54.
  p35 — 3 пары B выигрывает оба цвета, 7 пар делятся:
        счёт A = 7/20 = 35%, Elo = -107.54.
  p50 — 5 пар A выигрывает оба цвета, 5 пар B выигрывает оба цвета:
        счёт A = 50%, Elo = 0.

Запускать только с профилем calibration (без книги, concurrency=1,
restart=off).
"""

from __future__ import annotations

import argparse
import sys

SCRIPTS: dict[str, list[str]] = {
    # 1. e4 f6 2. d4 g5 3. Qh5# — мат белыми.
    "white": ["e2e4", "f7f6", "d2d4", "g7g5", "d1h5"],
    # 1. f3 e5 2. g4 Qh4# — мат чёрными.
    "black": ["f2f3", "e7e5", "g2g4", "d8h4"],
}


def desired_script(pattern: str, pair_index: int, role: str, my_is_white: bool) -> str:
    period = pair_index % 10
    if pattern in ("p65", "p35") and period >= 3:
        # 7 пар из 10 делятся: белые выигрывают в обеих партиях пары.
        return "white"
    if pattern == "p65":
        winner_role = "A" if period < 3 else "B"
    elif pattern == "p35":
        winner_role = "B" if period < 3 else "A"
    elif pattern == "p50":
        winner_role = "A" if period < 5 else "B"
    else:
        raise ValueError(f"неизвестный шаблон {pattern!r}")
    i_win = winner_role == role
    return "white" if (my_is_white == i_win) else "black"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--role", choices=("A", "B"), required=True)
    parser.add_argument("--pattern", choices=("p65", "p35", "p50"), default="p65")
    args = parser.parse_args()

    game = 0
    moves: list[str] = []
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        parts = line.split()
        cmd = parts[0]
        if cmd == "uci":
            print(f"id name FakeScripted{args.role}", flush=True)
            print("id author Pike calibration", flush=True)
            print("uciok", flush=True)
        elif cmd == "isready":
            print("readyok", flush=True)
        elif cmd == "ucinewgame":
            game += 1
        elif cmd == "position":
            if "moves" in parts:
                moves = parts[parts.index("moves") + 1 :]
            else:
                moves = []
        elif cmd == "go":
            pair_index = (game - 1) // 2
            my_is_white = len(moves) % 2 == 0
            script = desired_script(args.pattern, pair_index, args.role, my_is_white)
            script_moves = SCRIPTS[script]
            if len(moves) >= len(script_moves):
                print("bestmove 0000", flush=True)
                continue
            print(f"bestmove {script_moves[len(moves)]}", flush=True)
        elif cmd == "quit":
            break
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
