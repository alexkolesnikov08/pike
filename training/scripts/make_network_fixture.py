"""Сгенерировать маленькую тестовую сеть PKBN и эталонные логиты для C++-теста."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import torch

TRAINING_DIR = Path(__file__).resolve().parents[1]
if str(TRAINING_DIR) not in sys.path:
    sys.path.insert(0, str(TRAINING_DIR))

from pike_train.data import K_CP, fen_to_input  # noqa: E402
from pike_train.export import export_model  # noqa: E402
from pike_train.model import B1  # noqa: E402

FENS = [
    "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
    "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1",
    "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1",
    "8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1",
    "rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8",
    "r4rk1/1pp1qppp/p1np1n2/2b1p1B1/2B1P1b1/P1NP1N2/1PP1QPPP/R4RK1 w - - 0 10",
    "4k3/8/8/8/8/8/8/4K3 w - - 17 42",
    "8/8/8/8/8/8/4P3/4K2k b - - 0 1",
]


def _lround(value: float) -> int:
    return int(math.floor(value + 0.5)) if value >= 0 else -int(math.floor(-value + 0.5))


def main() -> None:
    out_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("tests/fixtures/network")
    out_dir.mkdir(parents=True, exist_ok=True)
    torch.manual_seed(20261223)
    model = B1(hidden=(8, 4), activation="silu").eval()
    net_path = out_dir / "tiny_b1_silu.pkbn"
    export_model(model, net_path)
    rows: list[str] = []
    for fen in FENS:
        x = torch.from_numpy(fen_to_input(fen).reshape(1, -1))
        with torch.no_grad():
            logit = float(model(x).item())
        cp = _lround(max(-1500.0, min(1500.0, logit / K_CP)))
        rows.append(f"{logit:.9f}\t{cp}\t{fen}")
    (out_dir / "tiny_b1_silu.expected").write_text("\n".join(rows) + "\n", encoding="utf-8")
    print(net_path, len(FENS), "FEN")


if __name__ == "__main__":
    main()
