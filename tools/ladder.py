#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Пул ladder-v1: калибровка якорей и гаунтлет Pike через Ordo.

anchors.csv (по умолчанию bench/ladder-v1/anchors.csv):
  name,cmd,args,options,declared_elo,reference,note

- declared_elo — фиксированный рейтинг якоря в шкале ladder-v1 (TSCP_D4 = 1600).
- reference=1 — референс дрейфа (например, PikeP2): в run он играет с теми же
  фиксированными якорями, но его рейтинг Ordo оценивает свободно; выход за 95%
  CI относительно declared_elo означает дрейф пула.
- options — строка опций fastchess через пробел: depth=1 option.Hash=16 ...

Калибровка якорей (один раз, результаты вписываются в declared_elo):
    python3 tools/ladder.py calibrate --pairs 20 --write-csv

Гаунтлет текущей сборки:
    python3 tools/ladder.py run --engine-cmd ./build/pike --engine-name PikeP3 \\
        --pairs 100
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import math
import os
import re
import shlex
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import measure  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ANCHORS = REPO_ROOT / "bench/ladder-v1/anchors.csv"
DEFAULT_ORDO = REPO_ROOT / "bench/tools/ordo-src/ordo"
CSV_FIELDS = ["name", "cmd", "args", "options", "declared_elo", "reference", "note"]
# Ordo печатает рейтинг с одним десятичным знаком, поэтому совпадение
# фиксированного якоря с declared_elo допускает ошибку округления 0.05;
# запас 0.01 — на представление числа. Реальный вывод даёт точные значения
# (2136.0/1325.6/... при тех же declared), сдвиг шкалы этим допуском не
# маскируется.
ANCHOR_RATING_TOLERANCE = 0.06
# Верхняя граница PLAYED из ordo.csv: 2**31-1 (INT_MAX). Дальше по коду
# PLAYED участвует в float-арифметике (100*POINTS/PLAYED, сравнение с
# POINTS, sum(PLAYED)/2); int больше ~1.8e308 там бросает OverflowError
# («int too large to convert to float») вместо ValueError. Предел INT_MAX
# заведомо безопасен для float и недостижим для реального вывода Ordo.
_ORDO_PLAYED_MAX = 2**31 - 1


def _safe_float(value: Any) -> float | None:
    """Конечный float из int/float; None для bool/нечисла/огромного int.

    ``float(10**400)`` бросает OverflowError вместо inf, поэтому голая
    проверка конечности роняла fail-closed проверки исключением.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        numeric = float(value)
    except (OverflowError, TypeError, ValueError):
        return None
    return numeric if math.isfinite(numeric) else None


def _engine_args_str(value: Any) -> str:
    """--engine-args из программного Namespace: только str, иначе ValueError."""
    if not isinstance(value, str):
        raise ValueError(f"--engine-args должен быть строкой, получено {value!r}")
    return value


def _validate_fixed_anchor_ratings(
    ratings: dict[str, dict[str, Any]],
    fixed: list[tuple[str, float]],
    *,
    check_error: bool = True,
) -> None:
    """Fail-closed: Ordo обязан вернуть фиксированным якорям их declared_elo.

    Без этой проверки loose-anchors (σ=0.01 в cmd_run) или single-anchor
    база (cmd_calibrate) со сдвинутой шкалой молча проходили с rc=0:
    цель получала рейтинг в чужой шкале. Несовпадение сверх допуска,
    неконечный рейтинг, а при check_error — также отсутствующая/
    неконечная/отрицательная ошибка Ordo — RuntimeError с именем якоря,
    declared и измеренным значением, до записи result/report.
    """
    problems: list[str] = []
    for name, declared in fixed:
        info = ratings.get(name) or {}
        rating = info.get("rating")
        error = info.get("error")
        rating_value = _safe_float(rating)
        declared_value = _safe_float(declared)
        error_value = _safe_float(error)
        if rating_value is None or declared_value is None:
            problems.append(
                f"{name}: declared_elo={declared!r}, Ordo rating={rating!r} не конечен"
            )
            continue
        if check_error and (error_value is None or error_value < 0):
            problems.append(
                f"{name}: declared_elo={declared!r}, Ordo rating={rating!r}, "
                f"error={error!r} не конечна или отрицательна"
            )
            continue
        if abs(rating_value - declared_value) > ANCHOR_RATING_TOLERANCE:
            problems.append(
                f"{name}: declared_elo={declared!r}, Ordo rating={rating!r} "
                f"(допуск {ANCHOR_RATING_TOLERANCE})"
            )
    if problems:
        raise RuntimeError(
            "Ordo рейтинг фиксированного якоря не совпал с declared_elo: "
            + "; ".join(problems)
        )


_MATCH_DIR_MAX_BYTES = 180
_MATCH_DIR_HASH_LEN = 16
_SIMPLE_COMPONENT_RE = re.compile(r"[A-Za-z0-9_.-]+")


def _names_hash(names: tuple[str, ...], domain: str = "") -> str:
    """Однозначный хэш пары/одного имени: длина в байтах + байты каждого имени.

    ``domain`` разделяет пространства хэшей одиночного имени и пары
    (payload начинается с домена), поэтому plain/slug-пространства
    одиночного имени не пересекаются с парным по построению хэша.
    """
    payload = domain.encode("utf-8") + b"\x00" + b"".join(
        str(len(name.encode("utf-8"))).encode("ascii") + b":" + name.encode("utf-8")
        for name in names
    )
    return hashlib.sha256(payload).hexdigest()[:_MATCH_DIR_HASH_LEN]


def _is_simple_component(name: str) -> bool:
    return (
        isinstance(name, str)
        and _SIMPLE_COMPONENT_RE.fullmatch(name) is not None
        and name not in {".", ".."}
    )


def _slug_component(name: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", name)
    if slug in {"", ".", ".."}:
        slug = "x"
    return slug


def _with_hash_suffix(slug: str, digest: str) -> str:
    suffix = f"-{digest}"
    max_slug = _MATCH_DIR_MAX_BYTES - len(suffix)
    truncated = slug[:max_slug] or "x"
    return f"{truncated}{suffix}"


def _safe_match_dir_name(name: str) -> str:
    """Одно безопасное имя компонента пути для каталога матча.

    Всегда ``slug-<hash16>`` от однозначного кодирования исходного имени
    (длина в байтах + байты, домен ``single``): даже простое имя получает
    хэш-суффикс, поэтому отображение строго инъективно (``A/B`` и ``A_B``,
    ``A B`` — разные каталоги) и не пересекается с парным пространством
    ``_match_dir_name``. Slug обрезан по ``_MATCH_DIR_MAX_BYTES``, поэтому
    имя длиннее ~255 байт не падает с ENAMETOOLONG. Результат — ASCII,
    не длиннее ``_MATCH_DIR_MAX_BYTES`` байт, никогда не ``.``/``..`` и
    не содержит ``/``/``\\``.
    """
    return _with_hash_suffix(
        _slug_component(name), _names_hash((name,), domain="single")
    )


def _match_dir_name(a_name: str, b_name: str) -> str:
    """Инъективное безопасное имя каталога матча для пары имён.

    Всегда человекочитаемый slug ``A-vs-B`` плюс суффикс-хэш
    (16 hex) от однозначного кодирования пары (длина в байтах + байты
    каждого имени, домен ``pair``). Хэш добавляется даже для простых
    имён, поэтому стык с разделителем ``-vs-`` не даёт коллизий:
    пары ``(A-vs, B)`` и ``(A, vs-B)`` (обе давали бы ``A-vs-vs-B``),
    ``(A_B, C-<hash пары A/B,C>)`` и ``(A/B, C)`` получают разные
    каталоги, а длинные имена обрезаются только по slug. Результат —
    ASCII, не длиннее ``_MATCH_DIR_MAX_BYTES`` байт, никогда не
    ``.``/``..`` и не содержит ``/``/``\\``.
    """
    slug = f"{_slug_component(a_name)}-vs-{_slug_component(b_name)}"
    return _with_hash_suffix(slug, _names_hash((a_name, b_name), domain="pair"))


# Строгий ASCII-разбор declared_elo: каноническое десятичное число без
# подчёркиваний (``1_600``), экспоненты (``1e3``), не-ASCII цифр
# (``١٦٠٠`` — ``float()`` их принимает), знака «плюс», хвостовой точки
# (``1600.``), ``.5``/``,5`` и ведущих нулей (``01600``, ``00``).
# Минус допустим: Elo формально может быть отрицательным. ``0``/``0.5``
# допустимы. Длина ограничена: у рейтинга не бывает десятков знаков.
_DECLARED_ELO_RE = re.compile(r"^-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?$")
_DECLARED_ELO_MAX_LEN = 64


def _parse_declared_elo(token: str) -> float:
    """Строгий конечный разбор declared_elo; ValueError при неканоне."""
    if (
        not token.isascii()
        or len(token) > _DECLARED_ELO_MAX_LEN
        or _DECLARED_ELO_RE.fullmatch(token) is None
    ):
        raise ValueError(f"не число: {token!r}")
    value = float(token)
    if not math.isfinite(value):
        raise ValueError(f"должно быть конечным числом: {token!r}")
    return value


def _engine_opt_list(value: Any) -> list[Any]:
    """--engine-opt: None → [], list/tuple → list, иначе ValueError.

    ``list(args.engine_opt or [])`` превращал строку ``"option.Hash=16"``
    в список символов и число — в TypeError уже после создания work_dir.
    """
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    raise ValueError(
        f"--engine-opt должен быть списком строк, получено {value!r}"
    )


def _require_positive_int(value: Any, option: str) -> int:
    """Строгий ``int >= 1`` для программных аргументов (не ``bool``).

    ``--pairs``/``--simulations`` из CLI всегда ``int``, но программный
    Namespace может дать ``"10"``/``True``/``10.0`` — раньше это давало
    TypeError или уходило в argv Ordo/матчей. Здесь — ValueError до
    любых каталогов и матчей.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{option} должен быть целым >= 1, получено {value!r}")
    return value


