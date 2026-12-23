"""Цикл обучения B1 и диагностические метрики val/*."""

from __future__ import annotations

from typing import Any

import numpy as np
import torch
from torch import nn

from .data import K_CP, split_group_indices, split_indices
from .model import build_model, count_params


def pick_device() -> torch.device:
    if torch.cuda.is_available():
        return torch.device("cuda:0")
    if torch.backends.mps.is_available():
        return torch.device("mps")
    return torch.device("cpu")


def _evaluate(
    model: nn.Module,
    xs: torch.Tensor,
    ys: torch.Tensor,
    cps: torch.Tensor,
    is_mate: torch.Tensor,
    batch_size: int,
) -> dict[str, float]:
    model.eval()
    loss_fn = nn.BCEWithLogitsLoss(reduction="sum")
    total_loss = 0.0
    brier_sum = 0.0
    abs_err_sum = 0.0
    n = 0
    n_cp = 0
    with torch.no_grad():
        for i in range(0, len(ys), batch_size):
            xb = xs[i : i + batch_size]
            yb = ys[i : i + batch_size]
            logits = model(xb)
            total_loss += float(loss_fn(logits, yb).item())
            p = torch.sigmoid(logits)
            brier_sum += float(((p - yb) ** 2).sum().item())
            mask = ~is_mate[i : i + batch_size]
            if mask.any():
                p_clamped = p[mask].clamp(1e-6, 1.0 - 1e-6)
                cp_pred = torch.log(p_clamped / (1.0 - p_clamped)) / K_CP
                cp_pred = cp_pred.clamp(-1500.0, 1500.0)
                abs_err_sum += float((cp_pred - cps[i : i + batch_size][mask].float()).abs().sum().item())
                n_cp += int(mask.sum().item())
            n += len(yb)
    return {
        "wdl_loss": total_loss / n,
        "brier": brier_sum / n,
        "mae": (abs_err_sum / n_cp) if n_cp else float("nan"),
    }


def train_and_eval(
    data: dict[str, np.ndarray],
    cfg: dict,
    device: torch.device,
    log=print,
) -> dict[str, Any]:
    """Обучить модель на data с разбиением train/val из конфига и вернуть модель и метрики."""
    optim = cfg["optim"]
    seed = int(optim["seed"])
    torch.manual_seed(seed)
    np.random.seed(seed)
    batch = int(optim["batch"])
    epochs = int(optim["epochs"])
    lr = float(optim["lr"])

    n = len(data["y"])
    val_fraction = float(cfg["data"]["val_fraction"])
    if cfg["data"].get("split", "random") == "group-position":
        if "keys" not in data:
            raise ValueError("split=group-position требует ключи позиций в данных")
        train_idx, val_idx = split_group_indices(data["keys"], val_fraction, seed)
    else:
        train_idx, val_idx = split_indices(n, val_fraction, seed)
    log(f"позиций: {n} (train {len(train_idx)}, val {len(val_idx)}), device={device}")

    xt = torch.from_numpy(data["x"])
    yt = torch.from_numpy(data["y"])
    train_x = xt[train_idx].to(device)
    train_y = yt[train_idx].to(device)
    val_x = xt[val_idx].to(device)
    val_y = yt[val_idx].to(device)
    val_cp = torch.from_numpy(data["cp"][val_idx]).to(device)
    val_mate = torch.from_numpy(data["is_mate"][val_idx]).to(device)

    model = build_model(cfg).to(device)
    log(f"модель: {cfg['model']['arch']}, параметров: {count_params(model)}")
    optimizer_name = optim.get("optimizer", "adam")
    weight_decay = float(optim.get("weight_decay", 0.0))
    optimizer_cls = torch.optim.AdamW if optimizer_name == "adamw" else torch.optim.Adam
    optimizer = optimizer_cls(model.parameters(), lr=lr, weight_decay=weight_decay)
    scheduler_name = optim.get("scheduler", "constant")
    scheduler = (
        torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=epochs, eta_min=0.0)
        if scheduler_name == "cosine"
        else None
    )
    loss_fn = nn.BCEWithLogitsLoss()

    last_train_loss = float("nan")
    val_metrics: dict[str, float] = {}
    history: list[dict[str, float | int]] = []
    for epoch in range(1, epochs + 1):
        lr_now = float(optimizer.param_groups[0]["lr"])
        model.train()
        perm = torch.randperm(len(train_y), device=device)
        running = 0.0
        steps = 0
        for i in range(0, len(train_y), batch):
            idx = perm[i : i + batch]
            optimizer.zero_grad(set_to_none=True)
            logits = model(train_x[idx])
            loss = loss_fn(logits, train_y[idx])
            loss.backward()
            optimizer.step()
            running += float(loss.item())
            steps += 1
        last_train_loss = running / max(steps, 1)
        val_metrics = _evaluate(model, val_x, val_y, val_cp, val_mate, batch)
        history.append(
            {
                "epoch": epoch,
                "lr": round(lr_now, 8),
                "train/wdl_loss": round(last_train_loss, 6),
                "val/wdl_loss": round(val_metrics["wdl_loss"], 6),
                "val/brier": round(val_metrics["brier"], 6),
                "val/mae": round(val_metrics["mae"], 3),
            }
        )
        if scheduler is not None:
            scheduler.step()
        log(
            f"эпоха {epoch}/{epochs}: train_loss={last_train_loss:.5f} "
            f"val_loss={val_metrics['wdl_loss']:.5f} brier={val_metrics['brier']:.5f} "
            f"mae={val_metrics['mae']:.1f}cp"
        )

    model.eval()
    logits_chunks: list[torch.Tensor] = []
    with torch.no_grad():
        for i in range(0, len(val_y), batch):
            logits_chunks.append(model(val_x[i : i + batch]).detach().float().cpu())
    val_logits = torch.cat(logits_chunks).numpy()
    val_probs = torch.sigmoid(torch.from_numpy(val_logits)).numpy()

    metrics = {
        "train/wdl_loss": round(last_train_loss, 6),
        "val/wdl_loss": round(val_metrics["wdl_loss"], 6),
        "val/brier": round(val_metrics["brier"], 6),
        "val/mae": round(val_metrics["mae"], 3),
    }
    return {
        "model": model,
        "metrics": metrics,
        "train_idx": train_idx,
        "val_idx": val_idx,
        "history": history,
        "val_predictions": {
            "p": val_probs.astype(np.float32),
            "logit": val_logits.astype(np.float32),
            "y": data["y"][val_idx],
            "cp": data["cp"][val_idx],
            "is_mate": data["is_mate"][val_idx],
        },
    }
