"""Точка входа: один запуск обучения (локально или в Kaggle kernel)."""

from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
import time
import traceback
from pathlib import Path

import numpy as np
import torch

from .config import load_config
from .data import load_fen_eval_csv, resolve_data_file, sha256_file
from .record import SCHEMA, write_manifest
from .train import pick_device, train_and_eval

KAGGLE_INPUT = Path("/kaggle/input")
KAGGLE_CODE = KAGGLE_INPUT / "pike-code"
KAGGLE_WORKING = Path("/kaggle/working")


def _code_root() -> Path:
    """Каталог снимка кода: /kaggle/input/pike-code на Kaggle, training/ локально."""
    if KAGGLE_CODE.is_dir():
        return KAGGLE_CODE
    return Path(__file__).resolve().parents[1]


def _repo_root() -> Path:
    if KAGGLE_CODE.is_dir():
        return Path("/")
    return Path(__file__).resolve().parents[2]


def _local_git_commit(repo_root: Path) -> str:
    """Commit локального дерева; с суффиксом -dirty, если есть незакоммиченные изменения."""
    try:
        sha = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "-C", str(repo_root), "status", "--porcelain"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown-local"
    return f"{sha}-dirty" if dirty else sha


def _env_block(device: str) -> dict:
    env = {"python": platform.python_version(), "torch": torch.__version__, "device": device}
    if torch.cuda.is_available():
        env["gpu"] = torch.cuda.get_device_name(0)
    return env


def _failed_manifest(
    run_id: str,
    commit: str,
    backend: str,
    kernel_slug: str | None,
    seed: int,
    dataset: dict,
    error: str,
) -> dict:
    manifest = {
        "schema": SCHEMA,
        "id": run_id,
        "status": "failed",
        "error": error,
        "git_commit": commit,
        "config": f"training/configs/{run_id}.toml",
        "dataset": dataset,
        "env": _env_block("unknown"),
        "backend": backend,
        "seed": seed,
        "metrics": {},
        "artifacts": [],
    }
    if kernel_slug:
        manifest["kernel"] = kernel_slug
    return manifest


def main(
    run_id: str | None = None,
    expected_commit: str | None = None,
    kernel_slug: str | None = None,
    config: str | Path | None = None,
    out_dir: str | Path | None = None,
) -> dict:
    """Выполнить один запуск и вернуть манифест; при ошибке пишет failed-манифест."""
    start = time.time()
    on_kaggle = KAGGLE_INPUT.is_dir()
    code_root = _code_root()
    rid = run_id or "unknown"
    commit = expected_commit or "unknown"
    backend = "kaggle" if on_kaggle else "local"
    seed = 0
    dataset: dict = {"train": {"name": "unknown", "sha256": ""}, "val": {"name": "unknown", "sha256": ""}}
    if out_dir is None:
        out_dir = (KAGGLE_WORKING if on_kaggle else Path("training/runs") / rid / "local_output")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / "manifest.json"

    try:
        if config is None:
            config = (code_root / "run.toml") if on_kaggle else (Path("training/configs") / f"{rid}.toml")
        config_path = Path(config)
        cfg = load_config(config_path)
        rid = cfg["id"]
        if run_id is not None and rid != run_id:
            raise ValueError(f"id в конфиге {rid!r} не совпадает с ожидаемым {run_id!r}")
        seed = int(cfg["optim"]["seed"])

        version_file = code_root / "VERSION"
        if expected_commit is not None and version_file.is_file():
            actual = version_file.read_text(encoding="utf-8").strip()
            if actual != expected_commit:
                raise RuntimeError(f"VERSION={actual} не совпадает с ожидаемым commit={expected_commit}")
        elif expected_commit is None:
            commit = "unknown-local"
            if version_file.is_file():
                commit = version_file.read_text(encoding="utf-8").strip()
            else:
                commit = _local_git_commit(_repo_root())

        data_cfg = cfg["data"]
        train_file = resolve_data_file(data_cfg["train_dataset"], data_cfg["train_file"], _repo_root())
        train_sha = sha256_file(train_file)
        dataset = {
            "train": {"name": data_cfg["train"], "sha256": train_sha},
            # для smoke val — срез train-файла, поэтому sha тот же; в notes это оговорено
            "val": {"name": data_cfg["val"], "sha256": train_sha},
        }
        raw = load_fen_eval_csv(
            train_file,
            data_cfg.get("max_positions"),
            dedup=bool(data_cfg.get("dedup", False)),
        )
        print(
            f"данные: {len(raw['y'])} позиций"
            + (" (dedup)" if data_cfg.get("dedup", False) else "")
        )
        device = pick_device()
        result = train_and_eval(raw, cfg, device, log=print)

        history_path = out_dir / "history.json"
        history_payload = {
            "id": rid,
            "n_positions": len(raw["y"]),
            "n_train": len(result["train_idx"]),
            "n_val": len(result["val_idx"]),
            "history": result["history"],
        }
        history_path.write_text(
            json.dumps(history_payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        predictions_path = out_dir / "val_predictions.npz"
        np.savez(predictions_path, **result["val_predictions"])

        model_path = out_dir / f"{rid}.pt"
        torch.save(result["model"].state_dict(), model_path)
        device_str = f"{device.type}:{device.index}" if device.index is not None else device.type
        manifest = {
            "schema": SCHEMA,
            "id": rid,
            "status": "ok",
            "git_commit": commit,
            "config": f"training/configs/{rid}.toml",
            "dataset": dataset,
            "env": _env_block(device_str),
            "backend": backend,
            "seed": seed,
            "metrics": result["metrics"],
            "artifacts": [{"name": rid, "sha256": sha256_file(model_path)}],
            "duration_s": round(time.time() - start, 1),
            "notes": cfg.get("notes", ""),
        }
        if kernel_slug:
            manifest["kernel"] = kernel_slug
        write_manifest(manifest_path, manifest)
        print(f"манифест: {manifest_path}")
        return manifest
    except Exception as exc:
        traceback.print_exc()
        error = f"{type(exc).__name__}: {exc}"
        failed = _failed_manifest(rid, commit, backend, kernel_slug, seed, dataset, error)
        try:
            write_manifest(manifest_path, failed)
            print(f"failed-манифест: {manifest_path}")
        except Exception as write_exc:
            print(f"не удалось записать failed-манифест: {write_exc}", file=sys.stderr)
        raise


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="pike_train.cli", description="Один запуск обучения Pike")
    parser.add_argument("--config", help="путь к TOML-конфигу")
    parser.add_argument("--run-id", help="ожидаемый id запуска")
    parser.add_argument("--out-dir", help="куда писать manifest.json и веса")
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = _parse_args(sys.argv[1:])
    main(run_id=args.run_id, config=args.config, out_dir=args.out_dir)
