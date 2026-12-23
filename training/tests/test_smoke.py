"""Лёгкие тесты пайплайна B1 smoke: конфиг, данные, модель, манифест."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest
import torch

TRAINING_DIR = Path(__file__).resolve().parents[1]
if str(TRAINING_DIR) not in sys.path:
    sys.path.insert(0, str(TRAINING_DIR))

from pike_train.config import load_config
from pike_train.data import (
    INPUT_SIZE,
    fen_to_input,
    load_fen_eval_csv,
    parse_eval,
    position_key,
    split_group_indices,
    split_indices,
)
from pike_train.model import B1, build_model, count_params
from pike_train.record import write_manifest
from pike_train.train import train_and_eval


def test_smoke_config_is_valid() -> None:
    cfg = load_config(TRAINING_DIR / "configs" / "20261223-b1-smoke.toml")
    assert cfg["id"] == "20261223-b1-smoke"
    assert cfg["model"]["arch"] == "b1"


def test_fen_input_planes_and_side_flip() -> None:
    x = fen_to_input("8/8/8/8/8/8/4P3/4K2k w - - 0 1")
    assert x.shape == (INPUT_SIZE,)
    # белая пешка e2 (своя, rank 1, file 4) и белый король e1
    assert x[0 * 64 + (1 * 8 + 4)] == 1.0
    assert x[5 * 64 + (0 * 8 + 4)] == 1.0
    # чёрный король h1 (чужой; при ходе белых доска не переворачивается)
    assert x[11 * 64 + (0 * 8 + 7)] == 1.0
    assert x.sum() == 3.0

    y = fen_to_input("8/8/8/8/8/8/4p3/4K2k b - - 0 1")
    # у чёрных «своя» пешка теперь на перевёрнутой доске: e2 (rank 1) -> rank 6
    assert y[0 * 64 + (6 * 8 + 4)] == 1.0
    # чёрный король h1 свой: rank 0 -> 7
    assert y[5 * 64 + (7 * 8 + 7)] == 1.0
    # белый король e1 (чужой) -> rank 7
    assert y[11 * 64 + (7 * 8 + 4)] == 1.0


def test_parse_eval_cp_and_mate() -> None:
    y, cp = parse_eval("0")
    assert cp == 0 and y == pytest.approx(0.5)
    y, cp = parse_eval("100")
    assert cp == 100 and y > 0.5
    y, cp = parse_eval("M3")
    assert cp is None and y == 1.0
    y, cp = parse_eval("M-2")
    assert cp is None and y == 0.0


def test_split_deterministic_and_sized() -> None:
    tr1, va1 = split_indices(1000, 0.1, 42)
    tr2, va2 = split_indices(1000, 0.1, 42)
    assert np.array_equal(tr1, tr2) and np.array_equal(va1, va2)
    assert len(va1) == 100 and len(tr1) == 900
    assert not set(tr1.tolist()) & set(va1.tolist())


def test_csv_loader_with_mate_and_bad_row(tmp_path: Path) -> None:
    p = tmp_path / "t.csv"
    p.write_text(
        "fen,move_1,move_2,move_3,move_4,move_5,evaluation\n"
        "8/8/8/8/8/8/4P3/4K2k w - - 0 1,e2e4,,,,,25\n"
        "8/8/8/8/8/8/4P3/4K2k w - - 0 1,e2e4,,,,,M2\n"
        "мусор,,,,,,5\n",
        encoding="utf-8",
    )
    data = load_fen_eval_csv(p)
    assert len(data["y"]) == 2
    assert data["is_mate"].tolist() == [False, True]
    assert data["cp"].tolist() == [25, 0]


def test_split_group_indices_keeps_groups() -> None:
    keys = np.asarray(["a", "a", "b", "c", "c", "d"], dtype=object)
    tr, va = split_group_indices(keys, 0.5, 7)
    assert len(tr) + len(va) == len(keys)
    assert set(keys[tr]).isdisjoint(set(keys[va]))
    tr2, va2 = split_group_indices(keys, 0.5, 7)
    assert np.array_equal(tr, tr2) and np.array_equal(va, va2)


def test_csv_loader_dedup_averages_duplicate_positions(tmp_path: Path) -> None:
    p = tmp_path / "t.csv"
    p.write_text(
        "fen,move_1,move_2,move_3,move_4,move_5,evaluation\n"
        "8/8/8/8/8/8/4P3/4K2k w - - 0 1,e2e4,,,,,100\n"
        "8/8/8/8/8/8/4P3/4K2k w - - 0 2,e2e4,,,,,200\n"
        "8/8/8/8/8/8/4P3/4K2k w - - 0 1,e2e4,,,,,M2\n",
        encoding="utf-8",
    )
    data = load_fen_eval_csv(p, dedup=True)
    assert len(data["y"]) == 1
    assert data["keys"].tolist() == [position_key("8/8/8/8/8/8/4P3/4K2k w - - 0 1")]
    assert data["is_mate"].tolist() == [False]
    assert data["cp"].tolist() == [150]


def test_model_forward_shape() -> None:
    model = B1(hidden=(32, 8))
    out = model(torch.zeros(4, INPUT_SIZE))
    assert out.shape == (4,)
    assert count_params(model) == INPUT_SIZE * 32 + 32 + 32 * 8 + 8 + 8 + 1
    with pytest.raises(ValueError):
        build_model({"model": {"arch": "nope"}})


def test_b1_variants_forward() -> None:
    model = build_model(
        {
            "model": {
                "arch": "b1",
                "hidden": [32, 16, 8],
                "activation": "gelu",
                "dropout": 0.1,
                "norm": "layernorm",
            }
        }
    )
    out = model(torch.zeros(3, INPUT_SIZE))
    assert out.shape == (3,)
    for bad in (
        {"arch": "b1", "hidden": [], "activation": "relu"},
        {"arch": "b1", "hidden": [8], "activation": "nope"},
        {"arch": "b1", "hidden": [8], "norm": "nope"},
    ):
        with pytest.raises(ValueError):
            build_model({"model": bad})


def test_train_and_eval_smoke() -> None:
    rng = np.random.default_rng(0)
    n = 64
    x = np.zeros((n, INPUT_SIZE), dtype=np.float32)
    for i in range(n):
        x[i, i % INPUT_SIZE] = 1.0
    data = {
        "x": x,
        "y": rng.uniform(0, 1, n).astype(np.float32),
        "cp": rng.integers(-500, 500, n).astype(np.int32),
        "is_mate": np.zeros(n, dtype=bool),
    }
    cfg = {
        "data": {"val_fraction": 0.25},
        "model": {"arch": "b1", "hidden": [16, 8], "activation": "silu"},
        "optim": {
            "lr": 1e-3,
            "batch": 16,
            "epochs": 2,
            "seed": 1,
            "optimizer": "adamw",
            "weight_decay": 1e-2,
            "scheduler": "cosine",
        },
    }
    result = train_and_eval(data, cfg, torch.device("cpu"), log=lambda *_: None)
    assert set(result["metrics"]) == {"train/wdl_loss", "val/wdl_loss", "val/brier", "val/mae"}
    assert all(np.isfinite(list(result["metrics"].values())))
    assert len(result["history"]) == 2
    assert result["history"][0]["lr"] > result["history"][1]["lr"]
    assert result["val_predictions"]["p"].shape[0] == len(result["val_idx"])
    assert np.all((result["val_predictions"]["p"] > 0) & (result["val_predictions"]["p"] < 1))


def test_manifest_requires_fields(tmp_path: Path) -> None:
    manifest = {
        "schema": 1,
        "id": "20261223-b1-smoke",
        "status": "ok",
        "git_commit": "abc",
        "config": "training/configs/20261223-b1-smoke.toml",
        "dataset": {"train": {"name": "t", "sha256": "0" * 64}, "val": {"name": "v", "sha256": "0" * 64}},
        "env": {"python": "3.14", "torch": "2.13", "device": "cpu"},
        "backend": "local",
        "seed": 1,
        "metrics": {"val/wdl_loss": 0.5},
        "artifacts": [],
    }
    path = write_manifest(tmp_path / "manifest.json", manifest)
    assert json.loads(path.read_text(encoding="utf-8"))["id"] == "20261223-b1-smoke"
    with pytest.raises(ValueError):
        write_manifest(tmp_path / "bad.json", {"schema": 1, "id": "x"})
