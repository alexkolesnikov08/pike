#!/usr/bin/env python3
"""Локальный оркестратор одного запуска Pike на Kaggle (один запуск = один kernel).

Шаги:
  1. проверить чистое git-дерево и взять commit;
  2. собрать снимок кода (pike_train.zip + run.toml + VERSION) и обновить
     приватный датасет <owner>/pike-code;
  3. сгенерировать kernel.py и kernel-metadata.json для запуска <id>;
  4. `kaggle kernels push`, дождаться завершения, забрать output и логи;
  5. положить манифест в training/runs/<id>/manifest.json и напечатать его.

Использование:
    python3 training/scripts/kaggle_run.py training/configs/<id>.toml
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import time
import tomllib
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TRAINING_DIR = REPO_ROOT / "training"
RUNS_DIR = TRAINING_DIR / "runs"
CODE_DATASET_SLUG = "pike-code"
ACCELERATOR = "NvidiaTeslaT4"
KERNEL_TIMEOUT_S = 3600
POLL_INTERVAL_S = 15
WAIT_TIMEOUT_S = 7200

KERNEL_TEMPLATE = '''"""Сгенерировано training/scripts/kaggle_run.py; вручную не редактировать."""

import sys

sys.path.insert(0, "/kaggle/input/pike-code/pike_train.zip")

from pike_train.cli import main

if __name__ == "__main__":
    main(
        run_id={run_id!r},
        expected_commit={commit!r},
        kernel_slug={slug!r},
    )
'''


def run_cmd(args: list[str], *, check: bool = True, capture: bool = False) -> subprocess.CompletedProcess:
    print("+", " ".join(str(a) for a in args), flush=True)
    if capture:
        return subprocess.run([str(a) for a in args], text=True, capture_output=True, check=False)
    result = subprocess.run([str(a) for a in args], text=True, check=False)
    if check and result.returncode != 0:
        raise SystemExit(f"команда завершилась с кодом {result.returncode}: {' '.join(str(a) for a in args)}")
    return result


def kaggle_cmd(*args: str, check: bool = True, capture: bool = False) -> subprocess.CompletedProcess:
    exe = shutil.which("kaggle") or str(Path.home() / ".local" / "bin" / "kaggle")
    return run_cmd([exe, *args], check=check, capture=capture)


def kaggle_username() -> str:
    result = kaggle_cmd("config", "view", capture=True)
    match = re.search(r"^\s*-?\s*username:\s*(\S+)\s*$", result.stdout, re.MULTILINE)
    if not match:
        raise SystemExit("не удалось определить username из `kaggle config view`")
    return match.group(1)


def git_commit_clean() -> str:
    status = run_cmd(["git", "-C", str(REPO_ROOT), "status", "--porcelain"], capture=True)
    if status.stdout.strip():
        raise SystemExit("рабочее дерево грязное; закоммить код и конфиг перед запуском:\n" + status.stdout)
    result = run_cmd(["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"], capture=True)
    return result.stdout.strip()


def wait_dataset_ready(dataset_id: str) -> None:
    deadline = time.time() + 600
    while time.time() < deadline:
        result = kaggle_cmd("datasets", "status", dataset_id, capture=True, check=False)
        out = (result.stdout + result.stderr).strip()
        if result.returncode == 0 and "ready" in out.lower():
            return
        print(f"датасет {dataset_id}: {out or 'нет статуса'}", flush=True)
        time.sleep(5)
    raise SystemExit(f"датасет {dataset_id} не стал ready за 600 с")


def build_code_dataset(cfg: dict, commit: str, owner: str, run_dir: Path) -> None:
    """Собрать снимок кода и создать/обновить приватный датасет <owner>/pike-code."""
    staging = run_dir / "code_dataset"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)

    package_dir = TRAINING_DIR / "pike_train"
    files = sorted(
        p
        for p in package_dir.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"
    )
    with zipfile.ZipFile(staging / "pike_train.zip", "w", zipfile.ZIP_DEFLATED) as zf:
        for path in files:
            info = zipfile.ZipInfo(path.relative_to(TRAINING_DIR).as_posix(), date_time=(2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, path.read_bytes())

    shutil.copyfile(TRAINING_DIR / "configs" / f"{cfg['id']}.toml", staging / "run.toml")
    (staging / "VERSION").write_text(commit + "\n", encoding="utf-8")

    dataset_id = f"{owner}/{CODE_DATASET_SLUG}"
    meta = {
        "title": "pike training code",
        "id": dataset_id,
        "licenses": [{"name": "CC0-1.0"}],
        "description": (
            "Приватный снимок кода Pike (training/) для запусков на Kaggle. "
            "Источник правды — git-репозиторий; в датасете лежат pike_train.zip, "
            "run.toml и VERSION (commit). Код проекта — GPL-3.0-or-later."
        ),
    }
    (staging / "dataset-metadata.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    probe = kaggle_cmd("datasets", "files", dataset_id, "-q", capture=True, check=False)
    if probe.returncode == 0:
        kaggle_cmd("datasets", "version", "-p", str(staging), "-m", f"commit {commit[:12]}", "-q")
    else:
        kaggle_cmd("datasets", "create", "-p", str(staging), "-q")
    wait_dataset_ready(dataset_id)


def build_kernel_dir(cfg: dict, commit: str, owner: str, run_dir: Path) -> tuple[Path, str]:
    run_id = cfg["id"]
    slug = f"{owner}/pike-{run_id}"
    kernel_dir = run_dir / "kernel"
    if kernel_dir.exists():
        shutil.rmtree(kernel_dir)
    kernel_dir.mkdir(parents=True)

    (kernel_dir / "kernel.py").write_text(
        KERNEL_TEMPLATE.format(run_id=run_id, commit=commit, slug=slug), encoding="utf-8"
    )
    sources = [f"{owner}/{CODE_DATASET_SLUG}"]
    for key in ("train_dataset", "val_dataset"):
        ref = cfg["data"].get(key)
        if ref and ref not in sources:
            sources.append(ref)
    meta = {
        "id": slug,
        "title": f"pike {run_id}",
        "code_file": "kernel.py",
        "language": "python",
        "kernel_type": "script",
        "is_private": True,
        "enable_gpu": True,
        "enable_internet": False,
        "dataset_sources": sources,
        "competition_sources": [],
        "kernel_sources": [],
        "model_sources": [],
    }
    (kernel_dir / "kernel-metadata.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return kernel_dir, slug


def wait_kernel(slug: str) -> str:
    deadline = time.time() + WAIT_TIMEOUT_S
    last_status = None
    while time.time() < deadline:
        result = kaggle_cmd("kernels", "status", slug, capture=True, check=False)
        out = (result.stdout + result.stderr).strip()
        match = re.search(r'has status "([^"]+)"', out)
        status = match.group(1).strip().lower() if match else out.lower()
        if status != last_status:
            print(f"статус kernel: {status}", flush=True)
            if "failure message" in out.lower():
                print(out, flush=True)
            last_status = status
        if "complete" in status:
            return status
        if "error" in status or "cancel" in status or "fail" in status:
            return status
        time.sleep(POLL_INTERVAL_S)
    raise SystemExit("таймаут ожидания kernel")


def fetch_result(slug: str, run_dir: Path) -> Path:
    out_dir = run_dir / "output"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    kaggle_cmd("kernels", "output", slug, "-p", str(out_dir), "-o", "-q", check=False)
    logs = kaggle_cmd("kernels", "logs", slug, capture=True, check=False)
    (run_dir / "kaggle.log").write_text(logs.stdout + logs.stderr, encoding="utf-8")
    return out_dir


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        raise SystemExit("использование: kaggle_run.py training/configs/<id>.toml")
    cfg_path = Path(argv[0])
    if not cfg_path.is_absolute():
        cfg_path = (Path.cwd() / cfg_path).resolve()
    with cfg_path.open("rb") as f:
        cfg = tomllib.load(f)
    if cfg.get("backend", {}).get("kind") != "kaggle":
        raise SystemExit("конфиг не для backend.kind = \"kaggle\"")
    run_id = cfg["id"]

    run_dir = RUNS_DIR / run_id
    if (TRAINING_DIR / "results" / run_id).exists():
        raise SystemExit(f"id {run_id} уже опубликован в results/; id не переиспользуется")

    commit = git_commit_clean()
    owner = kaggle_username()
    print(f"запуск {run_id}: commit {commit}, owner {owner}", flush=True)
    run_dir.mkdir(parents=True, exist_ok=True)

    build_code_dataset(cfg, commit, owner, run_dir)
    kernel_dir, slug = build_kernel_dir(cfg, commit, owner, run_dir)
    kaggle_cmd(
        "kernels",
        "push",
        "-p",
        str(kernel_dir),
        "--accelerator",
        ACCELERATOR,
        "-t",
        str(KERNEL_TIMEOUT_S),
    )
    status = wait_kernel(slug)
    out_dir = fetch_result(slug, run_dir)
    print(f"статус kernel: {status}", flush=True)

    manifest_src = out_dir / "manifest.json"
    if not manifest_src.is_file():
        raise SystemExit(f"в output нет manifest.json; смотри {run_dir / 'kaggle.log'}")
    local_manifest = run_dir / "manifest.json"
    shutil.copyfile(manifest_src, local_manifest)
    manifest = json.loads(local_manifest.read_text(encoding="utf-8"))
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    if manifest.get("status") != "ok":
        raise SystemExit(f"запуск зафиксирован как {manifest.get('status')}: {manifest.get('error')}")
    print(f"\nготово: {local_manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
