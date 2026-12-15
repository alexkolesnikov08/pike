#!/usr/bin/env python3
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
    score = sum(c * x for c, x in zip(counts5, scores_bins)) / pairs
    variance = sum(c * (x - score) ** 2 for c, x in zip(counts5, scores_bins)) / pairs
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
        los = 0.5 if score == 0.5 else (100.0 if score > 0.5 else 0.0)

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
        "draw_rate_fastchess_penta": (wl + dd) / pairs,
        "pairs_ratio": (
            (int(pair_counts["WW"]) + int(pair_counts["WD"]))
            / (int(pair_counts["LD"]) + int(pair_counts["LL"]))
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
        p * (a - s) / (1.0 + theta * (a - s)) for a, p in zip(scores, probs)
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
    return [p / (1.0 + theta * (a - s)) for a, p in zip(scores, probs)]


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
        v = float(value)
        if regularize and v == 0.0:
            v = 1e-3
        counts.append(v)
    total = sum(counts)
    probs = [c / total for c in counts]
    scores = [0.0, 0.25, 0.5, 0.75, 1.0]
    s0 = lelo_to_score(elo0)
    s1 = lelo_to_score(elo1)
    p0 = _sprt_mle_dist(scores, probs, s0)
    p1 = _sprt_mle_dist(scores, probs, s1)
    lpr = [math.log(b) - math.log(a) for a, b in zip(p0, p1)]
    llr = total * sum(pr * l for pr, l in zip(probs, lpr))
    return {"llr": llr, "total": total, "probs": probs, "mle0": p0, "mle1": p1}


def sprt_bounds(alpha: float, beta: float) -> tuple[float, float]:
    return math.log(beta / (1.0 - alpha)), math.log((1.0 - beta) / alpha)


# ---------------------------------------------------------------------------
# Разбор PGN
# ---------------------------------------------------------------------------

TAG_RE = re.compile(r'^\[([A-Za-z0-9_]+)\s+"((?:[^"\\]|\\.)*)"\]\s*$')
COMMENT_RE = re.compile(r"\{[^}]*\}", re.DOTALL)
VARIATION_RE = re.compile(r"\([^)]*\)", re.DOTALL)
NUMBER_RE = re.compile(r"\d+\.(?:\.\.)?")
UCI_MOVE_RE = re.compile(r"\b[a-h][1-8][a-h][1-8][qrbn]?\b")
RESULT_TOKENS = {"1-0", "0-1", "1/2-1/2", "*"}
FATAL_TERMINATIONS = {"time forfeit", "illegal move", "abandoned", "unterminated"}


def _unescape_pgn(value: str) -> str:
    return re.sub(r"\\(.)", r"\1", value)


def _extract_uci_moves(text: str) -> list[str]:
    clean = COMMENT_RE.sub(" ", text)
    clean = VARIATION_RE.sub(" ", clean)
    clean = re.sub(r"\$\d+", " ", clean)
    clean = NUMBER_RE.sub(" ", clean)
    return UCI_MOVE_RE.findall(clean)


def parse_pgn(path: Path | str, opening_plies: int = 16) -> list[dict[str, Any]]:
    """Читает PGN fastchess и возвращает список партий с тегами и префиксом ходов."""
    path = Path(path)
    games: list[dict[str, Any]] = []
    tags: dict[str, str] = {}
    movetext: list[str] = []
    in_moves = False

    def flush() -> None:
        nonlocal tags, movetext, in_moves
        if not tags and not movetext:
            return
        moves_text = " ".join(movetext)
        opening: list[str] = []
        if opening_plies > 0:
            opening = _extract_uci_moves(moves_text)[:opening_plies]
        games.append(
            {
                "round": tags.get("Round", ""),
                "white": tags.get("White", ""),
                "black": tags.get("Black", ""),
                "result": tags.get("Result", "*"),
                "termination": tags.get("Termination", "").strip().lower(),
                "opening": opening,
                "tags": dict(tags),
            }
        )
        tags = {}
        movetext = []
        in_moves = False

    with path.open(encoding="utf-8", errors="replace") as handle:
        for raw in handle:
            line = raw.rstrip("\r\n")
            if not line.strip():
                continue
            match = TAG_RE.match(line)
            if match:
                if in_moves:
                    flush()
                tags[match.group(1)] = _unescape_pgn(match.group(2))
            else:
                in_moves = True
                movetext.append(line)
    flush()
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
    pgn_path = Path(pgn_path)
    games = parse_pgn(pgn_path, opening_plies=max(book_plies, 16))
    errors: list[str] = []
    warnings: list[str] = []

    if not games:
        return {
            "schema": SCHEMA,
            "pgn": str(pgn_path),
            "engine": engine,
            "opponent": opponent,
            "games": 0,
            "validation": {"ok": False, "errors": ["PGN пуст"], "warnings": []},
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
                "termination": term,
                "opening": game["opening"],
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
        for round_key, group in zip(order, pair_groups):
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
            if book_plies > 0:
                available = all(len(g["opening"]) >= book_plies for g in group)
                if not available:
                    errors.append(
                        f"раунд {round_key!r}: не удалось проверить дебютные {book_plies} полуходов "
                        "(нужен PGN в UCI-нотации)"
                    )
                    continue
                if group[0]["opening"][:book_plies] != group[1]["opening"][:book_plies]:
                    errors.append(f"раунд {round_key!r}: разные дебютные ходы в паре")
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
    v = analysis["validation"]
    lines = [f"# {title}", ""]
    if analysis["games"] == 0:
        lines.append("PGN пуст или не разобран.")
        lines += ["", "Ошибки:"] + [f"- {e}" for e in v["errors"]]
        return "\n".join(lines) + "\n"
    penta = analysis["penta"]
    lines += [
        f"- Движок: `{analysis['engine']}` против `{analysis['opponent']}`",
        f"- Партий: {analysis['games']} (пар: {analysis['pairs']}, валидных: {analysis['valid_pairs']})",
        f"- W/D/L: {analysis['wins']}/{analysis['draws']}/{analysis['losses']}, "
        f"счёт: {analysis['score'] * 100:.2f}%, ничьи: {analysis['draw_rate_games'] * 100:.2f}%",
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
        + ", ".join(f"{k}={val}" for k, val in sorted(analysis["terminations"].items()))
    )
    if v["errors"]:
        lines += ["", "**Ошибки валидации:**"] + [f"- {e}" for e in v["errors"]]
    if v["warnings"]:
        lines += ["", "Предупреждения:"] + [f"- {w}" for w in v["warnings"]]
    lines += ["", f"Валидация: {'OK' if v['ok'] else 'FAIL'}"]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Манифест и запуск fastchess
# ---------------------------------------------------------------------------


def sha256_file(path: Path | str) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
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
    cmd_path = _resolve_repo_file(spec.cmd)
    if cmd_path is not None:
        candidates.append(cmd_path)
    else:
        found = shutil.which(spec.cmd)
        if found:
            candidates.append(Path(found).resolve())
    if spec.args:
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
        "cmd": spec.cmd,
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


def fastchess_identity(fastchess: Path) -> dict[str, Any]:
    version = None
    try:
        proc = subprocess.run(
            [str(fastchess), "--version"], capture_output=True, text=True, timeout=10
        )
        version = (proc.stdout or proc.stderr).strip() or None
    except (OSError, subprocess.TimeoutExpired):
        version = None
    return {
        "path": str(fastchess.resolve()),
        "sha256": sha256_file(fastchess) if fastchess.is_file() else None,
        "version": version,
    }


def resolve_profile(
    name: str,
    *,
    srand: int | None = None,
) -> dict[str, Any]:
    if name not in PROFILES:
        raise ValueError(f"неизвестный профиль {name!r}; доступны: {sorted(PROFILES)}")
    profile = copy.deepcopy(PROFILES[name])
    if srand is not None:
        if profile.get("book") is None:
            raise ValueError("--srand неприменим: в профиле нет книги")
        profile["book"]["srand"] = int(srand)
    return profile


def check_book(profile: dict[str, Any]) -> dict[str, Any] | None:
    book = profile.get("book")
    if not book:
        return None
    path = Path(book["path"])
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
    tokens = ["-engine", f"cmd={spec.cmd}", f"name={spec.name}"]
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
    argv: list[str] = [str(fastchess)]
    argv += build_engine_tokens(a, profile)
    argv += build_engine_tokens(b, profile)
    argv += ["-rounds", str(rounds), "-repeat"]
    argv += ["-concurrency", str(profile["concurrency"])]
    argv += ["-maxmoves", str(profile["maxmoves"])]
    book = profile.get("book")
    if book:
        argv += [
            "-openings",
            f"file={book['path']}",
            f"format={book['format']}",
            f"order={book['order']}",
            f"plies={book['plies']}",
            f"start={book.get('start', 1)}",
        ]
        argv += ["-srand", str(book.get("srand", 1))]
    argv += [
        "-pgnout",
        f"file={pgn_path}",
        "append=false",
        "notation=uci",
    ]
    argv += ["-report", "penta=true"]
    if sprt is not None:
        argv += [
            "-sprt",
            f"elo0={sprt['elo0']}",
            f"elo1={sprt['elo1']}",
            f"alpha={sprt['alpha']}",
            f"beta={sprt['beta']}",
            "model=logistic",
        ]
    return argv


def _last_regex_match(pattern: str, text: str) -> re.Match[str] | None:
    """Возвращает последнее совпадение: fastchess печатает промежуточные итоги."""
    matches = list(re.finditer(pattern, text, re.MULTILINE))
    return matches[-1] if matches else None


def parse_fastchess_summary(text: str) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    float_token = r"[-+]?(?:[0-9.]+|nan|inf)"
    elo_match = _last_regex_match(
        rf"^Elo:\s+({float_token})\s+\+/-\s+({float_token}),\s+nElo:\s+({float_token})\s+\+/-\s+({float_token})",
        text,
    )

    def parse_float(token: str) -> float | None:
        try:
            value = float(token)
        except ValueError:
            return None
        return value if math.isfinite(value) else None

    if elo_match:
        summary["elo"] = parse_float(elo_match.group(1))
        summary["elo_error_half"] = parse_float(elo_match.group(2))
        summary["nelo"] = parse_float(elo_match.group(3))
        summary["nelo_error_half"] = parse_float(elo_match.group(4))
    los_match = _last_regex_match(r"^LOS:\s+([0-9.]+)\s+%", text)
    if los_match:
        summary["los"] = float(los_match.group(1))
    games_match = _last_regex_match(
        r"^Games:\s+(\d+),\s+Wins:\s+(\d+),\s+Losses:\s+(\d+),\s+Draws:\s+(\d+),\s+Points:\s+([0-9.]+)",
        text,
    )
    if games_match:
        summary["games"] = int(games_match.group(1))
        summary["wins"] = int(games_match.group(2))
        summary["losses"] = int(games_match.group(3))
        summary["draws"] = int(games_match.group(4))
        summary["points"] = float(games_match.group(5))
    ptnml_match = _last_regex_match(
        r"^Ptnml\(0-2\):\s+\[(\d+),\s*(\d+),\s*(\d+),\s*(\d+),\s*(\d+)\]",
        text,
    )
    if ptnml_match:
        summary["ptnml"] = [int(ptnml_match.group(i)) for i in range(1, 6)]
    llr_match = _last_regex_match(
        r"^LLR:\s+([-+0-9.]+)\s+\([^)]*\)\s+\(([-+0-9.]+),\s*([-+0-9.]+)\)\s+\[([-+0-9.]+),\s*([-+0-9.]+)\]",
        text,
    )
    if llr_match:
        summary["llr"] = float(llr_match.group(1))
        summary["llr_lower"] = float(llr_match.group(2))
        summary["llr_upper"] = float(llr_match.group(3))
        summary["sprt_elo0"] = float(llr_match.group(4))
        summary["sprt_elo1"] = float(llr_match.group(5))
    decision_match = _last_regex_match(
        r"SPRT\s+\([^)]*\)\s+completed\s+-\s+(H[01])\s+was\s+accepted",
        text,
    )
    if decision_match:
        summary["sprt_decision"] = decision_match.group(1).upper()
    return summary


def _sanitize_json(value: Any) -> Any:
    """Заменяет nan/inf на None, чтобы JSON оставался строгим."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {k: _sanitize_json(v) for k, v in value.items()}
    if isinstance(value, list):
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
    if a.name == b.name:
        raise ValueError("имена движков должны различаться — иначе PGN не разобрать")
    if mode == "fixed":
        if pairs is None or pairs < 1:
            raise ValueError("для fixed-N нужен --pairs >= 1")
        if max_pairs is not None:
            raise ValueError("--max-pairs применим только к SPRT")
        rounds = pairs
    elif mode == "sprt":
        if pairs is not None:
            raise ValueError("--pairs применим только к fixed-N; для SPRT нужен --max-pairs")
        if max_pairs is None or max_pairs < 1:
            raise ValueError("для SPRT нужен --max-pairs >= 1")
        if sprt is None:
            raise ValueError("для SPRT нужны параметры elo0/elo1/alpha/beta")
        for key in ("elo0", "elo1", "alpha", "beta"):
            if key not in sprt or not math.isfinite(float(sprt[key])):
                raise ValueError(f"SPRT: параметр {key} должен быть конечным числом")
        if not float(sprt["elo0"]) < float(sprt["elo1"]):
            raise ValueError("SPRT: требуется elo0 < elo1")
        alpha = float(sprt["alpha"])
        beta = float(sprt["beta"])
        if not (0.0 < alpha < 1.0 and 0.0 < beta < 1.0 and alpha + beta < 1.0):
            raise ValueError("SPRT: нужны 0<alpha<1, 0<beta<1 и alpha+beta<1")
        rounds = max_pairs
    else:
        raise ValueError(f"неизвестный режим {mode!r}")

    if not fastchess.is_file():
        raise FileNotFoundError(f"fastchess не найден: {fastchess}")

    book = check_book(profile)

    out_dir = out_dir.resolve()
    if out_dir.exists():
        if not out_dir.is_dir():
            raise FileExistsError(f"путь замера существует и не является каталогом: {out_dir}")
        if any(out_dir.iterdir()):
            raise FileExistsError(f"каталог замера уже не пуст: {out_dir}")
    out_dir.mkdir(parents=True, exist_ok=True)
    pgn_path = out_dir / "games.pgn"
    log_path = out_dir / "fastchess.log"
    manifest_path = out_dir / "manifest.json"
    result_path = out_dir / "result.json"
    report_path = out_dir / "report.md"

    argv = build_fastchess_argv(
        fastchess.resolve(),
        profile,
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
        "profile": profile,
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
    if pgn_path.is_file() and pgn_path.stat().st_size > 0:
        try:
            analysis = analyze_pgn(
                pgn_path,
                a.name,
                b.name,
                book_plies=profile["book"]["plies"] if profile.get("book") else 0,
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
        check(
            "analysis_validation",
            bool(analysis["validation"]["ok"]),
            "; ".join(analysis["validation"]["errors"]),
        )
        if mode == "fixed":
            check(
                "fixed_pairs_complete",
                analysis["pairs"] == pairs and analysis["games"] == 2 * (pairs or 0),
                f"pairs={analysis['pairs']} games={analysis['games']} expected={pairs}",
            )
        else:
            check(
                "sprt_pairs_within_cap",
                1 <= analysis["pairs"] <= (max_pairs or 0)
                and analysis["games"] == 2 * analysis["pairs"],
                f"pairs={analysis['pairs']} cap={max_pairs} games={analysis['games']}",
            )
        if "games" in fastchess_summary:
            check(
                "fastchess_wdl_match",
                analysis["games"] == fastchess_summary["games"]
                and analysis["wins"] == fastchess_summary["wins"]
                and analysis["losses"] == fastchess_summary["losses"]
                and analysis["draws"] == fastchess_summary["draws"],
                "сверка W/D/L из PGN с выводом fastchess",
            )
        else:
            check("fastchess_wdl_match", False, "в логе fastchess нет строки Games")
        penta = analysis["penta"]
        ours_penta = penta.get("penta")
        if "ptnml" in fastchess_summary:
            check(
                "fastchess_ptnml_match",
                fastchess_summary["ptnml"] == ours_penta,
                f"fastchess={fastchess_summary['ptnml']} ours={ours_penta}",
            )
        else:
            check("fastchess_ptnml_match", False, "в логе fastchess нет строки Ptnml")
        if mode == "fixed":
            if "elo" not in fastchess_summary or "elo_error_half" not in fastchess_summary:
                check("fastchess_elo_match", False, "в логе fastchess нет строки Elo/nElo")
                check("fastchess_ci_match", False, "в логе fastchess нет CI")
            else:
                ours_elo = penta.get("elo")
                their_elo = fastchess_summary.get("elo")
                if ours_elo is None and their_elo is None:
                    elo_ok = True
                    elo_detail = "обе оценки на границе (100%/0%)"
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
                    ci_ok = True
                    ci_detail = "обе границы бесконечны (nan в fastchess)"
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
            if "llr" in fastchess_summary and fastchess_summary.get("llr") is not None:
                delta = abs(float(fastchess_summary["llr"]) - own["llr"])
                check(
                    "fastchess_llr_match",
                    delta <= 0.05,
                    f"|ours-fastchess|={delta:.4f}",
                )
            else:
                check("fastchess_llr_match", False, "в логе fastchess нет строки LLR")
            own_llr = own["llr"]
            if own_llr >= upper:
                own_decision = "H1"
            elif own_llr <= lower:
                own_decision = "H0"
            elif analysis["pairs"] >= (max_pairs or 0):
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
                consistent = analysis["pairs"] >= (max_pairs or 0) and fc_decision is None
            else:
                sprt_verdict = "STOPPED_UNEXPECTED"
                consistent = False
            check(
                "sprt_decision_consistency",
                consistent,
                f"own={own_decision} ({own_llr:.4f}), bounds=({lower:.4f},{upper:.4f}), "
                f"fastchess={fc_decision}, pairs={analysis['pairs']}/{max_pairs}",
            )

    all_ok = all(c["ok"] for c in checks)
    verdict = "VOID"
    if all_ok and analysis is not None:
        if mode == "fixed":
            penta = analysis["penta"]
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
        f"- Движок A: `{a.name}` — `{a.cmd}` {a.args}".rstrip(),
        f"- Движок B: `{b.name}` — `{b.cmd}` {b.args}".rstrip(),
        f"- Профиль: `{profile_name}`: tc={profile['tc']}, "
        f"book={book['path'] if book else None}, concurrency={profile['concurrency']}",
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
                "1. e2e4 e7e5 g1f3 b8c6 1-0",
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


def parse_engine_cli(prefix: str, args: argparse.Namespace) -> EngineSpec:
    return EngineSpec(
        name=getattr(args, f"{prefix}_name"),
        cmd=getattr(args, f"{prefix}_cmd"),
        args=getattr(args, f"{prefix}_args") or "",
        opts=list(getattr(args, f"{prefix}_opt") or []),
    )


def cmd_analyze(args: argparse.Namespace) -> int:
    result = analyze_pgn(
        args.pgn,
        args.engine,
        args.opponent,
        book_plies=args.book_plies,
        expected_pairs=args.expected_pairs,
    )
    if args.json:
        write_json(Path(args.json), result)
    print(render_report(result))
    if args.strict and not result["validation"]["ok"]:
        return 2
    return 0


def cmd_ab(args: argparse.Namespace) -> int:
    profile = resolve_profile(args.profile, srand=args.srand)
    a = parse_engine_cli("a", args)
    b = parse_engine_cli("b", args)
    mode = args.mode
    pairs = args.pairs if mode == "fixed" else None
    max_pairs = args.max_pairs if mode == "sprt" else None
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
    out_dir = Path(args.out_dir) if args.out_dir else default_out
    result = run_measurement(
        a=a,
        b=b,
        profile_name=args.profile,
        profile=profile,
        mode=mode,
        pairs=pairs,
        max_pairs=max_pairs,
        sprt=sprt,
        fastchess=Path(args.fastchess),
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
