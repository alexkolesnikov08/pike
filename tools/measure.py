#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Измерительный протокол Pike: анализ PGN, fixed-N A/B, SPRT и калибровка.

Только стандартная библиотека Python 3.10+. Скрипт не знает про UCI движков,
кроме запуска fastchess: он проверяет условия до старта, сохраняет манифест
замера, считает W/D/L, пентаномиальный 95% CI, Elo, LOS и LLR SPRT.

Примеры:
    python3 tools/measure.py analyze --pgn bench/runs/run/games.pgn --engine PikeNew
    python3 tools/measure.py ab --a-cmd ./build/pike --a-name PikeNew \\
        --b-cmd ./build/pike-p2 --b-name PikeP2 --profile ab-10+0.1 --pairs 500
    python3 tools/measure.py ab --mode sprt --max-pairs 5000 ... \\
        --sprt-elo0 0 --sprt-elo1 10 --alpha 0.05 --beta 0.05
    python3 tools/measure.py selfcheck
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import hashlib
import json
import math
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SCHEMA = "pike.measure/1"
UINT64_MAX = (1 << 64) - 1
Z95 = 1.959963984540054
LN10 = math.log(10.0)
BOOK_8MOVES_SHA256 = "5835239f88cc2c7511b177c32392a69f3ede21819cf0616f80a7f907cd21d17e"
DEFAULT_BOOK = REPO_ROOT / "bench/books/8moves_v3.pgn"
DEFAULT_FASTCHESS = REPO_ROOT / "bench/fastchess/fastchess-mac-arm64/fastchess"

# Профили фиксируют всё, кроме движков. Меняешь профиль — меняешь версию
# протокола и пишешь это в журнал.
PROFILES: dict[str, dict[str, Any]] = {
    "screen-1+0.05": {
        "description": "Быстрый скрининг патчей; для гейтов и релиза не годится.",
        "tc": "1+0.05",
        "timemargin": 200,
        "maxmoves": 200,
        "concurrency": 8,
        "restart": "on",
        "book": {
            "path": str(DEFAULT_BOOK),
            "sha256": BOOK_8MOVES_SHA256,
            "format": "pgn",
            "plies": 8,
            "order": "random",
            "start": 1,
            "srand": 20261215,
        },
    },
    "ab-10+0.1": {
        "description": "Канонический A/B: 10+0.1, 8moves_v3, random seed 20261215.",
        "tc": "10+0.1",
        "timemargin": 200,
        "maxmoves": 300,
        "concurrency": 8,
        "restart": "on",
        "book": {
            "path": str(DEFAULT_BOOK),
            "sha256": BOOK_8MOVES_SHA256,
            "format": "pgn",
            "plies": 8,
            "order": "random",
            "start": 1,
            "srand": 20261215,
        },
    },
    "ab-blitz": {
        "description": "Блиц-профиль (3+2), 8moves_v3, random seed 20261215.",
        "tc": "3+2",
        "timemargin": 200,
        "maxmoves": 300,
        "concurrency": 8,
        "restart": "on",
        "book": {
            "path": str(DEFAULT_BOOK),
            "sha256": BOOK_8MOVES_SHA256,
            "format": "pgn",
            "plies": 8,
            "order": "random",
            "start": 1,
            "srand": 20261215,
        },
    },
    "ab-60+0.6": {
        "description": "Подтверждающий A/B: 60+0.6, 8moves_v3, random seed 20261215.",
        "tc": "60+0.6",
        "timemargin": 200,
        "maxmoves": 300,
        "concurrency": 8,
        "restart": "on",
        "book": {
            "path": str(DEFAULT_BOOK),
            "sha256": BOOK_8MOVES_SHA256,
            "format": "pgn",
            "plies": 8,
            "order": "random",
            "start": 1,
            "srand": 20261215,
        },
    },
    "calibration": {
        "description": "Калибровка стенда: без книги, concurrency=1, restart=off.",
        "tc": "10+0.1",
        "timemargin": 500,
        "maxmoves": 100,
        "concurrency": 1,
        "restart": "off",
        "book": None,
    },
}


# ---------------------------------------------------------------------------
# Математика Elo и SPRT
# ---------------------------------------------------------------------------


def elo_from_score(score: float) -> float | None:
    """Логистическое Elo для счёта 0..1. На границах возвращает None."""
    if not (0.0 < score < 1.0):
        return None
    return -400.0 * math.log10(1.0 / score - 1.0)


def lelo_to_score(elo: float) -> float:
    return 1.0 / (1.0 + 10.0 ** (-elo / 400.0))


def penta_stats(
    pair_counts: dict[str, int],
    *,
    fastchess_compatible: bool = True,
) -> dict[str, Any]:
    """Статистика по парам партий.

    pair_counts: LL, LD, WL, DD, WD, WW — результат движка в паре из двух
    партий разными цветами. Пара даёт 0, 0.5, 1, 1.5 или 2 очка.
    """
    pairs = sum(int(pair_counts[k]) for k in ("LL", "LD", "WL", "DD", "WD", "WW"))
    if pairs == 0:
        return {"pairs": 0}

    # Оценка пары нормирована в 0..1, как score в fastchess.
    scores_bins = [0.0, 0.25, 0.5, 0.75, 1.0]
    counts5 = [
        int(pair_counts["LL"]),
        int(pair_counts["LD"]),
        int(pair_counts["WL"]) + int(pair_counts["DD"]),
        int(pair_counts["WD"]),
        int(pair_counts["WW"]),
    ]
    if pairs > (1 << 53):
        # Гигантские счётчики (например, 10**400): ``c * x`` (float)
        # переполнялся OverflowError при переводе int во float. Считаем
        # через целочисленные отношения (int/int в Python не переполняется
        # и корректно округляется): корзина i соответствует i/4.
        s1 = sum(c * i for i, c in enumerate(counts5))
        s2 = sum(c * i * i for i, c in enumerate(counts5))
        score = s1 / (4 * pairs)
        # variance = E[x^2]-E[x]^2 = (N*S2 - S1^2) / (16 N^2) — целиком
        # int/int, без float/int (тоже переполнялся на гигантских N).
        var_num = pairs * s2 - s1 * s1
        variance = var_num / (16 * pairs * pairs) if var_num > 0 else 0.0
        variance_per_pair = (
            var_num / (16 * pairs * pairs * pairs) if var_num > 0 else 0.0
        )
    else:
        score = sum(c * x for c, x in zip(counts5, scores_bins, strict=True)) / pairs
        variance = sum(
            c * (x - score) ** 2 for c, x in zip(counts5, scores_bins, strict=True)
        ) / pairs
        variance_per_pair = variance / pairs
    se_score = math.sqrt(max(0.0, variance_per_pair))

    if 0.0 < score < 1.0:
        elo = elo_from_score(score)
        lo_score = max(0.0, score - Z95 * se_score)
        hi_score = min(1.0, score + Z95 * se_score)
        ci_low = elo_from_score(lo_score) if lo_score > 0.0 else None
        ci_high = elo_from_score(hi_score) if hi_score < 1.0 else None
        if ci_low is not None and ci_high is not None:
            error_half = (ci_high - ci_low) / 2.0
        else:
            error_half = None
    else:
        elo = None
        ci_low = None
        ci_high = None
        error_half = None

    if se_score > 0.0:
        los = 0.5 * (1.0 + math.erf((score - 0.5) / math.sqrt(2.0 * variance_per_pair)))
    else:
        los = 0.5 if score == 0.5 else (1.0 if score > 0.5 else 0.0)

    if variance > 0.0:
        nelo = (score - 0.5) / math.sqrt(2.0 * variance) * (800.0 / LN10)
    else:
        nelo = None

    # Приблизительная SE Elo через дельту (для планирования, не для отчёта):
    # dElo/dp = 400 / (ln(10) * p * (1-p)).
    se_elo_approx = (
        (400.0 / LN10) * se_score / (score * (1.0 - score))
        if 0.0 < score < 1.0 and se_score > 0.0
        else None
    )

    wl = int(pair_counts["WL"])
    dd = int(pair_counts["DD"])
    penta = [counts5[0], counts5[1], counts5[2], counts5[3], counts5[4]]

    def _safe_ratio(numerator: int, denominator: int) -> float:
        """``int/int`` без OverflowError: непропорционально огромный
        результат (``10**400 / 1``) — знаковое ``inf``, а не трейсбек."""
        try:
            return numerator / denominator
        except OverflowError:
            sign = -1.0 if (numerator < 0) != (denominator < 0) else 1.0
            return math.copysign(math.inf, sign)

    result: dict[str, Any] = {
        "pairs": pairs,
        "score": score,
        "elo": elo,
        "ci_low": ci_low,
        "ci_high": ci_high,
        "error_half": error_half,
        "se_score": se_score,
        "variance_per_pair": variance_per_pair,
        "se_elo_approx": se_elo_approx,
        "los": los,
        "nelo": nelo,
        "penta": penta,
        "pair_counts": {k: int(pair_counts[k]) for k in ("LL", "LD", "WL", "DD", "WD", "WW")},
        "draw_rate_fastchess_penta": _safe_ratio(wl + dd, pairs),
        "pairs_ratio": (
            _safe_ratio(
                int(pair_counts["WW"]) + int(pair_counts["WD"]),
                int(pair_counts["LD"]) + int(pair_counts["LL"]),
            )
            if (int(pair_counts["LD"]) + int(pair_counts["LL"])) > 0
            else None
        ),
    }
    if fastchess_compatible:
        # fastchess 1.8.3-alpha считает именно так; при выходе score±1.96*se
        # за [0,1] он печатает nan — мы оставляем границу None (бесконечность).
        result["fastchess_error_half"] = error_half
    return result


def _solve_mle_theta(scores: list[float], probs: list[float], s: float) -> float:
    """Корень уравнения MLE для логистического SPRT (см. sprt.cpp fastchess)."""
    if s <= 0.0 or s >= 1.0:
        raise ValueError("SPRT score must be in (0,1)")
    f = lambda theta: sum(
        p * (a - s) / (1.0 + theta * (a - s)) for a, p in zip(scores, probs, strict=True)
    )
    lo = -1.0 / (scores[-1] - s)
    hi = -1.0 / (scores[0] - s)
    eps = 1e-12
    lo += eps
    hi -= eps
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if f(mid) > 0.0:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-13:
            break
    return 0.5 * (lo + hi)


def _sprt_mle_dist(scores: list[float], probs: list[float], s: float) -> list[float]:
    theta = _solve_mle_theta(scores, probs, s)
    return [p / (1.0 + theta * (a - s)) for a, p in zip(scores, probs, strict=True)]


def sprt_llr(
    penta5: list[int],
    elo0: float,
    elo1: float,
    *,
    regularize: bool = True,
) -> dict[str, Any]:
    """LLR логистического SPRT по пентаномиальному распределению.

    Повторяет fastchess: нулевые корзины заменяются на 1e-3 до нормировки.
    """
    counts = []
    for value in penta5:
        try:
            v = float(value)
        except OverflowError as exc:
            # Огромный int (10**400): float() бросает OverflowError, а LLR
            # по такой выборке всё равно не конечен и бессмыслен — fail-closed
            # ValueError вместо необработанного OverflowError.
            raise ValueError(
                "SPRT: объём выборки слишком велик для float "
                f"(значение {value!r})"
            ) from exc
        if regularize and v == 0.0:
            v = 1e-3
        counts.append(v)
    total = sum(counts)
    if not math.isfinite(total):
        raise ValueError("SPRT: объём выборки слишком велик для float")
    probs = [c / total for c in counts]
    scores = [0.0, 0.25, 0.5, 0.75, 1.0]
    s0 = lelo_to_score(elo0)
    s1 = lelo_to_score(elo1)
    p0 = _sprt_mle_dist(scores, probs, s0)
    p1 = _sprt_mle_dist(scores, probs, s1)
    lpr = [math.log(b) - math.log(a) for a, b in zip(p0, p1, strict=True)]
    try:
        llr = total * sum(pr * l for pr, l in zip(probs, lpr, strict=True))
    except OverflowError as exc:
        raise ValueError(
            "SPRT: объём выборки слишком велик для float"
        ) from exc
    return {"llr": llr, "total": total, "probs": probs, "mle0": p0, "mle1": p1}


def sprt_bounds(alpha: float, beta: float) -> tuple[float, float]:
    return math.log(beta / (1.0 - alpha)), math.log((1.0 - beta) / alpha)


# ---------------------------------------------------------------------------
# Разбор PGN
# ---------------------------------------------------------------------------

TAG_RE = re.compile(r'^\[([A-Za-z0-9_]+)\s+"((?:[^"\\]|\\.)*)"\]\s*$')
# Закрытая либо незакрытая (до конца текста) {...}-секция комментария.
COMMENT_RE = re.compile(r"\{[^}]*(?:\}|$)", re.DOTALL)
VARIATION_RE = re.compile(r"\([^)]*\)", re.DOTALL)
NUMBER_RE = re.compile(r"\d+\.(?:\.\.)?")
# UCI/LAN с опциональным разделителем x/- между клетками: e2e4, e2-e4,
# e4xd5, e7xe8=Q. Нормализация в UCI lower — в _extract_uci_moves.
UCI_MOVE_RE = re.compile(
    r"\b([a-h][1-8])[x-]?([a-h][1-8])(?:=?([qrbnQRBN]))?\b"
)
RESULT_TOKENS = {"1-0", "0-1", "1/2-1/2", "*"}
FATAL_TERMINATIONS = {"time forfeit", "illegal move", "abandoned", "unterminated"}

# Отсутствующий/пустой [FEN] означает стартовую позицию.
_STARTPOS_FEN_KEY = (
    "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR",
    "w",
    "KQkq",
    "-",
    "0",
)


def _fen_normalize_castling(castling: str) -> str:
    """Права рокировки как множество букв в каноническом порядке KQkq."""
    known = "".join(ch for ch in "KQkq" if ch in castling)
    # Нестандартные символы не выбрасываем: битый FEN должен отличаться.
    extra = "".join(sorted({ch for ch in castling if ch not in "KQkq-"}))
    return known + extra or "-"


def _fen_parse_board(board_field: str) -> list[str] | None:
    """Разбор поля доски FEN в список из 64 клеток (rank*8+file), или None."""
    rows = board_field.split("/")
    if len(rows) != 8:
        return None
    board = ["."] * 64
    for row_index, row in enumerate(rows):
        rank = 7 - row_index
        file = 0
        for ch in row:
            if ch in "12345678":
                file += int(ch)
            elif ch in "pnbrqkPNBRQK" and file < 8:
                board[rank * 8 + file] = ch
                file += 1
            else:
                return None
            if file > 8:
                return None
        if file != 8:
            return None
    return board


def _fen_canonical_board(board_field: str) -> str:
    """Каноническая запись доски: «8» и «11111111» — одна пустая горизонталь.

    Распарсенную доску пересобираем в стандартную FEN-строку (пустые клетки
    одной цифрой). Если доска не парсится, возвращаем сырую строку: разные
    битые FEN не должны склеиваться в один ключ.
    """
    board = _fen_parse_board(board_field)
    if board is None:
        return board_field
    rows: list[str] = []
    for rank in range(7, -1, -1):
        row = ""
        empty = 0
        for file in range(8):
            piece = board[rank * 8 + file]
            if piece == ".":
                empty += 1
            else:
                if empty:
                    row += str(empty)
                    empty = 0
                row += piece
        if empty:
            row += str(empty)
        rows.append(row)
    return "/".join(rows)


def _fen_square_attacked(board: list[str], sq: int, by_white: bool) -> bool:
    """Атака на клетку sq фигурами цвета by_white (как оракул в uci_smoke)."""
    file, rank = sq % 8, sq // 8
    pawn_rank = rank - 1 if by_white else rank + 1
    if 0 <= pawn_rank < 8:
        pawn = "P" if by_white else "p"
        for df in (-1, 1):
            f = file + df
            if 0 <= f < 8 and board[pawn_rank * 8 + f] == pawn:
                return True
    knight = "N" if by_white else "n"
    for df, dr in ((1, 2), (2, 1), (-1, 2), (-2, 1), (1, -2), (2, -1), (-1, -2), (-2, -1)):
        f, r = file + df, rank + dr
        if 0 <= f < 8 and 0 <= r < 8 and board[r * 8 + f] == knight:
            return True
    king = "K" if by_white else "k"
    for df in (-1, 0, 1):
        for dr in (-1, 0, 1):
            if df == 0 and dr == 0:
                continue
            f, r = file + df, rank + dr
            if 0 <= f < 8 and 0 <= r < 8 and board[r * 8 + f] == king:
                return True
    for dirs, kinds in (
        (((1, 0), (-1, 0), (0, 1), (0, -1)), "rq"),
        (((1, 1), (1, -1), (-1, 1), (-1, -1)), "bq"),
    ):
        for df, dr in dirs:
            f, r = file + df, rank + dr
            while 0 <= f < 8 and 0 <= r < 8:
                piece = board[r * 8 + f]
                if piece != ".":
                    if piece.isupper() == by_white and piece.lower() in kinds:
                        return True
                    break
                f += df
                r += dr
    return False


def _fen_ep_has_legal_capture(
    board_field: str, side: str, ep: str
) -> bool | None:
    """Есть ли у стороны хода легальное взятие на проходе на клетку ep.

    False — взятия нет (нет пешки соперника/своей пешки рядом, либо
    взятие оставляет своего короля под шахом, в т.ч. из-за пина, когда
    обе пешки уходят с одной линии). None — FEN не разобрать надёжно
    (битая доска/сторона/клетка), тогда ep оставляют как есть.
    """
    ep = ep.lower()
    if side not in ("w", "b") or not re.fullmatch(r"[a-h][1-8]", ep):
        return None
    board = _fen_parse_board(board_field)
    if board is None:
        return None
    white = side == "w"
    ep_file = ord(ep[0]) - ord("a")
    ep_rank = int(ep[1]) - 1
    # Клетка ep — 6-я горизонталь при ходе белых, 3-я при ходе чёрных.
    if ep_rank != (5 if white else 2):
        return False
    pawn_rank = ep_rank - (1 if white else -1)
    own_pawn = "P" if white else "p"
    enemy_pawn = "p" if white else "P"
    if board[pawn_rank * 8 + ep_file] != enemy_pawn:
        return False
    if board[ep_rank * 8 + ep_file] != ".":
        return False
    king_piece = "K" if white else "k"
    ep_sq = ep_rank * 8 + ep_file
    for df in (-1, 1):
        file = ep_file + df
        if not 0 <= file < 8:
            continue
        from_sq = pawn_rank * 8 + file
        if board[from_sq] != own_pawn:
            continue
        new_board = board[:]
        new_board[from_sq] = "."
        new_board[pawn_rank * 8 + ep_file] = "."
        new_board[ep_sq] = own_pawn
        if king_piece not in new_board:
            continue
        if not _fen_square_attacked(new_board, new_board.index(king_piece), not white):
            return True
    return False


