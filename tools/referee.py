#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["chess>=1.9"]
# ///
"""Судья случайных партий: два процесса Pike, легальность через python-chess.

Пример:
    uv run tools/referee.py --engine ./build/pike --games 20 --jobs 4
    uv run tools/referee.py --engine ./build/pike --games 1000 --jobs 8
"""

from __future__ import annotations

import argparse
import concurrent.futures
import queue
import subprocess
import sys
import threading
import time
from dataclasses import dataclass

import chess


class EngineError(RuntimeError):
    pass


class Engine:
    def __init__(self, path: str) -> None:
        self.path = path
        self.proc = subprocess.Popen(
            [path],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self.queue: queue.Queue[str | None] = queue.Queue()
        self.stderr_lines: list[str] = []
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()

    def _read_stdout(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self.queue.put(line.rstrip("\n"))
        self.queue.put(None)

    def _read_stderr(self) -> None:
        assert self.proc.stderr is not None
        for line in self.proc.stderr:
            self.stderr_lines.append(line.rstrip("\n"))

    def send(self, command: str) -> None:
        if self.proc.poll() is not None:
            raise EngineError(f"engine exited early with code {self.proc.returncode}")
        assert self.proc.stdin is not None
        try:
            self.proc.stdin.write(command + "\n")
            self.proc.stdin.flush()
        except BrokenPipeError as exc:
            raise EngineError("broken pipe") from exc

    def read_until(self, prefix: str, timeout: float) -> str:
        deadline = time.monotonic() + timeout
        seen: list[str] = []
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if self.proc.poll() is not None:
                    raise EngineError(
                        f"engine exited with code {self.proc.returncode}; stderr={self.stderr_lines!r}"
                    )
                raise EngineError(f"timeout waiting for {prefix!r}; seen={seen[-5:]!r}")
            try:
                line = self.queue.get(timeout=remaining)
            except queue.Empty:
                continue
            if line is None:
                raise EngineError(
                    f"engine exited with code {self.proc.returncode}; "
                    f"stderr={self.stderr_lines!r}"
                )
            if line.startswith(prefix):
                return line
            seen.append(line)

    def start(self) -> None:
        self.send("uci")
        # ASan/Debug на CI может строить таблицы магии несколько секунд.
        self.read_until("uciok", 30.0)
        self.send("isready")
        self.read_until("readyok", 10.0)

    def quit(self) -> tuple[int | None, list[str]]:
        try:
            if self.proc.poll() is None:
                self.send("quit")
                self.proc.wait(timeout=2.0)
        except (EngineError, subprocess.TimeoutExpired):
            self.proc.kill()
            self.proc.wait(timeout=2.0)
        return self.proc.returncode, list(self.stderr_lines)

    def kill(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=2.0)


def termination_name(board: chess.Board) -> str:
    if board.is_checkmate():
        return "CHECKMATE"
    if board.is_stalemate():
        return "STALEMATE"
    if board.is_insufficient_material():
        return "INSUFFICIENT_MATERIAL"
    try:
        if board.is_seventyfive_moves() or board.is_fivefold_repetition():
            return "DRAW_RULE"
    except AttributeError:
        pass
    if board.can_claim_fifty_moves() or board.can_claim_threefold_repetition():
        return "CLAIM_DRAW"
    return "DRAW_OTHER"


@dataclass
class GameResult:
    plies: int = 0
    illegal: str | None = None
    error: str | None = None
    termination: str = "unfinished"
    max_move_ms: float = 0.0
    moves: list[str] | None = None


def play_game(engine_path: str, game_index: int, args: argparse.Namespace) -> GameResult:
    result = GameResult()
    engines: list[Engine | None] = [None, None]
    board = chess.Board()
    moves: list[str] = []
    try:
        engines[0] = Engine(engine_path)
        engines[1] = Engine(engine_path)
        engines[0].start()
        engines[1].start()

        while not board.is_game_over(claim_draw=True) and len(board.move_stack) < args.max_plies:
            side = 0 if board.turn == chess.WHITE else 1
            engine = engines[side]
            assert engine is not None
            position_cmd = "position startpos"
            if moves:
                position_cmd += " moves " + " ".join(moves)
            engine.send(position_cmd)
            engine.send(f"go movetime {args.movetime_ms}")
            started = time.perf_counter()
            line = engine.read_until("bestmove ", args.timeout)
            result.max_move_ms = max(result.max_move_ms, (time.perf_counter() - started) * 1000.0)
            parts = line.split()
            move_text = parts[1] if len(parts) > 1 else ""
            if move_text == "0000":
                result.illegal = f"engine returned 0000 in non-terminal position {board.fen()}"
                return result
            try:
                move = chess.Move.from_uci(move_text)
            except ValueError:
                result.illegal = f"bad uci {move_text!r} in position {board.fen()}"
                return result
            if move not in board.legal_moves:
                result.illegal = f"illegal move {move_text} in position {board.fen()}"
                return result
            board.push(move)
            moves.append(move_text)
            result.plies = len(board.move_stack)

        result.moves = moves
        if board.is_game_over(claim_draw=True):
            result.termination = termination_name(board)
        else:
            result.termination = "MAX_PLIES"
        return result
    except Exception as exc:  # noqa: BLE001 — судья обязан собрать всё
        result.error = f"game {game_index}: {type(exc).__name__}: {exc}"
        return result
    finally:
        cleanup_errors: list[str] = []
        for engine in engines:
            if engine is not None:
                code, stderr_lines = engine.quit()
                if code != 0:
                    cleanup_errors.append(f"exit code {code}")
                if stderr_lines:
                    cleanup_errors.append(f"stderr={stderr_lines!r}")
        if cleanup_errors:
            message = "engine cleanup: " + "; ".join(cleanup_errors)
            result.error = f"{result.error}; {message}" if result.error else message


def main() -> int:
    parser = argparse.ArgumentParser(description="Судья случайных партий Pike")
    parser.add_argument("--engine", default="./build/pike", help="путь к бинарю Pike")
    parser.add_argument("--games", type=int, default=20)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--max-plies", type=int, default=400)
    parser.add_argument("--movetime-ms", type=int, default=1)
    parser.add_argument("--timeout", type=float, default=5.0, help="секунд на один ход")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    if args.games < 1 or args.jobs < 1:
        parser.error("--games и --jobs должны быть положительными")
    if args.max_plies < 1:
        parser.error("--max-plies должен быть положительным")
    if args.movetime_ms < 0:
        parser.error("--movetime-ms не может быть отрицательным")
    if args.timeout <= 0:
        parser.error("--timeout должен быть положительным")

    started = time.monotonic()
    illegal_games = 0
    error_games = 0
    total_plies = 0
    max_move_ms = 0.0
    terminations: dict[str, int] = {}

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures = [pool.submit(play_game, args.engine, i, args) for i in range(args.games)]
        for i, future in enumerate(concurrent.futures.as_completed(futures)):
            res = future.result()
            total_plies += res.plies
            max_move_ms = max(max_move_ms, res.max_move_ms)
            if res.illegal:
                illegal_games += 1
                print(f"FAIL {res.illegal}", file=sys.stderr)
            if res.error:
                error_games += 1
                print(f"ERROR {res.error}", file=sys.stderr)
            if not res.illegal and not res.error:
                terminations[res.termination] = terminations.get(res.termination, 0) + 1
            if args.verbose and (i + 1) % 50 == 0:
                print(f"  {i + 1}/{args.games} games done", file=sys.stderr)

    elapsed = time.monotonic() - started
    print(
        f"games={args.games} jobs={args.jobs} elapsed={elapsed:.1f}s "
        f"plies={total_plies} illegal={illegal_games} errors={error_games} "
        f"max_move_ms={max_move_ms:.1f} terminations={terminations}"
    )
    return 1 if illegal_games or error_games else 0


if __name__ == "__main__":
    sys.exit(main())
