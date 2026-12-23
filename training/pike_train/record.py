"""Запись манифеста запуска (training/SPEC.md §3)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SCHEMA = 1
REQUIRED_FIELDS = (
    "schema",
    "id",
    "status",
    "git_commit",
    "config",
    "dataset",
    "env",
    "backend",
    "seed",
    "metrics",
    "artifacts",
)


def write_manifest(path: str | Path, manifest: dict[str, Any]) -> Path:
    """Проверить обязательные поля и записать манифест в JSON."""
    missing = [key for key in REQUIRED_FIELDS if key not in manifest]
    if missing:
        raise ValueError(f"манифест: не хватает полей {missing}")
    if manifest["schema"] != SCHEMA:
        raise ValueError(f"манифест: schema должна быть {SCHEMA}")
    if manifest["status"] not in ("ok", "failed"):
        raise ValueError(f"манифест: status={manifest['status']!r} недопустим")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path