def _fen_pair_key(fen: Any) -> tuple[str, ...]:
    """Ключ стартовой позиции для сравнения пары партий.

    Пустой/отсутствующий FEN трактуется как стартовая позиция.
    Сравниваются доска в канонической записи («8» и «11111111» — одна
    пустая горизонталь; битая доска остаётся сырой строкой), сторона,
    нормализованные права рокировки
    (множество букв в порядке KQkq, пустое — "-") и взятие на проходе
    (клетка без легального взятия нормализуется в "-"), а также
    halfmove counter: он влияет на правило 50 ходов, поэтому разные
    счётчики — разные состояния. Игнорируется только номер полного
    хода (шестое поле); хвост после него (седьмое и дальше) входит в
    ключ, чтобы мусорный токен не считался равным валидному FEN.
    У FEN из 4-5 полей отсутствующий halfmove понимаем как 0;
    битый FEN из менее чем четырёх полей сравнивается как есть, чтобы
    не потерять различия и не упасть.
    """
    text = str(fen or "").strip()
    if not text:
        return _STARTPOS_FEN_KEY
    fields = text.split()
    if len(fields) < 4:
        return tuple(fields)
    board, side, castling, ep = fields[:4]
    halfmove = fields[4] if len(fields) >= 5 else "0"
    # halfmove оставляем как есть: каноническая ASCII-запись nonnegative
    # integer (0|[1-9][0-9]*) уже нормальна, а «1_0»/«+10»/«010»/не-ASCII
    # «١٠» обязаны остаться отдельными ключами, не склеиваясь через int().
    ep_key = ep.lower()
    if ep_key != "-":
        has_capture = _fen_ep_has_legal_capture(board, side, ep_key)
        if has_capture is False:
            ep_key = "-"
    return (
        _fen_canonical_board(board),
        side,
        _fen_normalize_castling(castling),
        ep_key,
        halfmove,
        *fields[6:],
    )


def _unescape_pgn(value: str) -> str:
    return re.sub(r"\\(.)", r"\1", value)


def _has_unclosed_brace_comment(text: str) -> bool:
    """True, если movetext заканчивается внутри незакрытого ``{``-комментария.

    Состояния повторяют _strip_movetext_markup: ``{`` внутри ``;``-хвоста
    или ``%``-строки (в начале строки) комментарий не открывает, внутри
    закрытого комментария ``;``/``%`` — обычные символы.
    """
    state = "normal"  # normal | brace | semi | percent
    at_line_start = True
    for ch in text:
        if state == "brace":
            if ch == "}":
                state = "normal"
                at_line_start = False
            continue
        if state in ("semi", "percent"):
            if ch == "\n":
                state = "normal"
                at_line_start = True
            continue
        if ch == "\n":
            at_line_start = True
        elif at_line_start and ch in " \t\r":
            pass
        elif at_line_start and ch == "%":
            state = "percent"
            at_line_start = False
        elif ch == "{":
            state = "brace"
            at_line_start = False
        elif ch == ";":
            state = "semi"
            at_line_start = False
        else:
            at_line_start = False
    return state == "brace"


def _strip_movetext_markup(text: str) -> str:
    """Первый проход очистки movetext: комментарии/«;»/«%»-строки в пробелы.

    Скобки вариаций здесь сохраняются — по результату этого прохода
    проверяется их баланс (см. _movetext_result_validation).
    """
    cleaned: list[str] = []
    state = "normal"  # normal | brace | semi | percent
    at_line_start = True
    for ch in text:
        if state == "brace":
            if ch == "}":
                state = "normal"
                at_line_start = False
                cleaned.append(" ")
            else:
                cleaned.append("\n" if ch == "\n" else " ")
            continue
        if state in ("semi", "percent"):
            if ch == "\n":
                state = "normal"
                at_line_start = True
                cleaned.append("\n")
            continue
        # normal
        if ch == "\n":
            at_line_start = True
            cleaned.append(ch)
        elif at_line_start and ch in " \t\r":
            cleaned.append(ch)
        elif at_line_start and ch == "%":
            state = "percent"
            at_line_start = False
        elif ch == "{":
            state = "brace"
            at_line_start = False
            cleaned.append(" ")
        elif ch == ";":
            state = "semi"
            at_line_start = False
            cleaned.append(" ")
        else:
            at_line_start = False
            cleaned.append(ch)
    return "".join(cleaned)


def _clean_movetext(text: str) -> str:
    """Очистить movetext от не-ходовой разметки PGN.

    Сначала _strip_movetext_markup убирает ``{...}``-комментарии
    (многострочные; внутри них ``;`` и ``%`` — обычные символы),
    ``;``-хвосты до конца строки и целиком ``%``-строки вне комментария.
    Затем вложенные вариации удаляются стековым проходом по глубине
    скобок (регулярка ``\\([^)]*\\)`` оставляла хвост вложенной вариации,
    который ложно считался главной линией).
    """
    clean = _strip_movetext_markup(text)
    out: list[str] = []
    depth = 0
    for ch in clean:
        if ch == "(":
            depth += 1
            out.append(" ")
        elif ch == ")":
            if depth > 0:
                depth -= 1
            out.append(" ")
        elif depth == 0:
            out.append(ch)
    return "".join(out)


def _extract_uci_moves(text: str) -> list[str]:
    clean = _clean_movetext(text)
    clean = re.sub(r"\$\d+", " ", clean)
    clean = NUMBER_RE.sub(" ", clean)
    moves: list[str] = []
    for match in UCI_MOVE_RE.finditer(clean):
        promo = match.group(3)
        moves.append(
            f"{match.group(1)}{match.group(2)}{promo.lower() if promo else ''}"
        )
    return moves


# SAN-подобный ход целиком: рокировка, UCI/LAN (e2e4, e2-e4), ход фигуры
# (Nf3, Nbd7, R1e2, Qxf7), взятие пешкой (exd5), ход пешкой (e4, e8=Q).
# Произвольные токены («...», «%eval», числа, служебные слова) сюда не
# попадают и ходом не считаются.
_SAN_MOVE_RE = re.compile(
    r"(?:O-O(?:-O)?|0-0(?:-0)?"
    # UCI/LAN клетка-клетка с опциональным разделителем: e2e4, e2-e4,
    # e4xd5, e7xe8=Q, a7xa8=Q.
    r"|[a-h][1-8][x-]?[a-h][1-8](?:=?[qrbnQRBN])?"
    r"|[KQRBN][a-h1-8]{0,2}(?:x|-)?[a-h][1-8](?:=?[QRBN])?"
    r"|[a-h](?:x|-)[a-h][1-8](?:=?[QRBN])?"
    r"|[a-h][1-8](?:=?[QRBN])?)"
)


def _count_move_tokens(text: str) -> int:
    """Число ходов в movetext (UCI или SAN), без номеров ходов и результата.

    Ходом считается только токен, целиком совпадающий с UCI- или
    SAN-шаблоном (допустимы хвостовые «+#!?»). Многоточия, «%eval» и его
    значение, NAG, номера ходов и результаты не считаются: мусорный
    movetext даёт 0.
    """
    clean = _clean_movetext(text)
    clean = re.sub(r"\$\d+", " ", clean)
    clean = NUMBER_RE.sub(" ", clean)
    count = 0
    for token in clean.split():
        if token in RESULT_TOKENS:
            continue
        token = token.rstrip("!?+#")
        if token and _SAN_MOVE_RE.fullmatch(token):
            count += 1
    return count


def _extract_movetext_result(text: str) -> str | None:
    """Финальный result-токен movetext, или None, если его нет.

    Очистка _clean_movetext убирает комментарии {...}, «;»-хвосты,
    «%»-строки и (вариации) целиком, поэтому приманка вида «{ 0-1 }»
    или «(1... 0-1)» результатом партии не считается.
    """
    found: str | None = None
    for token in _clean_movetext(text).split():
        if token in RESULT_TOKENS:
            found = token
    return found


def _movetext_result_validation(
    text: str, *, unclosed_comment: bool = False
) -> tuple[str | None, str | None]:
    """Строгая проверка финального результата movetext.

    Возвращает (последний result-токен или None, текст ошибки или None).
    После очистки (вне комментариев/«;»/«%» и полных вариаций) result-
    токенов должно быть ровно один, и он обязан быть последним токеном:
    хвостовой второй результат («0-1 *»), мусор после результата и
    пунктуация вместо токена («0-1.») — ошибка, а не тихий пропуск
    сверки с тегом. Дисбаланс скобок вариаций (незакрытая «(» поглощает
    результат, лишняя «)» при результате) — тоже ошибка: баланс считается
    по тексту после _strip_movetext_markup, где скобки ещё на месте, а
    скобки внутри комментариев/«;»/«%» уже убраны. Незакрытый «{» в
    movetext — тоже ошибка (unclosed_comment от parse_pgn или детект по
    сырому тексту). После финального result-токена в тексте после
    _strip_movetext_markup (комментарии/«;»/«%» убраны, вариации ещё на
    месте) не должно быть ничего, кроме пробелов: закрытая вариация
    после результата («1-0 (1. d2d4)») — ошибка, хотя _clean_movetext её
    вырезал бы; вариации до результата и хвостовые комментарии после
    результата допустимы. Пустой (после очистки) movetext без прочих
    проблем (включая дисбаланс скобок вариаций — он проверяется и для
    пустого после очистки текста) ошибкой здесь не считается — его ловит
    проверка «пустой movetext» в analyze_pgn.
    """
    stripped = _strip_movetext_markup(text)
    problems: list[str] = []
    if unclosed_comment or _has_unclosed_brace_comment(text):
        problems.append("незакрытый комментарий { в movetext")
    # Вариация/токены после result на глубине 0 в stripped-тексте.
    depth_at = 0
    after_result_tail: str | None = None
    idx = 0
    while idx < len(stripped):
        ch = stripped[idx]
        if ch == "(":
            depth_at += 1
            idx += 1
            continue
        if ch == ")":
            depth_at = max(0, depth_at - 1)
            idx += 1
            continue
        if depth_at == 0 and (idx == 0 or stripped[idx - 1].isspace() or stripped[idx - 1] == ")"):
            matched = next(
                (tok for tok in sorted(RESULT_TOKENS, key=len, reverse=True) if stripped.startswith(tok, idx)),
                None,
            )
            if matched is not None:
                end_idx = idx + len(matched)
                if end_idx == len(stripped) or stripped[end_idx].isspace() or stripped[end_idx] in "()":
                    tail = stripped[end_idx:]
                    if tail.strip():
                        after_result_tail = tail.strip()
                    break
                idx = end_idx
                continue
        idx += 1
    if after_result_tail is not None:
        problems.append(
            "после result-токена movetext есть хвост "
            f"(вариация/токены после результата недопустимы): {after_result_tail!r}"
        )
    # Баланс скобок — до раннего возврата по пустым токенам: для "(" /
    # "(e2e4" после очистки токенов нет, но дисбаланс — всё же ошибка.
    depth = 0
    unbalanced = False
    for ch in stripped:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                unbalanced = True
                depth = 0
    if unbalanced or depth != 0:
        problems.append(
            "дисбаланс скобок вариаций в movetext "
            "(незакрытая или лишняя скобка)"
        )
    tokens = _clean_movetext(text).split()
    if not tokens:
        return None, "; ".join(problems) if problems else None
    result_positions = [i for i, tok in enumerate(tokens) if tok in RESULT_TOKENS]
    if not result_positions:
        problems.append(
            "в movetext нет финального result-токена "
            "(ожидался ровно один в конце)"
        )
    elif len(result_positions) > 1:
        found = [tokens[i] for i in result_positions]
        problems.append(
            f"в movetext несколько result-токенов: {found!r} "
            "(ожидался ровно один в конце)"
        )
    elif result_positions[0] != len(tokens) - 1:
        pos = result_positions[0]
        problems.append(
            f"result-токен movetext {tokens[pos]!r} не последний "
            f"(после него токены: {tokens[pos + 1:]!r})"
        )
    found_result = tokens[result_positions[-1]] if result_positions else None
    return found_result, "; ".join(problems) if problems else None


# Теги, завершающие минимальную шапку партии, и теги Seven Tag Roster.
_HEADER_COMPLETE_TAGS = {"White", "Black", "Result"}
_START_TAGS = {"Event", "Site", "Date", "Round", "White", "Black", "Result"}
# Ведущие теги следующей партии: их появление начинает новый сегмент.
_LEADING_TAGS = _START_TAGS | {
    "FEN",
    "SetUp",
    "WhiteElo",
    "BlackElo",
    "WhiteTitle",
    "BlackTitle",
    "WhiteRating",
    "BlackRating",
    "WhiteTeam",
    "BlackTeam",
    "ECO",
}
# Хвостовые метаданные завершённой шапки: сегмент не должен с них начинаться.
_TAIL_TAGS = {"Termination", "TimeControl"}


def _segment_tag_block(
    block: list[tuple[str, str]],
) -> list[list[tuple[str, str]]]:
    """Режет блок подряд идущих тегов на шапки отдельных партий (DP).

    Блок — это теги между соседними movetext (или краями файла): внутри
    него tags-only партия без разделителя склеена со следующей. Сегмент
    не может содержать повтор ключа. Критерий оптимальности (лексикогра-
    фически): максимум сегментов с завершённой шапкой
    (White+Black+Result), затем минимум сегментов, затем максимум
    качества границ. Качество границы: +2, если предыдущий сегмент уже
    закрыт хвостовым тегом (Termination/TimeControl), а следующий
    начинается со стартового тега Seven Tag Roster, +1, если следующий
    сегмент начинается с ведущего тега (стартовый Seven Tag Roster или
    FEN/SetUp/WhiteElo/...), -1, если с хвостового (Termination,
    TimeControl), иначе 0; суммируется по всем границам разбиения.
    Стартовый тег после закрытой шапки предпочтительнее ведущего
    FEN/WhiteElo: хвостовые [FEN]/[WhiteElo] после завершённой шапки
    (White+Black+Result+Termination) остаются у предыдущей партии,
    граница проходит перед стартовым тегом следующей. При полном
    равенстве выбирается самая ранняя граница: так при незакрытой
    предыдущей шапке [FEN]/[WhiteElo] в начале следующей партии
    достаются ей, а не предыдущей, ведущие [FEN]/[WhiteElo] сами по
    себе фантомную партию не начинают, а одиночный тег продолжения
    текущей шапки (например, [Round]/[Date] после [Result] при не-STR
    порядке) границей не становится — сегментация в одну завершённую
    партию выигрывает у разрезов на фрагменты. Штраф за хвостовой тег
    нужен, чтобы tags-only партия, заканчивающаяся
    [Result][Termination], не отдавала свою Termination следующей
    партии без своей Termination: граница перед [Termination]
    проигрывает границе после неё (перед ведущим тегом следующей).

    Быстрый путь: если все ключи в блоке уникальны, один сегмент
    ``[block]`` оптимален по критериям выше — завершённым может быть
    не более одного сегмента (White/Black/Result встречаются по разу),
    а один сегмент — минимум возможного числа сегментов. Это O(n) и
    заодно не режет валидную шапку с любым числом уникальных тегов.

    Точный DP без ограничения длины сегмента за O(n log n): для
    позиции i пусть r_i — первый повтор любого ключа в суффиксе с i
    (сегмент [i, j) без повторов допустим при j <= r_i). На допустимом
    диапазоне j признаки сегмента (завершённость по
    White/Black/Result и наличие хвостового тега) постоянны на не
    более чем четырёх интервалах. Вклад границы при j < n зависит
    только от keys[j] и наличия хвоста в сегменте, поэтому для
    tail_seen=0/1 поддерживаются два сегментных дерева уже
    посчитанных j с ключом (best_complete[j], -best_segments[j],
    best_boundary[j] + вклад, -j); запрос максимума на интервале
    даёт точного предшественника без окна и без O(n^2).
    """
    n = len(block)
    if n == 0:
        return []
    keys = [key for key, _ in block]

    if len(set(keys)) == n:
        return [block]

    # next_same[p] — следующий индекс того же ключа (или n); r_i —
    # минимум next_same по суффиксу с i (максимальный конец j).
    next_same = [n] * n
    last_seen: dict[str, int] = {}
    for pos in range(n - 1, -1, -1):
        key = keys[pos]
        nxt = last_seen.get(key)
        next_same[pos] = n if nxt is None else nxt
        last_seen[key] = pos
    r_of = [n] * n
    running_min = n
    for i in range(n - 1, -1, -1):
        if next_same[i] < running_min:
            running_min = next_same[i]
        r_of[i] = running_min

    # Качество границы перед позицией j без учёта хвоста сегмента:
    # 2 — стартовый тег, 1 — ведущий, -1 — хвостовой, иначе 0.
    boundary_kind = [0] * (n + 1)
    for j in range(n):
        key = keys[j]
        if key in _START_TAGS:
            boundary_kind[j] = 2
        elif key in _LEADING_TAGS:
            boundary_kind[j] = 1
        elif key in _TAIL_TAGS:
            boundary_kind[j] = -1

    size = 1
    while size < n + 1:
        size <<= 1
    neg_inf = (-1, -1, -10**18, -10**18)
    trees: list[list[tuple[int, int, int, int]]] = [
        [neg_inf] * (2 * size),
        [neg_inf] * (2 * size),
    ]

    def tree_update(ts: int, pos: int, value: tuple[int, int, int, int]) -> None:
        tree = trees[ts]
        pos += size
        tree[pos] = value
        pos >>= 1
        while pos:
            left = tree[pos << 1]
            right = tree[(pos << 1) | 1]
            tree[pos] = left if left >= right else right
            pos >>= 1

    def tree_query(ts: int, lo: int, hi: int) -> tuple[int, int, int, int]:
        tree = trees[ts]
        lo += size
        hi += size
        best = neg_inf
        while lo <= hi:
            if lo & 1:
                if tree[lo] > best:
                    best = tree[lo]
                lo += 1
            if not hi & 1:
                if tree[hi] > best:
                    best = tree[hi]
                hi -= 1
            lo >>= 1
            hi >>= 1
        return best

    # Sentinel j=n: нулевые оптимумы суффикса за концом блока.
    for ts in (0, 1):
        tree_update(ts, n, (0, 0, 0, -n))

    # best[i] — оптимальное разбиение суффикса с позиции i.
    best_complete = [0] * (n + 1)
    best_segments = [0] * (n + 1)
    best_boundary = [0] * (n + 1)
    choice = [n] * (n + 1)
    # Первые позиции White/Black/Result и хвостового тега в суффиксе
    # с текущей i (обновляются при движении справа налево).
    first_white = first_black = first_result = first_tail = n + 1
    for i in range(n - 1, -1, -1):
        key = keys[i]
        if key == "White":
            first_white = i
        elif key == "Black":
            first_black = i
        elif key == "Result":
            first_result = i
        elif key in _TAIL_TAGS:
            first_tail = i
        r_i = r_of[i]
        # complete=1 при j >= complete_from, tail_seen=1 при
        # j >= tail_from; n+1 означает «никогда на допустимом диапазоне».
        if first_white < r_i and first_black < r_i and first_result < r_i:
            complete_from = max(first_white, first_black, first_result) + 1
        else:
            complete_from = n + 1
        tail_from = first_tail + 1 if first_tail < r_i else n + 1
        bounds = [i + 1]
        for point in (complete_from, tail_from):
            if i + 1 < point <= r_i and point not in bounds:
                bounds.append(point)
        bounds.sort()
        bounds.append(r_i + 1)
        cand: tuple[int, int, int, int] | None = None
        cand_end = i + 1
        for bound_idx in range(len(bounds) - 1):
            lo = bounds[bound_idx]
            hi = bounds[bound_idx + 1] - 1
            if hi < lo:
                continue
            complete_flag = 1 if lo >= complete_from else 0
            tail_flag = 1 if lo >= tail_from else 0
            stored = tree_query(tail_flag, lo, hi)
            # stored = (bestC, -bestS, bestB + вклад границы, -j);
            # константы сегмента [i, j) сдвигают только первые два поля.
            total = (
                complete_flag + stored[0],
                stored[1] - 1,
                stored[2],
                stored[3],
            )
            if cand is None or total > cand:
                cand = total
                cand_end = -stored[3]
        assert cand is not None
        best_complete[i] = cand[0]
        best_segments[i] = -cand[1]
        best_boundary[i] = cand[2]
        choice[i] = cand_end
        # Позиция i становится доступной предшественником для меньших
        # начал; вклад границы перед i зависит от tail_seen сегмента,
        # который в него заканчивается, — по дереву на каждый случай.
        kind = boundary_kind[i]
        base_c = best_complete[i]
        base_neg_s = -best_segments[i]
        base_b = best_boundary[i]
        tree_update(0, i, (base_c, base_neg_s, base_b + (1 if kind == 2 else kind), -i))
        tree_update(1, i, (base_c, base_neg_s, base_b + (2 if kind == 2 else kind), -i))
    segments: list[list[tuple[str, str]]] = []
    idx = 0
    while idx < n:
        end = choice[idx]
        segments.append(block[idx:end])
        idx = end
    return segments


