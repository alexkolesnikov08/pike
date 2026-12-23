"""Загрузка и проверка TOML-конфига запуска (training/SPEC.md §2)."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Any

ID_RE = re.compile(r"^\d{8}-[a-z0-9-]+$")
DATASET_REF_RE = re.compile(r"^[a-z0-9-]+/[a-z0-9-]+$")
REQUIRED_SECTIONS = ("data", "model", "optim", "backend")


def load_config(path: str | Path) -> dict[str, Any]:
    """Прочитать конфиг и проверить обязательные поля для поддерживаемых форматов."""
    path = Path(path)
    with path.open("rb") as f:
        cfg = tomllib.load(f)

    for key in ("id", "hypothesis", "kill_criterion"):
        value = cfg.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"config: обязательное строковое поле {key!r} отсутствует или пусто")
    if not ID_RE.match(cfg["id"]):
        raise ValueError(f"config: id {cfg['id']!r} не соответствует YYYYMMDD-<slug>")
    for section in REQUIRED_SECTIONS:
        if not isinstance(cfg.get(section), dict):
            raise ValueError(f"config: секция [{section}] обязательна")

    data = cfg["data"]
    for key in ("format", "train", "train_dataset", "train_file", "val"):
        value = data.get(key)
        if not isinstance(value, str) or not value:
            raise ValueError(f"config: [data].{key} обязателен")
    if data["format"] != "fen-eval-csv":
        raise ValueError(f"config: [data].format={data['format']!r} не поддерживается")
    if not DATASET_REF_RE.match(data["train_dataset"]):
        raise ValueError("config: [data].train_dataset должен быть owner/slug")
    if "val_dataset" in data and not DATASET_REF_RE.match(data["val_dataset"]):
        raise ValueError("config: [data].val_dataset должен быть owner/slug")
    val_fraction = float(data.get("val_fraction", 0.1))
    if not 0.0 < val_fraction < 1.0:
        raise ValueError("config: [data].val_fraction должен быть в (0, 1)")
    data["val_fraction"] = val_fraction
    max_positions = data.get("max_positions")
    if max_positions is not None and (not isinstance(max_positions, int) or max_positions <= 0):
        raise ValueError("config: [data].max_positions должен быть положительным целым")
    dedup = data.get("dedup", False)
    if not isinstance(dedup, bool):
        raise ValueError("config: [data].dedup должен быть true/false")
    data["dedup"] = dedup
    split = data.get("split", "random")
    if split not in ("random", "group-position"):
        raise ValueError("config: [data].split должен быть random или group-position")
    data["split"] = split

    model = cfg["model"]
    if model.get("arch") != "b1":
        raise ValueError(f"config: [model].arch={model.get('arch')!r} не поддерживается")
    hidden = model.get("hidden")
    if hidden is not None:
        if (
            not isinstance(hidden, list)
            or not hidden
            or not all(isinstance(x, int) and x > 0 for x in hidden)
        ):
            raise ValueError("config: [model].hidden должен быть непустым списком положительных целых")
    else:
        for key in ("hidden1", "hidden2"):
            value = model.get(key)
            if not isinstance(value, int) or value <= 0:
                raise ValueError(f"config: [model].{key} должен быть положительным целым")
    activation = model.get("activation", "relu")
    if activation not in ("relu", "gelu", "silu"):
        raise ValueError("config: [model].activation должен быть relu, gelu или silu")
    model["activation"] = activation
    dropout = float(model.get("dropout", 0.0))
    if not 0.0 <= dropout < 1.0:
        raise ValueError("config: [model].dropout должен быть в [0, 1)")
    model["dropout"] = dropout
    norm = model.get("norm", "none")
    if norm not in ("none", "layernorm"):
        raise ValueError("config: [model].norm должен быть none или layernorm")
    model["norm"] = norm

    optim = cfg["optim"]
    for key in ("lr", "batch", "epochs", "seed"):
        if key not in optim:
            raise ValueError(f"config: [optim].{key} обязателен")
    if float(optim["lr"]) <= 0 or int(optim["batch"]) <= 0 or int(optim["epochs"]) <= 0:
        raise ValueError("config: [optim] lr, batch и epochs должны быть положительными")
    optimizer = optim.get("optimizer", "adam")
    if optimizer not in ("adam", "adamw"):
        raise ValueError("config: [optim].optimizer должен быть adam или adamw")
    optim["optimizer"] = optimizer
    weight_decay = float(optim.get("weight_decay", 0.0))
    if weight_decay < 0.0:
        raise ValueError("config: [optim].weight_decay должен быть >= 0")
    optim["weight_decay"] = weight_decay
    scheduler = optim.get("scheduler", "constant")
    if scheduler not in ("constant", "cosine"):
        raise ValueError("config: [optim].scheduler должен быть constant или cosine")
    optim["scheduler"] = scheduler

    backend = cfg["backend"]
    if backend.get("kind") not in ("local", "kaggle"):
        raise ValueError("config: [backend].kind должен быть local или kaggle")

    return cfg
