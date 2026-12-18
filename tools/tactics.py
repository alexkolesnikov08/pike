#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Тактическая/стратегическая сюита STS v6 (1188 позиций) для guardrail.

Сюита: STS1-STS15_LAN_v6.epd (fsmosca/STS-Rating, MIT; 1188 позиций,
у каждой один лучший ход c9[0], отобранный с отрывом >=10 cp от второго).
Ожидаемый SHA256: 8638fdf0d0355cd498cb8002ca95feb7e9db0f5f6eb6fc9926be04a6e83673a6.

Пример:
    python3 tools/tactics.py run --engine-cmd ./build/pike --engine-name PikeP3 \\
        --engine-opt option.Hash=32 --movetime-ms 1000 --jobs 8 \\
        --suite bench/suites/STS1-STS15_LAN_v6.epd --out-dir bench/runs/tactics-p3-1s
    python3 tools/tactics.py compare --a A.json --b B.json
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import json
import math
import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import measure  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SUITE = REPO_ROOT / "bench/suites/STS1-STS15_LAN_v6.epd"
EXPECTED_SHA = "8638fdf0d0355cd498cb8002ca95feb7e9db0f5f6eb6fc9926be04a6e83673a6"
MOVE_RE = re.compile(
    r"^bestmove\s+([a-h][1-8][a-h][1-8][qrbn]?)"
    r"(?:\s+ponder\s+([a-h][1-8][a-h][1-8][qrbn]?))?\s*$"
)
UCI_MOVE_RE = re.compile(r"^[a-h][1-8][a-h][1-8][qrbn]?$")
# Маркеры ошибки в строках «info string ...» от движка (case-insensitive
# подстрочный поиск по уже приведённой к lower строке). Список включает
# формулировки Pike: «failed to set position», «Hash resize failed».
_ENGINE_INFO_ERROR_MARKERS = (
    "invalid",
    "illegal",
    "unexpected",
    "unknown",
    "must be",
    "requires",
    "not supported",
    "missing",
    "error",
    "failed",
    "expected",
    "cannot",
    "can not",
    "unable",
    "rejected",
    "denied",
    "out of memory",
    "resize failed",
)


_LAN_MOVE_RE = re.compile(r"^([a-h][1-8])[x-]?([a-h][1-8])(?:=?([qrbn]))?$")


def _require_path_arg(value: Any, what: str) -> Path:
    """Путь из программного Namespace: str/bytes/os.PathLike, иначе ValueError.

    ``Path(None)`` и кастомный PathLike с bytes-``__fspath__`` бросают
    необработанный TypeError вместо понятной ошибки с именем опции;
    main() ловит ValueError и печатает «ошибка: ...» без трейсбека.
    Нормализуем через ``os.fsdecode(os.fspath(...))`` (str/bytes/PathLike,
    включая bytes-``__fspath__``); невалидные значения (``__fspath__``
    вернул не str/bytes, None/int/bool, пустой путь) — ValueError.
    """
    if isinstance(value, bool) or not isinstance(value, (str, bytes, os.PathLike)):
        raise ValueError(f"{what}: ожидается путь (строка), получено {value!r}")
    try:
        raw = os.fspath(value)
    except (TypeError, ValueError, OSError) as exc:
        raise ValueError(
            f"{what}: ожидается путь (строка), получено {value!r}"
        ) from exc
    if not isinstance(raw, (str, bytes)):
        raise ValueError(f"{what}: ожидается путь (строка), получено {value!r}")
    try:
        text = os.fsdecode(raw)
    except (TypeError, ValueError, OSError) as exc:
        raise ValueError(
            f"{what}: ожидается путь (строка), получено {value!r}"
        ) from exc
    if text == "":
        raise ValueError(f"{what}: путь не должен быть пустым, получено {value!r}")
    return Path(text)


def _optional_path_arg(value: Any, what: str) -> Path | None:
    """Опциональный путь: None/пустая строка — None, иначе строгий путь.

    Truthiness-проверка (``if args.out_dir``/``if args.json``) молча
    превращала falsy-нестроковые 0/False/[] в «путь не задан» (дефолтный
    каталог/без JSON) вместо ValueError.
    """
    if value is None or (isinstance(value, str) and value == ""):
        return None
    return _require_path_arg(value, what)


def _engine_opt_list(value: Any) -> list[Any]:
    """--engine-opt: None → [], list/tuple → list, иначе ValueError.

    ``list(args.engine_opt or [])`` превращал строку ``"option.Hash=16"``
    в список символов до validate_engine_spec.
    """
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    raise ValueError(
        f"--engine-opt должен быть списком строк, получено {value!r}"
    )


def _engine_args_str(value: Any) -> str:
    """--engine-args из программного Namespace: только str, иначе ValueError.

    ``args.engine_args or ""`` маскировал None/[]/0/False в валидную
    пустую строку; контракт EngineSpec запрещает нестроковые args.
    Отсутствующий атрибут обрабатывает вызывающий через getattr(..., "").
    """
    if not isinstance(value, str):
        raise ValueError(
            f"--engine-args должен быть строкой, получено {value!r}"
        )
    return value