_TAG_KEY_RE = re.compile(r"[A-Za-z0-9_]+")


def _scan_leading_tags(text: str) -> tuple[list[tuple[str, str]], int]:
    """Разобрать ведущую серию тегов ``[Key "value"]`` в начале строки.

    Возвращает (теги, индекс после последнего тега). Значение в кавычках
    может содержать ``{``, ``}``, ``;`` и экранированные кавычки — они не
    считаются комментарием/разделителем. Если первый тег не разобран,
    возвращает пустой список и 0 (строка не теговая); битый хвост после
    хотя бы одного тега возвращается как остаток movetext.
    """
    tags: list[tuple[str, str]] = []
    i = 0
    n = len(text)
    while True:
        while i < n and text[i] in " \t":
            i += 1
        if i >= n or text[i] != "[":
            break
        key_match = _TAG_KEY_RE.match(text, i + 1)
        if key_match is None:
            break
        key = key_match.group(0)
        j = key_match.end()
        while j < n and text[j] in " \t":
            j += 1
        if j >= n or text[j] != '"':
            break
        j += 1
        value_chars: list[str] = []
        closed = False
        while j < n:
            ch = text[j]
            if ch == "\\" and j + 1 < n:
                value_chars.append(text[j : j + 2])
                j += 2
                continue
            if ch == '"':
                closed = True
                j += 1
                break
            value_chars.append(ch)
            j += 1
        if not closed:
            break
        while j < n and text[j] in " \t":
            j += 1
        if j >= n or text[j] != "]":
            break
        j += 1
        tags.append((key, _unescape_pgn("".join(value_chars))))
        i = j
    if not tags:
        return [], 0
    return tags, i


def parse_pgn(path: Path | str, opening_plies: int = 16) -> list[dict[str, Any]]:
    """Читает PGN fastchess и возвращает список партий с тегами и префиксом ходов.

    Файл делится на блоки «теги + movetext» (пустые строки блоки не
    разделяют, поэтому пустая строка внутри незавершённой шапки фантомов
    не создаёт). Блок тегов сегментируется _segment_tag_block: ранние
    сегменты — tags-only партии, movetext блока относится к последнему.
    Так партия с не-STR порядком тегов ([Round]/[Date] после [Result])
    остаётся одной партией, а tags-only партия без Round перед партией
    с [Round] (или начинающейся с [FEN]/[WhiteElo]) завершается до тегов
    следующей.
    """
    path = _coerce_path(path)
    games: list[dict[str, Any]] = []

    def emit(
        tags: dict[str, str], movetext: list[str], unclosed_comment: bool = False
    ) -> None:
        if not tags and not movetext:
            return
        # Границы строк уже зашиты в чанки при построчном разборе (явные
        # «\n» в конце исходных строк, комментарии — плейсхолдеры «{...}»):
        # склейка «\n».join превращала «%» в середине строки в %-строку.
        moves_text = "".join(movetext)
        _, movetext_result_error = _movetext_result_validation(
            moves_text, unclosed_comment=unclosed_comment
        )
        all_uci = _extract_uci_moves(moves_text)
        opening: list[str] = []
        if opening_plies > 0:
            opening = all_uci[:opening_plies]
        games.append(
            {
                "round": tags.get("Round", ""),
                "white": tags.get("White", ""),
                "black": tags.get("Black", ""),
                "result": tags.get("Result", "*"),
                "movetext_result": _extract_movetext_result(moves_text),
                "movetext_result_error": movetext_result_error,
                # parse_pgn отбрасывает содержимое комментариев при
                # реконструкции movetext, поэтому незакрытый «{» к этому
                # месту виден только по флагу из построчного разбора.
                "movetext_unclosed_comment": bool(unclosed_comment),
                "fen": tags.get("FEN", "").strip(),
                "termination": tags.get("Termination", "").strip().lower(),
                "opening": opening,
                # Полное число UCI-полуходов (opening обрезан opening_plies)
                # и число ходов в movetext в любой нотации (SAN тоже > 0).
                "plies": len(all_uci),
                "move_count": _count_move_tokens(moves_text),
                "tags": dict(tags),
            }
        )

    # Группируем строки в пары (блок тегов, блок movetext). Пустые строки
    # игнорируем: сами по себе границу не образуют.
    pairs: list[tuple[list[tuple[str, str]], list[str], bool]] = []
    cur_tags: list[tuple[str, str]] = []
    cur_moves: list[str] = []
    # «{» текущей партии ещё не закрыт: комментарий незакрыт, если так и
    # остался к концу файла (на границе партий in_comment быть не может —
    # теги внутри комментария не разбираются).
    cur_unclosed_comment = False
    in_moves = False
    # Состояние {...}-комментария ведём между строками: содержимое
    # многострочного комментария (включая строки вида [White "ZZZ"])
    # не разбирается как теги/ходы и фантомных партий не создаёт.
    # Закрывающая } выводит из комментария; остаток строки после неё
    # разбирается обычным образом.
    in_comment = False
    # utf-8-sig снимает только BOM в начале потока. При склейке двух
    # PGN с BOM (или двойном BOM в начале) \ufeff перед тегами следующей
    # партии иначе уходил в movetext предыдущей (ложная ошибка
    # результата) либо создавал фантомную пустую партию. Поэтому на
    # каждой строке дополнительно снимаем ведущие BOM-символы; BOM
    # внутри значения тега/строки не трогаем (только начало строки).
    with path.open(encoding="utf-8-sig", errors="replace") as handle:
        for raw in handle:
            line = raw.rstrip("\r\n").lstrip("\ufeff")
            pos = 0
            # Сегменты строки: пока in_comment, всё до «}» игнорируется
            # (включая тегоподобные строки), остаток после «}» разбирается
            # обычным образом — снова с проверкой тегов. «{» внутри
            # кавычек значения тега не виден: теги разбираются сканером
            # _scan_leading_tags до поиска комментариев в movetext.
            while pos < len(line):
                if in_comment:
                    close_idx = line.find("}", pos)
                    if close_idx == -1:
                        pos = len(line)
                        break
                    in_comment = False
                    cur_unclosed_comment = False
                    # Плейсхолдер закрытой скобки: содержимое комментария
                    # отброшено, но «}» сохраняет «середину строки» для
                    # остатка (например, «{} %eval ...»).
                    cur_moves.append("}")
                    pos = close_idx + 1
                    continue
                rest = line[pos:]
                if not rest.strip():
                    break
                if pos == 0 and rest.lstrip().startswith("%"):
                    break
                leading_ws = len(rest) - len(rest.lstrip())
                stripped_rest = rest.lstrip()
                if stripped_rest.startswith("["):
                    tags, consumed = _scan_leading_tags(stripped_rest)
                    if tags:
                        if in_moves:
                            pairs.append((cur_tags, cur_moves, cur_unclosed_comment))
                            cur_tags = []
                            cur_moves = []
                            cur_unclosed_comment = False
                            in_moves = False
                        cur_tags.extend(tags)
                        pos = pos + leading_ws + consumed
                        continue
                # Склейка двух PGN без завершающего "\n" у первого:
                # "...1-0[Event \"B\"]..." / "...1-0 \ufeff[Event ...]...".
                # Остаток после movetext нельзя целиком уносить в movetext:
                # ищем следующий "[" вне комментария (ветки "{" и ";" ниже
                # имеют приоритет — поиск ограничен позицией первого из
                # них) и вне незакрытой вариации; если от этой позиции
                # _scan_leading_tags даёт хотя бы один валидный тег —
                # завершаем movetext-чанк до "[" (BOM склейки отбрасываем)
                # и продолжаем цикл с тегов следующей партии. Если
                # валидного тега нет — "[" трактуем как обычный символ
                # movetext (прежнее поведение ниже, без бесконечного цикла).
                _limit = len(line)
                for _special in (line.find("{", pos), line.find(";", pos)):
                    if _special != -1:
                        _limit = min(_limit, _special)
                _search = pos
                _split_at = -1
                while True:
                    _cand = line.find("[", _search, _limit)
                    if _cand == -1:
                        break
                    _depth = 0
                    for _ch in line[pos:_cand]:
                        if _ch == "(":
                            _depth += 1
                        elif _ch == ")":
                            _depth = max(0, _depth - 1)
                    if _depth > 0:
                        _search = _cand + 1
                        continue
                    _probe, _consumed = _scan_leading_tags(line[_cand:])
                    if _probe:
                        _split_at = _cand
                        break
                    _search = _cand + 1
                if _split_at != -1:
                    _chunk = line[pos:_split_at].replace("\ufeff", "")
                    if _chunk.strip():
                        in_moves = True
                        cur_moves.append(_chunk)
                    pos = _split_at
                    continue
                brace_idx = line.find("{", pos)
                semi_idx = line.find(";", pos)
                if semi_idx != -1 and (brace_idx == -1 or semi_idx < brace_idx):
                    # «;»-комментарий до конца строки: «{» внутри него
                    # многострочный комментарий не открывает.
                    chunk = line[pos:semi_idx]
                    if chunk.strip():
                        in_moves = True
                        cur_moves.append(chunk)
                    break
                if brace_idx == -1:
                    chunk = line[pos:]
                    if chunk.strip():
                        in_moves = True
                        cur_moves.append(chunk)
                    break
                chunk = line[pos:brace_idx]
                if chunk.strip():
                    in_moves = True
                # Плейсхолдер «{» вместо отброшенного содержимого: без него
                # чанки до/после комментария одной строки при склейке
                # оказывались на разных «строках» реконструированного текста.
                cur_moves.append(chunk + "{")
                in_comment = True
                cur_unclosed_comment = True
                pos = brace_idx + 1
            # Граница исходной строки — только здесь: чанки одной строки
            # склеены выше без «\n», а конец строки завершает «;»-хвост и
            # делает «%» в начале следующей строки %-строкой. Внутри
            # многострочного «{»-комментария «\n» не ставим: плейсхолдеры
            # «{»/«}» уже держат остаток строки после «}» в середине строки.
            if not in_comment and in_moves:
                cur_moves.append("\n")
    if cur_tags or cur_moves:
        pairs.append((cur_tags, cur_moves, cur_unclosed_comment))

    for tag_block, moves, unclosed_comment in pairs:
        if tag_block:
            segments = _segment_tag_block(tag_block)
            for seg_idx, segment in enumerate(segments):
                # Movetext блока принадлежит последнему сегменту; ранние
                # сегменты — tags-only партии из того же блока.
                seg_moves = moves if seg_idx == len(segments) - 1 else []
                # Незакрытый комментарий принадлежит movetext последнего
                # сегмента блока (остальные — tags-only без movetext).
                emit(
                    dict(segment),
                    seg_moves,
                    unclosed_comment=unclosed_comment
                    if seg_idx == len(segments) - 1
                    else False,
                )
        elif moves:
            emit({}, moves, unclosed_comment=unclosed_comment)
    return games


def analyze_pgn(
    pgn_path: Path | str,
    engine: str,
    opponent: str | None = None,
    *,
    book_plies: int = 0,
    expected_pairs: int | None = None,
) -> dict[str, Any]:
    """Считает W/D/L, пары, пентаномиальный CI, Elo, LOS и проверяет PGN."""
    if book_plies < 0:
        raise ValueError("--book-plies должен быть >= 0")
    if expected_pairs is not None and expected_pairs < 0:
        raise ValueError("--expected-pairs должен быть >= 0")
    pgn_path = _coerce_path(pgn_path)
    games = parse_pgn(pgn_path, opening_plies=max(book_plies, 16))
    errors: list[str] = []
    warnings: list[str] = []

    if not games:
        # Полная схема (как в конце функции): вызывающие run_measurement и
        # render_report обращаются к pairs/wins/penta и т.п. без KeyError.
        empty_errors = ["PGN пуст"]
        if expected_pairs:
            empty_errors.append(
                f"ожидалось пар: {expected_pairs}, получено: 0"
            )
        return {
            "schema": SCHEMA,
            "pgn": str(pgn_path),
            "engine": engine,
            "opponent": opponent,
            "games": 0,
            "wins": 0,
            "losses": 0,
            "draws": 0,
            "points": 0.0,
            "score": None,
            "draw_rate_games": None,
            "pairs": 0,
            "valid_pairs": 0,
            "pair_counts": {"LL": 0, "LD": 0, "WL": 0, "DD": 0, "WD": 0, "WW": 0},
            "penta": {"pairs": 0},
            "terminations": {},
            "bad_terminations": [],
            "split": {
                "as_white": {"games": 0, "wins": 0, "losses": 0, "draws": 0, "points": 0.0},
                "as_black": {"games": 0, "wins": 0, "losses": 0, "draws": 0, "points": 0.0},
            },
            "validation": {"ok": False, "errors": empty_errors, "warnings": []},
        }

    players = sorted({g["white"] for g in games} | {g["black"] for g in games})
    if engine not in players:
        errors.append(f"движок {engine!r} не найден в PGN; игроки: {players}")
    if opponent is None:
        others = [p for p in players if p != engine]
        if len(others) == 1:
            opponent = others[0]
        else:
            errors.append(f"не удалось определить соперника; игроки: {players}")
    elif opponent not in players:
        errors.append(f"соперник {opponent!r} не найден в PGN; игроки: {players}")
    if opponent == engine:
        errors.append("engine и opponent должны различаться")
    if opponent is not None and len(players) != 2:
        errors.append(f"в PGN должны быть только {engine!r} и {opponent!r}, найдены: {players}")

    wins = losses = draws = 0
    points = 0.0
    terminations: dict[str, int] = {}
    bad_terminations: list[dict[str, Any]] = []
    records: list[dict[str, Any]] = []
    splits = {
        "as_white": {"games": 0, "wins": 0, "losses": 0, "draws": 0, "points": 0.0},
        "as_black": {"games": 0, "wins": 0, "losses": 0, "draws": 0, "points": 0.0},
    }

    for idx, game in enumerate(games, start=1):
        white, black = game["white"], game["black"]
        result = game["result"].strip()
        term = game["termination"]
        terminations[term or "(none)"] = terminations.get(term or "(none)", 0) + 1
        if opponent is not None and {white, black} != {engine, opponent}:
            errors.append(
                f"игра {idx}: состав участников {white!r} vs {black!r}, "
                f"ожидалось {engine!r} vs {opponent!r}"
            )
        if not game.get("move_count", len(game.get("opening") or [])):
            errors.append(f"игра {idx}: пустой movetext (нет ходов)")
        # Сверка результата: тег Result против финального токена movetext.
        # Строгая форма (см. _movetext_result_validation): ровно один
        # result-токен в конце movetext, без хвостовых токенов и без
        # дисбаланса скобок; при наличии тега Result значения обязаны
        # совпадать (одиночный «*» с обеих сторон согласован, пустой
        # movetext здесь не ошибка — только «пустой movetext» выше).
        movetext_result = game.get("movetext_result")
        movetext_result_error = game.get("movetext_result_error")
        result_mismatch = bool(movetext_result_error)
        if movetext_result_error:
            errors.append(
                f"игра {idx}: некорректный финальный результат "
                f"в movetext: {movetext_result_error}"
            )
        has_result_tag = "Result" in (game.get("tags") or {})
        if (
            not result_mismatch
            and has_result_tag
            and result in RESULT_TOKENS
            and movetext_result in RESULT_TOKENS
            and movetext_result != result
        ):
            result_mismatch = True
            errors.append(
                f"игра {idx}: результат в movetext {movetext_result!r} "
                f"не совпадает с тегом Result {result!r}"
            )
        if not term:
            errors.append(f"игра {idx}: отсутствует тег Termination")
        elif term in FATAL_TERMINATIONS:
            bad_terminations.append({"game": idx, "termination": term})
            errors.append(f"игра {idx}: фатальная терминация {term!r}")
        elif term not in {"normal", "adjudication"}:
            errors.append(f"игра {idx}: неизвестная терминация {term!r}")

        if result == "1-0":
            ws, bs = 1.0, 0.0
        elif result == "0-1":
            ws, bs = 0.0, 1.0
        elif result == "1/2-1/2":
            ws, bs = 0.5, 0.5
        else:
            ws = bs = None
            errors.append(f"игра {idx}: результат {result!r} не определён")

        score: float | None = None
        if ws is not None and bs is not None:
            if white == engine:
                score = ws
                color = "as_white"
            elif black == engine:
                score = bs
                color = "as_black"
            else:
                errors.append(f"игра {idx}: {engine!r} не играл")
                color = None
            if score is not None:
                splits[color]["games"] += 1
                splits[color]["points"] += score
                if score == 1.0:
                    wins += 1
                    splits[color]["wins"] += 1
                elif score == 0.0:
                    losses += 1
                    splits[color]["losses"] += 1
                else:
                    draws += 1
                    splits[color]["draws"] += 1
                points += score
        records.append(
            {
                "index": idx,
                "round": game["round"],
                "white": white,
                "black": black,
                "result": result,
                "movetext_result": movetext_result,
                "movetext_result_error": movetext_result_error,
                "movetext_unclosed_comment": bool(
                    game.get("movetext_unclosed_comment")
                ),
                "result_mismatch": result_mismatch,
                "fen": str(game.get("fen") or game.get("tags", {}).get("FEN", "")).strip(),
                "termination": term,
                "opening": game["opening"],
                "plies": game.get("plies", len(game["opening"])),
                "move_count": game.get("move_count", len(game["opening"])),
                "score": score,
            }
        )

    n_games = len(games)
    pair_counts = {"LL": 0, "LD": 0, "WL": 0, "DD": 0, "WD": 0, "WW": 0}
    pairs_total = 0
    valid_pairs = 0

    # Группируем по Round. Без Round пары восстановить нельзя — это ошибка.
    if all(r["round"] for r in records):
        grouped: dict[str, list[dict[str, Any]]] = {}
        order: list[str] = []
        for rec in records:
            key = rec["round"]
            if key not in grouped:
                grouped[key] = []
                order.append(key)
            grouped[key].append(rec)
        pair_groups = [grouped[k] for k in order]
        pairs_total = len(pair_groups)
        for round_key, group in zip(order, pair_groups, strict=True):
            if len(group) != 2:
                errors.append(f"раунд {round_key!r}: {len(group)} партий вместо 2")
                continue
            if {g["white"] for g in group} != {engine, opponent}:
                errors.append(f"раунд {round_key!r}: цвета не поменяны местами")
                continue
            if engine is not None and opponent is not None:
                colors = [
                    "white" if g["white"] == engine else "black"
                    for g in group
                    if engine in (g["white"], g["black"])
                ]
                if sorted(colors) != ["black", "white"]:
                    errors.append(f"раунд {round_key!r}: нет пары белый/чёрный для {engine}")
                    continue
            if _fen_pair_key(group[0].get("fen")) != _fen_pair_key(group[1].get("fen")):
                errors.append(f"раунд {round_key!r}: разные стартовые позиции (FEN) в паре")
                continue
            if book_plies > 0:
                # Партия может закончиться раньше book_plies (ранний мат,
                # повторение в той же книжной линии): тогда обе партии
                # обязаны иметь одинаковую длину. Если обе длиннее книги —
                # сравниваем первые book_plies полуходов; если обе короче
                # и равны по длине — весь их общий префикс.
                len0 = len(group[0]["opening"])
                len1 = len(group[1]["opening"])
                if len0 == 0 or len1 == 0:
                    errors.append(
                        f"раунд {round_key!r}: не удалось проверить дебютные {book_plies} полуходов "
                        "(нужен PGN в UCI-нотации)"
                    )
                    continue
                if min(len0, len1) < book_plies and len0 != len1:
                    errors.append(
                        f"раунд {round_key!r}: разная длина партий в паре "
                        f"({len0} vs {len1} полуходов) при book_plies={book_plies}"
                    )
                    continue
                common = min(len0, len1, book_plies)
                if group[0]["opening"][:common] != group[1]["opening"][:common]:
                    errors.append(f"раунд {round_key!r}: разные дебютные ходы в паре")
                    continue
            if not group[0].get("move_count", 1) or not group[1].get("move_count", 1):
                # Ошибка «пустой movetext» уже записана для самой партии;
                # такую пару в валидные не засчитываем.
                continue
            if group[0].get("result_mismatch") or group[1].get("result_mismatch"):
                # Ошибка сверки Result/movetext уже записана для партии;
                # пару с подменённым финальным результатом не засчитываем.
                continue
            scores = [g["score"] for g in group]
            if any(s is None for s in scores):
                continue
            total = scores[0] + scores[1]  # type: ignore[operator]
            valid_pairs += 1
            if total == 0.0:
                pair_counts["LL"] += 1
            elif total == 0.5:
                pair_counts["LD"] += 1
            elif total == 1.0:
                if sorted(scores) == [0.0, 1.0]:
                    pair_counts["WL"] += 1
                else:
                    pair_counts["DD"] += 1
            elif total == 1.5:
                pair_counts["WD"] += 1
            elif total == 2.0:
                pair_counts["WW"] += 1
            else:
                errors.append(f"раунд {round_key!r}: невозможная сумма очков {total}")
    else:
        errors.append("в PGN нет тега Round — пары партий не восстановить")

    if expected_pairs is not None:
        if pairs_total != expected_pairs:
            errors.append(f"ожидалось пар: {expected_pairs}, получено: {pairs_total}")
        if valid_pairs != expected_pairs:
            errors.append(f"валидных пар: {valid_pairs}, ожидалось: {expected_pairs}")

    if n_games % 2 != 0:
        errors.append(f"нечётное число партий: {n_games}")

    penta = penta_stats(pair_counts) if valid_pairs > 0 else {"pairs": 0}
    overall_score = points / n_games if n_games else None

    result: dict[str, Any] = {
        "schema": SCHEMA,
        "pgn": str(pgn_path),
        "engine": engine,
        "opponent": opponent,
        "games": n_games,
        "wins": wins,
        "losses": losses,
        "draws": draws,
        "points": points,
        "score": overall_score,
        "draw_rate_games": draws / n_games if n_games else None,
        "pairs": pairs_total,
        "valid_pairs": valid_pairs,
        "pair_counts": pair_counts,
        "penta": penta,
        "terminations": terminations,
        "bad_terminations": bad_terminations,
        "split": splits,
        "validation": {
            "ok": not errors,
            "errors": errors,
            "warnings": warnings,
        },
    }
    return result


