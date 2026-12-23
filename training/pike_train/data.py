"""Данные для B1 smoke: CSV FEN + оценка Stockfish из публичного Kaggle-датасета."""

from __future__ import annotations

import csv
import hashlib
import math
from pathlib import Path

import numpy as np

# Наклон логистики cp -> вероятность победы (та же константа, что у Lichess/Gigafish).
K_CP = 0.00368208
PIECE_PLANES = {"P": 0, "N": 1, "B": 2, "R": 3, "Q": 4, "K": 5}
INPUT_SIZE = 12 * 64


class NoFenError(ValueError):
    """Строка CSV без пригодного FEN."""


def sha256_file(path: str | Path) -> str:
    """sha256 файла потоково (файлы данных бывают большими)."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def resolve_data_file(dataset_ref: str, filename: str, repo_root: Path) -> Path:
    """Найти файл датасета: сначала в /kaggle/input/<slug>, затем в локальном кэше datasets/."""
    slug = dataset_ref.split("/", 1)[1]
    candidates = [
        Path("/kaggle/input") / slug / filename,
        repo_root / "datasets" / slug / filename,
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        f"файл данных не найден: {filename}; искали в: " + ", ".join(str(c) for c in candidates)
    )


def fen_to_input(fen: str) -> np.ndarray:
    """FEN -> плоский one-hot 12x64 (свои фигуры, затем чужие; доска со стороны хода).

    Плоскости: 0..5 — свои P,N,B,R,Q,K; 6..11 — чужие. Квадраты нумеруются
    как a1=0..h8=63; для чёрных доска разворачивается по вертикали (sq ^ 56).
    """
    parts = fen.split()
    if len(parts) < 2:
        raise NoFenError(f"неполный FEN: {fen!r}")
    board, side = parts[0], parts[1]
    if side not in ("w", "b"):
        raise NoFenError(f"неверная сторона хода в FEN: {fen!r}")
    x = np.zeros(INPUT_SIZE, dtype=np.float32)
    rank = 7
    file = 0
    for ch in board:
        if ch == "/":
            rank -= 1
            file = 0
        elif ch.isdigit():
            file += int(ch)
        else:
            plane = PIECE_PLANES[ch.upper()]
            white_piece = ch.isupper()
            own = (side == "w") == white_piece
            if not own:
                plane += 6
            sq = rank * 8 + file
            if side == "b":
                sq ^= 56
            x[plane * 64 + sq] = 1.0
            file += 1
    return x


def parse_eval(raw: str) -> tuple[float, int | None]:
    """Строка оценки -> (цель WDL от лица стороны хода, cp или None для мата)."""
    raw = raw.strip()
    if raw.upper().startswith("M"):
        return (1.0 if int(raw[1:]) > 0 else 0.0), None
    cp = int(raw)
    return 1.0 / (1.0 + math.exp(-K_CP * cp)), cp


def position_key(fen: str) -> str:
    """Ключ позиции: первые 4 поля FEN (без счётчиков ходов)."""
    parts = fen.split()
    if len(parts) < 4:
        raise NoFenError(f"неполный FEN: {fen!r}")
    return " ".join(parts[:4])


def split_indices(n: int, val_fraction: float, seed: int) -> tuple[np.ndarray, np.ndarray]:
    """Детерминированное разбиение индексов на train и val."""
    rng = np.random.default_rng(seed)
    perm = rng.permutation(n)
    n_val = max(1, int(round(n * val_fraction)))
    return perm[n_val:], perm[:n_val]


def split_group_indices(
    keys: np.ndarray, val_fraction: float, seed: int
) -> tuple[np.ndarray, np.ndarray]:
    """Разбиение по группам-позициям: все строки одной позиции попадают в одну часть."""
    unique = np.unique(keys)
    rng = np.random.default_rng(seed)
    perm = rng.permutation(len(unique))
    n_val = max(1, int(round(len(unique) * val_fraction)))
    val_keys = set(unique[perm[:n_val]].tolist())
    is_val = np.fromiter((k in val_keys for k in keys), dtype=bool, count=len(keys))
    return np.flatnonzero(~is_val), np.flatnonzero(is_val)


def load_fen_eval_csv(
    path: str | Path,
    max_positions: int | None = None,
    dedup: bool = False,
) -> dict[str, np.ndarray]:
    """Прочитать CSV с колонками fen и evaluation в массивы для обучения.

    При dedup=True строки с одинаковым ключом position_key агрегируются в одну
    позицию: для нон-матов усредняются cp и вероятность победы, для матов —
    вероятность и признак мата (по большинству строк группы).
    """
    if dedup:
        return _load_fen_eval_csv_dedup(path, max_positions)

    xs: list[np.ndarray] = []
    ys: list[float] = []
    cps: list[int] = []
    is_mate: list[bool] = []
    keys: list[str] = []
    with Path(path).open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fields = reader.fieldnames or []
        if "fen" not in fields or "evaluation" not in fields:
            raise ValueError(f"CSV {path}: нужны колонки fen и evaluation")
        for row in reader:
            if max_positions is not None and len(ys) >= max_positions:
                break
            try:
                fen = row["fen"]
                key = position_key(fen)
                x = fen_to_input(fen)
                y, cp = parse_eval(row["evaluation"])
            except (KeyError, ValueError, NoFenError):
                continue
            xs.append(x)
            ys.append(y)
            cps.append(0 if cp is None else cp)
            is_mate.append(cp is None)
            keys.append(key)
    if not ys:
        raise ValueError(f"CSV {path}: не прочитано ни одной позиции")
    return {
        "x": np.stack(xs),
        "y": np.asarray(ys, dtype=np.float32),
        "cp": np.asarray(cps, dtype=np.int32),
        "is_mate": np.asarray(is_mate, dtype=bool),
        "keys": np.asarray(keys, dtype=object),
    }


def _load_fen_eval_csv_dedup(path: str | Path, max_positions: int | None) -> dict[str, np.ndarray]:
    """Загрузка CSV с агрегацией строк по ключу позиции (см. load_fen_eval_csv)."""
    # key -> [sum_y, count, sum_cp_nonmate, count_nonmate, sum_y_mate, count_mate]
    groups: dict[str, list[float | int]] = {}
    with Path(path).open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fields = reader.fieldnames or []
        if "fen" not in fields or "evaluation" not in fields:
            raise ValueError(f"CSV {path}: нужны колонки fen и evaluation")
        for row in reader:
            if max_positions is not None and len(groups) >= max_positions:
                break
            try:
                fen = row["fen"]
                key = position_key(fen)
                y, cp = parse_eval(row["evaluation"])
            except (KeyError, ValueError, NoFenError):
                continue
            if key not in groups:
                groups[key] = [0.0, 0, 0.0, 0, 0.0, 0]
            g = groups[key]
            g[0] = float(g[0]) + y
            g[1] = int(g[1]) + 1
            if cp is None:
                g[4] = float(g[4]) + y
                g[5] = int(g[5]) + 1
            else:
                g[2] = float(g[2]) + cp
                g[3] = int(g[3]) + 1

    if not groups:
        raise ValueError(f"CSV {path}: не прочитано ни одной позиции")

    xs: list[np.ndarray] = []
    ys: list[float] = []
    cps: list[int] = []
    is_mate: list[bool] = []
    keys: list[str] = []
    for key, g in groups.items():
        n_cp = int(g[3])
        n_mate = int(g[5])
        mate = n_mate > n_cp  # при равенстве считаем позицию не матовой
        if mate:
            y = float(g[4]) / n_mate
            cp = 0
        else:
            y = (float(g[0]) - float(g[4])) / n_cp
            cp = int(round(float(g[2]) / n_cp))
        # key содержит доску и сторону хода; fen_to_input читает первые два поля.
        xs.append(fen_to_input(key))
        ys.append(y)
        cps.append(cp)
        is_mate.append(mate)
        keys.append(key)
    return {
        "x": np.stack(xs),
        "y": np.asarray(ys, dtype=np.float32),
        "cp": np.asarray(cps, dtype=np.int32),
        "is_mate": np.asarray(is_mate, dtype=bool),
        "keys": np.asarray(keys, dtype=object),
    }
