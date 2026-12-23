"""Модели оценщика. B1 — плоский MLP по доске 768 -> 512 -> 64 -> 1."""

from __future__ import annotations

import torch
from torch import nn

from .data import INPUT_SIZE


class B1(nn.Module):
    """Первый baseline из ROADMAP P4: без свёрток и king-relative фич."""

    def __init__(self, hidden1: int = 512, hidden2: int = 64) -> None:
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(INPUT_SIZE, hidden1),
            nn.ReLU(),
            nn.Linear(hidden1, hidden2),
            nn.ReLU(),
            nn.Linear(hidden2, 1),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.net(x).squeeze(-1)


def build_model(cfg: dict) -> nn.Module:
    model = cfg["model"]
    if model["arch"] != "b1":
        raise ValueError(f"неизвестная архитектура: {model['arch']!r}")
    return B1(hidden1=int(model["hidden1"]), hidden2=int(model["hidden2"]))


def count_params(model: nn.Module) -> int:
    return sum(p.numel() for p in model.parameters())