def _require_path_arg(value: Any, what: str) -> Path:
    """Путь из программного Namespace: str/bytes/os.PathLike, иначе ValueError.

    ``Path(None)``/``Path(123)`` и кастомный PathLike с bytes-``__fspath__``
    бросают необработанный TypeError, который main() не ловит; здесь —
    понятный ValueError с именем опции. Нормализуем через
    ``os.fsdecode(os.fspath(...))`` (str/bytes/PathLike, включая
    bytes-``__fspath__``); невалидные значения (``__fspath__`` вернул
    не str/bytes, None/int/bool, пустой путь) — ValueError.
    """
    if isinstance(value, bool) or not isinstance(value, (str, bytes, os.PathLike)):
        raise ValueError(f"{what}: ожидается путь (строка), получено {value!r}")
    try:
        raw = os.fspath(value)
    except (TypeError, ValueError, OSError) as exc:
        raise ValueError(
            f"{what}: ожидается путь (строка), получено {value!r}"
        ) from exc
    if not isinstance(raw, (str, bytes)):
        raise ValueError(f"{what}: ожидается путь (строка), получено {value!r}")
    try:
        text = os.fsdecode(raw)
    except (TypeError, ValueError, OSError) as exc:
        raise ValueError(
            f"{what}: ожидается путь (строка), получено {value!r}"
        ) from exc
    if text == "":
        raise ValueError(f"{what}: путь не должен быть пустым, получено {value!r}")
    return Path(text)


def _work_dir_arg(value: Any, default: Path) -> Path:
    """--work-dir: None/пустая строка — дефолт; нестроковое иное — ValueError."""
    if value is None or (isinstance(value, str) and value == ""):
        return default
    return _require_path_arg(value, "--work-dir").resolve()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _require_external_tools(fastchess: Path, ordo: Path) -> None:
    """Предпроверка внешних бинарей до каталога/манифеста/матчей.

    Иначе несуществующий --ordo/--fastchess обнаруживался только после
    всех матчей (в run_ordo или при первом запуске fastchess).
    """
    if not fastchess.is_file():
        raise FileNotFoundError(f"fastchess не найден: {fastchess}")
    if not os.access(fastchess, os.X_OK):
        raise PermissionError(f"fastchess не исполняемый: {fastchess}")
    if not ordo.is_file():
        raise FileNotFoundError(f"Ordo не найден: {ordo}")
    if not os.access(ordo, os.X_OK):
        raise PermissionError(f"Ordo не исполняемый: {ordo}")