def _validate_timeout(value: Any, what: str = "timeout") -> float:
    """Строгий timeout: int/float (не bool), конечный, > 0; иначе ValueError.

    ``True`` раньше проходил как 1.0, а ``"10"`` давал TypeError из
    math.isfinite вместо ValueError до запуска процесса.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{what} (timeout) должен быть конечным числом > 0 "
            f"(не bool и не строка), получено {value!r}"
        )
    try:
        numeric = float(value)
    except (OverflowError, TypeError, ValueError):
        # Огромный int (10**400) бросает OverflowError из float(), а не
        # ValueError; для вызывающих это тот же невалидный timeout.
        raise ValueError(
            f"{what} (timeout) должен быть конечным числом > 0 "
            f"(не bool и не строка), получено {value!r}"
        ) from None
    if not math.isfinite(numeric) or not numeric > 0:
        raise ValueError(
            f"{what} (timeout) должен быть конечным числом > 0 "
            f"(не bool и не строка), получено {value!r}"
        )
    return numeric


# Верхняя граница movetime: 2**31-1 мс (INT_MAX, как в UCI). Дальше по коду
# movetime_ms / 1000.0 участвует в float-арифметике ожидания bestmove;
# int вида 10**20/10**400 бросал там OverflowError на каждой позиции
# вместо раннего ValueError.
_MOVETIME_MS_MAX = 2**31 - 1


def _validate_movetime_ms(value: Any, what: str = "--movetime-ms") -> int:
    """Строгий movetime: int (не bool), > 0 и <= 2**31-1; иначе ValueError."""
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value <= 0
        or value > _MOVETIME_MS_MAX
    ):
        raise ValueError(
            f"{what} должен быть целым > 0 и <= {_MOVETIME_MS_MAX} "
            f"(2**31-1), получено {value!r}"
        )
    return value


def _same_from_to(move: str) -> bool:
    """True, если UCI-ход ведёт из клетки в ту же клетку (``a1a1``)."""
    return len(move) >= 4 and move[:2] == move[2:4]


def _normalized_uci_move(token: str) -> str | None:
    """Нормализовать UCI/LAN-ход в lower UCI; None — если формат не тот.

    Принимаются формы ``e2e4``, ``e2-e4``, ``e4xd5``, ``e7xe8=Q``,
    ``e7e8q`` (lower). SAN (``Nf6``, ``exd5``) по-прежнему отвергается:
    у него нет клетки начала в UCI-смысле, сравнивать с bestmove нельзя.
    Ход из клетки в ту же («a1a1», «a1-a1», «a1xa1») не ход — None.
    """
    normalized = token.strip().lower()
    match = _LAN_MOVE_RE.fullmatch(normalized)
    if match is None:
        return None
    if match.group(1) == match.group(2):
        return None
    promo = match.group(3) or ""
    return f"{match.group(1)}{match.group(2)}{promo}"


def _fen_attacked(
    grid: dict[tuple[int, int], str], target: tuple[int, int], by_white: bool
) -> bool:
    """Атакуется ли клетка ``target`` фигурами цвета ``by_white``.

    Зеркало ``Position::is_attacked`` (src/position.cpp): пешки, кони,
    король и скользящие слоны/ладьи/ферзи с перекрытием своими фигурами.
    """
    file_no, rank = target

    def piece_at(f: int, r: int) -> str | None:
        if 0 <= f <= 7 and 1 <= r <= 8:
            return grid.get((f, r))
        return None

    pawn = "P" if by_white else "p"
    pawn_rank = rank - 1 if by_white else rank + 1
    if pawn in (piece_at(file_no - 1, pawn_rank), piece_at(file_no + 1, pawn_rank)):
        return True
    knight = "N" if by_white else "n"
    for df, dr in (
        (1, 2), (2, 1), (2, -1), (1, -2),
        (-1, -2), (-2, -1), (-2, 1), (-1, 2),
    ):
        if piece_at(file_no + df, rank + dr) == knight:
            return True
    king = "K" if by_white else "k"
    for df in (-1, 0, 1):
        for dr in (-1, 0, 1):
            if (df or dr) and piece_at(file_no + df, rank + dr) == king:
                return True
    diagonal_attackers = ("B", "Q") if by_white else ("b", "q")
    straight_attackers = ("R", "Q") if by_white else ("r", "q")
    for directions, attackers in (
        (((1, 1), (1, -1), (-1, 1), (-1, -1)), diagonal_attackers),
        (((1, 0), (-1, 0), (0, 1), (0, -1)), straight_attackers),
    ):
        for df, dr in directions:
            step_file, step_rank = file_no + df, rank + dr
            while 0 <= step_file <= 7 and 1 <= step_rank <= 8:
                found = grid.get((step_file, step_rank))
                if found is not None:
                    if found in attackers:
                        return True
                    break
                step_file += df
                step_rank += dr
    return False


def _fen_move_legality_detail(fen_fields: list[str], move: str) -> str | None:
    """Детали первой причины, почему ``move`` нелегален в позиции FEN; None — легален.

    Независимая проверка легальности UCI-хода (только stdlib): фигура
    на клетке начала принадлежит ходящей стороне; паттерн движения
    (пешка с двойным ходом/взятием/проходом/промоушеном, конь, слон/
    ладья/ферзь со свободным путём, король, рокировка с правами,
    пустым путём и без шаха на клетках короля); взятия своей фигуры
    и чужого короля запрещены; после применения хода свой король не
    под шахом. FEN здесь предполагается структурно валидным (compare
    проверяет это раньше), но разбор защищён от битых полей.
    """
    if len(fen_fields) < 4:
        return (
            f"FEN {fen_fields!r}: нужно минимум 4 поля, "
            f"получено {len(fen_fields)}"
        )
    board_field, side, castling, ep = fen_fields[:4]
    if side not in ("w", "b"):
        return f"сторона хода {side!r} в FEN: нужно 'w' или 'b'"
    grid: dict[tuple[int, int], str] = {}
    rows = board_field.split("/")
    if len(rows) != 8:
        return f"доска {board_field!r} в FEN: нужно 8 рангов, получено {len(rows)}"
    for row_index, row in enumerate(rows):
        rank = 8 - row_index
        file_no = 0
        for ch in row:
            if ch in "12345678":
                file_no += int(ch)
            elif ch in "pnbrqkPNBRQK" and file_no < 8:
                grid[(file_no, rank)] = ch
                file_no += 1
            else:
                return f"доска {board_field!r} в FEN: недопустимый символ {ch!r}"
            if file_no > 8:
                return f"доска {board_field!r} в FEN: ранг шире 8 клеток"
        if file_no != 8:
            return f"доска {board_field!r} в FEN: ранг {row!r} не даёт 8 клеток"
    if UCI_MOVE_RE.fullmatch(move) is None:
        return (
            f"ход {move!r} не UCI-ход ([a-h][1-8][a-h][1-8][qrbn]?)"
        )
    from_sq = (ord(move[0]) - ord("a"), int(move[1]))
    to_sq = (ord(move[2]) - ord("a"), int(move[3]))
    if from_sq == to_sq:
        return f"ход {move!r} из клетки в неё же"
    from_name, to_name = move[:2], move[2:4]
    promo = move[4:]
    white = side == "w"
    piece = grid.get(from_sq)
    if piece is None:
        return f"на клетке {from_name} нет фигуры, которой можно ходить {move!r}"
    if piece.isupper() != white:
        return (
            f"фигура {piece!r} на клетке {from_name} принадлежит стороне, "
            f"не ходящей сейчас (ход {move!r})"
        )
    target = grid.get(to_sq)
    if target is not None and target.isupper() == white:
        return f"взятие своей фигуры {target!r} на клетке {to_name} запрещено (ход {move!r})"
    if target is not None and target.lower() == "k":
        return f"взятие чужого короля {target!r} на клетке {to_name} запрещено (ход {move!r})"
    from_file, from_rank = from_sq
    to_file, to_rank = to_sq
    df, dr = to_file - from_file, to_rank - from_rank
    kind = piece.lower()
    if kind == "p":
        last_rank = 8 if white else 1
        if to_rank == last_rank and not promo:
            return (
                f"ход пешки {move!r} на последнюю горизонталь требует "
                "суффикса промоушена [qrbn]"
            )
        if to_rank != last_rank and promo:
            return (
                f"суффикс промоушена в ходе {move!r} допустим только при "
                "ходе пешки на последнюю горизонталь"
            )
    elif promo:
        return f"суффикс промоушена в ходе {move!r} допустим только для пешки"

    def square_name(sq: tuple[int, int]) -> str:
        return f"{chr(ord('a') + sq[0])}{sq[1]}"

    def path_clear() -> bool:
        steps = max(abs(df), abs(dr))
        step_file = (df > 0) - (df < 0)
        step_rank = (dr > 0) - (dr < 0)
        for i in range(1, steps):
            if (from_file + step_file * i, from_rank + step_rank * i) in grid:
                return False
        return True

    # Рокировка: король с домашней клетки на g/c того же ранга. Дальше
    # обычной клетки король так не ходит, поэтому проверяем отдельно:
    # право в поле castling, ладья на месте, путь пуст, король не стоит
    # и не проходит под шахом.
    home_rank = 1 if white else 8
    if (
        kind == "k"
        and from_sq == (4, home_rank)
        and to_sq in ((6, home_rank), (2, home_rank))
    ):
        kingside = to_sq == (6, home_rank)
        flag = ("K" if kingside else "Q") if white else ("k" if kingside else "q")
        if castling == "-" or flag not in castling:
            return (
                f"рокировка {move!r} без права {flag!r} "
                f"(поле рокировки FEN: {castling!r})"
            )
        rook_sq = (7, home_rank) if kingside else (0, home_rank)
        rook_piece = "R" if white else "r"
        if grid.get(rook_sq) != rook_piece:
            return (
                f"рокировка {move!r}: на клетке {square_name(rook_sq)} нет ладьи "
                f"{rook_piece!r}"
            )
        between = (
            [(5, home_rank), (6, home_rank)]
            if kingside
            else [(3, home_rank), (2, home_rank), (1, home_rank)]
        )
        for sq in between:
            if sq in grid:
                return (
                    f"путь рокировки {move!r} занят фигурой "
                    f"{grid[sq]!r} на клетке {square_name(sq)}"
                )
        king_path = (
            [from_sq, (5, home_rank), to_sq]
            if kingside
            else [from_sq, (3, home_rank), to_sq]
        )
        for sq in king_path:
            if _fen_attacked(grid, sq, by_white=not white):
                return (
                    f"рокировка {move!r} недопустима: король на клетке "
                    f"{square_name(sq)} под шахом"
                )
        new_grid = dict(grid)
        del new_grid[from_sq]
        del new_grid[rook_sq]
        new_grid[to_sq] = piece
        new_grid[(5, home_rank) if kingside else (3, home_rank)] = rook_piece
        if _fen_attacked(new_grid, to_sq, by_white=not white):
            return f"рокировка {move!r} оставляет своего короля под шахом"
        return None

    ep_capture_sq: tuple[int, int] | None = None
    if kind == "p":
        direction = 1 if white else -1
        start_rank = 2 if white else 7
        if df == 0 and dr == direction:
            if target is not None:
                return (
                    f"пешка не может идти вперёд на занятую клетку {to_name} "
                    f"(ход {move!r})"
                )
        elif df == 0 and dr == 2 * direction and from_rank == start_rank:
            if target is not None or (from_file, from_rank + direction) in grid:
                return (
                    f"двойной ход пешки {move!r} через занятую клетку "
                    f"{square_name((from_file, from_rank + direction))} недопустим"
                )
        elif abs(df) == 1 and dr == direction:
            if target is not None:
                pass  # взятие фигуры соперника (не короля — проверено выше)
            elif ep == to_name:
                capture_sq = (to_file, from_rank)
                enemy_pawn = "p" if white else "P"
                if grid.get(capture_sq) != enemy_pawn:
                    return (
                        f"взятие на проходе {move!r}: на клетке "
                        f"{square_name(capture_sq)} нет пешки соперника "
                        f"{enemy_pawn!r}"
                    )
                ep_capture_sq = capture_sq
            else:
                return (
                    f"пешка может идти по диагонали только с взятием или "
                    f"на проходе (ход {move!r} на пустую клетку {to_name})"
                )
        else:
            return f"недопустимый ход пешки {move!r} с {from_name} на {to_name}"
    elif kind == "n":
        if (abs(df), abs(dr)) not in ((1, 2), (2, 1)):
            return f"конь так не ходит (ход {move!r} с {from_name} на {to_name})"
    elif kind == "k":
        if max(abs(df), abs(dr)) != 1:
            return f"король ходит только на соседнюю клетку (ход {move!r})"
    elif kind in ("b", "r", "q"):
        diagonal = abs(df) == abs(dr) and df != 0
        straight = (df == 0) != (dr == 0)
        if kind == "b" and not diagonal:
            return f"слон ходит только по диагонали (ход {move!r})"
        if kind == "r" and not straight:
            return f"ладья ходит только по прямым линиям (ход {move!r})"
        if kind == "q" and not (diagonal or straight):
            return f"ферзь так не ходит (ход {move!r} с {from_name} на {to_name})"
        if not path_clear():
            return f"путь фигуры {piece!r} в ходе {move!r} перекрыт"
    # Применение хода: снятие взятой фигуры (и EP-пешки), промоушен.
    new_grid = dict(grid)
    del new_grid[from_sq]
    if ep_capture_sq is not None:
        del new_grid[ep_capture_sq]
    placed = (promo.upper() if white else promo.lower()) if promo else piece
    new_grid[to_sq] = placed
    king_piece = "K" if white else "k"
    king_sq = next((sq for sq, p in new_grid.items() if p == king_piece), None)
    if king_sq is None:
        return f"после хода {move!r} нет своего короля"
    if _fen_attacked(new_grid, king_sq, by_white=not white):
        return (
            f"ход {move!r} оставляет своего короля на клетке "
            f"{square_name(king_sq)} под шахом"
        )
    return None


def _fen_after_move_for_legality(
    fen_fields: list[str], move: str
) -> list[str] | None:
    """Применить (предположительно легальный) UCI-ход к первым 4 полям FEN.

    Возвращает ``[board, side, castling, ep]`` после хода или ``None``,
    если FEN/ход не разбираются либо фигуры на клетке начала нет.
    Двигает фигуру from→to (промоушен ставит фигуру промоушена, взятие
    заменяет цель, en passant снимает пешку позади цели, рокировка
    двигает и ладью), обновляет права рокировки (ход/взятие короля или
    ладьи с домашней клетки), выставляет EP-клетку после двойного хода
    пешки, иначе ``-``, и меняет сторону хода.
    """
    if len(fen_fields) < 4 or UCI_MOVE_RE.fullmatch(move) is None:
        return None
    board_field, side, castling, ep = fen_fields[:4]
    if side not in ("w", "b"):
        return None
    grid: dict[tuple[int, int], str] = {}
    rows = board_field.split("/")
    if len(rows) != 8:
        return None
    for row_index, row in enumerate(rows):
        rank = 8 - row_index
        file_no = 0
        for ch in row:
            if ch in "12345678":
                file_no += int(ch)
            elif ch in "pnbrqkPNBRQK" and file_no < 8:
                grid[(file_no, rank)] = ch
                file_no += 1
            else:
                return None
            if file_no > 8:
                return None
        if file_no != 8:
            return None
    from_sq = (ord(move[0]) - ord("a"), int(move[1]))
    to_sq = (ord(move[2]) - ord("a"), int(move[3]))
    if from_sq == to_sq:
        return None
    piece = grid.get(from_sq)
    if piece is None:
        return None
    white = side == "w"
    if piece.isupper() != white:
        return None
    promo = move[4:]
    from_file, from_rank = from_sq
    to_file, to_rank = to_sq
    captured = grid.get(to_sq)
    # En passant: пешка по диагонали на пустую EP-клетку снимает пешку
    # соперника с клетки (to_file, from_rank).
    ep_capture_sq: tuple[int, int] | None = None
    if (
        piece.lower() == "p"
        and captured is None
        and ep == move[2:4]
        and abs(to_file - from_file) == 1
        and to_rank - from_rank == (1 if white else -1)
    ):
        ep_capture_sq = (to_file, from_rank)
        captured = grid.get(ep_capture_sq)
    # Рокировка: король на домашней клетке на g/c — двигается и ладья.
    home_rank = 1 if white else 8
    rook_from: tuple[int, int] | None = None
    rook_to: tuple[int, int] | None = None
    if (
        piece.lower() == "k"
        and from_sq == (4, home_rank)
        and to_sq in ((6, home_rank), (2, home_rank))
    ):
        if to_sq == (6, home_rank):
            rook_from, rook_to = (7, home_rank), (5, home_rank)
        else:
            rook_from, rook_to = (0, home_rank), (3, home_rank)
    # Права рокировки: уходят при ходе короля/ладьи с домашней клетки
    # и при взятии ладьи на угловой клетке.
    rights: set[str] = set() if castling == "-" else set(castling) & set("KQkq")
    corner_flags = {
        (7, 1): "K",
        (0, 1): "Q",
        (7, 8): "k",
        (0, 8): "q",
    }
    if piece == "K":
        rights.discard("K")
        rights.discard("Q")
    elif piece == "k":
        rights.discard("k")
        rights.discard("q")
    if from_sq in corner_flags:
        rights.discard(corner_flags[from_sq])
    if captured is not None and to_sq in corner_flags:
        rights.discard(corner_flags[to_sq])
    new_castling = "".join(flag for flag in "KQkq" if flag in rights) or "-"
    # Применение хода на сетке.
    del grid[from_sq]
    if ep_capture_sq is not None:
        grid.pop(ep_capture_sq, None)
    if rook_from is not None and rook_to is not None:
        rook_piece = grid.pop(rook_from, None)
        if rook_piece is not None:
            grid[rook_to] = rook_piece
    placed = (promo.upper() if white else promo) if promo else piece
    grid[to_sq] = placed
    # EP-поле: только после двойного хода пешки (клетка за ней).
    new_ep = "-"
    if piece.lower() == "p" and abs(to_rank - from_rank) == 2 and to_file == from_file:
        mid_rank = (from_rank + to_rank) // 2
        new_ep = f"{chr(ord('a') + from_file)}{mid_rank}"
    new_rows: list[str] = []
    for rank in range(8, 0, -1):
        row_str = ""
        empty = 0
        for file_no in range(8):
            cell = grid.get((file_no, rank))
            if cell is None:
                empty += 1
            else:
                if empty:
                    row_str += str(empty)
                    empty = 0
                row_str += cell
        if empty:
            row_str += str(empty)
        new_rows.append(row_str)
    return ["/".join(new_rows), "b" if white else "w", new_castling, new_ep]


def _fen_structure_detail(fen_fields: list[str]) -> str | None:
    """Детали первой структурной ошибки четырёх полей FEN; None — валидны.

    Доска: 8 рангов по 8 клеток, только фигуры pnbrqkPNBRQK и цифры 1-8
    (0/9 и прочий мусор недопустимы), без соседних цифр пустых клеток,
    ровно по одному королю каждого цвета, пешки не на 1-й/8-й
    горизонталях, материал каждой стороны достижим (пешек <= 8, фигур
    <= 16, лишние фигуры сверх исходного комплекта укладываются в
    бюджет превращений 8 - пешки). Сторона — строго «w»/«b», а король
    стороны, не ходящей сейчас, не под боем (невозможная позиция).
    Рокировка — «-» или
    подмножество KQkq без повторов, согласованное с фигурами на стартовых
    полях. En passant — «-» или клетка ранга 6 при ходе белых / ранга 3
    при ходе чёрных, семантически достижимая (пустая ep-клетка, пешка
    соперника позади, пустая клетка старта двойного хода).
    """
    if len(fen_fields) < 4:
        return f"нужно минимум 4 поля FEN, получено {len(fen_fields)}: {fen_fields!r}"
    board, side, castling, ep = fen_fields[:4]
    rows = board.split("/")
    if len(rows) != 8:
        return f"доска {board!r}: нужно 8 рангов, получено {len(rows)}"
    # grid: (file 0..7, rank 1..8) -> фигура; первый ранг доски — 8-й.
    grid: dict[tuple[int, int], str] = {}
    for row_index, row in enumerate(rows):
        rank = 8 - row_index
        width = 0
        previous_digit = False
        for ch in row:
            if ch in "12345678":
                if previous_digit:
                    return (
                        f"доска {board!r}: соседние цифры пустых клеток "
                        f"в ранге {row!r} недопустимы"
                    )
                previous_digit = True
                width += int(ch)
            elif ch in "pnbrqkPNBRQK":
                previous_digit = False
                if width < 8:
                    grid[(width, rank)] = ch
                width += 1
            else:
                return f"доска {board!r}: недопустимый символ {ch!r} в ранге {row!r}"
            if width > 8:
                return f"доска {board!r}: ранг {row!r} шире 8 клеток"
        if width != 8:
            return f"доска {board!r}: ранг {row!r} даёт {width} клеток, нужно 8"
    white_kings = sum(1 for piece in grid.values() if piece == "K")
    black_kings = sum(1 for piece in grid.values() if piece == "k")
    if white_kings != 1 or black_kings != 1:
        return (
            f"доска {board!r}: нужен ровно один белый король K и один "
            f"чёрный k, получено K={white_kings}, k={black_kings}"
        )
    for (file_no, rank), piece in grid.items():
        if piece in "pP" and rank in (1, 8):
            square = f"{chr(ord('a') + file_no)}{rank}"
            return (
                f"доска {board!r}: пешка {piece!r} на клетке {square} "
                "1-й/8-й горизонтали недопустима"
            )
    # Материал, зеркально Position::parse_fen: на сторону не больше
    # 8 пешек и 16 фигур; каждая лишняя фигура сверх исходного комплекта
    # (ферзь > 1, ладья/слон/конь > 2) должна объясняться превращением,
    # которых у стороны не больше, чем пропало пешек (8 - pawns).
    for white_side, label in ((True, "белых"), (False, "чёрных")):
        own = [
            piece
            for piece in grid.values()
            if piece.isupper() == white_side
        ]
        counts = {piece: own.count(piece) for piece in set(own)}
        pawn_piece = "P" if white_side else "p"
        pawns = counts.get(pawn_piece, 0)
        if pawns > 8:
            return (
                f"доска {board!r}: у {label} {pawns} пешек, максимум 8"
            )
        if len(own) > 16:
            return (
                f"доска {board!r}: у {label} {len(own)} фигур, максимум 16"
            )
        extra_pieces = (
            max(0, counts.get("Q" if white_side else "q", 0) - 1)
            + max(0, counts.get("R" if white_side else "r", 0) - 2)
            + max(0, counts.get("B" if white_side else "b", 0) - 2)
            + max(0, counts.get("N" if white_side else "n", 0) - 2)
        )
        if extra_pieces > 8 - pawns:
            return (
                f"доска {board!r}: у {label} лишних фигур {extra_pieces} "
                f"при {pawns} пешках: бюджет превращений {8 - pawns} "
                "превышен (невозможный материал)"
            )
    if side not in ("w", "b"):
        return f"сторона {side!r}: нужно 'w' или 'b'"
    if castling != "-":
        if (
            not castling
            or any(ch not in "KQkq" for ch in castling)
            or len(set(castling)) != len(castling)
        ):
            return (
                f"рокировка {castling!r}: нужен '-' или допустимые флаги KQkq без повторов"
            )
        castling_needs = {
            "K": ((4, 1), "K", (7, 1), "R"),
            "Q": ((4, 1), "K", (0, 1), "R"),
            "k": ((4, 8), "k", (7, 8), "r"),
            "q": ((4, 8), "k", (0, 8), "r"),
        }
        for flag in castling:
            king_square, king_piece, rook_square, rook_piece = castling_needs[flag]
            if grid.get(king_square) != king_piece or grid.get(rook_square) != rook_piece:
                return (
                    f"рокировка {castling!r}: флаг {flag!r} требует "
                    f"{king_piece!r} и {rook_piece!r} на стартовых полях, "
                    f"на доске {board!r} их нет"
                )
    if ep != "-":
        if re.fullmatch(r"[a-h][1-8]", ep) is None:
            return f"en passant {ep!r}: нужен '-' или клетка вида [a-h][1-8]"
        expected_rank = "6" if side == "w" else "3"
        if ep[1] != expected_rank:
            return (
                f"en passant {ep!r}: при ходе {'белых' if side == 'w' else 'чёрных'} "
                f"нужен ранг {expected_rank} (клетка вида [a-h]{expected_rank})"
            )
        # Семантика Position::parse_fen: ep-клетка пуста, пешка соперника
        # стоит позади неё (при w — чёрная на rank5 того же файла, при b —
        # белая на rank4), а клетка старта двойного хода пуста (при w —
        # rank7, при b — rank2). Ранга одного мало: e6 на стартовой доске
        # движок отвергает.
        ep_file = ord(ep[0]) - ord("a")
        ep_rank = int(ep[1])
        if (ep_file, ep_rank) in grid:
            return (
                f"en passant {ep!r}: клетка {ep} занята "
                f"{grid[(ep_file, ep_rank)]!r} на доске {board!r}, нужна пустая"
            )
        white_to_move = side == "w"
        pawn_rank = ep_rank - 1 if white_to_move else ep_rank + 1
        pawn_piece = "p" if white_to_move else "P"
        pawn_square = f"{ep[0]}{pawn_rank}"
        if grid.get((ep_file, pawn_rank)) != pawn_piece:
            return (
                f"en passant {ep!r}: нужна пешка соперника {pawn_piece!r} "
                f"на клетке {pawn_square} позади ep, на доске {board!r} "
                f"там {grid.get((ep_file, pawn_rank))!r}"
            )
        start_rank = ep_rank + 1 if white_to_move else ep_rank - 1
        start_square = f"{ep[0]}{start_rank}"
        if (ep_file, start_rank) in grid:
            return (
                f"en passant {ep!r}: клетка старта двойного хода "
                f"{start_square} занята {grid[(ep_file, start_rank)]!r} "
                f"на доске {board!r}, нужна пустая"
            )
    # Невозможная позиция, зеркально Position::parse_fen: король стороны,
    # чей ход НЕ сейчас, не может быть под боем — ход уже сделан, и его
    # обязаны были отразить. Король ходящей стороны под шахом — норма.
    # Соседние короли ловятся сами: король не-ходящей стороны под боем
    # второго короля.
    white_to_move_final = side == "w"
    non_moving_king = "k" if white_to_move_final else "K"
    king_square = next(
        square for square, piece in grid.items() if piece == non_moving_king
    )
    if _fen_attacked(grid, king_square, by_white=white_to_move_final):
        king_name = f"{chr(ord('a') + king_square[0])}{king_square[1]}"
        return (
            f"доска {board!r}: король стороны, не ходящей сейчас "
            f"({non_moving_king!r} на {king_name}), под боем — "
            "невозможная позиция"
        )
    return None


def _validate_epd_fen_fields(fen_fields: list[str], path: Path, line_no: int) -> None:
    """Структурная проверка четырёх полей FEN в строке EPD.

    Без этой проверки строка вида «garbage tokens here stuff» проходила
    как FEN, движок отклонял её («info string invalid fen») и молча
    решал предыдущую позицию.
    """
    detail = _fen_structure_detail(fen_fields)
    if detail is not None:
        raise ValueError(f"{path}:{line_no}: битый FEN в EPD: {detail}")


def _split_epd_segments(line: str, path: Path, line_no: int) -> list[str]:
    """Разрезать строку EPD по ``;`` только вне двойных кавычек.

    Внутри кавычек ``;`` — часть значения (``id "a;b"`` не режется),
    экранированные ``\\"``/``\\\\`` кавычку не закрывают. Незакрытая
    кавычка — ValueError с path:line.
    """
    segments: list[str] = []
    current: list[str] = []
    in_quotes = False
    idx = 0
    while idx < len(line):
        ch = line[idx]
        if in_quotes and ch == "\\" and idx + 1 < len(line) and line[idx + 1] in ('"', "\\"):
            current.append(ch)
            current.append(line[idx + 1])
            idx += 2
            continue
        if ch == '"':
            in_quotes = not in_quotes
            current.append(ch)
            idx += 1
            continue
        if ch == ";" and not in_quotes:
            segments.append("".join(current))
            current = []
            idx += 1
            continue
        current.append(ch)
        idx += 1
    if in_quotes:
        raise ValueError(
            f"{path}:{line_no}: незакрытая двойная кавычка в строке EPD {line!r}"
        )
    segments.append("".join(current))
    return segments


def parse_epd(path: Path) -> list[dict[str, str]]:
    positions: list[dict[str, str]] = []
    seen_ids: dict[str, int] = {}
    for line_no, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), start=1):
        # utf-8-sig снимает BOM только в начале файла; при склейке двух
        # EPD вторая строка начинается с BOM и отвергалась как «битый FEN».
        line = raw.strip().lstrip("\ufeff").strip()
        if not line:
            continue
        parts = _split_epd_segments(line, path, line_no)
        fen_fields = parts[0].split()
        if len(fen_fields) < 4:
            raise ValueError(f"{path}:{line_no}: битый FEN в EPD")
        _validate_epd_fen_fields(fen_fields, path, line_no)
        # Первый сегмент до ';': 4 поля FEN, далее либо два счётчика
        # шестипольного FEN, либо STS-операция «bm <ход>» (счётчики перед
        # ней допустимы), либо ничего. Раньше токены после первых четырёх
        # молча отбрасывались и счётчики всегда заменялись на «0 1»:
        # битые счётчики и мусор («xyz abc») проходили незамеченными.
        extra = fen_fields[4:]
        halfmove, fullmove = "0", "1"
        sts_bm_move: str | None = None

        def validate_counter(
            token: str,
            field: str,
            pattern: str,
            minimum: int,
            desc: str,
            line: str = line,
            line_no: int = line_no,
        ) -> None:
            int_max = 2147483647
            if (
                re.fullmatch(pattern, token) is None
                or len(token) > 10
                or not minimum <= int(token) <= int_max
            ):
                raise ValueError(
                    f"{path}:{line_no}: поле {field} в FEN должно быть {desc} "
                    f"в диапазоне [{minimum}, {int_max}], получено {token!r} "
                    f"в строке EPD {line!r}"
                )

        def read_counters(tokens: list[str]) -> tuple[str, str]:
            validate_counter(
                tokens[0], "halfmove", r"0|[1-9][0-9]*", 0,
                "каноническим целым >= 0 без ведущих нулей (0 или [1-9][0-9]*)",
            )
            validate_counter(
                tokens[1], "fullmove", r"[1-9][0-9]*", 1,
                "целым >= 1 без ведущих нулей ([1-9][0-9]*)",
            )
            return tokens[0], tokens[1]

        if extra.count("bm") > 1:
            raise ValueError(
                f"{path}:{line_no}: дублирующаяся операция 'bm' в первом "
                f"сегменте EPD {extra!r} в строке {line!r}"
            )
        if "bm" in extra:
            bm_index = extra.index("bm")
            if bm_index == 0:
                if len(extra) != 2:
                    raise ValueError(
                        f"{path}:{line_no}: после 'bm' в первом сегменте EPD "
                        f"ожидается ровно один ход, получено {extra[1:]!r} "
                        f"в строке {line!r}"
                    )
                sts_bm_move = extra[1]
            elif bm_index == 2:
                halfmove, fullmove = read_counters(extra[:2])
                if len(extra) != 4:
                    raise ValueError(
                        f"{path}:{line_no}: после 'bm' в первом сегменте EPD "
                        f"ожидается ровно один ход и никаких лишних токенов "
                        f"после него, получено {extra[3:]!r} в строке {line!r}"
                    )
                sts_bm_move = extra[3]
            else:
                raise ValueError(
                    f"{path}:{line_no}: недопустимые токены {extra!r} после "
                    f"четырёх полей FEN до ';': допустимы только два поля-счётчика "
                    f"(halfmove/fullmove) или STS 'bm <ход>' в первом сегменте EPD"
                )
        elif len(extra) == 2:
            halfmove, fullmove = read_counters(extra)
        elif extra:
            raise ValueError(
                f"{path}:{line_no}: недопустимые токены {extra!r} после четырёх "
                f"полей FEN до ';': ожидаются два поля-счётчика (halfmove/fullmove) "
                f"шестипольного FEN или STS 'bm <ход>', получено полей FEN "
                f"{len(fen_fields)} в строке {line!r}"
            )
        fen = " ".join(fen_fields[:4]) + f" {halfmove} {fullmove}"
        ops: dict[str, str] = {}
        for seg_index, part in enumerate(parts[1:], start=1):
            stripped = part.strip()
            if not stripped:
                # Пустой сегмент допустим только как последний, возникший
                # из одной завершающей ``;`` в конце строки. Ведущие/
                # внутренние пустые сегменты (``fen;; c9 ...``,
                # ``fen; ; c9 ...``) и ``;;`` — ошибка разбора.
                if seg_index == len(parts) - 1:
                    continue
                raise ValueError(
                    f"{path}:{line_no}: пустой сегмент EPD "
                    f"(сегмент {seg_index}) в строке EPD {line!r}"
                )
            tokens = stripped.split(None, 1)
            key = tokens[0]
            if key in ops:
                raise ValueError(
                    f"{path}:{line_no}: дублирующаяся операция {key!r} "
                    f"(некорректная операция EPD {part.strip()!r}) "
                    f"в строке EPD {line!r}"
                )
            if len(tokens) != 2 or not tokens[0] or not tokens[1].strip():
                raise ValueError(
                    f"{path}:{line_no}: некорректная операция EPD "
                    f"{part.strip()!r}: ожидается ровно два токена "
                    f"'ключ значение' в строке EPD {line!r}"
                )
            _key, value = tokens
            value = value.strip()
            was_quoted = len(value) >= 2 and value[0] == '"' and value[-1] == '"'
            if was_quoted:
                value = value[1:-1]
            if not value:
                raise ValueError(
                    f"{path}:{line_no}: некорректная операция EPD "
                    f"{part.strip()!r}: пустое значение в строке EPD {line!r}"
                )
            # Лишние токены после хода молча отбрасывались
            # (``c9 e2e4 junk`` давал bestmove e2e4): значение bm — ровно
            # один токен; c9 без кавычек — ровно один ход. Единственное
            # исключение — кавычковая c9 сюиты STS: это PV-список, где
            # первый ход лучший, а остальные обязаны быть UCI/LAN-ходами
            # (``"e2e4 junk"`` с не-ходом лишним токеном всё равно ошибка).
            c9_tokens = value.split()
            if key == "bm" and len(c9_tokens) != 1:
                raise ValueError(
                    f"{path}:{line_no}: операция {key!r} должна содержать "
                    f"ровно один ход, получено {value!r} "
                    f"в строке EPD {line!r}"
                )
            if key == "c9" and (
                (not was_quoted and len(c9_tokens) != 1)
                or (
                    was_quoted
                    and len(c9_tokens) > 1
                    and any(
                        _normalized_uci_move(tok) is None for tok in c9_tokens
                    )
                )
            ):
                raise ValueError(
                    f"{path}:{line_no}: операция {key!r} должна содержать "
                    f"ровно один ход, получено {value!r} "
                    f"в строке EPD {line!r}"
                )
            ops[key] = value
        if sts_bm_move is not None and "bm" in ops:
            # STS bm в первом сегменте и ops bm одновременно — два значения
            # одной операции лучшего хода; молчаливый приоритет одного из
            # них скрыл бы битую строку. STS bm вместе с ops c9 допустим:
            # в закреплённой сюите c9 задаёт UCI-ход, bm — SAN-справка.
            raise ValueError(
                f"{path}:{line_no}: дублирующаяся операция 'bm' "
                f"(STS в первом сегменте и операция bm) в строке EPD {line!r}"
            )
        c9 = ops.get("c9", "").split()
        bm = ops.get("bm", "").split()
        if not bm and sts_bm_move is not None:
            # STS-стиль: bm стоит в первом сегменте до ';', в ops не попадает.
            bm = [sts_bm_move]
        if c9:
            bestmove = _normalized_uci_move(c9[0])
            if bestmove is None:
                raise ValueError(
                    f"{path}:{line_no}: c9 {c9[0]!r} не UCI/LAN-ход "
                    "(нужен формат клетка-клетка, например e2e4, e2-e4, e4xd5, "
                    "с опциональным промоушеном [qrbn] или =Q)"
                )
        elif bm:
            normalized_bm = _normalized_uci_move(bm[0])
            if normalized_bm is not None:
                # bm в UCI/LAN-формате принимаем как лучший ход.
                bestmove = normalized_bm
            else:
                # Стандартный EPD bm — SAN, а движок отвечает UCI-ходом.
                # Сравнивать их нельзя: это тихо дало бы 0% вместо ошибки разбора.
                raise ValueError(
                    f"{path}:{line_no}: нет операции c9 с UCI-ходом "
                    f"(bm={bm[0]!r} — SAN, не поддерживается; нужна c9 с UCI-ходом)"
                )
        else:
            raise ValueError(f"{path}:{line_no}: нет c9/bm")
        legality_detail = _fen_move_legality_detail(fen_fields[:4], bestmove)
        if legality_detail is not None:
            raise ValueError(
                f"{path}:{line_no}: c9/bm {bestmove!r} нелегален в позиции "
                f"{fen!r}: {legality_detail}"
            )
        pos_id = ops.get("id", f"pos-{line_no}")
        if pos_id in seen_ids:
            raise ValueError(
                f"{path}:{line_no}: дублирующийся id {pos_id!r} "
                f"(уже в строке {seen_ids[pos_id]})"
            )
        seen_ids[pos_id] = line_no
        positions.append(
            {
                "index": str(len(positions) + 1),
                "id": pos_id,
                "fen": fen,
                "bestmove": bestmove,
            }
        )
    return positions


def parse_engine_opt(opt: str) -> tuple[str, str]:
    """Разобрать одну опцию вида ``option.<имя>=<значение>``.

    Опции с иным форматом раньше молча отбрасывались, хотя попадали
    в манифест как применённые. Теперь формат обязателен.
    """
    if not isinstance(opt, str) or not opt.startswith("option."):
        raise ValueError(
            f"недопустимая опция движка {opt!r}: нужен формат option.<имя>=<значение>"
        )
    rest = opt[len("option.") :]
    if "=" not in rest:
        raise ValueError(
            f"недопустимая опция движка {opt!r}: нужен формат option.<имя>=<значение>"
        )
    name, value = rest.split("=", 1)
    name = name.strip()
    value = value.strip()
    if not name:
        raise ValueError(f"недопустимая опция движка {opt!r}: пустое имя опции")
    if not value:
        raise ValueError(f"недопустимая опция движка {opt!r}: пустое значение опции")
    return name, value


def validate_engine_opts(opts: list[str]) -> list[tuple[str, str]]:
    return [parse_engine_opt(opt) for opt in opts]


def validate_sha256_arg(value: Any) -> str:
    """Проверить аргумент --sha256: 64 hex-символа, проверка не отключается.

    Пустая строка (или пробелы) раньше молча отключала проверку сюиты
    через ``if args.sha256 and ...``. Теперь пустой SHA — ошибка: для
    своей сюиты нужно указать её фактический SHA256.
    """
    if not isinstance(value, str) or not value.strip():
        raise ValueError(
            "--sha256 не должен быть пустым: пустой SHA не отключает проверку "
            "SHA256 сюиты; для своей сюиты укажите её фактический SHA256 "
            "(64 hex-символа), для стандартной STS v6 — "
            f"дефолтный {EXPECTED_SHA}"
        )
    stripped = value.strip()
    if re.fullmatch(r"[0-9a-fA-F]{64}", stripped) is None:
        raise ValueError(
            f"--sha256 должен быть 64-символьным hex SHA256, получено {value!r}; "
            "пустой SHA не отключает проверку: для своей сюиты укажите "
            "фактический SHA256"
        )
    return stripped.lower()


class WorkerEngine:
    def __init__(self, cmd: str, args: str, opts: list[str], timeout: float) -> None:
        timeout = _validate_timeout(timeout)
        parsed_opts = validate_engine_opts(opts)
        argv = [cmd]
        if args:
            argv += __import__("shlex").split(args)
        self.proc = subprocess.Popen(
            argv,
            cwd=str(REPO_ROOT),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
        )
        self.timeout = timeout
        self.read_error: str | None = None
        self.q: queue.Queue[str | None] = queue.Queue()
        threading.Thread(target=self._reader, daemon=True).start()
        try:
            self.send("uci")
            self._wait_prefix("uciok", self.timeout)
            self.isready()
            for name, value in parsed_opts:
                self.send(f"setoption name {name} value {value}")
            self.isready()
        except Exception:
            try:
                self.proc.kill()
            except Exception:  # noqa: BLE001
                pass
            raise

    def _reader(self) -> None:
        assert self.proc.stdout is not None
        try:
            for line in self.proc.stdout:
                self.q.put(line.rstrip("\n"))
        except Exception as exc:  # noqa: BLE001 — в т.ч. UnicodeDecodeError
            # Невалидный UTF-8 от движка убивал поток без sentinel, и
            # _wait_prefix ждал полный timeout вместо немедленной ошибки.
            self.read_error = f"{type(exc).__name__}: {exc}"
        finally:
            self.q.put(None)

    def send(self, command: str) -> None:
        assert self.proc.stdin is not None
        if self.proc.poll() is not None:
            raise RuntimeError("engine exited")
        self.proc.stdin.write(command + "\n")
        self.proc.stdin.flush()

    def _wait_prefix(
        self, prefix: str, timeout: float, predicate: Any = None
    ) -> str:
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"timeout waiting {prefix!r}")
            try:
                line = self.q.get(timeout=remaining)
            except queue.Empty:
                read_error = getattr(self, "read_error", None)
                if read_error:
                    raise RuntimeError(f"ошибка вывода движка: {read_error}") from None
                continue
            if line is None:
                read_error = getattr(self, "read_error", None)
                if read_error:
                    raise RuntimeError(f"ошибка вывода движка: {read_error}")
                raise RuntimeError("engine EOF")
            # «info string ...» с ошибкой (invalid fen, illegal move и т.п.)
            # означает, что движок отклонил команду — обычно позицию fen;
            # молча игнорировать такую строку нельзя: следующий bestmove
            # относится к предыдущей позиции. Поднимаем ошибку с текстом
            # строки, run_worker перезапустит движок и пометит позицию.
            lowered = line.lstrip().lower()
            if lowered.startswith("info string") and any(
                marker in lowered for marker in _ENGINE_INFO_ERROR_MARKERS
            ):
                raise RuntimeError(f"engine error: {line.strip()!r}")
            if predicate is not None:
                if predicate(line):
                    return line
            elif prefix.strip() == "bestmove":
                # Любой whitespace после bestmove (пробел/таб) и ведущий
                # whitespace перед ним: MOVE_RE после strip() принимает
                # ``\s+``, а startswith("bestmove ") ждал бы полный
                # timeout на ``bestmove\te2e4``/``" bestmove e2e4"``.
                # Голое ``bestmove`` тоже матчим — разбор хода даст
                # RuntimeError, не timeout. ``bestmovefoo`` и строки вида
                # ``info ... bestmove`` не матчим: пропускаем дальше.
                # Для остальных префиксов семантика startswith прежняя.
                lstripped = line.lstrip()
                if lstripped.startswith("bestmove") and (
                    len(lstripped) == len("bestmove")
                    or lstripped[len("bestmove")].isspace()
                ):
                    return line
            elif line.startswith(prefix):
                return line

    def isready(self) -> None:
        self.send("isready")
        self._wait_prefix("readyok", self.timeout)

    def solve(self, fen: str, movetime_ms: int) -> str:
        # Прямой вызов API: тот же строгий лимит, что в cmd_run, — до
        # отправки команд и вычисления таймаута ожидания bestmove.
        movetime_ms = _validate_movetime_ms(movetime_ms)
        self.send("ucinewgame")
        self.isready()
        self.send(f"position fen {fen}")
        self.send(f"go movetime {movetime_ms}")
        line = self._wait_prefix("bestmove ", movetime_ms / 1000.0 + self.timeout)
        stripped = line.strip()
        match = MOVE_RE.match(stripped)
        if match is None:
            raise RuntimeError(f"невалидная строка bestmove от движка: {stripped!r}")
        move = match.group(1)
        # «bestmove 0000» сюда не доходит: MOVE_RE его не матчит, и выше
        # срабатывает «невалидная строка bestmove» (закрыто тестом на MOVE_RE).
        # Ход из клетки в ту же («a1a1») не UCI-ход, хотя MOVE_RE его
        # формально пропускает; тот же запрет — для ponder-хода.
        ponder = match.group(2)
        if _same_from_to(move) or (ponder is not None and _same_from_to(ponder)):
            raise RuntimeError(
                f"движок вернул bestmove из клетки в неё же: {stripped!r}"
            )
        legality_detail = _fen_move_legality_detail(fen.split(), move)
        if legality_detail is not None:
            raise RuntimeError(
                f"движок вернул нелегальный ход {move!r} в позиции {fen}: "
                f"{legality_detail}"
            )
        if ponder is not None:
            after_fields = _fen_after_move_for_legality(fen.split(), move)
            if after_fields is None:
                raise RuntimeError(
                    f"движок вернул нелегальный ponder-ход {ponder!r} после "
                    f"{move!r} в позиции {fen}: не удалось применить основной ход"
                )
            ponder_detail = _fen_move_legality_detail(after_fields, ponder)
            if ponder_detail is not None:
                raise RuntimeError(
                    f"движок вернул нелегальный ponder-ход {ponder!r} после "
                    f"{move!r} в позиции {fen}: {ponder_detail}"
                )
        return move

    def close(self) -> None:
        try:
            if self.proc.poll() is None:
                self.send("quit")
                self.proc.wait(timeout=2)
        except Exception:  # noqa: BLE001
            self.proc.kill()
            self.proc.wait(timeout=2)


def _error_result(
    pos: dict[str, str], error: str, elapsed_ms: float = 0.0
) -> dict[str, Any]:
    return {
        **pos,
        "move": "?",
        "solved": False,
        "elapsed_ms": round(elapsed_ms, 1),
        "error": error,
    }


def run_worker(
    positions: list[dict[str, str]],
    cmd: str,
    args: str,
    opts: list[str],
    movetime_ms: int,
    timeout: float,
) -> list[dict[str, Any]]:
    # До запуска движка и позиций: битый movetime — ValueError вызывающему,
    # а не per-position «OverflowError» с рестартами движка.
    _validate_movetime_ms(movetime_ms)
    if not positions:
        return []
    results: list[dict[str, Any]] = []
    engine: WorkerEngine | None = None
    try:
        try:
            engine = WorkerEngine(cmd, args, opts, timeout)
        except Exception as exc:  # noqa: BLE001
            # Старт воркера упал: не роняем пул и не теряем чанк,
            # помечаем все его позиции ошибкой (exit code 2 даст cmd_run).
            error = f"{type(exc).__name__}: {exc}"
            return [_error_result(pos, error) for pos in positions]
        for idx, pos in enumerate(positions):
            started = time.perf_counter()
            try:
                move = engine.solve(pos["fen"], movetime_ms)
                error = None
            except Exception as exc:  # noqa: BLE001
                move = "?"
                error = f"{type(exc).__name__}: {exc}"
                try:
                    engine.close()
                except Exception:  # noqa: BLE001
                    pass
                engine = None
                try:
                    engine = WorkerEngine(cmd, args, opts, timeout)
                except Exception as restart_exc:  # noqa: BLE001
                    # Рестарт упал: текущая позиция — с исходной ошибкой,
                    # оставшиеся — с ошибкой рестарта; пул не роняем.
                    restart_error = f"{type(restart_exc).__name__}: {restart_exc}"
                    elapsed = (time.perf_counter() - started) * 1000.0
                    results.append(
                        _error_result(
                            pos,
                            f"{error}; restart failed: {restart_error}",
                            elapsed,
                        )
                    )
                    results.extend(
                        _error_result(rest, restart_error) for rest in positions[idx + 1 :]
                    )
                    break
            elapsed = (time.perf_counter() - started) * 1000.0
            results.append(
                {
                    **pos,
                    "move": move,
                    "solved": bool(error is None and move == pos["bestmove"]),
                    "elapsed_ms": round(elapsed, 1),
                    "error": error,
                }
            )
    finally:
        if engine is not None:
            try:
                engine.close()
            except Exception:  # noqa: BLE001
                pass
    return results


def wilson_ci(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n) / denom
    return (center - half, center + half)


def cmd_run(args: argparse.Namespace) -> int:
    # Пустое/пробельное имя движка отвергаем до out_dir/манифеста/сюиты:
    # раньше tactics run писал results.json с engine_name="", который
    # compare потом отвергал уже после прогона.
    engine_name = measure.validate_engine_name(
        getattr(args, "engine_name", None), what="--engine-name (имя движка)"
    )
    # --jobs проверяем следующим: 0/отрицательный/не-int раньше молча
    # превращался в 1 через max(1, args.jobs) уже после чтения сюиты.
    jobs_arg = getattr(args, "jobs", 8)
    if isinstance(jobs_arg, bool) or not isinstance(jobs_arg, int) or jobs_arg < 1:
        raise ValueError(f"--jobs должен быть целым >= 1, получено {jobs_arg!r}")
    # Валидация до создания out_dir/манифеста: иначе битые опции и
    # таймауты попадали бы в манифест как применённые.
    engine_opts = _engine_opt_list(getattr(args, "engine_opt", None))
    validate_engine_opts(engine_opts)
    # Строгий адаптер до out_dir/validate_engine_spec: None/нестрока из
    # программного Namespace — ValueError, отсутствие атрибута — "".
    engine_args = _engine_args_str(getattr(args, "engine_args", ""))
    _validate_timeout(getattr(args, "timeout", None), what="--timeout")
    _validate_movetime_ms(getattr(args, "movetime_ms", None))
    # --out-dir строго: None/"" — дефолт позже, falsy-нестроковое
    # (0/False/[]) — ValueError до чтения сюиты и создания каталога.
    explicit_out_dir = _optional_path_arg(getattr(args, "out_dir", None), "--out-dir")
    # Пустой --sha256 — ошибка, а не отключение проверки (до out_dir).
    expected_sha = validate_sha256_arg(getattr(args, "sha256", EXPECTED_SHA))
    suite = _require_path_arg(args.suite, "--suite").resolve()
    if not suite.is_file():
        raise FileNotFoundError(f"сюита не найдена: {suite}")
    actual_sha = measure.sha256_file(suite)
    if actual_sha != expected_sha:
        raise ValueError(
            f"SHA256 сюиты не совпадает: ожидался {expected_sha}, получен {actual_sha}"
        )
    positions = parse_epd(suite)
    if not positions:
        raise ValueError(f"пустая сюита: нет позиций в {suite}")
    if len(positions) < 1000 and not args.allow_small:
        raise ValueError(f"в сюите {len(positions)} позиций, нужно >=1000 (см. --allow-small)")
    # EngineSpec создаём и валидируем до out_dir: битые cmd/args/opts
    # иначе падали уже после создания каталога (TypeError из
    # engine_identity) или тихо уходили в манифест.
    engine_spec = measure.EngineSpec(
        name=engine_name,
        cmd=args.engine_cmd,
        args=engine_args,
        opts=list(engine_opts),
    )
    measure.validate_engine_spec(engine_spec, what="tactics run")
    jobs = min(jobs_arg, len(positions))
    # Детерминированное распределение по воркерам: один воркер = свой процесс движка.
    chunks: list[list[dict[str, str]]] = [[] for _ in range(jobs)]
    for i, pos in enumerate(positions):
        chunks[i % jobs].append(pos)
    out_dir = explicit_out_dir.resolve() if explicit_out_dir is not None else (
        REPO_ROOT / "bench/runs" / (
            "tactics-" + re.sub(r"[^A-Za-z0-9_.-]+", "_", engine_name)
            + f"-{args.movetime_ms}ms-" + dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
        )
    )
    if out_dir.exists():
        if not out_dir.is_dir():
            raise FileExistsError(f"путь результата существует и не является каталогом: {out_dir}")
        if any(out_dir.iterdir()):
            raise FileExistsError(f"каталог уже не пуст: {out_dir}")
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema": "pike.tactics/1",
        "created_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "suite": {"path": str(suite), "sha256": actual_sha, "positions": len(positions)},
        "movetime_ms": args.movetime_ms,
        "jobs": jobs,
        "engine": measure.engine_identity(engine_spec),
        "git": measure.git_identity(),
    }
    measure.write_json(out_dir / "manifest.json", manifest)
    started = dt.datetime.now(dt.timezone.utc)
    print(
        f"STS: {len(positions)} позиций, {args.movetime_ms} мс, jobs={jobs}, {engine_name}",
        flush=True,
    )
    all_results: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        future_to_chunk = {
            pool.submit(
                run_worker,
                chunk,
                args.engine_cmd,
                engine_args,
                list(engine_opts),
                args.movetime_ms,
                args.timeout,
            ): chunk
            for chunk in chunks
        }
        for future in concurrent.futures.as_completed(future_to_chunk):
            try:
                all_results.extend(future.result())
            except Exception as exc:  # noqa: BLE001
                # run_worker сам превращает сбои движка в записи с error,
                # но неожиданное исключение воркера не должно терять
                # уже собранные чанки и ронять запись результатов.
                error = f"{type(exc).__name__}: {exc}"
                all_results.extend(
                    _error_result(pos, error) for pos in future_to_chunk[future]
                )
    all_results.sort(key=lambda r: int(r["index"]))
    solved = sum(1 for r in all_results if r["solved"])
    errors = [r for r in all_results if r.get("error")]
    lo, hi = wilson_ci(solved, len(all_results))
    finished = dt.datetime.now(dt.timezone.utc)
    payload = {
        "schema": "pike.tactics.result/1",
        "created_utc": manifest["created_utc"],
        "suite_sha256": actual_sha,
        "engine_name": engine_name,
        "engine": manifest["engine"],
        "movetime_ms": args.movetime_ms,
        "jobs": jobs,
        "positions": len(all_results),
        "solved": solved,
        "score": solved / len(all_results) if all_results else 0.0,
        "wilson_ci95": [lo, hi],
        "errors": len(errors),
        "elapsed_sec": (finished - started).total_seconds(),
        "results": all_results,
    }
    measure.write_json(out_dir / "results.json", payload)
    lines = [
        f"# STS v6: {engine_name}",
        "",
        f"- Сюита: `{suite.name}` ({len(all_results)} позиций), SHA256 `{actual_sha}`",
        f"- Время на позицию: {args.movetime_ms} мс; jobs={jobs}",
        f"- Решено: **{solved}/{len(all_results)} ({solved / len(all_results) * 100:.2f}%)**, "
        f"95% CI (Wilson): [{lo * 100:.2f}%, {hi * 100:.2f}%]",
        f"- Ошибок/таймаутов: {len(errors)}; время: {payload['elapsed_sec']:.1f} с",
        "",
    ]
    (out_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    print(f"JSON: {out_dir / 'results.json'}")
    return 0 if not errors else 2


def _validated_compare_results(
    label: str, path_str: str, payload: Any
) -> tuple[dict[str, dict[str, Any]], int]:
    """Проверить целостность одного results.json для compare.

    Возвращает записи по каноническому index (строка int) и пересчитанный
    solved. Заголовки solved/score/positions (если есть) должны сходиться
    с записями, иначе статистика подделана или файл битый.
    """
    if not isinstance(payload, dict):
        raise ValueError(f"результаты {label} ({path_str}): ожидается объект JSON")
    results = payload.get("results")
    if not isinstance(results, list):
        raise ValueError(
            f"в результатах {label} ({path_str}): поле results должно быть списком записей"
        )
    by_index: dict[str, dict[str, Any]] = {}
    duplicates: list[str] = []
    for pos, record in enumerate(results, start=1):
        if not isinstance(record, dict):
            raise ValueError(
                f"в результатах {label} ({path_str}): запись {pos} не объект: {record!r}"
            )
        missing = [
            f for f in ("index", "solved", "move", "fen", "bestmove") if f not in record
        ]
        if missing:
            note = f" (index={record.get('index')!r})" if "index" in record else ""
            raise ValueError(
                f"в результатах {label} ({path_str}): записи {pos}{note} "
                f"не хватает полей {missing}"
            )
        index = record["index"]
        if isinstance(index, bool):
            raise ValueError(
                f"в результатах {label} ({path_str}): запись {pos}: "
                f"index должен быть int >= 1 или строкой вида [1-9][0-9]*, "
                f"получено {index!r}"
            )
        if isinstance(index, int):
            if index < 1:
                raise ValueError(
                    f"в результатах {label} ({path_str}): запись {pos}: "
                    f"index должен быть >= 1, получено {index!r}"
                )
            canonical = str(index)
        elif isinstance(index, str):
            if re.fullmatch(r"[1-9][0-9]*", index) is None:
                raise ValueError(
                    f"в результатах {label} ({path_str}): запись {pos}: "
                    f"index должен быть строкой вида [1-9][0-9]* "
                    f"(без +, -, ведущих нулей и пробелов), получено {index!r}"
                )
            canonical = index
        else:
            raise ValueError(
                f"в результатах {label} ({path_str}): запись {pos}: "
                f"index должен быть int >= 1 или строкой вида [1-9][0-9]*, "
                f"получено {index!r}"
            )
        solved = record["solved"]
        if not (
            isinstance(solved, bool)
            or (isinstance(solved, int) and not isinstance(solved, bool) and solved in (0, 1))
        ):
            raise ValueError(
                f"в результатах {label} ({path_str}): запись index={canonical}: "
                f"solved должен быть bool, получено {solved!r}"
            )
        for field in ("fen", "bestmove", "move"):
            if not isinstance(record[field], str):
                raise ValueError(
                    f"в результатах {label} ({path_str}): запись index={canonical}: "
                    f"{field} должен быть строкой, получено {record[field]!r}"
                )
        # Продюсер пишет только null/отсутствие либо непустую строку ошибки.
        # Любое другое присутствие ключа error (включая "", 0, False) — ошибка,
        # а не «чистая» запись: truthiness-проверка пропускала бы их молча.
        if "error" in record and record["error"] is not None:
            raise ValueError(
                f"в результатах {label} ({path_str}): запись index={canonical}: "
                f"error ({record['error']!r}); сравнение невозможно: сбои движка "
                f"не должны оформляться как регрессия качества"
            )
        # fen продюсера — полноценный шестипольный FEN ("... 0 1"): пустая
        # строка и мусор раньше проходили по одной лишь проверке типа str.
        fen_value = record["fen"]
        fen_fields = fen_value.split()
        if not fen_value.strip():
            raise ValueError(
                f"в результатах {label} ({path_str}): запись index={canonical}: "
                f"fen должен быть непустой строкой из 6 полей (FEN), "
                f"получено {fen_value!r}"
            )
        if len(fen_fields) != 6:
            raise ValueError(
                f"в результатах {label} ({path_str}): запись index={canonical}: "
                f"fen должен состоять ровно из 6 полей (FEN), "
                f"получено {len(fen_fields)}: {fen_value!r}"
            )
        fen_detail = _fen_structure_detail(fen_fields)
        if fen_detail is not None:
            raise ValueError(
                f"в результатах {label} ({path_str}): запись index={canonical}: "
                f"fen невалиден ({fen_value!r}): {fen_detail}"
            )
        # Счётчики — канонические целые в int-диапазоне, как пишет продюсер
        # («0 1») и разбирает Position: halfmove в [0, INT_MAX], fullmove
        # в [1, INT_MAX] без ведущих нулей/мусора. «01»/«-1»/«x» — битый
        # FEN, а 2147483648/9999999999 (10 цифр, длина проходит) — вне
        # int-диапазона, а не «разумная длина»: сверяем само значение.
        int_max = 2147483647
        for counter_name, counter_value, counter_pattern, counter_min, counter_desc in (
            ("halfmove", fen_fields[4], r"(?:0|[1-9][0-9]*)", 0, "каноническим целым >= 0 без ведущих нулей (0 или [1-9][0-9]*)"),
            ("fullmove", fen_fields[5], r"[1-9][0-9]*", 1, "целым >= 1 без ведущих нулей ([1-9][0-9]*, FEN начинается с 1)"),
        ):
            counter_invalid = re.fullmatch(counter_pattern, counter_value) is None
            if not counter_invalid and len(counter_value) > 10:
                counter_invalid = True
            if not counter_invalid and int(counter_value) > int_max:
                counter_invalid = True
            if counter_invalid:
                raise ValueError(
                    f"в результатах {label} ({path_str}): запись index={canonical}: "
                    f"fen: поле {counter_name} должно быть {counter_desc} в диапазоне "
                    f"[{counter_min}, {int_max}] (INT_MAX), "
                    f"получено {counter_value!r} в fen {fen_value!r}"
                )
        # Чистые записи обязаны нести валидные UCI-ходы: равенство move==bestmove
        # само по себе недостаточно (move=bestmove="?" или "banana" давало бы
        # solved=True на мусоре, а move="?" с ошибкой движка — на заглушке
        # воркера). Продюсер пишет lower UCI, поэтому проверка строгая.
        for field in ("bestmove", "move"):
            if UCI_MOVE_RE.fullmatch(record[field]) is None:
                raise ValueError(
                    f"в результатах {label} ({path_str}): запись index={canonical}: "
                    f"{field} должен быть валидным UCI-ходом "
                    f"([a-h][1-8][a-h][1-8][qrbn]?), получено {record[field]!r}"
                )
            if _same_from_to(record[field]):
                raise ValueError(
                    f"в результатах {label} ({path_str}): запись index={canonical}: "
                    f"{field} не должен быть ходом из клетки в неё же "
                    f"(from == to), получено {record[field]!r}"
                )
        # Формат UCI сам по себе не гарантирует легальность: move/bestmove
        # обязаны быть легальными ходами в позиции fen (иначе запись вида
        # startpos + a1a8 с solved=True проходила как честное решение).
        # Для solved=False move — реальный ход движка, bestmove — ожидаемый;
        # оба легальны, иначе запись подделана/бита.
        for field in ("bestmove", "move"):
            legality_detail = _fen_move_legality_detail(fen_fields, record[field])
            if legality_detail is not None:
                raise ValueError(
                    f"в результатах {label} ({path_str}): запись index={canonical}: "
                    f"{field} {record[field]!r} нелегален в позиции "
                    f"fen={fen_value!r}: {legality_detail}"
                )
        expected_solved = record["move"] == record["bestmove"]
        if bool(solved) != expected_solved:
            raise ValueError(
                f"в результатах {label} ({path_str}): запись index={canonical}: "
                f"solved={solved!r} не соответствует move/bestmove "
                f"(move={record['move']!r}, bestmove={record['bestmove']!r}); "
                f"solved обязан быть True тогда и только тогда, когда move == bestmove"
            )
        if canonical in by_index:
            duplicates.append(canonical)
        else:
            by_index[canonical] = record
    if duplicates:
        raise ValueError(
            f"в результатах {label} ({path_str}): дублирующиеся index: {duplicates}"
        )
    actual_indices = {int(k) for k in by_index}
    expected_indices = set(range(1, len(results) + 1))
    if actual_indices != expected_indices:
        missing_indices = sorted(expected_indices - actual_indices)
        extra_indices = sorted(actual_indices - expected_indices)
        raise ValueError(
            f"в результатах {label} ({path_str}): индексы должны быть ровно "
            f"{{1..{len(results)}}}, получено {sorted(actual_indices)} "
            f"(не хватает: {missing_indices}, лишние/вне диапазона: {extra_indices})"
        )
    # Заголовок errors обязателен и должен сходиться с записями. Записи с
    # error выше уже отвергнуты по записям, поэтому здесь фактически 0:
    # errors != 0 при чистых записях означает подделанный/битый заголовок.
    if "errors" not in payload:
        raise ValueError(
            f"в результатах {label} ({path_str}): нет обязательного заголовка errors"
        )
    header_errors = payload["errors"]
    actual_errors = sum(
        1
        for r in by_index.values()
        if "error" in r and r["error"] is not None
    )
    if (
        isinstance(header_errors, bool)
        or not isinstance(header_errors, int)
        or header_errors < 0
        or header_errors != actual_errors
    ):
        raise ValueError(
            f"в результатах {label} ({path_str}): errors в заголовке "
            f"({header_errors!r}) не совпадает с фактическим числом записей "
            f"с error ({actual_errors}); errors должен быть неотрицательным "
            f"int (не bool)"
        )
    solved_count = sum(1 for r in by_index.values() if r["solved"])
    if "solved" not in payload:
        raise ValueError(
            f"в результатах {label} ({path_str}): нет заголовка solved "
            f"(пересчитано из записей: {solved_count})"
        )
    header_solved = payload["solved"]
    if (
        isinstance(header_solved, bool)
        or not isinstance(header_solved, int)
        or header_solved != solved_count
    ):
        raise ValueError(
            f"в результатах {label} ({path_str}): solved в заголовке ({header_solved!r}) "
            f"не совпадает с пересчитанным из записей ({solved_count})"
        )
    if "score" not in payload:
        raise ValueError(
            f"в результатах {label} ({path_str}): нет заголовка score "
            f"(пересчитано из записей: {solved_count}/{len(results)})"
        )
    header_score = payload["score"]
    expected_score = solved_count / len(results) if results else 0.0
    # Огромный int из подделанного results.json (10**400) бросает
    # OverflowError из float(), а не проходит проверку конечности:
    # это битый заголовок score, а не traceback.
    try:
        header_score_value = (
            float(header_score)
            if isinstance(header_score, (int, float))
            and not isinstance(header_score, bool)
            else None
        )
    except (OverflowError, TypeError, ValueError):
        header_score_value = None
    if (
        header_score_value is None
        or not math.isfinite(header_score_value)
        or not math.isclose(
            header_score_value, expected_score, rel_tol=0.0, abs_tol=1e-9
        )
    ):
        raise ValueError(
            f"в результатах {label} ({path_str}): score в заголовке ({header_score!r}) "
            f"не совпадает с пересчитанным из записей ({expected_score!r})"
        )
    # positions обязателен: продюсер всегда пишет его в results.json.
    if "positions" not in payload:
        raise ValueError(
            f"в результатах {label} ({path_str}): нет обязательного заголовка positions "
            f"(продюсер всегда пишет positions в results.json; записей: {len(results)})"
        )
    header_positions = payload["positions"]
    if (
        isinstance(header_positions, bool)
        or not isinstance(header_positions, int)
        or header_positions < 0
        or header_positions != len(results)
    ):
        raise ValueError(
            f"в результатах {label} ({path_str}): positions в заголовке "
            f"({header_positions!r}) должен быть неотрицательным int (не bool) "
            f"и совпадать с числом записей ({len(results)})"
        )
    return by_index, solved_count


def _validate_compare_payload(label: str, path_str: str, payload: Any) -> None:
    """Проверить обязательные верхнеуровневые поля одного results.json для compare.

    Без этой проверки файлы без suite_sha256/movetime_ms/engine_name
    проходили бы сравнение через ``.get() == .get()`` и падали
    необработанным KeyError/AttributeError вместо понятного ValueError.
    """
    if not isinstance(payload, dict):
        raise ValueError(
            f"результаты {label} ({path_str}): ожидается объект JSON, "
            f"получено {type(payload).__name__}: {payload!r}"
        )
    for field in ("suite_sha256", "engine_name"):
        if field not in payload:
            raise ValueError(
                f"в результатах {label} ({path_str}): нет обязательного поля {field!r}"
            )
        value = payload[field]
        if (
            not isinstance(value, str)
            or not value.strip()
            or value != value.strip()
        ):
            raise ValueError(
                f"в результатах {label} ({path_str}): поле {field!r} должно быть "
                f"непустой строкой без ведущих/хвостовых пробелов, "
                f"получено {value!r}"
            )
        if field == "engine_name":
            try:
                measure.validate_engine_name(
                    value,
                    what=f"в результатах {label} ({path_str}): "
                    "поле 'engine_name' (имя движка)",
                )
            except ValueError as exc:
                raise ValueError(
                    f"в результатах {label} ({path_str}): поле 'engine_name' "
                    f"недопустимо: {exc}"
                ) from exc
    if re.fullmatch(r"[0-9a-f]{64}", payload["suite_sha256"]) is None:
        raise ValueError(
            f"в результатах {label} ({path_str}): поле 'suite_sha256' должно быть "
            f"ровно 64 lowercase hex-символами, получено {payload['suite_sha256']!r}"
        )
    if "movetime_ms" not in payload:
        raise ValueError(
            f"в результатах {label} ({path_str}): нет обязательного поля 'movetime_ms'"
        )
    movetime_ms = payload["movetime_ms"]
    # Продюсер пишет только int в [1, 2**31-1] (см. _validate_movetime_ms):
    # -5/0/100.5/строка/bool/10**20/10**400 — битый или поддельный заголовок.
    if (
        isinstance(movetime_ms, bool)
        or not isinstance(movetime_ms, int)
        or movetime_ms <= 0
        or movetime_ms > _MOVETIME_MS_MAX
    ):
        raise ValueError(
            f"в результатах {label} ({path_str}): поле 'movetime_ms' должно быть "
            f"положительным int (не bool, не float) в диапазоне "
            f"[1, {_MOVETIME_MS_MAX}] (2**31-1), получено {movetime_ms!r}"
        )
    if "results" not in payload:
        raise ValueError(
            f"в результатах {label} ({path_str}): нет обязательного поля 'results'"
        )
    if not isinstance(payload["results"], list):
        raise ValueError(
            f"в результатах {label} ({path_str}): поле 'results' должно быть списком, "
            f"получено {type(payload['results']).__name__}: {payload['results']!r}"
        )
    # positions обязателен (продюсер всегда пишет): неотрицательный int
    # (не bool), равный len(results).
    if "positions" not in payload:
        raise ValueError(
            f"в результатах {label} ({path_str}): нет обязательного заголовка positions "
            f"(поле 'positions'; продюсер всегда пишет positions в results.json)"
        )
    header_positions = payload["positions"]
    if (
        isinstance(header_positions, bool)
        or not isinstance(header_positions, int)
        or header_positions < 0
        or header_positions != len(payload["results"])
    ):
        raise ValueError(
            f"в результатах {label} ({path_str}): positions в заголовке "
            f"({header_positions!r}) должно быть неотрицательным int (не bool) "
            f"и совпадать с числом записей ({len(payload['results'])}); "
            f"поле 'positions'"
        )
    if "errors" not in payload:
        raise ValueError(
            f"в результатах {label} ({path_str}): нет обязательного поля 'errors' "
            f"(продюсер всегда пишет errors в results.json)"
        )
    header_errors = payload["errors"]
    if (
        isinstance(header_errors, bool)
        or not isinstance(header_errors, int)
        or header_errors < 0
    ):
        raise ValueError(
            f"в результатах {label} ({path_str}): поле 'errors' должно быть "
            f"неотрицательным int (не bool), получено {header_errors!r}"
        )
    actual_errors = sum(
        1
        for r in payload["results"]
        if isinstance(r, dict) and "error" in r and r["error"] is not None
    )
    # При чистых записях заголовок обязан совпадать с фактом (0). Если есть
    # записи с error, их отвергнет проверка записей в _validated_compare_results
    # с индексом конкретной записи — раньше, чем сверка заголовка здесь.
    if actual_errors == 0 and header_errors != actual_errors:
        raise ValueError(
            f"в результатах {label} ({path_str}): errors в заголовке "
            f"({header_errors!r}) не совпадает с фактическим числом записей "
            f"с error ({actual_errors})"
        )


def cmd_compare(args: argparse.Namespace) -> int:
    # --json строго: None/"" — без JSON, falsy-нестроковое (0/False/[]) —
    # ValueError до чтения результатов, а не тихий пропуск записи.
    json_path = _optional_path_arg(getattr(args, "json", None), "--json")
    a = json.loads(_require_path_arg(args.a, "--a").read_text(encoding="utf-8"))
    b = json.loads(_require_path_arg(args.b, "--b").read_text(encoding="utf-8"))
    _validate_compare_payload("a", args.a, a)
    _validate_compare_payload("b", args.b, b)
    if a["suite_sha256"] != b["suite_sha256"]:
        raise ValueError("сравнение только внутри одной сюиты (SHA256 различаются)")
    if a["movetime_ms"] != b["movetime_ms"]:
        raise ValueError("сравнение только при одинаковом movetime")
    ra, solved_a = _validated_compare_results("a", args.a, a)
    rb, solved_b = _validated_compare_results("b", args.b, b)
    for label, path_str, payload in (("a", args.a, a), ("b", args.b, b)):
        bad = [
            r
            for r in (payload.get("results") or [])
            if "error" in r and r.get("error") is not None
        ]
        if bad:
            indices = [r.get("index") for r in bad]
            raise ValueError(
                f"в результатах {label} ({path_str}) {len(bad)} записей с error "
                f"(индексы: {indices}); сравнение невозможно: сбои движка "
                f"не должны оформляться как регрессия качества "
                f"(первая ошибка: {bad[0].get('error')!r})"
            )
    if set(ra) != set(rb):
        only_a_idx = sorted(set(ra) - set(rb), key=int)
        only_b_idx = sorted(set(rb) - set(ra), key=int)
        raise ValueError(
            f"наборы позиций различаются: только в a: {only_a_idx}, "
            f"только в b: {only_b_idx}"
        )
    for idx in sorted(ra, key=int):
        differing = [
            f for f in ("fen", "bestmove") if ra[idx][f] != rb[idx][f]
        ]
        if differing:
            detail = "; ".join(
                f"{f}: a={ra[idx][f]!r} != b={rb[idx][f]!r}" for f in differing
            )
            raise ValueError(
                f"позиция index={idx}: расходятся поля {differing} между a и b ({detail})"
            )
    n = len(ra)
    if n == 0:
        raise ValueError("сравнение пустых результатов: нет позиций")
    diffs: list[int] = []
    only_a = only_b = both = neither = 0
    for idx in sorted(ra, key=int):
        sa = bool(ra[idx]["solved"])
        sb = bool(rb[idx]["solved"])
        diffs.append(int(sa) - int(sb))
        if sa and sb:
            both += 1
        elif sa:
            only_a += 1
        elif sb:
            only_b += 1
        else:
            neither += 1
    mean_d = sum(diffs) / n
    var_d = sum((d - mean_d) ** 2 for d in diffs) / (n - 1) if n > 1 else 0.0
    se = math.sqrt(var_d / n)
    lo = mean_d - 1.96 * se
    hi = mean_d + 1.96 * se
    # Точный McNemar (двусторонний) через биномиальное распределение only_a/only_b.
    discordant = only_a + only_b
    if discordant == 0:
        p_value = 1.0
    else:
        k = min(only_a, only_b)
        tail = sum(math.comb(discordant, i) for i in range(0, k + 1)) / (2 ** discordant)
        p_value = min(1.0, 2.0 * tail)
    payload = {
        "schema": "pike.tactics.compare/1",
        "suite_sha256": a["suite_sha256"],
        "movetime_ms": a["movetime_ms"],
        "a": a["engine_name"],
        "b": b["engine_name"],
        "positions": n,
        "solved_a": solved_a,
        "solved_b": solved_b,
        "diff": mean_d,
        "ci95": [lo, hi],
        "mcnemar_p": p_value,
        "both": both,
        "only_a": only_a,
        "only_b": only_b,
        "neither": neither,
    }
    print(
        f"A={a['engine_name']} {solved_a}/{n} ({solved_a / n * 100:.2f}%), "
        f"B={b['engine_name']} {solved_b}/{n} ({solved_b / n * 100:.2f}%)"
    )
    print(
        f"Парная разница A-B: {mean_d * 100:+.2f} п.п., 95% CI "
        f"[{lo * 100:+.2f}, {hi * 100:+.2f}], McNemar p={p_value:.4g}; "
        f"both={both}, onlyA={only_a}, onlyB={only_b}, neither={neither}"
    )
    if json_path is not None:
        measure.write_json(json_path, payload)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="STS v6 guardrail для Pike")
    sub = parser.add_subparsers(dest="command", required=True)
    p_run = sub.add_parser("run")
    p_run.add_argument("--engine-cmd", required=True)
    p_run.add_argument("--engine-name", required=True)
    p_run.add_argument("--engine-args", default="")
    p_run.add_argument("--engine-opt", action="append", default=[])
    p_run.add_argument("--suite", default=str(DEFAULT_SUITE))
    p_run.add_argument("--sha256", default=EXPECTED_SHA)
    p_run.add_argument("--movetime-ms", type=int, required=True)
    p_run.add_argument("--jobs", type=int, default=8)
    p_run.add_argument(
        "--timeout",
        type=float,
        default=10.0,
        help=(
            "таймаут handshake/isready в секундах; ожидание bestmove — "
            "movetime + timeout (по умолчанию 10.0)"
        ),
    )
    p_run.add_argument("--out-dir", default=None)
    p_run.add_argument("--allow-small", action="store_true")
    p_run.set_defaults(func=cmd_run)
    p_cmp = sub.add_parser("compare")
    p_cmp.add_argument("--a", required=True)
    p_cmp.add_argument("--b", required=True)
    p_cmp.add_argument("--json", default=None)
    p_cmp.set_defaults(func=cmd_compare)
    args = parser.parse_args()
    try:
        return int(args.func(args))
    except (OSError, ValueError, RuntimeError) as exc:
        # RuntimeError — в т.ч. EOF/старт движка вне run_worker: без трейсбека.
        print(f"ошибка: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