def _fmt_elo(value: float | None, signed: bool = True) -> str:
    if value is None:
        return "null"
    if signed:
        return f"{value:+.2f}"
    return f"{value:.2f}"


def render_report(analysis: dict[str, Any], title: str = "Отчёт измерения") -> str:
    v = analysis.get("validation") or {"ok": False, "errors": [], "warnings": []}
    lines = [f"# {title}", ""]
    if not analysis.get("games"):
        lines.append("PGN пуст или не разобран.")
        lines += ["", "Ошибки:"] + [f"- {e}" for e in v.get("errors", [])]
        return "\n".join(lines) + "\n"
    penta = analysis.get("penta") or {"pairs": 0}
    lines += [
        f"- Движок: `{analysis.get('engine')}` против `{analysis.get('opponent')}`",
        f"- Партий: {analysis.get('games', 0)} (пар: {analysis.get('pairs', 0)}, валидных: {analysis.get('valid_pairs', 0)})",
        f"- W/D/L: {analysis.get('wins', 0)}/{analysis.get('draws', 0)}/{analysis.get('losses', 0)}, "
        f"счёт: {(analysis.get('score') or 0) * 100:.2f}%, ничьи: {(analysis.get('draw_rate_games') or 0) * 100:.2f}%",
    ]
    if penta.get("pairs", 0) > 0:
        pc = penta["pair_counts"]
        lines += [
            f"- Пары (LL/LD/WL/DD/WD/WW): {pc['LL']}/{pc['LD']}/{pc['WL']}/"
            f"{pc['DD']}/{pc['WD']}/{pc['WW']}",
            f"- Пентаномиальный счёт: {penta['score'] * 100:.2f}%, "
            f"SE(pair): {penta['se_score']:.4f}",
            f"- Elo: {_fmt_elo(penta['elo'])}; 95% CI: "
            f"[{_fmt_elo(penta['ci_low'])}, {_fmt_elo(penta['ci_high'])}]",
            f"- LOS: {penta['los'] * 100.0:.2f}%",
        ]
    lines.append(
        "- Терминации: "
        + ", ".join(f"{k}={val}" for k, val in sorted((analysis.get("terminations") or {}).items()))
    )
    if v.get("errors"):
        lines += ["", "**Ошибки валидации:**"] + [f"- {e}" for e in v["errors"]]
    if v.get("warnings"):
        lines += ["", "Предупреждения:"] + [f"- {w}" for w in v["warnings"]]
    lines += ["", f"Валидация: {'OK' if v.get('ok') else 'FAIL'}"]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Манифест и запуск fastchess
# ---------------------------------------------------------------------------


def sha256_file(path: Path | str) -> str:
    digest = hashlib.sha256()
    with _coerce_path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class EngineSpec:
    name: str
    cmd: str
    args: str = ""
    opts: list[str] = field(default_factory=list)


def _path_text(value: Any) -> str:
    """Строковое представление пути для JSON/манифеста/argv.

    ``validate_engine_spec`` разрешает ``cmd`` как ``str`` или
    ``os.PathLike``, но сырой ``Path`` в манифесте ронял ``write_json``
    с ``TypeError: Object of type PosixPath is not JSON serializable``
    уже после создания out_dir. PathLike сериализуем через
    ``os.fspath`` (bytes-пути — через ``os.fsdecode``), ``str``
    оставляем как есть; прочие значения приводим ``str()`` только в
    местах сериализации — строгую проверку типов по-прежнему делает
    ``validate_engine_spec`` до запуска.
    """
    if isinstance(value, os.PathLike):
        return os.fsdecode(os.fspath(value))
    if isinstance(value, bytes):
        return os.fsdecode(value)
    if isinstance(value, str):
        return value
    return str(value)


def _coerce_path(value: Any) -> Path:
    """Путь как ``Path``: ``str``/``bytes``/``os.PathLike`` (включая
    bytes-``__fspath__``) нормализуем через ``os.fsdecode(os.fspath(...))``
    (``Path(bytes)`` и ``Path(custom_bytes_pathlike)`` иначе падают
    ``TypeError``). Прочие типы (None/int/bool/объект без ``__fspath__``,
    PathLike с невалидным ``__fspath__``) — понятный ``ValueError``,
    который ``main()`` ловит, вместо необработанного ``TypeError``.
    Пустая строка сохраняет прежнее поведение (``Path("")`` == ``"."``);
    строгие CLI-адаптеры пустой путь отвергают отдельно.
    """
    if isinstance(value, bool) or not isinstance(value, (str, bytes, os.PathLike)):
        raise ValueError(f"ожидается путь (строка), получено {value!r}")
    try:
        raw = os.fspath(value)
    except (TypeError, ValueError, OSError) as exc:
        raise ValueError(f"ожидается путь (строка), получено {value!r}") from exc
    if not isinstance(raw, (str, bytes)):
        raise ValueError(f"ожидается путь (строка), получено {value!r}")
    try:
        text = os.fsdecode(raw)
    except (TypeError, ValueError, OSError) as exc:
        raise ValueError(f"ожидается путь (строка), получено {value!r}") from exc
    return Path(text)


def _strict_path(value: Any, what: str) -> Path:
    """Строгий путь CLI/программного Namespace; ``ValueError`` с именем опции.

    Только ``str``/``bytes``/``os.PathLike`` (включая bytes-``__fspath__``),
    непустой после нормализации; falsy-нестроковые ``0``/``False``/``[]``,
    ``None``/int/bool и битый ``__fspath__`` — ``ValueError`` до любых
    каталогов и записей.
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


def _optional_path(value: Any, what: str) -> Path | None:
    """Опциональный путь: ``None``/``""`` — ``None``, иначе строгий путь.

    Truthiness-проверка (``if args.out_dir``/``if args.json``) молча
    превращала falsy-нестроковые ``0``/``False``/``[]`` в «путь не задан»
    (дефолтный каталог/без JSON) вместо ``ValueError``.
    """
    if value is None or (isinstance(value, str) and value == ""):
        return None
    return _strict_path(value, what)


def _resolve_repo_file(token: str) -> Path | None:
    """Ищет файл так же, как fastchess: относительно cwd=REPO_ROOT либо абсолютный."""
    candidate = Path(token)
    if candidate.is_absolute():
        return candidate.resolve() if candidate.is_file() else None
    repo_candidate = REPO_ROOT / candidate
    if repo_candidate.is_file():
        return repo_candidate.resolve()
    if candidate.is_file():
        return candidate.resolve()
    return None


def engine_identity(spec: EngineSpec) -> dict[str, Any]:
    hashes: dict[str, str] = {}
    candidates: list[Path] = []
    # cmd может быть os.PathLike (validate_engine_spec его разрешает):
    # в манифест/JSON кладём строку, иначе write_json падает TypeError
    # уже после создания out_dir/work_dir у вызывающих (ladder/tactics
    # используют эту же функцию).
    cmd_text = _path_text(spec.cmd)
    cmd_path = _resolve_repo_file(cmd_text)
    if cmd_path is not None:
        candidates.append(cmd_path)
    else:
        found = shutil.which(cmd_text)
        if found:
            candidates.append(Path(found).resolve())
    if isinstance(spec.args, str) and spec.args:
        for token in shlex.split(spec.args):
            token_path = _resolve_repo_file(token)
            if token_path is not None:
                candidates.append(token_path)
    for candidate in candidates:
        try:
            hashes[str(candidate.resolve())] = sha256_file(candidate)
        except OSError:
            pass
    return {
        "name": spec.name,
        "cmd": cmd_text,
        "args": spec.args,
        "fastchess_options": list(spec.opts),
        "file_sha256": hashes,
    }


def git_identity() -> dict[str, Any]:
    info: dict[str, Any] = {}
    try:
        commit = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        status = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "status", "--porcelain"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        info = {"commit": commit, "dirty": bool(status.strip())}
    except (OSError, subprocess.CalledProcessError):
        info = {"commit": None, "dirty": None}
    return info


def fastchess_identity(fastchess: Path | str | os.PathLike) -> dict[str, Any]:  # type: ignore[type-arg]
    """Идентичность fastchess; unreadable/execute-only бинарь не падает.

    Execute-only файл (chmod 0111) проходит проверку X_OK, но открыть
    его для sha256 нельзя: PermissionError здесь не должен всплывать
    уже после создания out_dir (по аналогии с engine_identity sha
    просто остаётся None, --version при необходимости тоже).

    Путь может быть ``str``/``bytes``/``os.PathLike`` (не только ``Path``,
    включая bytes-``__fspath__``): нормализуем в ``Path`` через
    ``os.fsdecode(os.fspath(...))``, в манифест путь и так попадает
    строкой. Иное (int/None/bool/float/объект без ``__fspath__``, битый
    ``__fspath__``, пустой путь) — ``ValueError`` до любого запуска.
    """
    fastchess = _strict_path(fastchess, "fastchess")
    version = None
    try:
        proc = subprocess.run(
            [str(fastchess), "--version"], capture_output=True, text=True, timeout=10
        )
        # Неуспешный --version (например, execute-only скрипт, который
        # интерпретатор не может прочитать) — не версия, а None.
        version = (
            ((proc.stdout or proc.stderr).strip() or None)
            if proc.returncode == 0
            else None
        )
    except (OSError, subprocess.TimeoutExpired, ValueError):
        version = None
    sha256: str | None = None
    try:
        if fastchess.is_file():
            sha256 = sha256_file(fastchess)
    except OSError:
        sha256 = None
    return {
        "path": str(fastchess.resolve()),
        "sha256": sha256,
        "version": version,
    }


def validate_engine_name(name: Any, *, what: str = "имя движка") -> str:
    """Строгая проверка имени движка; возвращает исходное (валидное) имя.

    Пустое/пробельное имя раньше доходило до запуска и потом падало
    в compare/Ordo уже после матчей. Требуем: строка, без ведущих/
    хвостовых пробелов (``name == name.strip()``), непустая после strip,
    без управляющих символов и переводов строк внутри.
    """
    if not isinstance(name, str):
        raise ValueError(f"{what} должно быть строкой, получено {name!r}")
    if name != name.strip():
        raise ValueError(
            f"{what} {name!r} не должно содержать ведущих/хвостовых пробелов"
        )
    if not name.strip():
        raise ValueError(f"{what} не должно быть пустым, получено {name!r}")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        raise ValueError(
            f"{what} {name!r} не должно содержать управляющих символов "
            "и переводов строк"
        )
    if '"' in name or "\\" in name:
        raise ValueError(
            f"{what} {name!r} не должно содержать кавычку (\") "
            "и обратную косую черту (\\): они ломают PGN-заголовок"
        )
    try:
        name.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError(
            f"{what} {name!r}: кодирование в UTF-8 невозможно "
            f"(например, lone surrogate): {exc}"
        ) from exc
    return name


def _utf8_text(value: str, what: str) -> str:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError(
            f"{what} {value!r}: кодирование в UTF-8 невозможно "
            f"(например, lone surrogate): {exc}"
        ) from exc
    return value


def _reject_control_chars(value: str, what: str) -> None:
    """Отвергает управляющие символы (ord<32 или DEL=127) и NUL в поле.

    Такие значения иначе доходят до subprocess.run и падают уже после
    создания out_dir/манифеста необработанным ``ValueError: embedded
    null byte`` (для NUL) или ломают argv/логи. Проверка — часть
    validate_engine_spec, строго до каталогов.
    """
    for ch in value:
        code = ord(ch)
        if code < 32 or code == 127:
            raise ValueError(
                f"{what} {value!r} не должно содержать управляющих "
                f"символов (U+{code:04X})"
            )


def validate_engine_spec(spec: EngineSpec, *, what: str = "движок") -> EngineSpec:
    """Строгая проверка EngineSpec до создания каталогов/файлов.

    Проверяет имя (validate_engine_name; оно уже отвергает управляющие
    символы и DEL), cmd (непустая строка или os.PathLike, включая
    PathLike с bytes-``__fspath__`` — нормализуется через
    ``os.fsdecode(os.fspath(cmd))`` тем же способом, что ``_path_text``,
    в непустую UTF-8-кодируемую строку), args (строка, может быть пустой; None и иные типы
    запрещены) и opts (список/tuple непустых строк; строка вместо
    списка запрещена, иначе list() разрезал бы её на символы). Поля
    cmd/args/каждый opts дополнительно отвергают управляющие символы
    (ord<32, включая NUL/\\n/\\r/\\t, и DEL=127): иначе subprocess.run
    упал бы уже после создания out_dir/манифеста. Возвращает исходный
    spec без мутации.
    """
    name = getattr(spec, "name", None)
    validate_engine_name(name, what=f"имя движка ({what})")
    cmd = getattr(spec, "cmd", None)
    if isinstance(cmd, bool) or not isinstance(cmd, (str, os.PathLike)):
        raise ValueError(
            f"{what}: поле cmd должно быть непустой строкой или os.PathLike, "
            f"получено {cmd!r}"
        )
    try:
        # bytes-__fspath__ (b"./engine") обязан проходить: нормализуем
        # в str тем же os.fsdecode(os.fspath(...)), что и _path_text;
        # голый os.fspath возвращал bytes, и проверка isinstance(str)
        # ниже ложно отвергала валидный PathLike.
        cmd_text = os.fsdecode(os.fspath(cmd))
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"{what}: поле cmd должно быть непустой строкой или os.PathLike, "
            f"получено {cmd!r}"
        ) from exc
    if not isinstance(cmd_text, str) or not cmd_text.strip():
        raise ValueError(
            f"{what}: поле cmd должно быть непустой строкой или os.PathLike, "
            f"получено {cmd!r}"
        )
    _utf8_text(cmd_text, f"{what}: поле cmd")
    _reject_control_chars(cmd_text, f"{what}: поле cmd")
    args = getattr(spec, "args", None)
    if not isinstance(args, str):
        raise ValueError(
            f"{what}: поле args должно быть строкой (пустая допустима), "
            f"получено {args!r}"
        )
    _utf8_text(args, f"{what}: поле args")
    _reject_control_chars(args, f"{what}: поле args")
    try:
        shlex.split(args)
    except ValueError as exc:
        raise ValueError(
            f"{what}: поле args некорректно для shlex-разбора: "
            f"{args!r}: {exc}"
        ) from exc
    opts = getattr(spec, "opts", None)
    if isinstance(opts, (str, bytes)) or not isinstance(opts, (list, tuple)):
        raise ValueError(
            f"{what}: поле opts должно быть списком/tuple строк, "
            f"получено {opts!r}"
        )
    for opt in opts:
        if not isinstance(opt, str) or not opt.strip():
            raise ValueError(
                f"{what}: каждый элемент opts должен быть непустой строкой, "
                f"получено {opt!r} в {opts!r}"
            )
        _utf8_text(opt, f"{what}: элемент opts")
        _reject_control_chars(opt, f"{what}: элемент opts")
    return spec


def validate_srand(value: Any, *, name: str = "--srand") -> int:
    """Проверить seed: целое (не bool) в диапазоне uint64 0..2^64-1.

    fastchess ждёт именно uint64; отрицательные и >= 2^64 значения раньше
    доходили до него и падали уже после создания каталога замера.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(
            f"{name} должен быть целым числом (uint64) в диапазоне "
            f"0..{UINT64_MAX}, получено {value!r}"
        )
    if not 0 <= value <= UINT64_MAX:
        raise ValueError(
            f"{name} должен быть в диапазоне 0..{UINT64_MAX} (uint64), "
            f"получено {value!r}"
        )
    return value


