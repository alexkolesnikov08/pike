"""Модели оценщика. B1 — плоский MLP по доске; форма и регуляризация задаются конфигом."""

from __future__ import annotations

import torch
from torch import nn

from .data import INPUT_SIZE

ACTIVATIONS = {"relu": nn.ReLU, "gelu": nn.GELU, "silu": nn.SiLU}
NORMS = {"none": None, "layernorm": nn.LayerNorm}


class B1(nn.Module):
    """Первый baseline из ROADMAP P4: без свёрток и king-relative фич."""

    def __init__(
        self,
        hidden: tuple[int, ...] | list[int] = (512, 64),
        activation: str = "relu",
        dropout: float = 0.0,
        norm: str = "none",
    ) -> None:
        super().__init__()
        if not hidden or any(int(h) <= 0 for h in hidden):
            raise ValueError(f"B1: некорректные скрытые размеры: {hidden!r}")
        if activation not in ACTIVATIONS:
            raise ValueError(f"B1: неизвестная активация: {activation!r}")
        if norm not in NORMS:
            raise ValueError(f"B1: неизвестная нормализация: {norm!r}")
        self.hidden = tuple(int(h) for h in hidden)
        self.activation = activation
        self.dropout = float(dropout)
        self.norm = norm
        layers: list[nn.Module] = []
        width = INPUT_SIZE
        for size in hidden:
            size = int(size)
            layers.append(nn.Linear(width, size))
            if norm == "layernorm":
                layers.append(nn.LayerNorm(size))
            layers.append(ACTIVATIONS[activation]())
            if dropout > 0:
                layers.append(nn.Dropout(dropout))
            width = size
        layers.append(nn.Linear(width, 1))
        self.net = nn.Sequential(*layers)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.net(x).squeeze(-1)


def build_model(cfg: dict) -> nn.Module:
    model = cfg["model"]
    if model["arch"] != "b1":
        raise ValueError(f"неизвестная архитектура: {model['arch']!r}")
    hidden = model.get("hidden")
    if hidden is None:
        hidden = [int(model["hidden1"]), int(model["hidden2"])]
    return B1(
        hidden=hidden,
        activation=model.get("activation", "relu"),
        dropout=float(model.get("dropout", 0.0)),
        norm=model.get("norm", "none"),
    )


def count_params(model: nn.Module) -> int:
    return sum(p.numel() for p in model.parameters())
