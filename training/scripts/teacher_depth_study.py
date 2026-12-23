#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["matplotlib"]
# ///
"""Исследование «5000 узлов Stockfish против depth 12».

Берёт детерминированную выборку уникальных позиций из CSV
`stockfish_position_evaluations.csv`, гоняет локальный Stockfish 19 с
`go nodes 5000` и `go depth 12` (Threads 1, Hash 16), считает статистики
и строит два графика для docs/research.

Использование:
    uv run training/scripts/teacher_depth_study.py \
        --csv datasets/stockfish-position-evaluations/stockfish_position_evaluations.csv \
        --engine bench/engines/stockfish/stockfish-macos-universal \
        --n 500 --seed 20261223 --out-dir training/runs/teacher-depth-study \
        --figures-dir docs/research/figures

Сырые результаты (JSONL) и summary.json пишутся в --out-dir (локальная,
gitignored папка `training/runs/`); графики — PNG в --figures-dir.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import random
import statistics
import subprocess
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.ticker import PercentFormatter  # noqa: E402

DEFAULT_CSV = "datasets/stockfish-position-evaluations/stockfish_position_evaluations.csv"
DEFAULT_ENGINE = "bench/engines/stockfish/stockfish-macos-universal"
DEFAULT_OUT_DIR = "training/runs/teacher-depth-study"
DEFAULT_FIGURES_DIR = "docs/research/figures"
THREADS = 1
HASH_MB = 16
NODES = 5000
DEPTH = 12


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def position_key(fen: str) -> str:
    """Ключ дедупликации: первые 4 поля FEN (до halfmove/fullmove)."""
    fields = fen.split()
    if len(fields) < 4:
        raise ValueError(f"некорректный FEN: {fen!r}")
    return " ".join(fields[:4])


def load_sample(csv_path: Path, n: int, seed: int) -> tuple[list[dict], dict]:
    """Детерминированная выборка n уникальных позиций (дедуп по 4 полям FEN)."""
    seen: set[str] = set()
    unique_rows: list[dict] = []
    total_rows = 0
    with csv_path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            total_rows += 1
            fen = row["fen"]
            key = position_key(fen)
            if key in seen:
                continue
            seen.add(key)
            unique_rows.append(
                {
                    "fen": fen,
                    "csv_evaluation": row["evaluation"],
                    "moves": [row[f"move_{i}"] for i in range(1, 6) if row.get(f"move_{i}")],
                }
            )
    if n > len(unique_rows):
        raise SystemExit(f"просили {n} позиций, уникальных всего {len(unique_rows)}")
    rng = random.Random(seed)
    chosen = sorted(rng.sample(range(len(unique_rows)), n))
    sample = [unique_rows[i] for i in chosen]
    meta = {
        "csv_path": str(csv_path),
        "csv_sha256": sha256_file(csv_path),
        "csv_rows": total_rows,
        "csv_unique_positions": len(unique_rows),
        "n": n,
        "seed": seed,
        "sample_rule": "sorted(random.Random(seed).sample(range(csv_unique_positions), n))",
    }
    return sample, meta


class UciEngine:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.proc = subprocess.Popen(
            [str(path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
        )
        assert self.proc.stdin and self.proc.stdout
        self.id_name = ""
        self._send("uci")
        while True:
            line = self._readline()
            if line.startswith("id name "):
                self.id_name = line[len("id name ") :].strip()
            if line == "uciok":
                break
        self._send(f"setoption name Threads value {THREADS}")
        self._send(f"setoption name Hash value {HASH_MB}")
        self._ready()

    def _send(self, cmd: str) -> None:
        assert self.proc.stdin
        self.proc.stdin.write(cmd + "\n")
        self.proc.stdin.flush()

    def _readline(self) -> str:
        assert self.proc.stdout
        line = self.proc.stdout.readline()
        if line == "":
            raise RuntimeError("движок закрыл stdout")
        return line.rstrip("\r\n")

    def _ready(self) -> None:
        self._send("isready")
        while self._readline() != "readyok":
            pass

    def search(self, fen: str, go_cmd: str) -> dict:
        self._send("ucinewgame")
        self._ready()
        self._send(f"position fen {fen}")
        self._send(go_cmd)
        last_info: dict | None = None
        bestmove = ""
        while True:
            line = self._readline()
            if line.startswith("info "):
                parsed = parse_info(line)
                if parsed is not None:
                    last_info = parsed
            elif line.startswith("bestmove "):
                parts = line.split()
                bestmove = parts[1] if len(parts) > 1 else ""
                break
        if last_info is None:
            return {"depth": None, "score_type": None, "score": None, "nodes": None, "bound": None,
                    "bestmove": bestmove, "valid": False}
        result = dict(last_info)
        result["bestmove"] = bestmove
        result["valid"] = bool(bestmove and bestmove not in ("0000", "(none)") and result["score_type"])
        return result

    def close(self) -> None:
        try:
            self._send("quit")
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()


def parse_info(line: str) -> dict | None:
    tokens = line.split()
    try:
        i = tokens.index("depth")
        depth = int(tokens[i + 1])
    except (ValueError, IndexError):
        return None
    score_type = None
    score = None
    if "score" in tokens:
        j = tokens.index("score")
        if j + 2 < len(tokens) and tokens[j + 1] in ("cp", "mate"):
            score_type = tokens[j + 1]
            score = int(tokens[j + 2])
    if score_type is None:
        return None
    nodes = None
    if "nodes" in tokens:
        k = tokens.index("nodes")
        nodes = int(tokens[k + 1])
    bound = None
    if "lowerbound" in tokens:
        bound = "lower"
    elif "upperbound" in tokens:
        bound = "upper"
    return {
        "depth": depth,
        "score_type": score_type,
        "score": score,
        "nodes": nodes,
        "bound": bound,
    }


def quantile(sorted_vals: list[float], q: float) -> float:
    """Квантиль линейной интерполяцией (numpy percentile, type 7)."""
    if not sorted_vals:
        return math.nan
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    pos = (len(sorted_vals) - 1) * q
    lo = math.floor(pos)
    hi = math.ceil(pos)
    frac = pos - lo
    return sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac


def summarize_depths(values: list[float]) -> dict:
    if not values:
        return {"n": 0}
    s = sorted(values)
    mean = statistics.fmean(s)
    sd = statistics.stdev(s) if len(s) > 1 else 0.0
    return {
        "n": len(s),
        "mean": mean,
        "sd": sd,
        "min": int(s[0]),
        "q1": quantile(s, 0.25),
        "median": quantile(s, 0.5),
        "q3": quantile(s, 0.75),
        "p90": quantile(s, 0.9),
        "max": int(s[-1]),
    }


def summarize_deltas(values: list[float]) -> dict:
    if not values:
        return {"n": 0}
    s = sorted(values)
    mean = statistics.fmean(s)
    sd = statistics.stdev(s) if len(s) > 1 else 0.0
    return {
        "n": len(s),
        "mean": mean,
        "sd": sd,
        "min": s[0],
        "median": quantile(s, 0.5),
        "p75": quantile(s, 0.75),
        "p90": quantile(s, 0.9),
        "p95": quantile(s, 0.95),
        "p99": quantile(s, 0.99),
        "max": s[-1],
        "le_10": sum(v <= 10 for v in s) / len(s),
        "le_25": sum(v <= 25 for v in s) / len(s),
        "le_50": sum(v <= 50 for v in s) / len(s),
        "le_100": sum(v <= 100 for v in s) / len(s),
    }


def sign(v: int) -> int:
    return (v > 0) - (v < 0)


def compute_summary(rows: list[dict]) -> dict:
    n = len(rows)
    valid = [r for r in rows if r["nodes5000"]["valid"] and r["depth12"]["valid"]]
    invalid = n - len(valid)

    def score_kind(entry: dict) -> str:
        return "mate" if entry["score_type"] == "mate" else "cp"

    depth_all = [r["nodes5000"]["depth"] for r in valid]
    depth_cp = [r["nodes5000"]["depth"] for r in valid if score_kind(r["nodes5000"]) == "cp"]
    depth_mate = [r["nodes5000"]["depth"] for r in valid if score_kind(r["nodes5000"]) == "mate"]
    depth12_all = [r["depth12"]["depth"] for r in valid]

    both_cp = [
        r for r in valid if score_kind(r["nodes5000"]) == "cp" and score_kind(r["depth12"]) == "cp"
    ]
    deltas = [abs(r["nodes5000"]["score"] - r["depth12"]["score"]) for r in both_cp]
    sign_match = sum(sign(r["nodes5000"]["score"]) == sign(r["depth12"]["score"]) for r in both_cp)

    nodes_counts = [r["nodes5000"]["nodes"] for r in valid if r["nodes5000"]["nodes"] is not None]
    n_mate_5000 = sum(score_kind(r["nodes5000"]) == "mate" for r in valid)
    n_mate_d12 = sum(score_kind(r["depth12"]) == "mate" for r in valid)
    n_mate_either = sum(
        score_kind(r["nodes5000"]) == "mate" or score_kind(r["depth12"]) == "mate" for r in valid
    )
    # Знак у позиций, где хотя бы у одного поиска мат, отдельно не сравниваем.
    return {
        "n_requested": n,
        "n_valid": len(valid),
        "n_invalid": invalid,
        "n_mates_nodes5000": n_mate_5000,
        "n_mates_depth12": n_mate_d12,
        "n_mates_either": n_mate_either,
        "n_both_cp": len(both_cp),
        "n_mismatched_types_excluded_from_delta": len(valid) - len(both_cp),
        "depth_nodes5000_all": summarize_depths(depth_all),
        "depth_nodes5000_cp": summarize_depths(depth_cp),
        "depth_nodes5000_mate": summarize_depths(depth_mate),
        "depth_depth12_all": summarize_depths(depth12_all),
        "delta_cp": summarize_deltas(deltas),
        "sign_match_fraction": sign_match / len(both_cp) if both_cp else math.nan,
        "sign_match_count": sign_match,
        "nodes_nodes5000": {
            "min": min(nodes_counts),
            "median": quantile(sorted(nodes_counts), 0.5),
            "max": max(nodes_counts),
        }
        if nodes_counts
        else {"n": 0},
        "depth_nodes5000_counts": {
            str(k): sum(1 for d in depth_all if d == k) for k in sorted(set(depth_all))
        },
    }


def setup_matplotlib() -> None:
    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "font.size": 11,
            "axes.titlesize": 13,
            "axes.titleweight": "bold",
            "axes.labelsize": 11,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.grid": True,
            "grid.alpha": 0.25,
            "grid.linewidth": 0.6,
            "figure.facecolor": "white",
            "axes.facecolor": "white",
            "savefig.facecolor": "white",
        }
    )


def plot_depth(rows: list[dict], summary: dict, out_path: Path) -> None:
    valid = [r for r in rows if r["nodes5000"]["valid"] and r["depth12"]["valid"]]
    cp_depths = [r["nodes5000"]["depth"] for r in valid if r["nodes5000"]["score_type"] == "cp"]
    mate_depths = [r["nodes5000"]["depth"] for r in valid if r["nodes5000"]["score_type"] == "mate"]
    main_min, main_max = min(cp_depths), max(cp_depths)
    bins = list(range(main_min, main_max + 2))  # границы [k, k+1) для целых глубин

    fig, ax = plt.subplots(figsize=(8.0, 4.8))
    counts, edges, _ = ax.hist(
        cp_depths,
        bins=bins,
        color="#3b6ea5",
        edgecolor="white",
        linewidth=0.8,
        label=f"позиции с оценкой cp (n={len(cp_depths)})",
    )
    for x, cnt in zip(edges[:-1], counts, strict=False):
        if cnt > 0:
            ax.text(
                x + 0.5,
                cnt + 1.5,
                f"{int(cnt)}",
                ha="center",
                va="bottom",
                fontsize=8.5,
                color="#333333",
            )
    median = summary["depth_nodes5000_cp"]["median"]
    mean = summary["depth_nodes5000_cp"]["mean"]
    ax.axvline(median, color="#1f3550", linestyle="--", linewidth=1.5, label=f"медиана cp {median:.1f}")
    ax.axvline(mean, color="#c0392b", linestyle=":", linewidth=1.7, label=f"среднее cp {mean:.1f}")
    ax.set_ylim(0, max(counts) * 1.16)
    ax.set_xlabel("Достигнутая глубина при go nodes 5000")
    ax.set_ylabel("Число позиций")
    ax.set_title("Глубина Stockfish 19 при бюджете 5000 узлов")
    ax.set_xticks(range(main_min, main_max + 1))
    ax.legend(loc="upper left", frameon=False, fontsize=9.5)
    if mate_depths:
        m = summary["depth_nodes5000_mate"]
        note = (
            f"Отдельно: {len(mate_depths)} позиций с найденным матом — глубина "
            f"{int(m['min'])}–{int(m['max'])} (медиана {m['median']:.1f}, "
            f"IQR {m['q1']:.1f}–{m['q3']:.1f}); не показаны."
        )
        fig.text(0.5, 0.015, note, ha="center", va="bottom", fontsize=8.5, color="#555555")
        fig.tight_layout(rect=(0, 0.05, 1, 1))
    else:
        fig.tight_layout()
    fig.savefig(out_path, dpi=200)
    plt.close(fig)


def plot_delta(rows: list[dict], summary: dict, out_path: Path) -> None:
    both_cp = [
        r
        for r in rows
        if r["nodes5000"]["valid"]
        and r["depth12"]["valid"]
        and r["nodes5000"]["score_type"] == "cp"
        and r["depth12"]["score_type"] == "cp"
    ]
    deltas = sorted(abs(r["nodes5000"]["score"] - r["depth12"]["score"]) for r in both_cp)
    stats = summary["delta_cp"]
    cap = 100
    inside = [d for d in deltas if d <= cap]
    beyond = len(deltas) - len(inside)

    fig, ax = plt.subplots(figsize=(8.0, 4.6))
    bins = list(range(0, cap + 5, 5))
    counts, edges, _ = ax.hist(
        inside,
        bins=bins,
        color="#2f7d5b",
        edgecolor="white",
        linewidth=0.8,
        weights=[1 / len(deltas)] * len(inside),
    )
    ax.yaxis.set_major_formatter(PercentFormatter(1.0, decimals=0))
    for x, cnt in zip(edges[:-1], counts, strict=False):
        if cnt >= 0.005:
            ax.text(
                x + 2.5,
                cnt + 0.008,
                f"{cnt * 100:.0f}%",
                ha="center",
                va="bottom",
                fontsize=7.5,
                color="#333333",
            )
    ax.set_ylim(0, max(counts) * 1.22)
    ax.set_xlabel("|Δcp| между go nodes 5000 и go depth 12, cp")
    ax.set_ylabel("Доля позиций")
    ax.set_title("Расхождение оценки: 5000 узлов против depth 12")
    ax.set_xlim(0, cap)
    ax.set_xticks(range(0, cap + 1, 10))

    # ECDF на второй оси: наглядно видно медиану/p90 и пороги 10/25/50.
    ax2 = ax.twinx()
    xs = [0.0]
    ys = [0.0]
    n = len(deltas)
    for i, d in enumerate(deltas, 1):
        if d > cap:
            break
        xs.append(float(d))
        ys.append(i / n)
    if beyond:
        xs.append(float(cap))
        ys.append(1.0)
    ax2.plot(xs, ys, color="#c0392b", linewidth=1.8, drawstyle="steps-post")
    ax2.set_ylim(0, 1.02)
    ax2.set_ylabel("Накопленная доля (ECDF)", color="#c0392b")
    ax2.tick_params(axis="y", colors="#c0392b")
    ax2.spines["right"].set_visible(True)
    ax2.spines["right"].set_color("#c0392b")
    ax2.grid(False)
    for value, style, caption in (
        (stats["median"], "--", "медиана"),
        (stats["p90"], ":", "p90"),
    ):
        if value <= cap:
            ax2.axvline(value, color="#c0392b", linestyle=style, linewidth=1.1, alpha=0.8)
            ax2.text(
                value + 0.8,
                0.98,
                f"{caption} {value:.1f}",
                color="#c0392b",
                fontsize=8.5,
                rotation=90,
                ha="left",
                va="top",
                bbox={"facecolor": "white", "edgecolor": "none", "alpha": 0.85, "pad": 1.5},
            )
    ax.grid(True, alpha=0.25, linewidth=0.6)
    fig.text(
        0.99,
        0.02,
        (
            f"n={len(deltas)} (обе оценки cp); совпадение знака "
            f"{summary['sign_match_fraction'] * 100:.1f}%; "
            f"≤10/25/50 cp: {stats['le_10'] * 100:.1f}% / "
            f"{stats['le_25'] * 100:.1f}% / {stats['le_50'] * 100:.1f}%"
            + (f"; >{cap} cp: {beyond} ({beyond / len(deltas) * 100:.1f}%)" if beyond else "")
        ),
        ha="right",
        va="bottom",
        fontsize=8.5,
        color="#666666",
    )
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(out_path, dpi=200)
    plt.close(fig)


def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--csv", default=DEFAULT_CSV, type=Path)
    p.add_argument("--engine", default=DEFAULT_ENGINE, type=Path)
    p.add_argument("--n", default=500, type=int)
    p.add_argument("--seed", default=20261223, type=int)
    p.add_argument("--out-dir", default=DEFAULT_OUT_DIR, type=Path)
    p.add_argument("--figures-dir", default=DEFAULT_FIGURES_DIR, type=Path)
    p.add_argument("--skip-figures", action="store_true", help="только сырые данные и summary.json")
    return p.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    csv_path: Path = args.csv
    engine_path: Path = args.engine
    out_dir: Path = args.out_dir
    figures_dir: Path = args.figures_dir
    if not csv_path.is_file():
        raise SystemExit(f"нет CSV: {csv_path}")
    if not engine_path.is_file():
        raise SystemExit(f"нет движка: {engine_path}")

    out_dir.mkdir(parents=True, exist_ok=True)
    sample, meta = load_sample(csv_path, args.n, args.seed)
    engine_sha = sha256_file(engine_path)
    print(
        f"CSV: {csv_path} sha256={meta['csv_sha256']} строк={meta['csv_rows']} "
        f"уникальных={meta['csv_unique_positions']}",
        flush=True,
    )
    print(f"выборка: n={args.n}, seed={args.seed}", flush=True)

    engine = UciEngine(engine_path)
    print(f"движок: {engine.id_name} sha256={engine_sha}", flush=True)
    rows: list[dict] = []
    try:
        for idx, item in enumerate(sample, 1):
            fen = item["fen"]
            nodes_res = engine.search(fen, f"go nodes {NODES}")
            depth_res = engine.search(fen, f"go depth {DEPTH}")
            row = {
                "idx": idx,
                "fen": fen,
                "key4": position_key(fen),
                "csv_evaluation": item["csv_evaluation"],
                "nodes5000": nodes_res,
                "depth12": depth_res,
            }
            rows.append(row)
            if idx % 50 == 0 or idx == args.n:
                print(f"  {idx}/{args.n}", flush=True)
    finally:
        engine.close()

    meta.update(
        {
            "engine_path": str(engine_path),
            "engine_sha256": engine_sha,
            "engine_name": engine.id_name,
            "threads": THREADS,
            "hash_mb": HASH_MB,
            "uci_commands": [
                f"setoption name Threads value {THREADS}",
                f"setoption name Hash value {HASH_MB}",
                "ucinewgame",
                "position fen <FEN>",
                f"go nodes {NODES}",
                f"go depth {DEPTH}",
            ],
        }
    )
    summary = compute_summary(rows)
    summary["meta"] = meta

    jsonl_path = out_dir / "teacher-depth-study-raw.jsonl"
    with jsonl_path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    summary_path = out_dir / "summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"сырьё: {jsonl_path}")
    print(f"сводка: {summary_path}")

    if not args.skip_figures:
        figures_dir.mkdir(parents=True, exist_ok=True)
        setup_matplotlib()
        depth_png = figures_dir / "teacher-nodes-5000-depth.png"
        delta_png = figures_dir / "teacher-nodes-5000-delta-cp.png"
        plot_depth(rows, summary, depth_png)
        plot_delta(rows, summary, delta_png)
        print(f"графики: {depth_png}, {delta_png}")

    print(json.dumps({k: v for k, v in summary.items() if k != "meta"}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