def _normalize_sprt_params(sprt: Any) -> dict[str, float]:
    """Строгая нормализация SPRT-параметров; возвращает dict[str, float].

    sprt обязан быть dict с ключами elo0/elo1/alpha/beta; значения —
    int/float (не bool, не строки/None/списки) и конечные. Проверки
    диапазонов те же, что раньше в run_measurement: elo0 < elo1,
    0<alpha<1, 0<beta<1, alpha+beta<1 и score в [1e-6, 1-1e-6].
    Все ошибки — ValueError.
    """
    if not isinstance(sprt, dict):
        raise ValueError(
            f"SPRT: параметры должны быть словарём (dict) или None, "
            f"получено {sprt!r}"
        )
    normalized: dict[str, float] = {}
    for key in ("elo0", "elo1", "alpha", "beta"):
        if key not in sprt:
            raise ValueError(
                f"SPRT: параметр {key} должен быть конечным числом, отсутствует"
            )
        value = sprt[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(
                f"SPRT: параметр {key} должен быть конечным числом "
                f"(int/float, не bool), получено {value!r}"
            )
        try:
            numeric = float(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(
                f"SPRT: параметр {key} должен быть конечным числом "
                f"(int/float, не bool), получено {value!r}: {exc}"
            ) from exc
        if not math.isfinite(numeric):
            raise ValueError(
                f"SPRT: параметр {key} должен быть конечным числом, "
                f"получено {value!r}"
            )
        normalized[key] = numeric
    if not normalized["elo0"] < normalized["elo1"]:
        raise ValueError("SPRT: требуется elo0 < elo1")
    # Экстремальные Elo насыщают lelo_to_score в 0.0/1.0 (а значения
    # вроде -10000 дают score ~1e-25, формально внутри (0,1)), и
    # fastchess виснет в MLE, а sprt_llr упал бы уже после прогона.
    # Требуем score строго в [1e-6, 1-1e-6] (это |Elo| ≲ 2400):
    # типичные 0..10 и ±100 проходят, вырожденные — нет.
    for key in ("elo0", "elo1"):
        elo_value = normalized[key]
        try:
            sprt_score = lelo_to_score(elo_value)
        except OverflowError:
            sprt_score = 0.0 if elo_value < 0.0 else 1.0
        if (
            not math.isfinite(sprt_score)
            or not 1e-6 <= sprt_score <= 1.0 - 1e-6
        ):
            raise ValueError(
                f"SPRT: {key}={elo_value} даёт score {sprt_score} вне (0,1); "
                "нужны умеренные elo0/elo1 (score в [1e-6, 1-1e-6])"
            )
    alpha = normalized["alpha"]
    beta = normalized["beta"]
    if not (0.0 < alpha < 1.0 and 0.0 < beta < 1.0 and alpha + beta < 1.0):
        raise ValueError("SPRT: нужны 0<alpha<1, 0<beta<1 и alpha+beta<1")
    return normalized


def resolve_profile(
    name: str,
    *,
    srand: int | None = None,
) -> dict[str, Any]:
    if name not in PROFILES:
        raise ValueError(f"неизвестный профиль {name!r}; доступны: {sorted(PROFILES)}")
    profile = copy.deepcopy(PROFILES[name])
    if srand is not None:
        srand = validate_srand(srand)
        if profile.get("book") is None:
            raise ValueError("--srand неприменим: в профиле нет книги")
        profile["book"]["srand"] = srand
    return profile


def check_book(profile: dict[str, Any]) -> dict[str, Any] | None:
    """Проверяет книгу и возвращает её копию с абсолютным путём.

    Относительный ``book['path']`` резолвится относительно текущего
    cwd процесса (так Path открывает файл и так его хэширует
    sha256_file — ``path.resolve()`` использует тот же cwd). Именно
    этот абсолютный путь обязан попасть в argv fastchess и манифест:
    сам fastchess запускается с ``cwd=REPO_ROOT``, и нерезолвленный
    относительный путь открыл бы там другой/несуществующий файл, хотя
    хэш в манифесте был бы от файла из cwd.
    """
    book = profile.get("book")
    if not book:
        return None
    path = _coerce_path(book["path"])
    if not path.is_file():
        raise FileNotFoundError(f"книга не найдена: {path}")
    actual = sha256_file(path)
    pinned = book.get("sha256")
    if pinned and actual != pinned:
        raise ValueError(f"SHA256 книги не совпадает: ожидалось {pinned}, получено {actual}")
    resolved = dict(book)
    resolved["path"] = str(path.resolve())
    resolved["actual_sha256"] = actual
    return resolved


def build_engine_tokens(spec: EngineSpec, profile: dict[str, Any]) -> list[str]:
    tokens = ["-engine", f"cmd={_path_text(spec.cmd)}", f"name={spec.name}"]
    if spec.args:
        tokens.append(f"args={spec.args}")
    tokens += [
        f"tc={profile['tc']}",
        f"timemargin={profile['timemargin']}",
        f"restart={profile['restart']}",
    ]
    for opt in spec.opts:
        tokens.append(opt)
    return tokens


def build_fastchess_argv(
    fastchess: Path,
    profile: dict[str, Any],
    a: EngineSpec,
    b: EngineSpec,
    pgn_path: Path,
    rounds: int,
    *,
    sprt: dict[str, float] | None = None,
) -> list[str]:
    argv: list[str] = [_path_text(fastchess)]
    argv += build_engine_tokens(a, profile)
    argv += build_engine_tokens(b, profile)
    argv += ["-rounds", str(rounds), "-repeat"]
    argv += ["-concurrency", str(profile["concurrency"])]
    argv += ["-maxmoves", str(profile["maxmoves"])]
    book = profile.get("book")
    if book:
        argv += [
            "-openings",
            f"file={_path_text(book['path'])}",
            f"format={book['format']}",
            f"order={book['order']}",
            f"plies={book['plies']}",
            f"start={book.get('start', 1)}",
        ]
        argv += ["-srand", str(book.get("srand", 1))]
    argv += [
        "-pgnout",
        f"file={_path_text(pgn_path)}",
        "append=false",
        "notation=uci",
    ]
    argv += ["-report", "penta=true"]
    if sprt is not None:
        normalized_sprt = _normalize_sprt_params(sprt)
        argv += [
            "-sprt",
            f"elo0={normalized_sprt['elo0']}",
            f"elo1={normalized_sprt['elo1']}",
            f"alpha={normalized_sprt['alpha']}",
            f"beta={normalized_sprt['beta']}",
            "model=logistic",
        ]
    return argv


def _last_regex_match(pattern: str, text: str) -> re.Match[str] | None:
    """Возвращает последнее совпадение: fastchess печатает промежуточные итоги."""
    matches = list(re.finditer(pattern, text, re.MULTILINE))
    return matches[-1] if matches else None


def _decimal_ulp(token: Any) -> float | None:
    """Шаг округления напечатанного числа по числу знаков после точки.

    ``2.95`` -> 0.01, ``95`` -> 1.0, ``.5`` -> 0.1; nan/inf/мусор -> None.
    Токены с показателем степени сюда не попадают (парсер их отвергает),
    такую форму считаем непригодной (None).
    """
    if not isinstance(token, str):
        return None
    text = token.strip()
    if not text or text.lower().lstrip("+-") in ("nan", "infinity", "inf"):
        return None
    if "e" in text or "E" in text:
        return None
    if re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", text) is None:
        return None
    if "." not in text:
        return 1.0
    decimals = len(text.split(".", 1)[1])
    try:
        return 10.0 ** (-decimals)
    except OverflowError:
        return None


def _token_sign_negative(token: Any, value: Any) -> bool | None:
    """Знак по сырому токену: ``startswith("-")`` — отрицательный, иначе
    положительный (``+0.0`` и ``0.0`` положительны, ``-0.0`` отрицателен).

    ``float`` для знакового нуля знак теряет (``-0.0 == 0.0``), поэтому
    токен в приоритете; без токена — ``copysign`` значения. Нечисловое
    значение без токена даёт ``None`` (знак не определён — проверка
    пропускается, как для nonfinite).
    """
    if isinstance(token, str) and token.strip():
        return token.strip().startswith("-")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(numeric):
        return None
    return math.copysign(1.0, numeric) < 0.0


def _llr_fraction_allowed_range(
    llr: Any,
    llr_token: Any,
    lower: Any,
    lower_token: Any,
    upper: Any,
    upper_token: Any,
) -> tuple[float, float, float] | None:
    """Интервал f=100*|LLR|/|граница| с учётом округления печати fastchess.

    fastchess печатает LLR и границы с ``{:.2f}``, а процент считает из
    неокруглённых значений и печатает с ``{:.1f}``. Поэтому пересчёт из
    напечатанных значений отличается от напечатанного процента больше,
    чем на «полшага» процента: настоящее значение лежит внутри
    прямоугольника неопределённости [L±ulpL/2]×[B±ulpB/2]. Величина для
    L>=0 равна 100*L/upper, для L<0 — 100*|L|/|lower|, но fastchess
    печатает процент со знаком LLR (проверено на живом бинаре:
    ``LLR: -0.18 (-6.0%) ...``), поэтому отрицательная ветка даёт
    знаковый диапазон. Знак выбирается по самому токену LLR, а не по
    ``float(token)``: ``-0.00 == 0.0``, и замена знака у нуля иначе
    объединяла бы обе ветки и пропускала подделку вида
    ``LLR: -0.00 (+0.1%) ...``. Для отрицательного токена (включая
    ``-0.00``) допустима только отрицательная ветка с интервалом
    величины [max(0, |L|-ulpL/2), |L|+ulpL/2] и отрицательным знаком,
    для неотрицательного — только положительная. Возвращает
    (min, max, ulpF) по углам доступной ветки, либо None, если
    значения не конечны или знаменатель неопределён (проверку тогда
    пропускают).
    """
    try:
        llr_f = float(llr)
        lower_f = float(lower)
        upper_f = float(upper)
    except (TypeError, ValueError, OverflowError):
        return None
    if not (math.isfinite(llr_f) and math.isfinite(lower_f) and math.isfinite(upper_f)):
        return None
    ulp_llr = _decimal_ulp(llr_token) if isinstance(llr_token, str) else 0.01
    ulp_lower = _decimal_ulp(lower_token) if isinstance(lower_token, str) else 0.01
    ulp_upper = _decimal_ulp(upper_token) if isinstance(upper_token, str) else 0.01
    if ulp_llr is None or ulp_lower is None or ulp_upper is None:
        return None
    # Знак — по сырому токену: float("-0.00") теряет знак. Без токена
    # (прямые вызовы) падаем обратно на знак числа (copysign для -0.0).
    if isinstance(llr_token, str) and llr_token.strip():
        is_negative = llr_token.strip().startswith("-")
    else:
        is_negative = math.copysign(1.0, llr_f) < 0.0
    mag_lo = max(0.0, abs(llr_f) - ulp_llr / 2.0)
    mag_hi = abs(llr_f) + ulp_llr / 2.0
    if is_negative:
        # Ветка L<0: величина 100*|L|/|lower|, печать знаковая (f <= 0).
        den_lo = abs(lower_f) - ulp_lower / 2.0
        den_hi = abs(lower_f) + ulp_lower / 2.0
        if den_lo <= 0.0 or den_hi <= 0.0 or lower_f >= 0.0:
            return None
        vals = [
            -100.0 * n / d for n in (mag_lo, mag_hi) for d in (den_lo, den_hi)
        ]
    else:
        # Ветка L>=0: f = 100*L/upper (>= 0).
        den_lo = upper_f - ulp_upper / 2.0
        den_hi = upper_f + ulp_upper / 2.0
        if den_lo <= 0.0 or den_hi <= 0.0:
            return None
        vals = [
            100.0 * n / d for n in (mag_lo, mag_hi) for d in (den_lo, den_hi)
        ]
    return (min(vals), max(vals), 0.1)


def parse_fastchess_summary(text: str) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    # Парсится только финальный блок лога: заголовки «Results of» начинают
    # блоки fastchess, и значения из промежуточных блоков не должны
    # подставляться, когда финальный блок битый (LOS: nan %, LLR: inf …).
    # Без заголовка блок один — весь текст.
    headers = list(re.finditer(r"^Results of\b", text, re.MULTILINE))
    block = text[headers[-1].start() :] if headers else text
    # Строгий разбор: захватываем весь не-пробельный токен поля (делимитеры
    # «,», «+/-», «%», «(», «)», «]», конец строки исключаются из захвата) и
    # валидируем токен целиком. Префиксный разбор раньше пропускал хвосты
    # вида «1e1», «12.5junk», «6.00junk» как валидные числа.
    # Только ASCII-цифры: \d пропускал арабские «١٢.٥», а float()/int()
    # их парсят (и «1_0» тоже) — такие токены обязаны быть invalid.
    float_token_re = re.compile(
        r"^[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+|nan|inf)$", re.IGNORECASE
    )
    int_token_re = re.compile(r"^[+-]?[0-9]+$")
    elo_match = _last_regex_match(
        r"^Elo:\s+([^\s,]+)\s+\+/-\s+([^\s,]+),\s+nElo:\s+([^\s,]+)\s+\+/-\s+([^\s,]+)",
        block,
    )

    invalid_fields: list[str] = []
    # Исходные нечисловые токены (lowercase): «nan» != «inf» != «-inf» —
    # run_measurement сверяет именно их с легитимными сценариями fastchess.
    nonfinite_tokens: dict[str, str] = {}

    def mark_invalid(field: str | None) -> None:
        if field is not None and field not in invalid_fields:
            invalid_fields.append(field)

    def parse_float(token: str, field: str | None = None) -> float | None:
        # Легитимные nan/inf (граничный счёт и нулевая дисперсия) дают None
        # без invalid_fields; мусорные токены (1.2.3, --1, 1e1, 12.5junk,
        # огромный токен) — None плюс имя поля в invalid_fields, чтобы
        # run_measurement не принял их за границу.
        token = token.strip()
        if not token.isascii() or float_token_re.fullmatch(token) is None:
            mark_invalid(field)
            return None
        if token.lower().lstrip("+-") in ("nan", "inf"):
            if field is not None:
                nonfinite_tokens[field] = token.lower()
            return None
        # Огромный токен (тысячи цифр) не должен ни падать на лимите
        # str->число, ни давать inf: поле становится None.
        if len(token) > 100:
            mark_invalid(field)
            return None
        try:
            value = float(token)
        except ValueError:
            mark_invalid(field)
            return None
        if not math.isfinite(value):
            mark_invalid(field)
            return None
        return value

    def parse_int(token: str, field: str | None = None) -> int | None:
        token = token.strip()
        if not token.isascii() or int_token_re.fullmatch(token) is None:
            mark_invalid(field)
            return None
        sign = "-" if token.startswith("-") else ""
        digits = token.lstrip("+-").lstrip("0") or "0"
        if len(digits) > 30:
            mark_invalid(field)
            return None
        return int(sign + digits)

    if elo_match:
        summary["elo"] = parse_float(elo_match.group(1), "elo")
        summary["elo_error_half"] = parse_float(elo_match.group(2), "elo_error_half")
        summary["nelo"] = parse_float(elo_match.group(3), "nelo")
        summary["nelo_error_half"] = parse_float(elo_match.group(4), "nelo_error_half")
    los_match = _last_regex_match(r"^LOS:\s+([^\s%,]+)\s*%", block)
    if los_match:
        summary["los"] = parse_float(los_match.group(1), "los")
    # Производные поля той же строки LOS (при -report penta=true):
    # DrawRatio: Y %, опционально PairsRatio: Z далее в строке.
    draw_match = _last_regex_match(
        r"^LOS:[^\n]*?\bDrawRatio:\s+([^\s%,]+)", block
    )
    if draw_match:
        summary["draw_ratio"] = parse_float(draw_match.group(1), "draw_ratio")
    pairs_ratio_match = _last_regex_match(
        r"^LOS:[^\n]*?\bPairsRatio:\s+([^\s%,]+)", block
    )
    if pairs_ratio_match:
        summary["pairs_ratio"] = parse_float(
            pairs_ratio_match.group(1), "pairs_ratio"
        )
    games_match = _last_regex_match(
        r"^Games:\s+([^\s,]+),\s+Wins:\s+([^\s,]+),\s+Losses:\s+([^\s,]+),\s+Draws:\s+([^\s,]+),\s+Points:\s+([^\s,(]+)(?:\s*\(\s*([^\s%,()]+)\s*%\))?",
        block,
    )
    if games_match:
        summary["games"] = parse_int(games_match.group(1), "games")
        summary["wins"] = parse_int(games_match.group(2), "wins")
        summary["losses"] = parse_int(games_match.group(3), "losses")
        summary["draws"] = parse_int(games_match.group(4), "draws")
        summary["points"] = parse_float(games_match.group(5), "points")
        if games_match.group(6) is not None:
            summary["points_percent"] = parse_float(
                games_match.group(6), "points_percent"
            )
    ptnml_match = _last_regex_match(
        r"^Ptnml\(0-2\):\s+\[([^\s,\]]+),\s*([^\s,\]]+),\s*([^\s,\]]+),\s*([^\s,\]]+),\s*([^\s,\]]+)\](?:,\s*WL/DD Ratio:\s+([^\s,]+))?",
        block,
    )
    if ptnml_match:
        summary["ptnml"] = [
            parse_int(ptnml_match.group(i), "ptnml") for i in range(1, 6)
        ]
        if ptnml_match.group(6) is not None:
            summary["wl_dd_ratio"] = parse_float(
                ptnml_match.group(6), "wl_dd_ratio"
            )
    llr_match = _last_regex_match(
        r"^LLR:\s+([^\s(]+)\s+\(([^)]*)\)\s+\(([^\s,()]+),\s*([^\s,()]+)\)\s+\[([^\s,\[\]]+),\s*([^\s,\[\]]+)\]",
        block,
    )
    if llr_match:
        # Битые токены вида 1.2.3/--1/nan/inf дают None (как Elo выше), а не
        # ValueError: run_measurement обязан завершить замер VOID-отчётом.
        summary["llr"] = parse_float(llr_match.group(1), "llr")
        fraction_raw = llr_match.group(2).strip()
        if fraction_raw.endswith("%"):
            fraction_token = fraction_raw[:-1].strip()
        else:
            mark_invalid("llr_fraction")
            fraction_token = fraction_raw
        summary["llr_fraction"] = parse_float(fraction_token, "llr_fraction")
        summary["llr_lower"] = parse_float(llr_match.group(3), "llr_lower")
        summary["llr_upper"] = parse_float(llr_match.group(4), "llr_upper")
        summary["sprt_elo0"] = parse_float(llr_match.group(5), "sprt_elo0")
        summary["sprt_elo1"] = parse_float(llr_match.group(6), "sprt_elo1")
        # Исходные токены нужны интервальной сверке процента LLR: шаг
        # округления определяется числом знаков после точки в самом токене.
        summary["raw_tokens"] = {
            "llr": llr_match.group(1).strip(),
            "llr_fraction": fraction_token,
            "llr_lower": llr_match.group(3).strip(),
            "llr_upper": llr_match.group(4).strip(),
        }
    decision_match = _last_regex_match(
        r"SPRT\s+\([^)]*\)\s+completed\s+-\s+(H[01])\s+was\s+accepted",
        block,
    )
    if decision_match:
        summary["sprt_decision"] = decision_match.group(1).upper()
    summary["invalid_fields"] = invalid_fields
    summary["nonfinite_tokens"] = nonfinite_tokens
    return summary


def _sanitize_json(value: Any) -> Any:
    """Заменяет nan/inf на None, чтобы JSON оставался строгим.

    ``os.PathLike`` (например, ``cmd`` движка из манифеста/профиля)
    сериализует в строку: сырой ``Path`` иначе ронял бы ``json.dumps``
    уже после создания out_dir.
    """
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, os.PathLike):
        return _path_text(value)
    if isinstance(value, bytes):
        return os.fsdecode(value)
    if isinstance(value, dict):
        return {
            (_path_text(k) if isinstance(k, (os.PathLike, bytes)) else k): _sanitize_json(v)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_sanitize_json(v) for v in value]
    return value


def write_json(path: Path, payload: Any) -> None:
    path.write_text(
        json.dumps(_sanitize_json(payload), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def run_measurement(
    *,
    a: EngineSpec,
    b: EngineSpec,
    profile_name: str,
    profile: dict[str, Any],
    mode: str,
    pairs: int | None,
    max_pairs: int | None,
    sprt: dict[str, float] | None,
    fastchess: Path,
    out_dir: Path,
    srand_override: int | None,
    quiet: bool = False,
) -> dict[str, Any]:
    # Имена движков проверяем первыми: пустое/пробельное имя не должно
    # создавать out_dir/манифест и доходить до запуска fastchess.
    validated_a_name = validate_engine_name(a.name, what="имя движка A")
    validated_b_name = validate_engine_name(b.name, what="имя движка B")
    # Поля cmd/args/opts проверяем сразу после имён и строго до
    # создания out_dir/манифеста и запуска fastchess.
    validate_engine_spec(a, what="движок A")
    validate_engine_spec(b, what="движок B")
    # Seed проверяем следующим: битый srand не должен создавать out_dir.
    if srand_override is not None:
        validate_srand(srand_override)
    _profile_book = profile.get("book")
    if _profile_book and "srand" in _profile_book:
        validate_srand(_profile_book["srand"])
    effective_profile = profile
    if srand_override is not None:
        if not profile.get("book"):
            raise ValueError("--srand неприменим: в профиле нет книги")
        effective_profile = copy.deepcopy(profile)
        effective_profile["book"]["srand"] = validate_srand(srand_override)
    if validated_a_name == validated_b_name:
        raise ValueError("имена движков должны различаться — иначе PGN не разобрать")
    if mode == "fixed":
        if pairs is None:
            raise ValueError("для fixed-N нужен --pairs >= 1")
        if isinstance(pairs, bool) or not isinstance(pairs, int):
            raise ValueError(
                f"для fixed-N нужен --pairs >= 1 (целое число), получено {pairs!r}"
            )
        if pairs < 1:
            raise ValueError("для fixed-N нужен --pairs >= 1")
        if max_pairs is not None:
            raise ValueError("--max-pairs применим только к SPRT")
        if sprt is not None:
            # None допустим для fixed; переданный dict обязан быть строгим.
            _normalize_sprt_params(sprt)
        rounds = pairs
    elif mode == "sprt":
        if pairs is not None:
            raise ValueError("--pairs применим только к fixed-N; для SPRT нужен --max-pairs")
        if max_pairs is None:
            raise ValueError("для SPRT нужен --max-pairs >= 1")
        if isinstance(max_pairs, bool) or not isinstance(max_pairs, int):
            raise ValueError(
                f"для SPRT нужен --max-pairs >= 1 (целое число), получено {max_pairs!r}"
            )
        if max_pairs < 1:
            raise ValueError("для SPRT нужен --max-pairs >= 1")
        if sprt is None:
            raise ValueError("для SPRT нужны параметры elo0/elo1/alpha/beta")
        # Строгий разбор до out_dir/запуска: bool/строки/None/списки и
        # неконечные значения дают ValueError, в argv попадают float.
        sprt = _normalize_sprt_params(sprt)
        rounds = max_pairs
    else:
        raise ValueError(f"неизвестный режим {mode!r}")

    # fastchess/out_dir могут прийти str/bytes/os.PathLike (включая
    # bytes-__fspath__): нормализуем в Path до .is_file()/.resolve(),
    # иначе кастомный PathLike падал AttributeError уже здесь.
    fastchess = _coerce_path(fastchess)
    if not fastchess.is_file():
        raise FileNotFoundError(f"fastchess не найден: {fastchess}")

    book = check_book(effective_profile)
    if book is not None:
        # Эффективный профиль обязан нести тот же абсолютный путь книги,
        # что хэшировал check_book (относительно текущего cwd): argv
        # fastchess, манифест (profile/book) и отчёт берут путь оттуда,
        # а не нерезолвленный book['path'] входного профиля. Копируем
        # профиль, входной/global не мутируем (при --srand effective
        # уже копия, без него — алиас входа).
        effective_profile = copy.deepcopy(effective_profile)
        effective_profile["book"]["path"] = book["path"]

    out_dir = _coerce_path(out_dir).resolve()
    if out_dir.exists():
        if not out_dir.is_dir():
            raise FileExistsError(f"путь замера существует и не является каталогом: {out_dir}")
        if any(out_dir.iterdir()):
            raise FileExistsError(f"каталог замера уже не пуст: {out_dir}")
    # Исполняемость проверяем после is_file, но строго до создания
    # out_dir/манифеста: иначе неисполняемый --fastchess оставлял
    # каталог с манифестом и падал уже на запуске.
    if not os.access(fastchess, os.X_OK):
        raise PermissionError(f"fastchess не исполняемый: {fastchess}")
    out_dir.mkdir(parents=True, exist_ok=True)
    pgn_path = out_dir / "games.pgn"
    log_path = out_dir / "fastchess.log"
    manifest_path = out_dir / "manifest.json"
    result_path = out_dir / "result.json"
    report_path = out_dir / "report.md"

    argv = build_fastchess_argv(
        fastchess.resolve(),
        effective_profile,
        a,
        b,
        pgn_path,
        rounds,
        sprt=sprt if mode == "sprt" else None,
    )
    manifest: dict[str, Any] = {
        "schema": SCHEMA,
        "created_utc": utc_now(),
        "status": "declared",
        "mode": mode,
        "profile_name": profile_name,
        "profile": effective_profile,
        "srand_override": srand_override,
        "book": book,
        "engines": {"a": engine_identity(a), "b": engine_identity(b)},
        "pairs": pairs,
        "max_pairs": max_pairs,
        "sprt": sprt if mode == "sprt" else None,
        "fastchess": {**fastchess_identity(fastchess), "argv": argv, "cwd": str(REPO_ROOT)},
        "git": git_identity(),
        "host": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "cpu_count": os.cpu_count(),
            "python": sys.version.split()[0],
        },
        "outputs": {
            "pgn": str(pgn_path),
            "log": str(log_path),
            "manifest": str(manifest_path),
            "result": str(result_path),
            "report": str(report_path),
        },
        "policy": {
            "paired": True,
            "repeat": True,
            "recover": False,
            "notation": "uci",
            "penta_ci95": True,
        },
    }
    write_json(manifest_path, manifest)

    started = dt.datetime.now(dt.timezone.utc)
    if not quiet:
        print("fastchess:", " ".join(shlex.quote(x) for x in argv), flush=True)
    returncode = -1
    run_error: str | None = None
    with log_path.open("w", encoding="utf-8") as log_handle:
        try:
            proc = subprocess.run(
                argv,
                cwd=str(REPO_ROOT),
                stdout=log_handle,
                stderr=subprocess.STDOUT,
            )
            returncode = proc.returncode
        except OSError as exc:
            run_error = f"{type(exc).__name__}: {exc}"
            log_handle.write(f"failed to run fastchess: {run_error}\n")
    finished = dt.datetime.now(dt.timezone.utc)
    log_text = log_path.read_text(encoding="utf-8", errors="replace")
    fastchess_summary = parse_fastchess_summary(log_text)

    analysis: dict[str, Any] | None = None
    analysis_error: str | None = None
    if pgn_path.is_file():
        try:
            analysis = analyze_pgn(
                pgn_path,
                a.name,
                b.name,
                book_plies=effective_profile["book"]["plies"]
                if effective_profile.get("book")
                else 0,
                expected_pairs=pairs if mode == "fixed" else None,
            )
        except Exception as exc:  # noqa: BLE001 — отчёт обязан собрать всё
            analysis_error = f"{type(exc).__name__}: {exc}"
    else:
        analysis_error = "PGN не создан"

    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    exit_detail = f"returncode={returncode}" + (f"; {run_error}" if run_error else "")
    check("fastchess_exit_zero", returncode == 0, exit_detail)
    check("pgn_exists", analysis is not None, analysis_error or "")
    sprt_verdict: str | None = None
    if analysis is not None:
        _validation = analysis.get("validation") or {"ok": False, "errors": []}
        check(
            "analysis_validation",
            bool(_validation.get("ok")),
            "; ".join(_validation.get("errors") or []),
        )
        _pairs = analysis.get("pairs", 0)
        _games = analysis.get("games", 0)
        if mode == "fixed":
            check(
                "fixed_pairs_complete",
                _pairs == pairs and _games == 2 * (pairs or 0),
                f"pairs={_pairs} games={_games} expected={pairs}",
            )
        else:
            check(
                "sprt_pairs_within_cap",
                1 <= _pairs <= (max_pairs or 0) and _games == 2 * _pairs,
                f"pairs={_pairs} cap={max_pairs} games={_games}",
            )
        def _finite_num(value: Any) -> bool:
            return (
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and math.isfinite(float(value))
            )

        def _summary_int(key: str) -> int | None:
            value = fastchess_summary.get(key)
            if isinstance(value, bool) or not isinstance(value, int):
                return None
            return value

        # penta нужна ДО сверок LOS/nElo: при легитимной нулевой дисперсии
        # fastchess печатает нечисловые LOS/nElo (nan/inf), и это не VOID.
        penta = analysis.get("penta") or {"pairs": 0}
        _penta_pairs_count = penta.get("pairs") if isinstance(penta, dict) else None
        zero_variance = bool(
            isinstance(_penta_pairs_count, int)
            and not isinstance(_penta_pairs_count, bool)
            and _penta_pairs_count > 0
            and (
                (_finite_num(penta.get("variance_per_pair")) and float(penta["variance_per_pair"]) == 0.0)
                or (_finite_num(penta.get("se_score")) and float(penta["se_score"]) == 0.0)
            )
        )
        summary_invalid_fields = fastchess_summary.get("invalid_fields") or []

        # Фактические nonfinite-токены fastchess («nan»/«inf»/«-inf» — разные
        # вещи): легитимность None-поля сверяем с ожидаемым токеном по penta,
        # а не с одним лишь фактом None. Правила из penta_stats/fastchess:
        # score 0 -> Elo/nElo «-inf», score 1 -> «inf», нулевая дисперсия при
        # score 0.5 -> nElo/LOS «nan», при score 0.25 -> nElo «-inf», при
        # 0.75 -> «inf»; error_half/nelo_error при бесконечной границе/нулевой
        # дисперсии — «nan». «inf» и «+inf» — один канонический «+inf».
        _raw_nonfinite = fastchess_summary.get("nonfinite_tokens") or {}
        if not isinstance(_raw_nonfinite, dict):
            _raw_nonfinite = {}

        def _canon_token(field_name: str) -> str | None:
            raw_token = _raw_nonfinite.get(field_name)
            if not isinstance(raw_token, str):
                return None
            lowered = raw_token.strip().lower()
            # Знак NaN не несёт смысла: fastchess при 0/0 печатает «-nan»,
            # при других путях — «nan»/«+nan». Канонизируем к «nan», не
            # смешивая с ±inf (там знак важен).
            if lowered in ("nan", "+nan", "-nan"):
                return "nan"
            if lowered in ("inf", "+inf"):
                return "+inf"
            return lowered or None

        def _token_is(field_name: str, expected: str | None) -> bool:
            return expected is not None and _canon_token(field_name) == expected

        _expected_tokens: dict[str, str] = {}
        _penta_score = penta.get("score") if isinstance(penta, dict) else None
        if (
            isinstance(_penta_pairs_count, int)
            and not isinstance(_penta_pairs_count, bool)
            and _penta_pairs_count > 0
            and _finite_num(_penta_score)
        ):
            _score_f = float(_penta_score)
            if penta.get("elo") is None:
                if _score_f == 0.0:
                    _expected_tokens["elo"] = "-inf"
                elif _score_f == 1.0:
                    _expected_tokens["elo"] = "+inf"
            if "error_half" in penta and penta.get("error_half") is None:
                _expected_tokens["elo_error_half"] = "nan"
            if zero_variance and penta.get("nelo") is None:
                if _score_f == 0.5:
                    _expected_tokens["nelo"] = "nan"
                elif _score_f < 0.5:
                    _expected_tokens["nelo"] = "-inf"
                else:
                    _expected_tokens["nelo"] = "+inf"
                _expected_tokens["nelo_error_half"] = "nan"

        # LOS/Points/nElo финального блока обязаны быть осмысленными числами:
        # отсутствие или None (nan/inf/мусор в финальном блоке) — VOID, а не
        # INCONCLUSIVE/успех по значениям промежуточного блока.
        los_value = fastchess_summary.get("los")
        points_value = fastchess_summary.get("points")
        fc_games = _summary_int("games")
        fc_wins = _summary_int("wins")
        fc_losses = _summary_int("losses")
        fc_draws = _summary_int("draws")
        # При нулевой дисперсии и score==0.5 fastchess печатает «LOS: nan %»:
        # строка LOS в логе есть, токен nan легитимен (не в invalid_fields),
        # хотя конечного числа нет. При score 0.25/0.75 LOS конечен (0/100)
        # и сверяется как обычно — nan там не разрешён.
        zero_variance_half = bool(
            zero_variance
            and _finite_num(_penta_score)
            and float(_penta_score) == 0.5
        )
        los_nan_allowed = bool(
            zero_variance_half
            and "los" in fastchess_summary
            and los_value is None
            and "los" not in summary_invalid_fields
            and _token_is("los", "nan")
        )
        los_problems: list[str] = []
        if not _finite_num(los_value):
            if not los_nan_allowed:
                los_problems.append(f"LOS={los_value!r} не конечное число")
        elif not 0.0 <= float(los_value) <= 100.0:
            los_problems.append(f"LOS={los_value!r} вне 0..100")
        if zero_variance_half and _finite_num(los_value):
            # При нулевой дисперсии и score=0.5 легитимен только токен
            # nan; конечный LOS (в т.ч. 50.00) — подделка, а не совпадение
            # с нашим los=0.5.
            los_problems.append(
                f"LOS={los_value!r} при нулевой дисперсии и score=0.5 "
                "обязан быть nan"
            )
        if not _finite_num(points_value):
            los_problems.append(f"Points={points_value!r} не конечное число")
        if fc_games is None or fc_games < 0:
            los_problems.append(f"Games={fastchess_summary.get('games')!r} не целое >= 0")
        if fc_wins is None or fc_wins < 0:
            los_problems.append(f"Wins={fastchess_summary.get('wins')!r} не целое >= 0")
        if fc_losses is None or fc_losses < 0:
            los_problems.append(f"Losses={fastchess_summary.get('losses')!r} не целое >= 0")
        if fc_draws is None or fc_draws < 0:
            los_problems.append(f"Draws={fastchess_summary.get('draws')!r} не целое >= 0")
        if (
            _finite_num(points_value)
            and fc_wins is not None
            and fc_draws is not None
            and abs(float(points_value) - (fc_wins + 0.5 * fc_draws)) > 1e-6
        ):
            los_problems.append(
                f"Points={points_value!r} != Wins+0.5*Draws={fc_wins + 0.5 * fc_draws!r}"
            )
        check(
            "fastchess_los_points_valid",
            not los_problems,
            "; ".join(los_problems)
            or f"LOS={los_value}%, Points={points_value}, Games={fc_games}",
        )

        nelo_value = fastchess_summary.get("nelo")
        nelo_err_value = fastchess_summary.get("nelo_error_half")
        elo_value = fastchess_summary.get("elo")
        elo_err_value = fastchess_summary.get("elo_error_half")
        nelo_keys_present = (
            "nelo" in fastchess_summary
            and "nelo_error_half" in fastchess_summary
            and "elo" in fastchess_summary
            and "elo_error_half" in fastchess_summary
        )
        nelo_both_none_boundary = (
            nelo_value is None
            and nelo_err_value is None
            and elo_value is None
            and elo_err_value is None
            and _finite_num(_penta_score)
            and float(_penta_score) in (0.0, 1.0)
            and _token_is("elo", _expected_tokens.get("elo"))
            and _token_is("nelo", _expected_tokens.get("nelo"))
            and _token_is("elo_error_half", _expected_tokens.get("elo_error_half"))
            and _token_is("nelo_error_half", _expected_tokens.get("nelo_error_half"))
        )
        nelo_both_finite = _finite_num(nelo_value) and _finite_num(nelo_err_value)
        # При нулевой дисперсии (или на границе score 0/1, где наш nelo
        # тоже None) fastchess печатает nan/inf в nElo±ошибка — обе стороны
        # None, при этом конечные Elo±0 легитимны и не должны требовать
        # Elo=None. Разрешаем пару None/None в этом случае.
        nelo_both_none = nelo_value is None and nelo_err_value is None
        nelo_none_legit = bool(
            nelo_both_none
            and isinstance(_penta_pairs_count, int)
            and not isinstance(_penta_pairs_count, bool)
            and _penta_pairs_count > 0
            and (zero_variance or penta.get("nelo") is None)
            and "nelo" not in summary_invalid_fields
            and "nelo_error_half" not in summary_invalid_fields
            and _token_is("nelo", _expected_tokens.get("nelo"))
            and _token_is("nelo_error_half", _expected_tokens.get("nelo_error_half"))
        )
        nelo_ok = nelo_keys_present and (
            nelo_both_none_boundary or nelo_both_finite or nelo_none_legit
        )
        check(
            "fastchess_nelo_valid",
            nelo_ok,
            ""
            if nelo_ok
            else (
                f"nElo={nelo_value!r} +/- {nelo_err_value!r} при "
                f"Elo={elo_value!r} +/- {elo_err_value!r}, "
                f"ключи присутствуют: {nelo_keys_present}"
            ),
        )

        if "games" in fastchess_summary:
            check(
                "fastchess_wdl_match",
                _games == fastchess_summary["games"]
                and analysis.get("wins", 0) == fastchess_summary["wins"]
                and analysis.get("losses", 0) == fastchess_summary["losses"]
                and analysis.get("draws", 0) == fastchess_summary["draws"],
                "сверка W/D/L из PGN с выводом fastchess",
            )
        else:
            check("fastchess_wdl_match", False, "в логе fastchess нет строки Games")
        penta = analysis.get("penta") or {"pairs": 0}
        ours_penta = penta.get("penta")
        if "ptnml" in fastchess_summary:
            check(
                "fastchess_ptnml_match",
                fastchess_summary["ptnml"] == ours_penta,
                f"fastchess={fastchess_summary['ptnml']} ours={ours_penta}",
            )
        else:
            check("fastchess_ptnml_match", False, "в логе fastchess нет строки Ptnml")
        # Производные поля лога fastchess сверяем с нашим PGN/анализом:
        # подделка DrawRatio/PairsRatio/WL-DD/процента Points — VOID.
        _pc_raw = analysis.get("pair_counts")
        if not isinstance(_pc_raw, dict):
            _pc_raw = penta.get("pair_counts") if isinstance(penta, dict) else None
        if not isinstance(_pc_raw, dict):
            _pc_raw = {}

        def _pc_int(key: str) -> int | None:
            _v = _pc_raw.get(key)
            if isinstance(_v, bool) or not isinstance(_v, int):
                return None
            return _v

        _pc = {k: _pc_int(k) for k in ("LL", "LD", "WL", "DD", "WD", "WW")}
        _pc_ok = all(v is not None for v in _pc.values())
        _pc_pairs = sum(v for v in _pc.values() if v is not None) if _pc_ok else None

        def _expected_ratio(
            numerator: int | None, denominator: int | None
        ) -> tuple[float | None, str | None]:
            if numerator is None or denominator is None:
                return None, None
            if denominator == 0:
                return None, ("nan" if numerator == 0 else "+inf")
            try:
                return numerator / denominator, None
            except OverflowError:
                # Непропорционально огромные int: знаковое inf вместо
                # OverflowError из проверки лога fastchess.
                sign = -1.0 if (numerator < 0) != (denominator < 0) else 1.0
                return math.copysign(math.inf, sign), None

        def _ratio_ok(
            field_name: str, expected: float | None, expected_token: str | None, tolerance: float
        ) -> bool:
            their_value = fastchess_summary.get(field_name)
            if expected_token is not None:
                return (
                    their_value is None
                    and field_name not in summary_invalid_fields
                    and _token_is(field_name, expected_token)
                )
            if expected is None:
                return False
            return _finite_num(their_value) and abs(float(their_value) - expected) <= tolerance

        # DrawRatio = (WL+DD)/pairs*100.
        if "draw_ratio" not in fastchess_summary:
            check("fastchess_draw_ratio_match", False, "в логе fastchess нет DrawRatio")
        elif not _pc_ok or _pc_pairs is None:
            check("fastchess_draw_ratio_match", False, f"pair_counts непригодны: {_pc_raw!r}")
        else:
            _draw_expected, _draw_token = _expected_ratio(
                (_pc["WL"] or 0) + (_pc["DD"] or 0), _pc_pairs
            )
            if _draw_expected is not None:
                _draw_expected *= 100.0
            _draw_ok = _ratio_ok("draw_ratio", _draw_expected, _draw_token, 0.02)
            check(
                "fastchess_draw_ratio_match",
                _draw_ok,
                ""
                if _draw_ok
                else f"DrawRatio={fastchess_summary.get('draw_ratio')!r} != ожидалось "
                f"{_draw_expected!r} (токен={_canon_token('draw_ratio')!r})",
            )
        # PairsRatio = (WW+WD)/(LD+LL); отсутствует в старых логах — допустимо.
        if "pairs_ratio" not in fastchess_summary:
            check(
                "fastchess_pairs_ratio_match",
                True,
                "PairsRatio отсутствует в логе (допустимо)",
            )
        elif not _pc_ok:
            check("fastchess_pairs_ratio_match", False, f"pair_counts непригодны: {_pc_raw!r}")
        else:
            _pairs_expected, _pairs_token = _expected_ratio(
                (_pc["WW"] or 0) + (_pc["WD"] or 0), (_pc["LD"] or 0) + (_pc["LL"] or 0)
            )
            _pairs_ok = _ratio_ok("pairs_ratio", _pairs_expected, _pairs_token, 0.011)
            check(
                "fastchess_pairs_ratio_match",
                _pairs_ok,
                ""
                if _pairs_ok
                else f"PairsRatio={fastchess_summary.get('pairs_ratio')!r} != ожидалось "
                f"{_pairs_expected!r} (токен={_canon_token('pairs_ratio')!r})",
            )
        # Процент у Points сверяем с самим логом: 100*Points/Games.
        _points_pct_problems: list[str] = []
        if "points_percent" not in fastchess_summary:
            _points_pct_problems.append("в логе fastchess нет процента Points")
        elif "points_percent" in summary_invalid_fields:
            _points_pct_problems.append(
                f"Points %={fastchess_summary.get('points_percent')!r} — мусорный токен"
            )
        elif _finite_num(points_value) and fc_games is not None and fc_games > 0:
            _points_pct_expected = 100.0 * float(points_value) / fc_games
            _their_pct = fastchess_summary.get("points_percent")
            if not _finite_num(_their_pct) or abs(float(_their_pct) - _points_pct_expected) > 0.02:
                _points_pct_problems.append(
                    f"Points %={_their_pct!r} != 100*{points_value!r}/{fc_games}="
                    f"{_points_pct_expected:.4f}"
                )
        elif _finite_num(points_value) and fc_games == 0:
            _pct_token = "nan" if float(points_value) == 0.0 else "+inf"
            if fastchess_summary.get("points_percent") is not None or not _token_is(
                "points_percent", _pct_token
            ):
                _points_pct_problems.append(
                    f"Points % при Games=0 обязан быть {_pct_token}, "
                    f"получено {fastchess_summary.get('points_percent')!r}"
                )
        # Иначе (P/Games невалидны/None) числовую сверку пропускаем:
        # битые поля уже ловят fastchess_los_points_valid/invalid_fields.
        check(
            "fastchess_points_percent_match",
            not _points_pct_problems,
            "; ".join(_points_pct_problems),
        )
        # WL/DD Ratio = WL/DD из наших pair_counts.
        if "wl_dd_ratio" not in fastchess_summary:
            check("fastchess_wl_dd_ratio_match", False, "в логе fastchess нет WL/DD Ratio")
        elif not _pc_ok:
            check("fastchess_wl_dd_ratio_match", False, f"pair_counts непригодны: {_pc_raw!r}")
        else:
            _wldd_expected, _wldd_token = _expected_ratio(_pc["WL"], _pc["DD"])
            _wldd_ok = _ratio_ok("wl_dd_ratio", _wldd_expected, _wldd_token, 0.011)
            check(
                "fastchess_wl_dd_ratio_match",
                _wldd_ok,
                ""
                if _wldd_ok
                else f"WL/DD Ratio={fastchess_summary.get('wl_dd_ratio')!r} != ожидалось "
                f"{_wldd_expected!r} (токен={_canon_token('wl_dd_ratio')!r})",
            )
        # Мусорные числовые токены (1.2.3, --1) — не легитимная граница:
        # legit nan/inf в invalid_fields не попадают и проходят ниже как
        # обе-None граница, а мусор даёт VOID даже на граничном счёте.
        invalid_fields = fastchess_summary.get("invalid_fields") or []
        check(
            "fastchess_invalid_fields",
            not invalid_fields,
            f"invalid_fields={invalid_fields}" if invalid_fields else "мусорных токенов нет",
        )
        # LOS из лога обязан совпадать с пересчитанным по PGN (допуск —
        # округление fastchess до 2 знаков с запасом).
        ours_los = penta.get("los")
        their_los = fastchess_summary.get("los")
        if los_nan_allowed and their_los is None:
            # Нулевая дисперсия при score 0.5: наш penta_stats отдаёт
            # los=0.5, fastchess печатает nan — легитимно, не VOID.
            check(
                "fastchess_los_match",
                True,
                "нулевая дисперсия при score 0.5: fastchess LOS nan (наш los=0.5)",
            )
        elif zero_variance_half:
            check(
                "fastchess_los_match",
                False,
                f"при нулевой дисперсии и score 0.5 LOS обязан быть nan, "
                f"fastchess={their_los!r} (ours={ours_los!r})",
            )
        elif _finite_num(ours_los) and _finite_num(their_los):
            los_delta = abs(float(ours_los) * 100.0 - float(their_los))
            check(
                "fastchess_los_match",
                los_delta <= 0.1,
                f"|ours-fastchess|={los_delta:.4f} (ours={float(ours_los) * 100.0:.2f}%, fastchess={their_los})",
            )
        else:
            check(
                "fastchess_los_match",
                False,
                f"ours={ours_los!r} fastchess={their_los!r}",
            )
        # nElo/nEloError из лога — сверка с формулой fastchess по penta:
        # nelo = penta["nelo"],
        # nEloError = Z95 * se_score / sqrt(2*variance) * 800/ln10,
        # где variance — дисперсия одного парного счёта
        # (variance_per_pair * pairs из penta). При границе/нулевой
        # дисперсии обе стороны обязаны быть None согласованно.
        ours_nelo = penta.get("nelo")
        ours_nelo_err: float | None = None
        _var_per_pair = penta.get("variance_per_pair")
        _penta_pairs = penta.get("pairs")
        if (
            _finite_num(_var_per_pair)
            and isinstance(_penta_pairs, int)
            and not isinstance(_penta_pairs, bool)
            and _penta_pairs > 0
            and _finite_num(penta.get("se_score"))
        ):
            _variance = float(_var_per_pair) * _penta_pairs
            if _variance > 0.0:
                ours_nelo_err = (
                    Z95 * float(penta["se_score"]) / math.sqrt(2.0 * _variance) * 800.0 / LN10
                )
        their_nelo = fastchess_summary.get("nelo")
        their_nelo_err = fastchess_summary.get("nelo_error_half")
        if "nelo" not in fastchess_summary or "nelo_error_half" not in fastchess_summary:
            check("fastchess_nelo_match", False, "в логе fastchess нет строки Elo/nElo")
        elif ours_nelo is None and ours_nelo_err is None:
            nelo_match_ok = (
                their_nelo is None
                and their_nelo_err is None
                and _token_is("nelo", _expected_tokens.get("nelo"))
                and _token_is("nelo_error_half", _expected_tokens.get("nelo_error_half"))
            )
            check(
                "fastchess_nelo_match",
                nelo_match_ok,
                "обе оценки на границе (None)"
                if nelo_match_ok
                else f"ours=None fastchess={their_nelo!r} +/- {their_nelo_err!r}",
            )
        elif (
            _finite_num(ours_nelo)
            and _finite_num(ours_nelo_err)
            and _finite_num(their_nelo)
            and _finite_num(their_nelo_err)
        ):
            nelo_delta = abs(float(ours_nelo) - float(their_nelo))
            nelo_err_delta = abs(float(ours_nelo_err) - float(their_nelo_err))
            check(
                "fastchess_nelo_match",
                nelo_delta <= 0.15 and nelo_err_delta <= 0.15,
                f"|nElo ours-fastchess|={nelo_delta:.4f}, |nEloError ours-fastchess|={nelo_err_delta:.4f}",
            )
        else:
            check(
                "fastchess_nelo_match",
                False,
                f"ours={ours_nelo!r} +/- {ours_nelo_err!r} fastchess={their_nelo!r} +/- {their_nelo_err!r}",
            )
        # Elo/CI сверяем в обоих режимах: в SPRT битая Elo-строка — тоже VOID.
        if "elo" not in fastchess_summary or "elo_error_half" not in fastchess_summary:
            check("fastchess_elo_match", False, "в логе fastchess нет строки Elo/nElo")
            check("fastchess_ci_match", False, "в логе fastchess нет CI")
        else:
            ours_elo = penta.get("elo")
            their_elo = fastchess_summary.get("elo")
            if ours_elo is None and their_elo is None:
                elo_ok = _token_is("elo", _expected_tokens.get("elo"))
                elo_detail = (
                    "обе оценки на границе (100%/0%)"
                    if elo_ok
                    else f"ours=None fastchess token={_canon_token('elo')!r}, "
                    f"ожидался {_expected_tokens.get('elo')!r}"
                )
            elif ours_elo is not None and their_elo is not None:
                delta = abs(float(ours_elo) - float(their_elo))
                elo_ok = delta <= 0.11
                elo_detail = f"|ours-fastchess|={delta:.4f}"
            else:
                elo_ok = False
                elo_detail = f"ours={ours_elo} fastchess={their_elo}"
            check("fastchess_elo_match", elo_ok, elo_detail)
            ours_err = penta.get("error_half")
            their_err = fastchess_summary.get("elo_error_half")
            if ours_err is None and their_err is None:
                ci_ok = _token_is(
                    "elo_error_half", _expected_tokens.get("elo_error_half")
                )
                ci_detail = (
                    "обе границы бесконечны (nan в fastchess)"
                    if ci_ok
                    else f"ours=None fastchess token={_canon_token('elo_error_half')!r}, "
                    f"ожидался {_expected_tokens.get('elo_error_half')!r}"
                )
            elif ours_err is not None and their_err is not None:
                delta = abs(float(ours_err) - float(their_err))
                ci_ok = delta <= 0.06
                ci_detail = f"|ours-fastchess|={delta:.4f}"
            else:
                ci_ok = False
                ci_detail = f"ours={ours_err} fastchess={their_err}"
            check("fastchess_ci_match", ci_ok, ci_detail)
        if mode == "sprt" and sprt is not None:
            own = sprt_llr(
                penta.get("penta", [0, 0, 0, 0, 0]),
                sprt["elo0"],
                sprt["elo1"],
            )
            analysis["sprt_llr"] = own["llr"]
            lower, upper = sprt_bounds(sprt["alpha"], sprt["beta"])
            analysis["sprt_bounds"] = [lower, upper]
            llr_fields = ("llr", "llr_lower", "llr_upper", "sprt_elo0", "sprt_elo1")
            llr_bad = [
                f"{k}={fastchess_summary.get(k)!r}"
                for k in llr_fields
                if k not in fastchess_summary or not _finite_num(fastchess_summary.get(k))
            ]
            if (
                not llr_bad
                and not float(fastchess_summary["llr_lower"]) < float(fastchess_summary["llr_upper"])
            ):
                llr_bad.append(
                    "llr_lower >= llr_upper: "
                    f"{fastchess_summary.get('llr_lower')!r} >= {fastchess_summary.get('llr_upper')!r}"
                )
            if (
                not llr_bad
                and not float(fastchess_summary["sprt_elo0"]) < float(fastchess_summary["sprt_elo1"])
            ):
                llr_bad.append(
                    "sprt_elo0 >= sprt_elo1: "
                    f"{fastchess_summary.get('sprt_elo0')!r} >= {fastchess_summary.get('sprt_elo1')!r}"
                )
            check(
                "fastchess_llr_valid",
                not llr_bad,
                "; ".join(llr_bad) or f"LLR={fastchess_summary.get('llr')}",
            )
            if "llr" in fastchess_summary and fastchess_summary.get("llr") is not None:
                delta = abs(float(fastchess_summary["llr"]) - own["llr"])
                check(
                    "fastchess_llr_match",
                    delta <= 0.05,
                    f"|ours-fastchess|={delta:.4f}",
                )
            else:
                check("fastchess_llr_match", False, "в логе fastchess нет строки LLR")
            # Процент у LLR: (L>=0 ? L/upper : -L/lower)*100, один знак.
            # fastchess печатает L/границы с {:.2f}, а процент считает из
            # неокруглённых значений: сверяем интервально по прямоугольнику
            # округления напечатанных токенов (см. _llr_fraction_allowed_range).
            _llr_frac_problems: list[str] = []
            if "llr_fraction" not in fastchess_summary:
                _llr_frac_problems.append("в логе fastchess нет процента LLR")
            elif "llr_fraction" in summary_invalid_fields:
                _llr_frac_problems.append(
                    f"LLR %={fastchess_summary.get('llr_fraction')!r} — мусорный токен"
                )
            else:
                _log_llr = fastchess_summary.get("llr")
                _log_lower = fastchess_summary.get("llr_lower")
                _log_upper = fastchess_summary.get("llr_upper")
                _their_frac = fastchess_summary.get("llr_fraction")
                _raw_tokens = fastchess_summary.get("raw_tokens")
                if not isinstance(_raw_tokens, dict):
                    _raw_tokens = {}
                if (
                    _finite_num(_log_llr)
                    and _finite_num(_log_lower)
                    and _finite_num(_log_upper)
                ):
                    if not _finite_num(_their_frac):
                        _llr_frac_problems.append(
                            f"LLR %={_their_frac!r} — не конечное число"
                        )
                    else:
                        # Знак процента обязан совпасть со знаком LLR в
                        # том числе для знакового нуля: float-интервал
                        # ниже ``-0.00 (+0.0%)`` и ``0.00 (-0.0%)``
                        # пропускал (+0.0 == -0.0). Знак берём из сырых
                        # токенов (raw_tokens сохраняет токен процента):
                        # ``startswith("-")`` — отрицательный, иначе
                        # положительный (+0.0/0.0 положительны). Nonfinite
                        # сюда не попадает (finite-ветки выше).
                        _llr_token = _raw_tokens.get("llr")
                        _frac_token = _raw_tokens.get("llr_fraction")
                        _llr_negative = _token_sign_negative(_llr_token, _log_llr)
                        _frac_negative = _token_sign_negative(
                            _frac_token, _their_frac
                        )
                        if (
                            _llr_negative is not None
                            and _frac_negative is not None
                            and _llr_negative != _frac_negative
                        ):
                            _llr_frac_problems.append(
                                f"LLR %={_frac_token!r} — знак процента не "
                                f"совпадает со знаком LLR {_llr_token!r} "
                                f"(LLR={_log_llr!r}, %={_their_frac!r})"
                            )
                        _allowed = _llr_fraction_allowed_range(
                            _log_llr,
                            _llr_token,
                            _log_lower,
                            _raw_tokens.get("llr_lower"),
                            _log_upper,
                            _raw_tokens.get("llr_upper"),
                        )
                        if _allowed is not None:
                            _frac_lo, _frac_hi, _ulp_frac_default = _allowed
                            _frac_token = _raw_tokens.get("llr_fraction")
                            _ulp_frac = (
                                _decimal_ulp(_frac_token)
                                if isinstance(_frac_token, str)
                                else None
                            )
                            if _ulp_frac is None:
                                _ulp_frac = _ulp_frac_default
                            _eps = 1e-9
                            if not (
                                _frac_lo - _ulp_frac / 2.0 - _eps
                                <= float(_their_frac)
                                <= _frac_hi + _ulp_frac / 2.0 + _eps
                            ):
                                _llr_frac_expected = (
                                    float(_log_llr) / float(_log_upper)
                                    if float(_log_llr) >= 0.0
                                    else -float(_log_llr) / float(_log_lower)
                                ) * 100.0 if (
                                    (float(_log_llr) >= 0.0 and float(_log_upper) != 0.0)
                                    or (float(_log_llr) < 0.0 and float(_log_lower) != 0.0)
                                ) else float("nan")
                                _llr_frac_problems.append(
                                    f"LLR %={_their_frac!r} вне интервального "
                                    f"допуска [{_frac_lo:.4f}, {_frac_hi:.4f}] "
                                    f"(±{_ulp_frac / 2.0}, пересчёт из печати "
                                    f"{_llr_frac_expected:.4f})"
                                )
                # nan/inf LLR/границы/нулевой знаменатель: конечной сверки
                # не требуем (токены nan/inf не invalid; битые границы
                # ловит llr_valid).
            check(
                "fastchess_llr_fraction_match",
                not _llr_frac_problems,
                "; ".join(_llr_frac_problems),
            )
            # Границы LLR и elo0/elo1 из лога обязаны совпадать с запрошенными
            # параметрами (допуск — округление fastchess до 2 знаков с запасом):
            # одного порядка недостаточно, подделанные границы — VOID.
            bounds_problems: list[str] = []
            log_lower = fastchess_summary.get("llr_lower")
            log_upper = fastchess_summary.get("llr_upper")
            if not _finite_num(log_lower) or abs(float(log_lower) - lower) > 0.05:
                bounds_problems.append(
                    f"llr_lower={log_lower!r} != sprt_bounds={lower:.4f}"
                )
            if not _finite_num(log_upper) or abs(float(log_upper) - upper) > 0.05:
                bounds_problems.append(
                    f"llr_upper={log_upper!r} != sprt_bounds={upper:.4f}"
                )
            check(
                "fastchess_sprt_bounds_match",
                not bounds_problems,
                "; ".join(bounds_problems) or f"bounds=({log_lower}, {log_upper})",
            )
            sprt_elo_problems: list[str] = []
            log_elo0 = fastchess_summary.get("sprt_elo0")
            log_elo1 = fastchess_summary.get("sprt_elo1")
            if not _finite_num(log_elo0) or abs(float(log_elo0) - float(sprt["elo0"])) > 0.05:
                sprt_elo_problems.append(
                    f"sprt_elo0={log_elo0!r} != запрошено {sprt['elo0']!r}"
                )
            if not _finite_num(log_elo1) or abs(float(log_elo1) - float(sprt["elo1"])) > 0.05:
                sprt_elo_problems.append(
                    f"sprt_elo1={log_elo1!r} != запрошено {sprt['elo1']!r}"
                )
            check(
                "fastchess_sprt_elo_match",
                not sprt_elo_problems,
                "; ".join(sprt_elo_problems) or f"elo=({log_elo0}, {log_elo1})",
            )
            own_llr = own["llr"]
            if own_llr >= upper:
                own_decision = "H1"
            elif own_llr <= lower:
                own_decision = "H0"
            elif _pairs >= (max_pairs or 0):
                own_decision = "CAP"
            else:
                own_decision = "CONTINUE"
            analysis["sprt_own_decision"] = own_decision
            fc_decision = fastchess_summary.get("sprt_decision")
            analysis["sprt_fastchess_decision"] = fc_decision
            if own_decision == "H1":
                sprt_verdict = "H1_ACCEPTED"
                consistent = fc_decision == "H1"
            elif own_decision == "H0":
                sprt_verdict = "H0_ACCEPTED"
                consistent = fc_decision == "H0"
            elif own_decision == "CAP":
                sprt_verdict = "CAP_INCONCLUSIVE"
                consistent = _pairs >= (max_pairs or 0) and fc_decision is None
            else:
                sprt_verdict = "STOPPED_UNEXPECTED"
                consistent = False
            check(
                "sprt_decision_consistency",
                consistent,
                f"own={own_decision} ({own_llr:.4f}), bounds=({lower:.4f},{upper:.4f}), "
                f"fastchess={fc_decision}, pairs={_pairs}/{max_pairs}",
            )

    all_ok = all(c["ok"] for c in checks)
    verdict = "VOID"
    if all_ok and analysis is not None:
        if mode == "fixed":
            penta = analysis.get("penta") or {"pairs": 0}
            if penta.get("pairs", 0) > 0:
                if penta["score"] == 1.0:
                    verdict = "A_HIGHER_UNBOUNDED"
                elif penta["score"] == 0.0:
                    verdict = "A_LOWER_UNBOUNDED"
                elif penta["ci_low"] is not None and penta["ci_low"] > 0.0:
                    verdict = "A_HIGHER"
                elif penta["ci_high"] is not None and penta["ci_high"] < 0.0:
                    verdict = "A_LOWER"
                else:
                    verdict = "INCONCLUSIVE"
        elif mode == "sprt" and sprt is not None:
            verdict = sprt_verdict or "VOID"

    manifest.update(
        {
            "status": "completed" if returncode == 0 else "process_failed",
            "started_utc": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "finished_utc": finished.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "elapsed_sec": (finished - started).total_seconds(),
            "returncode": returncode,
            "run_error": run_error,
            "files": {
                "pgn_sha256": sha256_file(pgn_path) if pgn_path.is_file() else None,
                "log_sha256": sha256_file(log_path) if log_path.is_file() else None,
            },
        }
    )
    write_json(manifest_path, manifest)

    result: dict[str, Any] = {
        "schema": SCHEMA,
        "mode": mode,
        "profile_name": profile_name,
        "verdict": verdict,
        "ok": all_ok,
        "checks": checks,
        "fastchess_summary": fastchess_summary,
        "analysis": analysis,
        "analysis_error": analysis_error,
        "manifest": str(manifest_path),
        "elapsed_sec": manifest["elapsed_sec"],
    }
    write_json(result_path, result)

    # Markdown-отчёт: манифест, математика, проверки, хвост лога.
    md: list[str] = [f"# Замер Pike: {mode} ({profile_name})", ""]
    md += [
        f"- Движок A: `{a.name}` — `{_path_text(a.cmd)}` {a.args}".rstrip(),
        f"- Движок B: `{b.name}` — `{_path_text(b.cmd)}` {b.args}".rstrip(),
        f"- Профиль: `{profile_name}`: tc={effective_profile['tc']}, "
        f"book={book['path'] if book else None}, concurrency={effective_profile['concurrency']}",
        f"- Режим: {mode}; партий в паре: 2 (paired repeat); recover=false",
        f"- Вердикт: **{verdict}**; проверки: {'OK' if all_ok else 'FAIL'}",
        f"- Время: {manifest['elapsed_sec']:.1f} с; лог: `{log_path}`",
        "",
    ]
    if analysis is not None:
        md.append(render_report(analysis, title="Результат"))
    if checks:
        md += ["## Проверки", ""]
        for item in checks:
            status = "OK" if item["ok"] else "FAIL"
            detail = f" — {item['detail']}" if item["detail"] else ""
            md.append(f"- [{status}] {item['name']}{detail}")
    if not all_ok:
        md += ["", "## Хвост fastchess.log", "", "```"]
        md += log_text.splitlines()[-40:]
        md += ["```"]
    report_path.write_text("\n".join(md) + "\n", encoding="utf-8")
    return result


# ---------------------------------------------------------------------------
# Встроенная самопроверка математики (без fastchess)
# ---------------------------------------------------------------------------


def selfcheck() -> int:
    # 1. Совпадение с примером fastchess: Ptnml [1,1,3,2,18] => 85%, Elo +301.33 ±178.18.
    counts = {"LL": 1, "LD": 1, "WL": 2, "DD": 1, "WD": 2, "WW": 18}
    stats = penta_stats(counts)
    assert abs(stats["score"] - 0.85) < 1e-12
    assert abs(stats["elo"] - 301.33) < 0.02, stats["elo"]
    assert abs(stats["error_half"] - 178.18) < 0.02, stats["error_half"]
    assert stats["los"] > 0.9999, stats["los"]

    # 2. Симметричный no-op: WW=LL, WD=LD, WL/DD => score 0.5, Elo 0, CI накрывает 0.
    sym = penta_stats({"LL": 10, "LD": 15, "WL": 20, "DD": 10, "WD": 15, "WW": 10})
    assert abs(sym["score"] - 0.5) < 1e-12
    assert abs(sym["elo"]) < 1e-9
    assert sym["ci_low"] < 0 < sym["ci_high"]
    assert abs(sym["los"] - 0.5) < 1e-9

    # 3. Точный скриптованный тест p=0.65: 3 WW + 7 WL на 10 пар.
    exact = penta_stats({"LL": 0, "LD": 0, "WL": 7, "DD": 0, "WD": 0, "WW": 3})
    assert abs(exact["score"] - 0.65) < 1e-12
    assert abs(exact["elo"] - 107.54) < 0.02, exact["elo"]
    assert exact["ci_low"] is not None and exact["ci_low"] < 107.54 < exact["ci_high"]

    # 3b. Точные границы 95% CI и SE Elo (дельта-метод 400/ln10) на 100 парах.
    p65_100 = penta_stats({"LL": 0, "LD": 0, "WL": 70, "DD": 0, "WD": 0, "WW": 30})
    assert abs(p65_100["se_elo_approx"] - 17.496) < 0.01, p65_100["se_elo_approx"]
    assert abs(p65_100["ci_low"] - 74.13) < 0.02, p65_100["ci_low"]
    assert abs(p65_100["ci_high"] - 143.00) < 0.02, p65_100["ci_high"]
    assert abs(p65_100["error_half"] - 34.43) < 0.02, p65_100["error_half"]
    p50_100 = penta_stats({"LL": 50, "LD": 0, "WL": 0, "DD": 0, "WD": 0, "WW": 50})
    assert abs(p50_100["ci_low"] + 68.99) < 0.02 and abs(p50_100["ci_high"] - 68.99) < 0.02

    # 4. 100% побед не даёт nan и помечается как бесконечный Elo.
    perfect = penta_stats({"LL": 0, "LD": 0, "WL": 0, "DD": 0, "WD": 0, "WW": 20})
    assert perfect["elo"] is None and perfect["ci_low"] is None and perfect["score"] == 1.0

    # 5. SPRT: сверка с выводом fastchess (LLR 0.85 для Ptnml [0,0,21,0,9])
    # и знак LLR для симметричного распределения.
    llr_zero = sprt_llr([20, 15, 30, 15, 20], 0.0, 10.0)["llr"]
    assert -0.5 < llr_zero < 0.0, llr_zero
    llr_fastchess = sprt_llr([0, 0, 21, 0, 9], 0.0, 10.0)["llr"]
    assert abs(llr_fastchess - 0.85) < 0.005, llr_fastchess
    llr_pos = sprt_llr([10, 10, 20, 20, 40], 0.0, 10.0)["llr"]
    llr_neg = sprt_llr([40, 20, 20, 10, 10], 0.0, 10.0)["llr"]
    assert llr_pos > 0 > llr_neg, (llr_pos, llr_neg)
    lower, upper = sprt_bounds(0.05, 0.05)
    assert abs(lower + 2.944439) < 1e-5 and abs(upper - 2.944439) < 1e-5

    # 6. PGN-парсер на синтетическом PGN: 10 пар p=0.65.
    import tempfile

    pgn_lines: list[str] = []
    for i in range(10):
        for color in (0, 1):
            white, black = ("A", "B") if color == 0 else ("B", "A")
            if i < 3:
                result = "1-0" if color == 0 else "0-1"
            else:
                result = "1-0"  # белые (неважно кто) выигрывают: split
            pgn_lines += [
                '[Event "test"]',
                f'[Round "{i + 1}"]',
                f'[White "{white}"]',
                f'[Black "{black}"]',
                f'[Result "{result}"]',
                '[Termination "normal"]',
                "",
                f"1. e2e4 e7e5 g1f3 b8c6 {result}",
                "",
            ]
    # В split-партии при color==0 белые A выигрывают, при color==1 белые B выигрывают,
    # значит для A это win+loss = WL. Но в PGN выше для color==1 Result "1-0" — B win.
    with tempfile.TemporaryDirectory() as tmp:
        pgn = Path(tmp) / "s.pgn"
        pgn.write_text("\n".join(pgn_lines) + "\n", encoding="utf-8")
        res = analyze_pgn(pgn, "A", "B", book_plies=4, expected_pairs=10)
        assert res["validation"]["ok"], res["validation"]
        assert res["wins"] == 13 and res["losses"] == 7 and res["draws"] == 0, res
        assert res["pair_counts"] == {"LL": 0, "LD": 0, "WL": 7, "DD": 0, "WD": 0, "WW": 3}
        assert abs(res["penta"]["elo"] - 107.54) < 0.02
        # Ломаем пару: убираем одну партию → ошибка валидации.
        broken = Path(tmp) / "broken.pgn"
        broken.write_text("\n".join(pgn_lines[:-9]) + "\n", encoding="utf-8")
        bad = analyze_pgn(broken, "A", "B")
        assert not bad["validation"]["ok"]

    print("selfcheck ok")
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _normalize_engine_args_cli(value: Any, *, opt_name: str) -> str:
    """Адаптер CLI-строки args движка: только ``str``, иначе ValueError.

    ``getattr(args, ..., ...) or ""`` маскировал ``None``/``0``/``False``/
    ``[]`` в валидную пустую строку; контракт ``EngineSpec.args`` (и
    строгая проверка в ladder/tactics) требует именно строку. Пустая
    строка валидна. Отсутствующий атрибут сюда не попадает:
    ``parse_engine_cli`` подставляет ``""`` через ``getattr(..., "")``,
    что совпадает с default ``--a-args/--b-args`` в ``build_parser``.
    Ошибка — ``ValueError`` с именем опции, до создания каталогов и
    запуска; ``main`` превращает её в код 1 без traceback.
    """
    if not isinstance(value, str):
        raise ValueError(
            f"опция {opt_name} (поле args): ожидается строка "
            f"(пустая допустима), получено {value!r}"
        )
    return value


def _normalize_engine_opts_cli(value: Any, *, opt_name: str) -> list[Any]:
    """Адаптер CLI-опций движка: None -> [], list/tuple -> list(...).

    Строку/байты/число/bool и прочее не превращаем в список символов
    через list(): падаем ValueError с именем опции до создания каталогов.
    Содержимое строк потом проверяет validate_engine_spec.
    """
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    raise ValueError(
        f"опция {opt_name} (поле opts): ожидается список/tuple строк "
        f"или None, получено {value!r}"
    )


def _normalize_engine_cmd_cli(value: Any) -> Any:
    """Адаптер cmd движка: str/bytes/os.PathLike (включая bytes-fspath)
    нормализуем в ``str`` через ``_path_text`` (``os.fsdecode``).

    Прочие значения (None/int/bool/объект без ``__fspath__``) и PathLike,
    чей ``__fspath__`` падает/возвращает не str/bytes, пропускаем как есть:
    строгий ``ValueError`` по-прежнему даёт ``validate_engine_spec`` до
    создания каталогов (как раньше для битых cmd) — здесь не маскируем
    битый тип строкой ``str(value)``.
    """
    if isinstance(value, (str, bytes, os.PathLike)):
        try:
            return _path_text(value)
        except (TypeError, ValueError):
            return value
    return value


def parse_engine_cli(prefix: str, args: argparse.Namespace) -> EngineSpec:
    return EngineSpec(
        name=getattr(args, f"{prefix}_name"),
        cmd=_normalize_engine_cmd_cli(getattr(args, f"{prefix}_cmd")),
        # Отсутствующий атрибут — "" (как default в build_parser);
        # присутствующий не-`str` (None/bool/int/list/float) — строгий
        # ValueError с именем --a-args/--b-args, без маскировки в "".
        args=_normalize_engine_args_cli(
            getattr(args, f"{prefix}_args", ""),
            opt_name=f"--{prefix}-args",
        ),
        opts=_normalize_engine_opts_cli(
            getattr(args, f"{prefix}_opt", None),
            opt_name=f"--{prefix}-opt",
        ),
    )


def cmd_analyze(args: argparse.Namespace) -> int:
    # Строгие пути до чтения/записи: falsy-нестроковые json=0/False/[]
    # раньше молча пропускали JSON, а pgn=0 давал TypeError из Path().
    # None/"" для --json — без файла (CLI-поведение).
    json_path = _optional_path(getattr(args, "json", None), "--json")
    pgn_path = _strict_path(getattr(args, "pgn", None), "--pgn")
    result = analyze_pgn(
        pgn_path,
        args.engine,
        args.opponent,
        book_plies=args.book_plies,
        expected_pairs=args.expected_pairs,
    )
    if json_path is not None:
        write_json(json_path, result)
    print(render_report(result))
    if args.strict and not result["validation"]["ok"]:
        return 2
    return 0


def cmd_ab(args: argparse.Namespace) -> int:
    # Строгие пути до профиля/движков/каталогов: falsy-нестроковые
    # out_dir=0/False/[] раньше молча уходили в дефолтный каталог.
    # None/"" для --out-dir — дефолт (CLI-поведение).
    explicit_out_dir = _optional_path(getattr(args, "out_dir", None), "--out-dir")
    fastchess_path = _strict_path(
        getattr(args, "fastchess", str(DEFAULT_FASTCHESS)), "--fastchess"
    )
    profile = resolve_profile(args.profile, srand=args.srand)
    a = parse_engine_cli("a", args)
    b = parse_engine_cli("b", args)
    mode = args.mode
    # Не отбрасываем молча: несовместимые с режимом --pairs/--max-pairs
    # должны ловиться проверками run_measurement с понятной ошибкой.
    sprt = None
    if mode == "sprt":
        sprt = {
            "elo0": args.sprt_elo0,
            "elo1": args.sprt_elo1,
            "alpha": args.alpha,
            "beta": args.beta,
        }
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", f"{mode}-{a.name}-vs-{b.name}")
    default_out = REPO_ROOT / "bench" / "runs" / f"{stamp}-{slug}"
    out_dir = explicit_out_dir if explicit_out_dir is not None else default_out
    result = run_measurement(
        a=a,
        b=b,
        profile_name=args.profile,
        profile=profile,
        mode=mode,
        pairs=args.pairs,
        max_pairs=args.max_pairs,
        sprt=sprt,
        fastchess=fastchess_path,
        out_dir=out_dir,
        srand_override=args.srand,
    )
    print(f"Вердикт: {result['verdict']} ({'OK' if result['ok'] else 'FAIL'})")
    print(f"Отчёт: {out_dir / 'report.md'}")
    if not result["ok"]:
        for item in result["checks"]:
            if not item["ok"]:
                print(f"FAIL {item['name']}: {item['detail']}", file=sys.stderr)
        return 2
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Измерительный протокол Pike")
    sub = parser.add_subparsers(dest="command", required=True)

    p_analyze = sub.add_parser("analyze", help="разобрать PGN и посчитать Elo/CI")
    p_analyze.add_argument("--pgn", required=True)
    p_analyze.add_argument("--engine", required=True)
    p_analyze.add_argument("--opponent", default=None)
    p_analyze.add_argument("--book-plies", type=int, default=0)
    p_analyze.add_argument("--expected-pairs", type=int, default=None)
    p_analyze.add_argument("--json", default=None)
    p_analyze.add_argument("--strict", action="store_true")
    p_analyze.set_defaults(func=cmd_analyze)

    p_self = sub.add_parser("selfcheck", help="проверить математику и PGN-парсер")
    p_self.set_defaults(func=lambda _args: selfcheck())

    for name in ("ab",):
        p_ab = sub.add_parser(name, help="запустить A/B fixed-N или SPRT через fastchess")
        p_ab.add_argument("--a-cmd", required=True)
        p_ab.add_argument("--a-name", required=True)
        p_ab.add_argument("--a-args", default="")
        p_ab.add_argument("--a-opt", action="append", default=[])
        p_ab.add_argument("--b-cmd", required=True)
        p_ab.add_argument("--b-name", required=True)
        p_ab.add_argument("--b-args", default="")
        p_ab.add_argument("--b-opt", action="append", default=[])
        p_ab.add_argument("--profile", default="ab-10+0.1", choices=sorted(PROFILES))
        p_ab.add_argument("--srand", type=int, default=None)
        p_ab.add_argument("--mode", choices=("fixed", "sprt"), default="fixed")
        p_ab.add_argument("--pairs", type=int, default=None)
        p_ab.add_argument("--max-pairs", type=int, default=None)
        p_ab.add_argument("--sprt-elo0", type=float, default=0.0)
        p_ab.add_argument("--sprt-elo1", type=float, default=10.0)
        p_ab.add_argument("--alpha", type=float, default=0.05)
        p_ab.add_argument("--beta", type=float, default=0.05)
        p_ab.add_argument("--fastchess", default=str(DEFAULT_FASTCHESS))
        p_ab.add_argument("--out-dir", default=None)
        p_ab.set_defaults(func=cmd_ab)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (OSError, ValueError) as exc:
        print(f"ошибка: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
