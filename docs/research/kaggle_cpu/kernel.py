# SPDX-License-Identifier: GPL-3.0-or-later
"""Пробный CPU-прогон Pike на Kaggle (CPU-only kernel).

Что делает:
1. Печатает характеристики инстанса (CPU, память, cgroup-лимиты, компиляторы).
2. Клонирует публичный репозиторий Pike на закреплённом коммите и собирает его.
3. Гоняет `bench`, fixed-depth `go depth 12` и короткий прогон fastchess
   (concurrency 4 и 8) для оценки однопоточной и многопоточной скорости.
4. Запускает `tools/measure.py ab` для screen-1+0.05 (100 пар) и ab-10+0.1
   (10 пар, экстраполяция на 100) на паре PikeP3 vs PikeP2.
5. Складывает манифесты/отчёты/логи в /kaggle/working/results и summary.json.

Это исследовательский замер, не гейт силы. Ничего в ядро не меняет.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path

REPO_URL = "https://github.com/alexkolesnikov08/pike.git"
REPO_COMMIT = "207ab6e"
P2_COMMIT = "e9db572"
FASTCHESS_URL = (
    "https://github.com/Disservin/fastchess/releases/download/"
    "v1.8.3-alpha/fastchess-linux-x86-64.tar"
)
BOOK_URL = "https://raw.githubusercontent.com/official-stockfish/books/master/8moves_v3.pgn.zip"
BOOK_SHA256 = "5835239f88cc2c7511b177c32392a69f3ede21819cf0616f80a7f907cd21d17e"

WORK = Path("/kaggle/working")
RESULTS = WORK / "results"
REPO = WORK / "pike"
SUMMARY: dict = {}


def sh(cmd: str | list[str], cwd: Path | None = None, timeout: int | None = None) -> subprocess.CompletedProcess:
    if isinstance(cmd, list):
        cmd = " ".join(str(x) for x in cmd)
    print(f"\n$ {cmd}", flush=True)
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        shell=True,
        text=True,
        capture_output=True,
        timeout=timeout,
    )


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def probe_env() -> None:
    print("=== ENV ===", flush=True)
    print("platform:", platform.platform(), platform.machine(), flush=True)
    print("python:", platform.python_version(), flush=True)
    for cmd in [
        "uname -a",
        "nproc",
        "lscpu",
        "free -h",
        "cat /proc/cpuinfo | head -40",
        "cat /sys/fs/cgroup/cpu.max 2>/dev/null || cat /sys/fs/cgroup/cpu/cpu.cfs_quota_us 2>/dev/null",
        "cat /sys/fs/cgroup/memory.max 2>/dev/null || cat /sys/fs/cgroup/memory/memory.limit_in_bytes 2>/dev/null",
        "g++ --version | head -1",
        "cmake --version | head -1",
        "ninja --version 2>&1 | head -1",
        "git --version",
    ]:
        r = sh(cmd)
        print(r.stdout or r.stderr, flush=True)


def install_build_tools() -> None:
    checks = {
        "cmake": "cmake --version",
        "ninja": "ninja --version",
        "git": "git --version",
        "g++": "g++ --version",
    }
    missing = []
    for name, cmd in checks.items():
        if sh(cmd).returncode != 0:
            missing.append(name)
    if missing:
        print("missing build tools:", missing, flush=True)
        sh("python3 -m pip install --quiet cmake ninja", timeout=600)
    if sh("git --version").returncode != 0:
        sh("python3 -m pip install --quiet dulwich", timeout=600)


def clone_and_build() -> None:
    sh(f"git clone {REPO_URL} {REPO}", timeout=600)
    r = sh(f"git checkout {REPO_COMMIT}", cwd=REPO)
    assert r.returncode == 0, r.stderr
    print(sh("git rev-parse HEAD", cwd=REPO).stdout, flush=True)

    # Книга дебютов и fastchess Linux x86-64.
    book_dir = REPO / "bench/books"
    book_dir.mkdir(parents=True, exist_ok=True)
    book = book_dir / "8moves_v3.pgn"
    zip_path = WORK / "8moves_v3.pgn.zip"
    sh(f"curl -sSL {BOOK_URL} -o {zip_path}", timeout=300)
    sh(f"unzip -o {zip_path} -d {book_dir}", timeout=120)
    assert sha256_file(book) == BOOK_SHA256, "book sha256 mismatch"

    fc_dir = REPO / "bench/fastchess/fastchess-linux-x86-64"
    fc_dir.mkdir(parents=True, exist_ok=True)
    tar = WORK / "fastchess-linux-x86-64.tar"
    sh(f"curl -sSL {FASTCHESS_URL} -o {tar}", timeout=300)
    sh(f"tar -xf {tar} -C {fc_dir}", timeout=120)
    fc = fc_dir / "fastchess"
    if not fc.exists():
        cand = [p for p in fc_dir.rglob("fastchess") if p.is_file()]
        assert cand, "fastchess binary not found"
        shutil.copy2(cand[0], fc)
    fc.chmod(0o755)
    print(sh(f"{fc} --version").stdout, flush=True)
    # fastchess отказывается запускаться с -concurrency больше числа CPU
    # (на Kaggle CPU 4 vCPU, профиль требует 8). Оборачиваем бинарь и
    # добавляем -force-concurrency в реальные матчи; --version пробрасываем.
    wrapper = WORK / "fastchess-force"
    wrapper.write_text(
        "#!/bin/sh\n"
        f'REAL="{fc}"\n'
        'if [ "$1" = "--version" ]; then exec "$REAL" "$@"; fi\n'
        'exec "$REAL" "$@" -force-concurrency\n'
    )
    wrapper.chmod(0o755)

    # Сборка текущего коммита (P3) и P2-базы для A/B.
    for name, commit in [("pike", REPO_COMMIT), ("pike-p2", P2_COMMIT)]:
        build_dir = WORK / f"build-{name}"
        src_dir = REPO if name == "pike" else WORK / "pike-p2-src"
        if name != "pike":
            sh(f"git worktree add {src_dir} {commit}", cwd=REPO)
        r = sh(
            f"cmake -S {src_dir} -B {build_dir} -G Ninja "
            "-DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF",
            timeout=300,
        )
        if r.returncode != 0:
            print(r.stdout, r.stderr, flush=True)
            sh(f"rm -rf {build_dir}")
            sh(
                f"cmake -S {src_dir} -B {build_dir} "
                "-DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF",
                timeout=300,
            )
        r = sh(f"cmake --build {build_dir} -j {os.cpu_count() or 4}", timeout=600)
        print(r.stdout[-2000:], r.stderr[-2000:], flush=True)
        assert r.returncode == 0, r.stderr
        exe = build_dir / "pike"
        assert exe.exists(), f"no binary {exe}"
        print(name, "sha256", sha256_file(exe), flush=True)
    p2_dir = REPO / "bench/engines/pike-p2"
    p2_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(WORK / "build-pike-p2/pike", p2_dir / "pike")


def run_pike_until(pike: Path, text: str, marker: str, timeout: float = 60.0) -> str:
    """Шлёт команды в pike и читает stdout до строки с marker."""
    import subprocess as sp
    import threading

    proc = sp.Popen(
        [str(pike)],
        cwd=str(REPO),
        stdin=sp.PIPE,
        stdout=sp.PIPE,
        stderr=sp.STDOUT,
        text=True,
        bufsize=1,
    )
    assert proc.stdin and proc.stdout
    lines: list[str] = []
    done = threading.Event()

    def reader() -> None:
        assert proc.stdout
        for line in proc.stdout:
            lines.append(line.rstrip("\n"))
            if marker in line:
                done.set()
        done.set()

    th = threading.Thread(target=reader, daemon=True)
    th.start()
    proc.stdin.write(text)
    proc.stdin.flush()
    done.wait(timeout)
    try:
        proc.stdin.write("quit\n")
        proc.stdin.flush()
    except BrokenPipeError:
        pass
    try:
        proc.wait(timeout=5)
    except sp.TimeoutExpired:
        proc.kill()
    th.join(timeout=2)
    return "\n".join(lines)


def bench_tests() -> None:
    pike = WORK / "build-pike/pike"
    print("\n=== BENCH / FIXED DEPTH ===", flush=True)
    bench_runs = []
    for _ in range(5):
        out = run_pike_until(pike, "uci\nisready\nbench\n", "time_ms", timeout=120)
        m = re.search(r"Nodes searched\s*:\s*(\d+)", out)
        t = re.search(r"time_ms\s*:\s*(\d+)", out)
        if m and t:
            bench_runs.append({"nodes": int(m.group(1)), "time_ms": int(t.group(1))})
    depth_runs = []
    for _ in range(5):
        out = run_pike_until(
            pike, "uci\nisready\nposition startpos\ngo depth 12\n", "bestmove", timeout=120
        )
        m = re.search(r"info depth 12 score .*? nodes (\d+) time (\d+)", out)
        if m:
            depth_runs.append({"nodes": int(m.group(1)), "time_ms": int(m.group(2))})
    SUMMARY["bench_perft"] = bench_runs
    SUMMARY["depth12_startpos"] = depth_runs
    print("bench:", bench_runs, flush=True)
    print("depth12:", depth_runs, flush=True)


def fastchess_direct(concurrency: int, rounds: int = 12, label: str = "") -> None:
    fc = REPO / "bench/fastchess/fastchess-linux-x86-64/fastchess"
    pgn = WORK / f"direct-c{concurrency}.pgn"
    cmd = (
        f"{fc} -engine cmd={WORK / 'build-pike/pike'} name=PikeA tc=1+0.05 timemargin=200 "
        f"restart=on option.Hash=32 -engine cmd={WORK / 'build-pike/pike'} name=PikeB "
        f"tc=1+0.05 timemargin=200 restart=on option.Hash=32 "
        f"-rounds {rounds} -repeat -concurrency {concurrency} -force-concurrency "
        f"-maxmoves 200 "
        f"-openings file=bench/books/8moves_v3.pgn format=pgn order=random plies=8 start=1 "
        f"-srand 20261215 -pgnout file={pgn} append=false notation=uci"
    )
    t0 = time.monotonic()
    r = sh(cmd, cwd=REPO, timeout=900)
    elapsed = time.monotonic() - t0
    (RESULTS / f"direct-c{concurrency}.log").write_text(r.stdout + "\n" + r.stderr)
    print(r.stdout[-1500:], r.stderr[-1000:], flush=True)
    entry = {
        "concurrency": concurrency,
        "rounds": rounds,
        "games": rounds * 2,
        "elapsed_s": elapsed,
        "games_per_min": (rounds * 2) / elapsed * 60 if elapsed > 0 else None,
        "returncode": r.returncode,
    }
    SUMMARY.setdefault("direct_fastchess", []).append(entry)
    print("direct fastchess:", entry, flush=True)


def run_measure(profile: str, pairs: int, out_name: str, timeout: int) -> None:
    fc = WORK / "fastchess-force"
    out_dir = RESULTS / out_name
    cmd = (
        f"python3 tools/measure.py ab --a-cmd {WORK / 'build-pike/pike'} --a-name PikeP3 "
        f"--a-opt option.Hash=32 --b-cmd ./bench/engines/pike-p2/pike --b-name PikeP2 "
        f"--b-opt option.Hash=32 --profile {profile} --pairs {pairs} "
        f"--fastchess {fc} --out-dir {out_dir}"
    )
    t0 = time.monotonic()
    try:
        r = sh(cmd, cwd=REPO, timeout=timeout)
        rc = r.returncode
        print(r.stdout[-3000:], r.stderr[-2000:], flush=True)
    except Exception as exc:  # noqa: BLE001
        rc = -1
        print("measure exception:", repr(exc), flush=True)
    elapsed = time.monotonic() - t0
    entry = {
        "profile": profile,
        "pairs": pairs,
        "elapsed_s": elapsed,
        "per_100_pairs_s": elapsed / pairs * 100,
        "returncode": rc,
    }
    SUMMARY.setdefault("measure", []).append(entry)
    print("measure:", entry, flush=True)
    # Убираем крупный PGN из выходного архива, оставляем манифест/отчёт/лог.
    for pgn in out_dir.glob("*.pgn"):
        try:
            pgn.unlink()
        except OSError:
            pass


def cleanup() -> None:
    """Чистим тяжёлые исходники/сборки, чтобы output kernel был маленьким."""
    for path in [
        REPO,
        WORK / "pike-p2-src",
        WORK / "build-pike",
        WORK / "build-pike-p2",
        WORK / "fastchess-linux-x86-64.tar",
        WORK / "8moves_v3.pgn.zip",
    ]:
        try:
            if path.is_dir():
                shutil.rmtree(path)
            elif path.exists():
                path.unlink()
        except OSError as exc:
            print("cleanup:", path, exc, flush=True)
    for pgn in WORK.glob("*.pgn"):
        try:
            pgn.unlink()
        except OSError:
            pass


def main() -> None:
    RESULTS.mkdir(parents=True, exist_ok=True)
    try:
        probe_env()
        install_build_tools()
        clone_and_build()
        bench_tests()
        fastchess_direct(4, rounds=12, label="c4")
        fastchess_direct(8, rounds=12, label="c8")
        run_measure("screen-1+0.05", 100, "kaggle-screen-vs-p2-100", timeout=1200)
        run_measure("ab-10+0.1", 20, "kaggle-ab10-vs-p2-20", timeout=900)
    finally:
        (WORK / "summary.json").write_text(json.dumps(SUMMARY, indent=2, ensure_ascii=False))
        print("\n=== SUMMARY ===", flush=True)
        print(json.dumps(SUMMARY, indent=2, ensure_ascii=False), flush=True)
        cleanup()


if __name__ == "__main__":
    main()