def read_anchors(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(f"anchors.csv не найден: {path}")
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        # utf-8-sig снимает BOM только в самом начале файла. При склейке
        # двух anchors.csv вторая часть начинается с BOM в начале своей
        # первой строки: без снятия он попадал в имя якоря. Снимаем
        # ведущие BOM-символы в начале каждой физической строки до
        # CSV-разбора (BOM внутри значений не трогаем).
        reader = csv.DictReader(line.lstrip("\ufeff") for line in handle)
        if reader.fieldnames != CSV_FIELDS:
            raise ValueError(f"ожидались колонки {CSV_FIELDS}, получено {reader.fieldnames}")
        for line_no, raw in enumerate(reader, start=2):
            # Строго по числу колонок: DictReader для недостающих полей
            # отдаёт None (раньше молча превращался в ""), а лишние поля
            # складывает под ключом None. Обрезанная строка иначе становилась
            # валидным якорем с пустыми хвостовыми полями. Пустые значения
            # в существующих колонках остаются допустимыми.
            missing = [k for k in CSV_FIELDS if raw.get(k) is None]
            extra = raw.get(None) or []
            if missing or extra:
                actual = sum(1 for k in CSV_FIELDS if raw.get(k) is not None) + len(extra)
                raise ValueError(
                    f"anchors.csv:{line_no}: ожидается {len(CSV_FIELDS)} колонок, "
                    f"получено {actual}"
                    + (f" (не хватает: {missing})" if missing else "")
                    + (f" (лишние: {extra!r})" if extra else "")
                )
            row = {k: (raw.get(k) or "").strip() for k in CSV_FIELDS}
            row["name"] = measure.validate_engine_name(
                row["name"], what=f"anchors.csv:{line_no}: имя якоря"
            )
            if not row["cmd"]:
                raise ValueError(f"anchors.csv:{line_no}: пустой cmd у {row['name']}")
            if row["declared_elo"]:
                try:
                    declared_value = _parse_declared_elo(row["declared_elo"])
                except ValueError as exc:
                    # «не конечным» только при переполнении float(); форма
                    # токена отклоняется как «не число». Оба сообщения —
                    # с номером строки, именем якоря и исходным значением.
                    if "конечн" in str(exc):
                        raise ValueError(
                            f"anchors.csv:{line_no}: {row['name']}: declared_elo "
                            f"должно быть конечным числом: {row['declared_elo']!r}"
                        ) from exc
                    raise ValueError(
                        f"anchors.csv:{line_no}: {row['name']}: declared_elo "
                        f"не число: {row['declared_elo']!r}"
                    ) from exc
                row["declared_elo_value"] = declared_value
            else:
                row["declared_elo_value"] = None
            ref_raw = row["reference"].strip().lower()
            if ref_raw in {"1", "true", "yes"}:
                row["reference_flag"] = True
            elif ref_raw in {"", "0", "false", "no"}:
                row["reference_flag"] = False
            else:
                raise ValueError(
                    f"anchors.csv:{line_no}: недопустимое значение reference "
                    f"{row['reference']!r} (допустимы 1/true/yes или 0/false/no/пусто)"
                )
            row["opt_list"] = shlex.split(row["options"])
            rows.append(row)
    names = [r["name"] for r in rows]
    if len(names) != len(set(names)):
        raise ValueError(f"дубли имён в anchors.csv: {names}")
    return rows


def write_anchors(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS, quoting=csv.QUOTE_MINIMAL)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in CSV_FIELDS})


def spec_from_row(row: dict[str, Any]) -> measure.EngineSpec:
    # opt_list из read_anchors — список (shlex.split); строка/скаляр здесь
    # означают битый программный ряд, а не опции посимвольно.
    if not isinstance(row, dict):
        raise ValueError(f"строка якоря должна быть объектом, получено {row!r}")
    missing = [key for key in ("name", "cmd", "args", "opt_list") if key not in row]
    if missing:
        raise ValueError(
            f"строка якоря {row.get('name')!r}: отсутствуют обязательные "
            f"ключи {missing}, получено {row!r}"
        )
    name = row["name"]
    cmd = row["cmd"]
    args_value = row["args"]
    opt_list = row["opt_list"]
    if not isinstance(name, str) or not name.strip():
        raise ValueError(
            f"имя якоря должно быть непустой строкой, получено {name!r} в строке {row!r}"
        )
    if not isinstance(cmd, str) or not cmd.strip():
        raise ValueError(
            f"cmd якоря {name!r} должен быть непустой строкой, получено {cmd!r}"
        )
    if not isinstance(args_value, str):
        raise ValueError(
            f"args якоря {name!r} должен быть строкой, получено {args_value!r}"
        )
    if not isinstance(opt_list, (list, tuple)):
        raise ValueError(
            f"opt_list якоря {name!r} должен быть списком строк, "
            f"получено {opt_list!r}"
        )
    if any(not isinstance(opt, str) for opt in opt_list):
        raise ValueError(
            f"opt_list якоря {name!r} должен содержать только строки, "
            f"получено {opt_list!r}"
        )
    return measure.EngineSpec(
        name=name,
        cmd=cmd,
        args=args_value,
        opts=list(opt_list),
    )


