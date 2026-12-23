"""Парити Python↔C++ на N FEN для экспортированной сети PKBN v1."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import random
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

TRAINING_DIR = Path(__file__).resolve().parents[1]
if str(TRAINING_DIR) not in sys.path:
    sys.path.insert(0, str(TRAINING_DIR))

from pike_train.data import K_CP, fen_to_input, position_key  # noqa: E402
from pike_train.export import forward_network, read_network  # noqa: E402


def _lround(value: float) -> int:
    return int(math.floor(value + 0.5)) if value >= 0 else -int(math.floor(-value + 0.5))


def _sample_fens(csv_path: Path, n: int, seed: int) -> list[str]:
    unique: dict[str, str] = {}
    with csv_path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            fen = row["fen"].strip()
            key = position_key(fen)
            unique.setdefault(key, fen)
    fens = list(unique.values())
    if n > len(fens):
        raise ValueError(f"в CSV только {len(fens)} уникальных позиций, нужно {n}")
    rng = random.Random(seed)
    return [fens[i] for i in rng.sample(range(len(fens)), n)]


def main() -> None:
    parser = argparse.ArgumentParser(description="Парити Python↔C++ для сети PKBN")
    parser.add_argument("--network", required=True, type=Path)
    parser.add_argument("--csv", required=True, type=Path)
    parser.add_argument("--helper", required=True, type=Path)
    parser.add_argument("--n", type=int, default=100)
    parser.add_argument("--seed", type=int, default=20261223)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--tolerance", type=float, default=1e-3)
    args = parser.parse_args()

    fens = _sample_fens(args.csv, args.n, args.seed)
    network = read_network(args.network)
    x = np.stack([fen_to_input(fen) for fen in fens])
    py_logits = forward_network(network, x).astype(np.float64)
    py_cps = [
        _lround(max(-1500.0, min(1500.0, float(logit) / K_CP))) for logit in py_logits
    ]

    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".fens", delete=False) as tmp:
        tmp.write("\n".join(fens) + "\n")
        fens_path = Path(tmp.name)
    try:
        proc = subprocess.run(
            [str(args.helper), str(args.network), str(fens_path)],
            check=True,
            capture_output=True,
            text=True,
        )
    finally:
        fens_path.unlink(missing_ok=True)

    rows = [line.split("\t") for line in proc.stdout.splitlines() if line.strip()]
    if len(rows) != args.n:
        raise RuntimeError(f"helper вернул {len(rows)} строк вместо {args.n}")
    cpp_logits = np.asarray([float(row[0]) for row in rows], dtype=np.float64)
    cpp_cps = [int(row[1]) for row in rows]
    for row, fen in zip(rows, fens, strict=True):
        if row[2] != fen:
            raise RuntimeError("порядок FEN от helper не совпал")

    diffs = np.abs(cpp_logits - py_logits)
    cp_diffs = [abs(a - b) for a, b in zip(cpp_cps, py_cps, strict=True)]
    summary = {
        "n": args.n,
        "seed": args.seed,
        "network": str(args.network),
        "network_sha256": hashlib.sha256(args.network.read_bytes()).hexdigest(),
        "max_abs_logit_diff": float(diffs.max()),
        "mean_abs_logit_diff": float(diffs.mean()),
        "max_abs_cp_diff": int(max(cp_diffs)),
        "cp_exact": sum(1 for d in cp_diffs if d == 0),
        "tolerance_logit": args.tolerance,
        "passed": bool(diffs.max() <= args.tolerance and all(d == 0 for d in cp_diffs)),
    }
    text = json.dumps(summary, ensure_ascii=False, indent=2)
    print(text)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
    if not summary["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
