#!/usr/bin/env python3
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
import json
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


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_anchors(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(f"anchors.csv не найден: {path}")
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != CSV_FIELDS:
            raise ValueError(f"ожидались колонки {CSV_FIELDS}, получено {reader.fieldnames}")
        for line_no, raw in enumerate(reader, start=2):
            row = {k: (raw.get(k) or "").strip() for k in CSV_FIELDS}
            if not row["name"]:
                raise ValueError(f"anchors.csv:{line_no}: пустое имя")
            if not row["cmd"]:
                raise ValueError(f"anchors.csv:{line_no}: пустой cmd у {row['name']}")
            try:
                row["declared_elo_value"] = (
                    float(row["declared_elo"]) if row["declared_elo"] else None
                )
            except ValueError as exc:
                raise ValueError(
                    f"anchors.csv:{line_no}: declared_elo не число: {row['declared_elo']!r}"
                ) from exc
            row["reference_flag"] = row["reference"] in {"1", "true", "True", "yes"}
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
    return measure.EngineSpec(
        name=row["name"],
        cmd=row["cmd"],
        args=row["args"],
        opts=list(row["opt_list"]),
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
    with (out_dir / "ordo.csv").open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            name = (row.get("PLAYER") or "").strip()
            if not name:
                continue
            error_text = (row.get("ERROR") or "").strip().strip('"')
            ratings[name] = {
                "rating": float(row["RATING"]),
                "error": None if error_text in {"", "-", "----"} else float(error_text),
                "points": float(row["POINTS"]),
                "played": int(row["PLAYED"]),
                "percent": float(row["(%)"]),
            }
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


def cmd_calibrate(args: argparse.Namespace) -> int:
    anchors_path = Path(args.anchors).resolve()
    rows = read_anchors(anchors_path)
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
    fastchess = Path(args.fastchess).resolve()
    ordo = Path(args.ordo).resolve()
    work_dir = Path(args.work_dir).resolve() if args.work_dir else (
        REPO_ROOT / "bench/runs" / ("ladder-calibrate-" + dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S"))
    )
    if work_dir.exists() and any(work_dir.iterdir()):
        raise FileExistsError(f"каталог уже не пуст: {work_dir}")
    work_dir.mkdir(parents=True, exist_ok=True)
    matches_dir = work_dir / "matches"
    matches_dir.mkdir()

    pgns: list[Path] = []
    matches_meta: list[dict[str, Any]] = []
    specs = {r["name"]: spec_from_row(r) for r in pool + refs}

    # Round-robin якорей.
    for i in range(len(pool)):
        for j in range(i + 1, len(pool)):
            a_row, b_row = pool[i], pool[j]
            match_name = f"{a_row['name']}-vs-{b_row['name']}"
            res = run_match(
                matches_dir, match_name, fastchess, args.profile, profile,
                specs[a_row["name"]], specs[b_row["name"]], args.pairs,
            )
            if not res["ok"]:
                print(f"FAIL {match_name}: {[c for c in res['checks'] if not c['ok']]}", file=sys.stderr)
                return 2
            pgns.append(matches_dir / match_name / "games.pgn")
            matches_meta.append({"match": match_name, "pairs": args.pairs, "ok": True})

    # Референс играет с каждым якорем, чтобы попасть в ту же шкалу.
    for ref in refs:
        for anchor in pool:
            match_name = f"{ref['name']}-vs-{anchor['name']}"
            res = run_match(
                matches_dir, match_name, fastchess, args.profile, profile,
                specs[ref["name"]], specs[anchor["name"]], args.pairs,
            )
            if not res["ok"]:
                print(f"FAIL {match_name}: {[c for c in res['checks'] if not c['ok']]}", file=sys.stderr)
                return 2
            pgns.append(matches_dir / match_name / "games.pgn")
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
        "anchors_sha256": sha256_file(anchors_path),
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
    anchors_path = Path(args.anchors).resolve()
    rows = read_anchors(anchors_path)
    anchors = [r for r in rows if not r["reference_flag"]]
    refs = [r for r in rows if r["reference_flag"]]
    if not anchors:
        raise ValueError("в anchors.csv нет якорей")
    if any(r["declared_elo_value"] is None for r in anchors):
        raise ValueError(
            "у всех якорей должен быть declared_elo; сначала выполните calibrate --write-csv"
        )
    target = measure.EngineSpec(
        name=args.engine_name,
        cmd=args.engine_cmd,
        args=args.engine_args or "",
        opts=list(args.engine_opt or []),
    )
    if target.name in {r["name"] for r in rows}:
        raise ValueError(f"имя движка {target.name!r} пересекается с anchors.csv")
    profile = measure.resolve_profile(args.profile, srand=args.srand)
    fastchess = Path(args.fastchess).resolve()
    ordo = Path(args.ordo).resolve()
    work_dir = Path(args.work_dir).resolve() if args.work_dir else (
        REPO_ROOT / "bench/runs" / ("ladder-" + dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S"))
    )
    if work_dir.exists() and any(work_dir.iterdir()):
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
    specs = {r["name"]: spec_from_row(r) for r in rows}

    def play_group(engine: measure.EngineSpec, role: str) -> bool:
        for anchor in anchors:
            match_name = f"{engine.name}-vs-{anchor['name']}"
            res = run_match(
                matches_dir, match_name, fastchess, args.profile, profile,
                engine, specs[anchor["name"]], args.pairs,
            )
            if not res["ok"]:
                print(f"FAIL {match_name}: {[c for c in res['checks'] if not c['ok']]}", file=sys.stderr)
                return False
            pgns.append(matches_dir / match_name / "games.pgn")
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
    if target.name not in ratings:
        raise RuntimeError(f"Ordo не вернул рейтинг цели {target.name}")

    drift: dict[str, Any] | None = None
    if refs:
        ref_drift = []
        for ref in refs:
            info = ratings.get(ref["name"])
            if info is None:
                ref_drift.append({"name": ref["name"], "error": "нет в Ordo"})
                continue
            declared = ref["declared_elo_value"]
            delta = None if declared is None else info["rating"] - declared
            within = None
            if declared is not None:
                assert delta is not None
                # Ordo ERROR — полуширина 95% CI; допускаем совпадение в пределах CI.
                within = info["error"] is None or abs(delta) <= info["error"]
            ref_drift.append(
                {
                    "name": ref["name"],
                    "declared_elo": declared,
                    "measured_elo": info["rating"],
                    "error_95": info["error"],
                    "delta": delta,
                    "within_ci": within,
                }
            )
        drift = {"references": ref_drift, "ok": all(x.get("within_ci") is not False for x in ref_drift)}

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
            if "error" in item:
                lines.append(f"- {item['name']}: ошибка — {item['error']}")
                continue
            err = "-" if item["error_95"] is None else f"±{item['error_95']:.1f}"
            if item.get("delta") is None:
                lines.append(
                    f"- {item['name']}: baseline не задан, измерено "
                    f"{item['measured_elo']:.1f} {err}; дрейф не проверить"
                )
            else:
                lines.append(
                    f"- {item['name']}: объявлено {item['declared_elo']}, измерено "
                    f"{item['measured_elo']:.1f} {err}, Δ={item['delta']:+.1f}, "
                    f"в пределах 95% CI: {'да' if item['within_ci'] else 'НЕТ'}"
                )
        lines.append(f"- Итог дрейфа: {'OK' if drift['ok'] else 'FAIL'}")
    lines += ["", f"Ordo: `{work_dir / 'ordo.txt'}`", ""]
    (work_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    return 0 if (drift is None or drift["ok"]) else 3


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
    except (FileNotFoundError, FileExistsError, ValueError, RuntimeError) as exc:
        print(f"ошибка: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