def run_ordo(
    ordo: Path,
    pgn_path: Path,
    *,
    anchors: list[tuple[str, float]] | None,
    single_anchor: tuple[str, float] | None,
    out_dir: Path,
    simulations: int,
) -> dict[str, dict[str, Any]]:
    argv: list[str] = [str(ordo), "-q", "-p", str(pgn_path)]
    if anchors is not None:
        loose_path = out_dir / "ordo-loose-anchors.csv"
        loose_path.write_text(
            "".join(f'"{name}",{rating:.4f},0.01\n' for name, rating in anchors),
            encoding="utf-8",
        )
        argv += ["-y", str(loose_path)]
    elif single_anchor is not None:
        name, rating = single_anchor
        argv += ["-a", f"{rating:.4f}", "-A", name]
    argv += [
        "-W",
        "-D",
        "-F",
        "95",
        "-s",
        str(simulations),
        "-o",
        str(out_dir / "ordo.txt"),
        "-c",
        str(out_dir / "ordo.csv"),
    ]
    try:
        proc = __import__("subprocess").run(
            argv, cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=600
        )
    except __import__("subprocess").TimeoutExpired as exc:
        raise RuntimeError("Ordo не завершился за 600 с") from exc
    (out_dir / "ordo.log").write_text(
        "".join(shlex.quote(x) + " " for x in argv) + "\n" + proc.stdout + proc.stderr,
        encoding="utf-8",
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Ordo завершился с кодом {proc.returncode}: {proc.stderr[-500:]}")
    ratings: dict[str, dict[str, Any]] = {}
    required_columns = ["PLAYER", "RATING", "ERROR", "POINTS", "PLAYED", "(%)"]
    # Допустимый набор колонок Ordo: шесть обязательных плюс опциональная
    # «#» (номер строки в реальном выводе) только первой. Дубли и любые
    # другие колонки недопустимы: DictReader молча оставлял последнее
    # значение дублирующейся колонки (RATING=9999 вместо 1500 проходил).
    allowed_columns = {"#", *required_columns}
    with (out_dir / "ordo.csv").open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        raw_fieldnames = reader.fieldnames or []
        fieldnames = [(name or "").strip() for name in raw_fieldnames]
        reader.fieldnames = fieldnames
        if not fieldnames:
            raise ValueError(
                "ordo.csv:1: отсутствует заголовок, "
                f"получены колонки {fieldnames}"
            )
        duplicates = sorted({c for c in fieldnames if fieldnames.count(c) > 1})
        if duplicates:
            raise ValueError(
                f"ordo.csv:1: дублирующиеся колонки в заголовке {duplicates}, "
                f"получены колонки {fieldnames}"
            )
        unknown_columns = [c for c in fieldnames if c not in allowed_columns]
        if unknown_columns:
            raise ValueError(
                f"ordo.csv:1: недопустимые колонки {unknown_columns}, "
                f"допустимы {sorted(allowed_columns)}, получены колонки {fieldnames}"
            )
        if "#" in fieldnames and fieldnames[0] != "#":
            raise ValueError(
                "ordo.csv:1: колонка '#' допустима только первой, "
                f"получены колонки {fieldnames}"
            )
        missing_columns = [c for c in required_columns if c not in fieldnames]
        if missing_columns:
            raise ValueError(
                f"ordo.csv:1: отсутствуют обязательные колонки {missing_columns}, "
                f"получены колонки {fieldnames}"
            )
        seen_players: dict[str, int] = {}

        # Строгий разбор числовых токенов Ordo: голый float()/int() принимал
        # «1_500» (подчёркивания), «1.5e3» (экспоненту) и «inf»/«nan».
        # Допустимы только десятичные конечные числа без экспоненты и
        # подчёркиваний (как печатает Ordo); нечисловой токен — ValueError
        # с номером строки, игроком, полем и исходным значением.
        # Только ASCII-цифры [0-9]: \d в Python матчит не-ASCII цифры
        # (арабские/деванагари), а float()/int() их затем принимают.
        float_token_re = re.compile(r"^[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)$")
        int_token_re = re.compile(r"^[+-]?[0-9]+$")

        def parse_finite(field: str, raw: Any, line_no: int, name: str) -> float:
            token = str(raw).strip().strip('"')
            if float_token_re.fullmatch(token) is None:
                raise ValueError(
                    f"ordo.csv:{line_no}: игрок {name!r}: поле {field} "
                    f"не число (ожидалось десятичное число без экспоненты "
                    f"и подчёркиваний): {raw!r}"
                )
            try:
                value = float(token)
            except (OverflowError, TypeError, ValueError):
                # Огромное число цифр: float() может бросить OverflowError
                # вместо inf — для вызывающих это то же «не конечное число»
                # с номером строки, а не traceback из main().
                raise ValueError(
                    f"ordo.csv:{line_no}: игрок {name!r}: поле {field} "
                    f"должно быть конечным числом, получено {raw!r}"
                ) from None
            if not math.isfinite(value):
                raise ValueError(
                    f"ordo.csv:{line_no}: игрок {name!r}: поле {field} "
                    f"должно быть конечным числом, получено {raw!r}"
                )
            return value

        def parse_played(raw: Any, line_no: int, name: str) -> int:
            token = str(raw).strip().strip('"')
            if int_token_re.fullmatch(token) is None:
                raise ValueError(
                    f"ordo.csv:{line_no}: игрок {name!r}: поле PLAYED "
                    f"не целое число (ожидалось целое без экспоненты "
                    f"и подчёркиваний): {raw!r}"
                )
            # Диапазон [0, _ORDO_PLAYED_MAX] проверяем до int()/float-арифметики:
            # 10**400 иначе проходил сюда и падал OverflowError при
            # сравнении с POINTS и в 100*POINTS/PLAYED. Цифры нормализуем
            # (знак + ведущие нули отбрасываем), чтобы int() не упёрся в
            # лимит длины десятичной записи на токене из тысяч нулей.
            sign = -1 if token.startswith("-") else 1
            digits = token.lstrip("+-").lstrip("0") or "0"
            if len(digits) > len(str(_ORDO_PLAYED_MAX)):
                raise ValueError(
                    f"ordo.csv:{line_no}: игрок {name!r}: поле PLAYED "
                    f"вне диапазона [0, {_ORDO_PLAYED_MAX}] "
                    f"(>= 0 и <= {_ORDO_PLAYED_MAX}), получено {raw!r}"
                )
            value = sign * int(digits)
            if value < 0 or value > _ORDO_PLAYED_MAX:
                raise ValueError(
                    f"ordo.csv:{line_no}: игрок {name!r}: поле PLAYED "
                    f"вне диапазона [0, {_ORDO_PLAYED_MAX}] "
                    f"(>= 0 и <= {_ORDO_PLAYED_MAX}), должно быть >= 0, "
                    f"получено {raw!r}"
                )
            return value

        for line_no, row in enumerate(reader, start=2):
            # Строго по числу полей: DictReader для недостающих полей
            # отдаёт None, лишние складывает под ключом None. Обрезанная
            # или вытянутая строка иначе тихо принималась.
            extra_fields = row.get(None) or []
            missing_fields = [c for c in fieldnames if row.get(c) is None]
            if missing_fields or extra_fields:
                actual = (
                    sum(1 for c in fieldnames if row.get(c) is not None)
                    + len(extra_fields)
                )
                if extra_fields:
                    detail = f"лишнее поле: лишние {extra_fields!r}"
                else:
                    detail = f"мало полей: не хватает {missing_fields}"
                raise ValueError(
                    f"ordo.csv:{line_no}: {detail}; ожидается "
                    f"{len(fieldnames)} колонок, получено {actual} "
                    f"(колонки {fieldnames})"
                )
            name = (row.get("PLAYER") or "").strip()
            if not name:
                # Пустая строка (все поля пустые) допустима; строка с
                # любыми непустыми значениями и пустым PLAYER — битый
                # Ordo-вывод, а не пропуск.
                row_values = [row.get(c) for c in fieldnames] + list(extra_fields)
                if all(
                    value is None or str(value).strip().strip('"') == ""
                    for value in row_values
                ):
                    continue
                raise ValueError(
                    f"ordo.csv:{line_no}: пустой PLAYER при непустой строке "
                    f"{row_values!r}"
                )
            if name in seen_players:
                raise ValueError(
                    f"ordo.csv:{line_no}: дублирующийся PLAYER {name!r} "
                    f"(предыдущая строка {seen_players[name]})"
                )
            seen_players[name] = line_no
            error_text = (row.get("ERROR") or "").strip().strip('"')
            for field in required_columns:
                if field != "PLAYER" and row.get(field) is None:
                    raise ValueError(
                        f"ordo.csv:{line_no}: игрок {name!r}: "
                        f"не удалось разобрать строку (нужны числовые "
                        f"RATING/ERROR/POINTS/PLAYED/(%)): нет поля {field}"
                    )
            played = parse_played(row.get("PLAYED"), line_no, name)
            if error_text in {"", "-", "----"}:
                error_value: float | None = None
            else:
                error_value = parse_finite("ERROR", error_text, line_no, name)
                if error_value < 0:
                    raise ValueError(
                        f"ordo.csv:{line_no}: игрок {name!r}: поле ERROR "
                        f"должно быть >= 0, получено {error_text!r}"
                    )
            # Диапазоны значений поверх конечности: PLAYED — целое >= 0,
            # POINTS >= 0, (%) в [0, 100]; RATING конечен (может быть
            # отрицательным), ERROR >= 0 проверен выше.
            if played < 0:
                raise ValueError(
                    f"ordo.csv:{line_no}: игрок {name!r}: поле PLAYED "
                    f"должно быть >= 0, получено {row.get('PLAYED')!r}"
                )
            points_value = parse_finite("POINTS", row["POINTS"], line_no, name)
            if points_value < 0:
                raise ValueError(
                    f"ordo.csv:{line_no}: игрок {name!r}: поле POINTS "
                    f"должно быть >= 0, получено {row.get('POINTS')!r}"
                )
            percent_value = parse_finite("(%)", row["(%)"], line_no, name)
            if not 0.0 <= percent_value <= 100.0:
                raise ValueError(
                    f"ordo.csv:{line_no}: игрок {name!r}: поле (%) "
                    f"должно быть в диапазоне [0, 100], получено {row.get('(%)')!r}"
                )
            # Согласованность POINTS/PLAYED/(%): очков не больше партий,
            # а процент — 100*POINTS/PLAYED (Ordo печатает с округлением,
            # поэтому допуск 0.5 п.п.; при PLAYED==0 процент обязан быть ~0).
            if points_value > played + 1e-6:
                raise ValueError(
                    f"ordo.csv:{line_no}: игрок {name!r}: поле POINTS "
                    f"({points_value!r}) не может превышать PLAYED ({played!r})"
                )
            if played == 0:
                if abs(points_value) > 1e-6 or abs(percent_value) > 0.5:
                    raise ValueError(
                        f"ordo.csv:{line_no}: игрок {name!r}: при PLAYED=0 "
                        f"ожидаются POINTS≈0 и (%)≈0, получено "
                        f"POINTS={points_value!r}, (%)={percent_value!r}"
                    )
            else:
                expected_percent = 100.0 * points_value / played
                if abs(percent_value - expected_percent) > 0.5:
                    raise ValueError(
                        f"ordo.csv:{line_no}: игрок {name!r}: поле (%) "
                        f"({percent_value!r}) не согласовано с "
                        f"100*POINTS/PLAYED={expected_percent!r} "
                        f"(POINTS={points_value!r}, PLAYED={played!r})"
                    )
            ratings[name] = {
                "rating": parse_finite("RATING", row["RATING"], line_no, name),
                "error": error_value,
                "points": points_value,
                "played": played,
                "percent": percent_value,
            }
        # Кросс-строчная согласованность: в закрытом пуле каждая партия
        # даёт ровно 1 очко в сумме на двоих, поэтому сумма POINTS всех
        # игроков обязана равняться sum(PLAYED)/2. Per-row проверки выше
        # пропускали, например, A: 2.0/2 + B: 1.0/2 (сумма 3.0 != 2.0).
        # Ordo печатает POINTS точными кратами 0.5 (проверено на живом
        # выводе), реального накопленного округления нет. Допуск поэтому
        # фиксированный и маленький, не зависящий от размера пула:
        # прежний ``0.01 * n`` при 100 игроках допускал подделку суммы
        # на 1.0.
        total_points = sum(float(info["points"]) for info in ratings.values())
        total_played = sum(int(info["played"]) for info in ratings.values())
        tolerance = 1e-6
        if abs(total_points - total_played / 2.0) > tolerance:
            raise ValueError(
                f"ordo.csv: сумма POINTS ({total_points!r}) не равна "
                f"sum(PLAYED)/2 ({total_played / 2.0!r}) "
                f"при PLAYED сумме {total_played!r} и допуске {tolerance!r} "
                f"(игроков: {len(ratings)})"
            )
    return ratings


def combine_pgns(pgns: list[Path], destination: Path) -> None:
    with destination.open("wb") as out:
        for path in pgns:
            data = path.read_bytes()
            out.write(data)
            if data and not data.endswith(b"\n"):
                out.write(b"\n")
            out.write(b"\n")


def run_match(
    work_dir: Path,
    name: str,
    fastchess: Path,
    profile_name: str,
    profile: dict[str, Any],
    a: measure.EngineSpec,
    b: measure.EngineSpec,
    pairs: int,
) -> dict[str, Any]:
    return measure.run_measurement(
        a=a,
        b=b,
        profile_name=profile_name,
        profile=profile,
        mode="fixed",
        pairs=pairs,
        max_pairs=None,
        sprt=None,
        fastchess=fastchess,
        out_dir=work_dir / name,
        srand_override=None,
        quiet=True,
    )


def compute_drift(
    refs: list[dict[str, Any]], ratings: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    """Проверка дрейфа референсов: fail-closed.

    Референс без результата Ordo, без declared_elo или без ошибки/CI Ordo
    (error is None, например ERROR=----) даёт within_ci=False и ok=False:
    отсутствие проверки — не успешная проверка (METRICS.md, §3.6).
    """
    ref_drift: list[dict[str, Any]] = []
    for ref in refs:
        name = ref["name"]
        declared = ref.get("declared_elo_value")
        info = ratings.get(name)
        if info is None:
            reason = "нет в Ordo"
            ref_drift.append(
                {
                    "name": name,
                    "declared_elo": declared,
                    "measured_elo": None,
                    "error_95": None,
                    "delta": None,
                    "within_ci": False,
                    "error": reason,
                    "reason": reason,
                }
            )
            continue
        measured = info["rating"]
        error = info["error"]

        def finite_number(value: Any) -> bool:
            return _safe_float(value) is not None

        declared_value = _safe_float(declared)
        measured_value = _safe_float(measured)
        error_value = _safe_float(error)
        delta: float | None = None
        if declared_value is not None and measured_value is not None:
            delta = measured_value - declared_value
        reason: str | None = None
        if declared is None:
            reason = "declared_elo не задан"
        elif not finite_number(declared):
            reason = "declared_elo неконечен"
        elif not finite_number(measured):
            reason = "Ordo вернул неконечный рейтинг"
        elif error is None:
            reason = "Ordo не вернул ошибку/CI"
        elif not finite_number(error):
            reason = "Ordo вернул неконечную ошибку/CI"
        elif error_value is not None and error_value < 0:
            reason = "Ordo вернул отрицательную ошибку/CI"
        within = (
            reason is None
            and declared_value is not None
            and measured_value is not None
            and error_value is not None
            and error_value >= 0
            and delta is not None
            and abs(delta) <= error_value
        )
        entry: dict[str, Any] = {
            "name": name,
            "declared_elo": declared,
            "measured_elo": measured,
            "error_95": error,
            "delta": delta,
            "within_ci": bool(within),
        }
        if reason is not None:
            entry["error"] = reason
            entry["reason"] = reason
        ref_drift.append(entry)
    return {
        "references": ref_drift,
        "ok": bool(ref_drift) and all(x.get("within_ci") is True for x in ref_drift),
    }


def cmd_calibrate(args: argparse.Namespace) -> int:
    _require_positive_int(args.simulations, "--simulations")
    _require_positive_int(args.pairs, "--pairs")
    anchors_path = _require_path_arg(args.anchors, "--anchors").resolve()
    rows = read_anchors(anchors_path)
    # Провенанс входа: хэш исходного anchors.csv — сразу после чтения, до
    # матчей/Ordo и до перезаписи при --write-csv.
    anchors_sha256_original = sha256_file(anchors_path)
    pool = [r for r in rows if not r["reference_flag"]]
    refs = [r for r in rows if r["reference_flag"]]
    if len(pool) < 2:
        raise ValueError("для калибровки нужно минимум 2 якоря")
    base = next((r for r in pool if r["declared_elo_value"] is not None), None)
    if base is None:
        raise ValueError("нужен хотя бы один якорь с declared_elo (точка привязки шкалы)")
    for r in pool:
        if r["declared_elo_value"] is not None and r is not base and r["declared_elo_value"] != base["declared_elo_value"]:
            # другие фиксированные якоря не мешают, но для калибровки используем только base
            pass
    profile = measure.resolve_profile(args.profile, srand=args.srand)
    fastchess = _require_path_arg(args.fastchess, "--fastchess").resolve()
    ordo = _require_path_arg(args.ordo, "--ordo").resolve()
    _require_external_tools(fastchess, ordo)
    # Specs якорей создаём и валидируем до work_dir/матчей: битые поля
    # (cmd/args/opts) иначе обнаруживались TypeError уже в матче.
    specs = {r["name"]: spec_from_row(r) for r in pool + refs}
    for spec in specs.values():
        measure.validate_engine_spec(spec, what=f"якорь {spec.name}")
    work_dir = _work_dir_arg(
        args.work_dir,
        REPO_ROOT / "bench/runs" / ("ladder-calibrate-" + dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")),
    )
    if work_dir.exists():
        if not work_dir.is_dir():
            raise FileExistsError(
                f"путь результата существует и не является каталогом: {work_dir}"
            )
        if any(work_dir.iterdir()):
            raise FileExistsError(f"каталог уже не пуст: {work_dir}")
    work_dir.mkdir(parents=True, exist_ok=True)
    matches_dir = work_dir / "matches"
    matches_dir.mkdir()

    pgns: list[Path] = []
    matches_meta: list[dict[str, Any]] = []

    # Round-robin якорей.
    for i in range(len(pool)):
        for j in range(i + 1, len(pool)):
            a_row, b_row = pool[i], pool[j]
            match_name = f"{a_row['name']}-vs-{b_row['name']}"
            safe_name = _match_dir_name(a_row["name"], b_row["name"])
            res = run_match(
                matches_dir, safe_name, fastchess, args.profile, profile,
                specs[a_row["name"]], specs[b_row["name"]], args.pairs,
            )
            if not res["ok"]:
                print(f"FAIL {match_name}: {[c for c in res['checks'] if not c['ok']]}", file=sys.stderr)
                return 2
            pgns.append(matches_dir / safe_name / "games.pgn")
            matches_meta.append({"match": match_name, "pairs": args.pairs, "ok": True})

    # Референс играет с каждым якорем, чтобы попасть в ту же шкалу.
    for ref in refs:
        for anchor in pool:
            match_name = f"{ref['name']}-vs-{anchor['name']}"
            safe_name = _match_dir_name(ref["name"], anchor["name"])
            res = run_match(
                matches_dir, safe_name, fastchess, args.profile, profile,
                specs[ref["name"]], specs[anchor["name"]], args.pairs,
            )
            if not res["ok"]:
                print(f"FAIL {match_name}: {[c for c in res['checks'] if not c['ok']]}", file=sys.stderr)
                return 2
            pgns.append(matches_dir / safe_name / "games.pgn")
            matches_meta.append({"match": match_name, "pairs": args.pairs, "ok": True})

    combined = work_dir / "combined.pgn"
    combine_pgns(pgns, combined)
    ratings = run_ordo(
        ordo,
        combined,
        anchors=None,
        single_anchor=(base["name"], float(base["declared_elo_value"])),
        out_dir=work_dir,
        simulations=args.simulations,
    )
    missing = [r["name"] for r in pool + refs if r["name"] not in ratings]
    if missing:
        raise RuntimeError(f"Ordo не вернул рейтинги для: {missing}")
    # Базовый якорь привязывает шкалу (single_anchor): Ordo обязан вернуть
    # ему ровно declared_elo_value, иначе вся калибровка — чужая шкала.
    # Fail-closed до --write-csv и записи отчёта.
    _validate_fixed_anchor_ratings(
        ratings,
        [(base["name"], float(base["declared_elo_value"]))],
        check_error=False,
    )

    if args.write_csv:
        for row in rows:
            info = ratings[row["name"]]
            row["declared_elo"] = f"{info['rating']:.1f}"
            raw = {k: row.get(k, "") for k in CSV_FIELDS}
            # write_anchors ждёт исходные поля; обновляем и их.
            row.update(raw)
        write_anchors(anchors_path, rows)

    report = {
        "schema": "pike.ladder.calibrate/1",
        "created_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "anchors_csv": str(anchors_path),
        "anchors_sha256": anchors_sha256_original,
        "profile": args.profile,
        "pairs_per_match": args.pairs,
        "base_anchor": {"name": base["name"], "rating": base["declared_elo_value"]},
        "ratings": ratings,
        "matches": matches_meta,
        "combined_pgn": str(combined),
        "written_to_csv": bool(args.write_csv),
    }
    measure.write_json(work_dir / "ladder-calibration.json", report)
    lines = [
        "# Калибровка якорей ladder-v1",
        "",
        f"- Профиль: `{args.profile}`; пар на матч: {args.pairs}",
        f"- Опорный якорь: {base['name']} = {base['declared_elo_value']}",
        "",
        "| Игрок | Рейтинг | Ошибка (95%) | Очки | Партий | % | Роль |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in pool + refs:
        info = ratings[row["name"]]
        role = "референс" if row["reference_flag"] else ("опорный" if row["name"] == base["name"] else "якорь")
        err = "-" if info["error"] is None else f"{info['error']:.1f}"
        lines.append(
            f"| {row['name']} | {info['rating']:.1f} | {err} | {info['points']:.1f} | "
            f"{info['played']} | {info['percent']:.1f} | {role} |"
        )
    lines += ["", f"Ordo: `{work_dir / 'ordo.txt'}`", ""]
    (work_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    _require_positive_int(args.simulations, "--simulations")
    _require_positive_int(args.pairs, "--pairs")
    # Пустое/пробельное имя цели — до work_dir/манифеста/матчей: иначе
    # ladder падал на Ordo уже после всех матчей, а имя расходилось с PGN.
    measure.validate_engine_name(
        getattr(args, "engine_name", None), what="--engine-name (имя движка)"
    )
    # Строгий адаптер до work_dir: None/нестрока — ValueError,
    # отсутствующий атрибут — валидная пустая строка (CLI-дефолт "").
    engine_args = _engine_args_str(getattr(args, "engine_args", ""))
    anchors_path = _require_path_arg(args.anchors, "--anchors").resolve()
    rows = read_anchors(anchors_path)
    anchors = [r for r in rows if not r["reference_flag"]]
    refs = [r for r in rows if r["reference_flag"]]
    if not anchors:
        raise ValueError("в anchors.csv нет якорей")
    if not args.no_reference and not refs:
        raise ValueError(
            "в anchors.csv нет референса дрейфа (reference=1); METRICS §3.6 требует "
            "референс в каждом замере — добавьте reference=1 или явно передайте --no-reference"
        )
    if any(r["declared_elo_value"] is None for r in anchors):
        raise ValueError(
            "у всех якорей должен быть declared_elo; сначала выполните calibrate --write-csv"
        )
    if not args.no_reference and any(r["declared_elo_value"] is None for r in refs):
        missing_declared = [r["name"] for r in refs if r["declared_elo_value"] is None]
        raise ValueError(
            f"у референсов дрейфа должен быть declared_elo: {missing_declared}; "
            "сначала выполните calibrate --write-csv"
        )
    target = measure.EngineSpec(
        name=args.engine_name,
        cmd=args.engine_cmd,
        args=engine_args,
        opts=_engine_opt_list(getattr(args, "engine_opt", None)),
    )
    if target.name in {r["name"] for r in rows}:
        raise ValueError(f"имя движка {target.name!r} пересекается с anchors.csv")
    # Target и specs строк-якорей валидируем до work_dir/manifest/matches:
    # битые cmd/args/opts иначе давали TypeError из engine_identity уже
    # после создания каталога.
    measure.validate_engine_spec(target, what="--engine-cmd (целевой движок)")
    specs = {r["name"]: spec_from_row(r) for r in rows}
    for spec in specs.values():
        measure.validate_engine_spec(spec, what=f"якорь {spec.name}")
    profile = measure.resolve_profile(args.profile, srand=args.srand)
    fastchess = _require_path_arg(args.fastchess, "--fastchess").resolve()
    ordo = _require_path_arg(args.ordo, "--ordo").resolve()
    _require_external_tools(fastchess, ordo)
    work_dir = _work_dir_arg(
        args.work_dir,
        REPO_ROOT / "bench/runs" / ("ladder-" + dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")),
    )
    if work_dir.exists():
        if not work_dir.is_dir():
            raise FileExistsError(
                f"путь результата существует и не является каталогом: {work_dir}"
            )
        if any(work_dir.iterdir()):
            raise FileExistsError(f"каталог уже не пуст: {work_dir}")
    work_dir.mkdir(parents=True, exist_ok=True)
    matches_dir = work_dir / "matches"
    matches_dir.mkdir()

    manifest: dict[str, Any] = {
        "schema": "pike.ladder.run/1",
        "created_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "anchors_csv": str(anchors_path),
        "anchors_sha256": sha256_file(anchors_path),
        "profile": args.profile,
        "pairs": args.pairs,
        "target": measure.engine_identity(target),
        "anchors": [
            {
                "name": r["name"],
                "declared_elo": r["declared_elo_value"],
                "reference": r["reference_flag"],
                "options": r["opt_list"],
            }
            for r in rows
        ],
        "fastchess": measure.fastchess_identity(fastchess),
        "ordo": str(ordo),
        "git": measure.git_identity(),
    }
    measure.write_json(work_dir / "manifest.json", manifest)

    pgns: list[Path] = []
    matches_meta: list[dict[str, Any]] = []
    per_opponent: list[dict[str, Any]] = []

    def play_group(engine: measure.EngineSpec, role: str) -> bool:
        for anchor in anchors:
            match_name = f"{engine.name}-vs-{anchor['name']}"
            safe_name = _match_dir_name(engine.name, anchor["name"])
            res = run_match(
                matches_dir, safe_name, fastchess, args.profile, profile,
                engine, specs[anchor["name"]], args.pairs,
            )
            if not res["ok"]:
                print(f"FAIL {match_name}: {[c for c in res['checks'] if not c['ok']]}", file=sys.stderr)
                return False
            pgns.append(matches_dir / safe_name / "games.pgn")
            matches_meta.append({"match": match_name, "pairs": args.pairs, "ok": True, "role": role})
            an = res["analysis"]
            per_opponent.append(
                {
                    "engine": engine.name,
                    "role": role,
                    "opponent": anchor["name"],
                    "wins": an["wins"],
                    "draws": an["draws"],
                    "losses": an["losses"],
                    "score": an["score"],
                    "pairs": an["pairs"],
                    "elo": an["penta"].get("elo"),
                    "ci": [an["penta"].get("ci_low"), an["penta"].get("ci_high")],
                }
            )
        return True

    if not play_group(target, "target"):
        return 2
    if args.no_reference:
        refs = []
    else:
        for ref in refs:
            if not play_group(specs[ref["name"]], "reference"):
                return 2

    combined = work_dir / "combined.pgn"
    combine_pgns(pgns, combined)
    fixed_ratings = [(r["name"], float(r["declared_elo_value"])) for r in anchors]
    ratings = run_ordo(
        ordo,
        combined,
        anchors=fixed_ratings,
        single_anchor=None,
        out_dir=work_dir,
        simulations=args.simulations,
    )
    expected_scale = [target.name] + [r["name"] for r in anchors]
    missing_scale = [name for name in expected_scale if name not in ratings]
    if missing_scale:
        raise RuntimeError(
            f"Ordo не вернул рейтинги обязательной шкалы (цель и якоря): {missing_scale}"
        )
    # Референсы здесь не требуем: отсутствующий референс даст fail-closed
    # FAIL дрейфа в compute_drift ниже, а не молчаливый успех.

    # Fail-closed по шкале: у цели и якорей Ordo обязан вернуть конечную
    # неотрицательную ошибку (ERROR="-"/"----" даёт error=None, и отчёт
    # печатал «± -» при rc=0). Проверяем до записи успешного result/report.
    scale_problems: list[str] = []
    for name in expected_scale:
        scale_error = ratings[name].get("error")
        scale_error_value = _safe_float(scale_error)
        if scale_error_value is None or scale_error_value < 0:
            scale_problems.append(f"{name}: error={scale_error!r}")
    if scale_problems:
        raise RuntimeError(
            "Ordo не вернул конечную неотрицательную ошибку (ERROR) для "
            f"обязательной шкалы (цель и якоря): {'; '.join(scale_problems)}"
        )
    # Loose-anchors с σ=0.01 обязан возвращать якорям их declared_elo:
    # сдвинутая шкала (цель 1750 при якоре 1700 вместо declared 1500)
    # иначе давала успешный rc=0 с чужим рейтингом цели.
    _validate_fixed_anchor_ratings(
        ratings,
        [(r["name"], float(r["declared_elo_value"])) for r in anchors],
    )

    drift: dict[str, Any] | None = None
    if refs:
        # Ordo ERROR — полуширина 95% CI; проверка fail-closed (см. compute_drift).
        drift = compute_drift(refs, ratings)

    target_info = ratings[target.name]
    report = {
        "schema": "pike.ladder.run/1",
        "created_utc": manifest["created_utc"],
        "target": target.name,
        "profile": args.profile,
        "pairs_per_opponent": args.pairs,
        "anchors_sha256": manifest["anchors_sha256"],
        "ratings": ratings,
        "target_rating": target_info,
        "drift": drift,
        "drift_disabled_by_flag": bool(args.no_reference),
        "per_opponent": per_opponent,
        "matches": matches_meta,
        "combined_pgn": str(combined),
    }
    measure.write_json(work_dir / "result.json", report)

    err_t = "-" if target_info["error"] is None else f"{target_info['error']:.1f}"
    lines = [
        f"# ladder-v1: {target.name}",
        "",
        f"- Профиль: `{args.profile}`; пар против каждого якоря: {args.pairs}",
        f"- anchors.csv SHA256: `{manifest['anchors_sha256']}`",
        f"- Рейтинг Ordo (шкала ladder-v1): **{target_info['rating']:.1f} ± {err_t}** (95% CI)",
        "",
        "| Движок | Рейтинг | 95% CI | Очки | Партий | % |",
        "|---|---|---|---|---|---|",
    ]
    for name in [target.name] + [r["name"] for r in anchors] + [r["name"] for r in refs]:
        info = ratings.get(name)
        if info is None:
            # Цель и якоря гарантированы проверкой после Ordo выше; сюда может
            # попасть только референс — показываем явно, а дрейф даст FAIL.
            lines.append(f"| {name} | нет в Ordo | - | - | 0 | - |")
            continue
        err = "-" if info["error"] is None else f"±{info['error']:.1f}"
        lines.append(
            f"| {name} | {info['rating']:.1f} | {err} | {info['points']:.1f} | "
            f"{info['played']} | {info['percent']:.1f} |"
        )
    lines += [
        "",
        "## По соперникам",
        "",
        "| Движок | Роль | Соперник | W/D/L | Счёт | Пар | Elo±CI |",
        "|---|---|---|---|---|---|---|",
    ]
    for item in per_opponent:
        elo = "-" if item["elo"] is None else f"{item['elo']:+.1f}"
        ci = item["ci"]
        ci_s = "" if ci[0] is None or ci[1] is None else f" [{ci[0]:+.1f}, {ci[1]:+.1f}]"
        lines.append(
            f"| {item['engine']} | {item['role']} | {item['opponent']} | "
            f"{item['wins']}/{item['draws']}/{item['losses']} | {item['score'] * 100:.1f}% | "
            f"{item['pairs']} | {elo}{ci_s} |"
        )
    if drift is not None:
        lines += ["", "## Дрейф якорей (референс)", ""]
        for item in drift["references"]:
            within = item.get("within_ci") is True
            status = "OK" if within else "FAIL"
            err = "-" if item.get("error_95") is None else f"±{item['error_95']:.1f}"
            declared_s = (
                "не задан" if item.get("declared_elo") is None else f"{item['declared_elo']:.1f}"
            )
            measured_s = (
                "нет в Ordo" if item.get("measured_elo") is None else f"{item['measured_elo']:.1f}"
            )
            delta_s = "" if item.get("delta") is None else f", Δ={item['delta']:+.1f}"
            reason = item.get("reason") or item.get("error")
            reason_s = "" if within or not reason else f"; причина: {reason}"
            lines.append(
                f"- {item['name']}: {status} — объявлено {declared_s}, измерено "
                f"{measured_s} {err}{delta_s}, "
                f"в пределах 95% CI: {'да' if within else 'НЕТ'}{reason_s}"
            )
        lines.append(f"- Итог дрейфа: {'OK' if drift['ok'] else 'FAIL'}")
    elif args.no_reference:
        lines += [
            "",
            "## Дрейф якорей (референс)",
            "",
            "- Отключён флагом --no-reference (осознанный обход; METRICS §3.6 требует референс; "
            "без выполненной проверки дрейфа замер не успешен, exit 3)",
        ]
    lines += ["", f"Ordo: `{work_dir / 'ordo.txt'}`", ""]
    (work_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    return 0 if (drift is not None and drift["ok"]) else 3


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="ladder-v1: калибровка и гаунтлет")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, func in (("calibrate", cmd_calibrate), ("run", cmd_run)):
        p = sub.add_parser(name)
        p.add_argument("--anchors", default=str(DEFAULT_ANCHORS))
        p.add_argument("--fastchess", default=str(measure.DEFAULT_FASTCHESS))
        p.add_argument("--ordo", default=str(DEFAULT_ORDO))
        p.add_argument("--profile", default="ab-10+0.1", choices=sorted(measure.PROFILES))
        p.add_argument("--srand", type=int, default=None)
        p.add_argument("--pairs", type=int, required=True)
        p.add_argument("--simulations", type=int, default=100)
        p.add_argument("--work-dir", default=None)
        if name == "calibrate":
            p.add_argument("--write-csv", action="store_true")
        else:
            p.add_argument("--engine-cmd", required=True)
            p.add_argument("--engine-name", required=True)
            p.add_argument("--engine-args", default="")
            p.add_argument("--engine-opt", action="append", default=[])
            p.add_argument("--no-reference", action="store_true")
        p.set_defaults(func=func)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        return int(args.func(args))
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"ошибка: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
