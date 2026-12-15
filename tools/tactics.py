#!/usr/bin/env python3
"""Тактическая/стратегическая сюита STS v6 (1188 позиций) для guardrail.

Сюита: STS1-STS15_LAN_v6.epd (fsmosca/STS-Rating, MIT; 1188 позиций,
у каждой один лучший ход c9[0], отобранный с отрывом >=10 cp от второго).
Ожидаемый SHA256: 8638fdf0d0355cd498cb8002ca95feb7e9db0f5f6eb6fc9926be04a6e83673a6.

Пример:
    python3 tools/tactics.py run --engine-cmd ./build/pike --engine-name PikeP3 \\
        --engine-opt option.Hash=32 --movetime-ms 1000 --jobs 8 \\
        --suite bench/suites/STS1-STS15_LAN_v6.epd --out-dir bench/runs/tactics-p3-1s
    python3 tools/tactics.py compare --a A.json --b B.json
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import json
import math
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import measure  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SUITE = REPO_ROOT / "bench/suites/STS1-STS15_LAN_v6.epd"
EXPECTED_SHA = "8638fdf0d0355cd498cb8002ca95feb7e9db0f5f6eb6fc9926be04a6e83673a6"
MOVE_RE = re.compile(r"^bestmove\s+([a-h][1-8][a-h][1-8][qrbn]?|0000)")


def parse_epd(path: Path) -> list[dict[str, str]]:
    positions: list[dict[str, str]] = []
    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        parts = line.split(";")
        fen_fields = parts[0].split()
        if len(fen_fields) < 4:
            raise ValueError(f"{path}:{line_no}: битый FEN в EPD")
        fen = " ".join(fen_fields[:4]) + " 0 1"
        ops: dict[str, str] = {}
        for part in parts[1:]:
            tokens = part.strip().split(None, 1)
            if len(tokens) == 2:
                key, value = tokens
                value = value.strip()
                if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
                    value = value[1:-1]
                ops[key] = value
        c9 = ops.get("c9", "").split()
        bm = ops.get("bm", "").split()
        if c9:
            bestmove = c9[0].lower()
        elif bm:
            bestmove = bm[0].lower()  # SAN не сравниваем напрямую; для v6 есть c9
        else:
            raise ValueError(f"{path}:{line_no}: нет c9/bm")
        positions.append(
            {
                "index": str(len(positions) + 1),
                "id": ops.get("id", f"pos-{line_no}"),
                "fen": fen,
                "bestmove": bestmove,
            }
        )
    return positions


class WorkerEngine:
    def __init__(self, cmd: str, args: str, opts: list[str], timeout: float) -> None:
        argv = [cmd]
        if args:
            argv += __import__("shlex").split(args)
        self.proc = subprocess.Popen(
            argv,
            cwd=str(REPO_ROOT),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
        )
        self.timeout = timeout
        self.q: queue.Queue[str | None] = queue.Queue()
        threading.Thread(target=self._reader, daemon=True).start()
        self.send("uci")
        self._wait_prefix("uciok", 15.0)
        self.isready()
        for opt in opts:
            if opt.startswith("option.") and "=" in opt:
                name, value = opt[len("option.") :].split("=", 1)
                self.send(f"setoption name {name} value {value}")
        self.isready()

    def _reader(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self.q.put(line.rstrip("\n"))
        self.q.put(None)

    def send(self, command: str) -> None:
        assert self.proc.stdin is not None
        if self.proc.poll() is not None:
            raise RuntimeError("engine exited")
        self.proc.stdin.write(command + "\n")
        self.proc.stdin.flush()

    def _wait_prefix(self, prefix: str, timeout: float) -> str:
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"timeout waiting {prefix!r}")
            try:
                line = self.q.get(timeout=remaining)
            except queue.Empty:
                continue
            if line is None:
                raise RuntimeError("engine EOF")
            if line.startswith(prefix):
                return line

    def isready(self) -> None:
        self.send("isready")
        self._wait_prefix("readyok", 10.0)

    def solve(self, fen: str, movetime_ms: int) -> str:
        self.send("ucinewgame")
        self.isready()
        self.send(f"position fen {fen}")
        self.send(f"go movetime {movetime_ms}")
        line = self._wait_prefix("bestmove ", movetime_ms / 1000.0 + 5.0)
        match = MOVE_RE.match(line.strip())
        return match.group(1) if match else "?"

    def close(self) -> None:
        try:
            if self.proc.poll() is None:
                self.send("quit")
                self.proc.wait(timeout=2)
        except Exception:  # noqa: BLE001
            self.proc.kill()
            self.proc.wait(timeout=2)


def run_worker(
    positions: list[dict[str, str]],
    cmd: str,
    args: str,
    opts: list[str],
    movetime_ms: int,
    timeout: float,
) -> list[dict[str, Any]]:
    engine = WorkerEngine(cmd, args, opts, timeout)
    results: list[dict[str, Any]] = []
    try:
        for pos in positions:
            started = time.perf_counter()
            try:
                move = engine.solve(pos["fen"], movetime_ms)
                error = None
            except Exception as exc:  # noqa: BLE001
                move = "?"
                error = f"{type(exc).__name__}: {exc}"
                engine.close()
                engine = WorkerEngine(cmd, args, opts, timeout)
            elapsed = (time.perf_counter() - started) * 1000.0
            results.append(
                {
                    **pos,
                    "move": move,
                    "solved": bool(error is None and move == pos["bestmove"]),
                    "elapsed_ms": round(elapsed, 1),
                    "error": error,
                }
            )
    finally:
        engine.close()
    return results


def wilson_ci(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n) / denom
    return (center - half, center + half)


def cmd_run(args: argparse.Namespace) -> int:
    suite = Path(args.suite).resolve()
    if not suite.is_file():
        raise FileNotFoundError(f"сюита не найдена: {suite}")
    actual_sha = measure.sha256_file(suite)
    if args.sha256 and actual_sha != args.sha256:
        raise ValueError(f"SHA256 сюиты не совпадает: {actual_sha}")
    positions = parse_epd(suite)
    if len(positions) < 1000 and not args.allow_small:
        raise ValueError(f"в сюите {len(positions)} позиций, нужно >=1000 (см. --allow-small)")
    jobs = max(1, args.jobs)
    jobs = min(jobs, len(positions))
    # Детерминированное распределение по воркерам: один воркер = свой процесс движка.
    chunks: list[list[dict[str, str]]] = [[] for _ in range(jobs)]
    for i, pos in enumerate(positions):
        chunks[i % jobs].append(pos)
    out_dir = Path(args.out_dir).resolve() if args.out_dir else (
        REPO_ROOT / "bench/runs" / (
            "tactics-" + re.sub(r"[^A-Za-z0-9_.-]+", "_", args.engine_name)
            + f"-{args.movetime_ms}ms-" + dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
        )
    )
    if out_dir.exists():
        if not out_dir.is_dir():
            raise FileExistsError(f"путь результата существует и не является каталогом: {out_dir}")
        if any(out_dir.iterdir()):
            raise FileExistsError(f"каталог уже не пуст: {out_dir}")
    out_dir.mkdir(parents=True, exist_ok=True)
    engine_spec = measure.EngineSpec(
        name=args.engine_name,
        cmd=args.engine_cmd,
        args=args.engine_args or "",
        opts=list(args.engine_opt or []),
    )
    manifest = {
        "schema": "pike.tactics/1",
        "created_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "suite": {"path": str(suite), "sha256": actual_sha, "positions": len(positions)},
        "movetime_ms": args.movetime_ms,
        "jobs": jobs,
        "engine": measure.engine_identity(engine_spec),
        "git": measure.git_identity(),
    }
    measure.write_json(out_dir / "manifest.json", manifest)
    started = dt.datetime.now(dt.timezone.utc)
    print(
        f"STS: {len(positions)} позиций, {args.movetime_ms} мс, jobs={jobs}, {args.engine_name}",
        flush=True,
    )
    all_results: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = [
            pool.submit(
                run_worker,
                chunk,
                args.engine_cmd,
                args.engine_args or "",
                list(args.engine_opt or []),
                args.movetime_ms,
                args.timeout,
            )
            for chunk in chunks
        ]
        for future in concurrent.futures.as_completed(futures):
            all_results.extend(future.result())
    all_results.sort(key=lambda r: int(r["index"]))
    solved = sum(1 for r in all_results if r["solved"])
    errors = [r for r in all_results if r.get("error")]
    lo, hi = wilson_ci(solved, len(all_results))
    finished = dt.datetime.now(dt.timezone.utc)
    payload = {
        "schema": "pike.tactics.result/1",
        "created_utc": manifest["created_utc"],
        "suite_sha256": actual_sha,
        "engine_name": args.engine_name,
        "engine": manifest["engine"],
        "movetime_ms": args.movetime_ms,
        "jobs": jobs,
        "positions": len(all_results),
        "solved": solved,
        "score": solved / len(all_results) if all_results else 0.0,
        "wilson_ci95": [lo, hi],
        "errors": len(errors),
        "elapsed_sec": (finished - started).total_seconds(),
        "results": all_results,
    }
    measure.write_json(out_dir / "results.json", payload)
    lines = [
        f"# STS v6: {args.engine_name}",
        "",
        f"- Сюита: `{suite.name}` ({len(all_results)} позиций), SHA256 `{actual_sha}`",
        f"- Время на позицию: {args.movetime_ms} мс; jobs={jobs}",
        f"- Решено: **{solved}/{len(all_results)} ({solved / len(all_results) * 100:.2f}%)**, "
        f"95% CI (Wilson): [{lo * 100:.2f}%, {hi * 100:.2f}%]",
        f"- Ошибок/таймаутов: {len(errors)}; время: {payload['elapsed_sec']:.1f} с",
        "",
    ]
    (out_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    print(f"JSON: {out_dir / 'results.json'}")
    return 0 if not errors else 2


def cmd_compare(args: argparse.Namespace) -> int:
    a = json.loads(Path(args.a).read_text(encoding="utf-8"))
    b = json.loads(Path(args.b).read_text(encoding="utf-8"))
    if a.get("suite_sha256") != b.get("suite_sha256"):
        raise ValueError("сравнение только внутри одной сюиты (SHA256 различаются)")
    if a.get("movetime_ms") != b.get("movetime_ms"):
        raise ValueError("сравнение только при одинаковом movetime")
    ra = {r["index"]: r for r in a["results"]}
    rb = {r["index"]: r for r in b["results"]}
    if set(ra) != set(rb):
        raise ValueError("наборы позиций различаются")
    n = len(ra)
    diffs: list[int] = []
    only_a = only_b = both = neither = 0
    for idx in sorted(ra, key=int):
        sa = bool(ra[idx]["solved"])
        sb = bool(rb[idx]["solved"])
        diffs.append(int(sa) - int(sb))
        if sa and sb:
            both += 1
        elif sa:
            only_a += 1
        elif sb:
            only_b += 1
        else:
            neither += 1
    mean_d = sum(diffs) / n
    var_d = sum((d - mean_d) ** 2 for d in diffs) / (n - 1) if n > 1 else 0.0
    se = math.sqrt(var_d / n)
    lo = mean_d - 1.96 * se
    hi = mean_d + 1.96 * se
    # Точный McNemar (двусторонний) через биномиальное распределение only_a/only_b.
    discordant = only_a + only_b
    if discordant == 0:
        p_value = 1.0
    else:
        k = min(only_a, only_b)
        tail = sum(math.comb(discordant, i) for i in range(0, k + 1)) / (2 ** discordant)
        p_value = min(1.0, 2.0 * tail)
    payload = {
        "schema": "pike.tactics.compare/1",
        "suite_sha256": a["suite_sha256"],
        "movetime_ms": a["movetime_ms"],
        "a": a["engine_name"],
        "b": b["engine_name"],
        "positions": n,
        "solved_a": a["solved"],
        "solved_b": b["solved"],
        "diff": mean_d,
        "ci95": [lo, hi],
        "mcnemar_p": p_value,
        "both": both,
        "only_a": only_a,
        "only_b": only_b,
        "neither": neither,
    }
    print(
        f"A={a['engine_name']} {a['solved']}/{n} ({a['score'] * 100:.2f}%), "
        f"B={b['engine_name']} {b['solved']}/{n} ({b['score'] * 100:.2f}%)"
    )
    print(
        f"Парная разница A-B: {mean_d * 100:+.2f} п.п., 95% CI "
        f"[{lo * 100:+.2f}, {hi * 100:+.2f}], McNemar p={p_value:.4g}; "
        f"both={both}, onlyA={only_a}, onlyB={only_b}, neither={neither}"
    )
    if args.json:
        measure.write_json(Path(args.json), payload)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="STS v6 guardrail для Pike")
    sub = parser.add_subparsers(dest="command", required=True)
    p_run = sub.add_parser("run")
    p_run.add_argument("--engine-cmd", required=True)
    p_run.add_argument("--engine-name", required=True)
    p_run.add_argument("--engine-args", default="")
    p_run.add_argument("--engine-opt", action="append", default=[])
    p_run.add_argument("--suite", default=str(DEFAULT_SUITE))
    p_run.add_argument("--sha256", default=EXPECTED_SHA)
    p_run.add_argument("--movetime-ms", type=int, required=True)
    p_run.add_argument("--jobs", type=int, default=8)
    p_run.add_argument("--timeout", type=float, default=10.0)
    p_run.add_argument("--out-dir", default=None)
    p_run.add_argument("--allow-small", action="store_true")
    p_run.set_defaults(func=cmd_run)
    p_cmp = sub.add_parser("compare")
    p_cmp.add_argument("--a", required=True)
    p_cmp.add_argument("--b", required=True)
    p_cmp.add_argument("--json", default=None)
    p_cmp.set_defaults(func=cmd_compare)
    args = parser.parse_args()
    try:
        return int(args.func(args))
    except (OSError, ValueError) as exc:
        print(f"ошибка: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
