#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["matplotlib", "numpy"]
# ///
"""Графики B1 для отчёта и поста: кривые loss, калибровка, pred cp vs SF cp.

Читает локальный каталог запуска (`history.json`, `manifest.json`,
`val_predictions.npz`) и сохраняет три PNG:

- `pike-b1-loss-curves.png` — train/val WDL-loss по эпохам;
- `pike-b1-calibration.png` — калибровка предсказанной WDL-вероятности;
- `pike-b1-pred-vs-sf-cp.png` — предсказанная cp против cp Stockfish.

Использование:
    uv run training/scripts/plot_b1_baseline.py \
        --run-dir training/runs/20261223-b1-arch-512x64-silu-s2 \
        --out-dir ~/Desktop
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.ticker import PercentFormatter  # noqa: E402

K_CP = 0.00368208
COLOR_TRAIN = "#35618f"
COLOR_VAL = "#d1603d"
COLOR_ACCENT = "#2b7a78"
COLOR_MUTED = "#8a8f98"


def _clean_axes(ax: plt.Axes) -> None:
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.grid(True, alpha=0.25, linestyle="--", linewidth=0.8)


def plot_loss(history: list[dict], manifest: dict, out_path: Path) -> None:
    epochs = [int(row["epoch"]) for row in history]
    train = [float(row["train/wdl_loss"]) for row in history]
    val = [float(row["val/wdl_loss"]) for row in history]
    best_row = min(history, key=lambda row: row["val/wdl_loss"])
    best_epoch = int(best_row["epoch"])
    best_val = float(best_row["val/wdl_loss"])
    final_val = val[-1]

    fig, ax = plt.subplots(figsize=(10, 6.2), dpi=160)
    ax.plot(epochs, train, color=COLOR_TRAIN, lw=2.2, marker="o", ms=4, label="train")
    ax.plot(
        epochs,
        val,
        color=COLOR_VAL,
        lw=2.2,
        marker="s",
        ms=4,
        label="val (dev)",
    )
    ax.scatter(
        [best_epoch],
        [best_val],
        s=80,
        color=COLOR_ACCENT,
        edgecolor="white",
        linewidth=1.2,
        zorder=5,
    )
    ax.annotate(
        f"лучший val: {best_val:.5f} (эпоха {best_epoch})",
        xy=(best_epoch, best_val),
        xytext=(best_epoch - 5.5, best_val - 0.012),
        fontsize=9.5,
        color="#1f3d3c",
        arrowprops={"arrowstyle": "-", "color": COLOR_ACCENT, "lw": 1.0},
    )
    ax.annotate(
        f"финал: {final_val:.5f}",
        xy=(epochs[-1], final_val),
        xytext=(epochs[-1] - 5.0, final_val + 0.013),
        fontsize=9.5,
        color="#7a3524",
        arrowprops={"arrowstyle": "-", "color": COLOR_VAL, "lw": 1.0},
    )
    ax.set_title(
        "B1: кривые обучения (512→64, SiLU)\n"
        f"WDL-BCE, 20 эпох, batch 512, Adam lr 1e-3, seed {manifest['seed']}",
        fontsize=13,
        pad=12,
    )
    ax.set_xlabel("Эпоха")
    ax.set_ylabel("WDL loss (BCE)")
    ax.set_xticks(epochs[::2])
    ax.set_xlim(0.5, epochs[-1] + 0.5)
    ax.legend(frameon=False)
    _clean_axes(ax)
    fig.tight_layout()
    fig.savefig(out_path, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def _calibration_bins(
    p: np.ndarray, y: np.ndarray, n_bins: int = 10
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, float]:
    quantiles = np.quantile(p, np.linspace(0.0, 1.0, n_bins + 1))
    quantiles[-1] += 1e-12
    counts = np.zeros(n_bins, dtype=int)
    mean_p = np.zeros(n_bins)
    mean_y = np.zeros(n_bins)
    edges = np.zeros(n_bins + 1)
    for i in range(n_bins):
        mask = (p >= quantiles[i]) & (p < quantiles[i + 1])
        counts[i] = int(mask.sum())
        mean_p[i] = float(p[mask].mean())
        mean_y[i] = float(y[mask].mean())
        edges[i] = float(quantiles[i])
    edges[-1] = float(quantiles[-1])
    ece = float(np.sum((counts / len(p)) * np.abs(mean_p - mean_y)))
    return counts, mean_p, mean_y, edges, ece


def plot_calibration(p: np.ndarray, y: np.ndarray, brier: float, out_path: Path) -> None:
    counts, mean_p, mean_y, edges, ece = _calibration_bins(p, y, n_bins=10)
    fig, (ax, ax_hist) = plt.subplots(
        2,
        1,
        figsize=(10, 8.2),
        dpi=160,
        sharex=True,
        gridspec_kw={"height_ratios": [3.4, 1.0], "hspace": 0.08},
    )
    ax.plot([0, 1], [0, 1], ls="--", lw=1.4, color=COLOR_MUTED, label="идеальная калибровка")
    ax.plot(
        mean_p,
        mean_y,
        color=COLOR_TRAIN,
        lw=2.4,
        marker="o",
        ms=7,
        markerfacecolor="white",
        markeredgewidth=1.8,
        label="B1 (10 равных по числу бинов)",
    )
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.set_aspect("equal", adjustable="box")
    ax.set_ylabel("Средняя цель Stockfish (WDL)")
    ax.set_title(
        "Калибровка предсказанной вероятности победы\n"
        f"val: {len(p):,} позиций; Brier = {brier:.5f}; ECE = {ece:.4f}".replace(",", " "),
        fontsize=13,
        pad=12,
    )
    ax.legend(frameon=False, loc="upper left")
    ax.text(
        0.98,
        0.04,
        "хвосты: сеть переуверена\n(предсказания слишком крайние)",
        transform=ax.transAxes,
        ha="right",
        va="bottom",
        fontsize=8.8,
        color="#555555",
        bbox={"boxstyle": "round,pad=0.35", "facecolor": "white", "edgecolor": "#d8d8d8"},
    )
    _clean_axes(ax)

    widths = np.diff(edges)
    centers = edges[:-1] + widths / 2
    ax_hist.bar(
        centers,
        counts,
        width=widths * 0.9,
        color=COLOR_VAL,
        alpha=0.8,
        edgecolor="white",
    )
    ax_hist.set_ylabel("Позиций")
    ax_hist.set_xlabel("Предсказанная вероятность победы")
    ax_hist.set_xlim(0, 1)
    ax_hist.yaxis.set_major_formatter(PercentFormatter(xmax=len(p), decimals=0))
    _clean_axes(ax_hist)
    fig.savefig(out_path, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def plot_pred_vs_cp(
    cp_true: np.ndarray, logit: np.ndarray, is_mate: np.ndarray, out_path: Path
) -> None:
    mask = ~is_mate
    x = cp_true[mask].astype(np.float64)
    y = np.clip(logit[mask].astype(np.float64) / K_CP, -1500.0, 1500.0)
    mae = float(np.abs(y - x).mean())
    corr = float(np.corrcoef(x, y)[0, 1])

    fig, ax = plt.subplots(figsize=(9.5, 8.2), dpi=160)
    hb = ax.hexbin(
        x,
        y,
        gridsize=64,
        bins="log",
        mincnt=1,
        cmap="viridis",
        linewidths=0.0,
        extent=(-1500, 1500, -1500, 1500),
    )
    ax.plot([-1500, 1500], [-1500, 1500], ls="--", lw=1.4, color="#f2f2f2", alpha=0.9)
    ax.set_xlim(-1500, 1500)
    ax.set_ylim(-1500, 1500)
    ax.set_aspect("equal", adjustable="box")
    ax.set_xlabel("Оценка Stockfish, cp")
    ax.set_ylabel("Предсказание сети, cp")
    n_nonmate = int(mask.sum())
    subtitle = (
        f"val, без матов: n = {n_nonmate:,}; MAE = {mae:.1f} cp; "
        f"r = {corr:.3f}; окно ±1500 cp"
    ).replace(",", " ")
    ax.set_title(
        "B1 (512→64, SiLU): предсказанная оценка против Stockfish\n" + subtitle,
        fontsize=12.5,
        pad=12,
    )
    cb = fig.colorbar(hb, ax=ax, shrink=0.82, pad=0.02)
    cb.set_label("log10(число позиций)")
    _clean_axes(ax)
    fig.tight_layout()
    fig.savefig(out_path, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description="Графики B1 baseline")
    parser.add_argument("--run-dir", required=True, type=Path)
    parser.add_argument("--out-dir", type=Path, default=Path("~/Desktop"))
    parser.add_argument("--prefix", default="pike-b1")
    args = parser.parse_args()

    run_dir = args.run_dir
    out_dir = args.out_dir.expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    history = json.loads((run_dir / "history.json").read_text(encoding="utf-8"))["history"]
    preds = np.load(run_dir / "val_predictions.npz")
    p = preds["p"].astype(np.float64)
    y = preds["y"].astype(np.float64)
    brier = float(np.mean((p - y) ** 2))

    loss_path = out_dir / f"{args.prefix}-loss-curves.png"
    cal_path = out_dir / f"{args.prefix}-calibration.png"
    cp_path = out_dir / f"{args.prefix}-pred-vs-sf-cp.png"
    plot_loss(history, manifest, loss_path)
    plot_calibration(p, y, brier, cal_path)
    plot_pred_vs_cp(preds["cp"], preds["logit"], preds["is_mate"].astype(bool), cp_path)
    for path in (loss_path, cal_path, cp_path):
        print(path)


if __name__ == "__main__":
    main()
