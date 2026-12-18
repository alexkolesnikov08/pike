#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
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
import math
import queue
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass

import chess


class EngineError(RuntimeError):
    pass


# Маркеры ошибки в строках «info string ...» от движка (case-insensitive).
_ENGINE_INFO_ERROR_MARKERS = (
    "invalid",
    "illegal",
    "failed",
    "error",
    "expected",
    "unexpected",
    "unknown",
    "must be",
    "requires",
    "not supported",
    "missing",
    "cannot",
    "can not",
    "unable",
    "rejected",
    "denied",
    "out of memory",
)

# Верхняя граница movetime: 2**31-1 мс (INT_MAX, как в UCI; 0 допустим —
# движок тогда сразу отвечает bestmove). Дальше movetime_ms / 1000.0
# участвует в float-арифметике ожидания; 10**20/10**400 бросали там
# OverflowError на каждой партии вместо ранней ошибки параметра.
_MOVETIME_MS_MAX = 2**31 - 1


def _validate_movetime_ms(value: object, what: str = "--movetime-ms") -> int:
    """Строгий movetime: int (не bool), >= 0 и <= 2**31-1; иначе ValueError."""
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value < 0
        or value > _MOVETIME_MS_MAX
    ):
        raise ValueError(
            f"{what} должен быть целым >= 0 и <= {_MOVETIME_MS_MAX} "
            f"(2**31-1), получено {value!r}"
        )
    return value


def _validate_timeout(value: object, what: str = "--timeout") -> float:
    """Строгий timeout: конечный int/float (не bool), > 0; иначе ValueError.

    Огромный int (10**400) бросает OverflowError из float() — здесь это
    тот же невалидный timeout, а не traceback.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{what} должен быть конечным положительным числом, получено {value!r}"
        )
    try:
        numeric = float(value)
    except (OverflowError, TypeError, ValueError):
        raise ValueError(
            f"{what} должен быть конечным положительным числом, получено {value!r}"
        ) from None
    if not math.isfinite(numeric) or not numeric > 0:
        raise ValueError(
            f"{what} должен быть конечным положительным числом, получено {value!r}"
        )
    return numeric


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
        self.read_error: str | None = None
        self.stderr_lines: list[str] = []
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()

    def _read_stdout(self) -> None:
        assert self.proc.stdout is not None
        try:
            for line in self.proc.stdout:
                self.queue.put(line.rstrip("\n"))
        except Exception as exc:  # noqa: BLE001 — в т.ч. UnicodeDecodeError
            # Невалидный UTF-8: sentinel в finally разбудит read_until
            # сразу, а read_error превратит EOF в decode-ошибку.
            self.read_error = f"{type(exc).__name__}: {exc}"
        finally:
            self.queue.put(None)

    def _read_stderr(self) -> None:
        assert self.proc.stderr is not None
        try:
            for line in self.proc.stderr:
                self.stderr_lines.append(line.rstrip("\n"))
        except Exception:  # noqa: BLE001 — битый stderr не роняет поток
            pass

    def send(self, command: str) -> None:
        if self.proc.poll() is not None:
            raise EngineError(f"engine exited early with code {self.proc.returncode}")
        assert self.proc.stdin is not None
        try:
            self.proc.stdin.write(command + "\n")
            self.proc.stdin.flush()
        except BrokenPipeError as exc:
            raise EngineError("broken pipe") from exc

    def _wait_exit(self, timeout: float) -> int | None:
        """Код возврата, ожидая не дольше ``timeout`` секунд.

        При EOF процесс мог закрыть stdout и ещё завершаться (``sleep``
        перед ``exit(3)``): ожидание в пределах оставшегося бюджета
        вызова даёт реальный код, а не ``None``. Не завершился в срок —
        ``None`` допустимо.
        """
        code = self.proc.poll()
        if code is not None:
            return code
        wait = getattr(self.proc, "wait", None)
        if callable(wait):
            try:
                return wait(timeout=max(0.0, timeout))
            except subprocess.TimeoutExpired:
                return None
        return self.proc.poll()

    def _exit_code(self, timeout: float = 0.2) -> int | None:
        """Короткое ожидание кода (timeout-ветка read_until)."""
        return self._wait_exit(timeout)

    def read_until(self, prefix: str, timeout: float, predicate=None) -> str:
        deadline = time.monotonic() + timeout
        seen: list[str] = []
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                read_error = getattr(self, "read_error", None)
                if read_error:
                    raise EngineError(
                        f"engine output decode error: {read_error}; "
                        f"stderr={self.stderr_lines!r}"
                    )
                code = self._exit_code()
                if code is not None:
                    raise EngineError(
                        f"engine exited with code {code}; stderr={self.stderr_lines!r}"
                    )
                raise EngineError(f"timeout waiting for {prefix!r}; seen={seen[-5:]!r}")
            try:
                line = self.queue.get(timeout=remaining)
            except queue.Empty:
                read_error = getattr(self, "read_error", None)
                if read_error:
                    raise EngineError(
                        f"engine output decode error: {read_error}; "
                        f"stderr={self.stderr_lines!r}"
                    ) from None
                continue
            if line is None:
                read_error = getattr(self, "read_error", None)
                if read_error:
                    raise EngineError(
                        f"engine output decode error: {read_error}; "
                        f"stderr={self.stderr_lines!r}"
                    )
                # Процесс мог закрыть stdout и завершаться ещё до
                # deadline: ждём код в пределах оставшегося времени.
                code = self._wait_exit(max(0.0, deadline - time.monotonic()))
                raise EngineError(
                    f"engine exited with code {code}; "
                    f"stderr={self.stderr_lines!r}"
                )
            # «info string ...» с ошибкой означает, что движок отверг
            # позицию/ход; следующий bestmove мог бы относиться к другой
            # позиции, и партия дошла бы до финала молча. Нейтральные
            # info string без маркеров пропускаем как раньше.
            lowered = line.lstrip().lower()
            if lowered.startswith("info string") and any(
                marker in lowered for marker in _ENGINE_INFO_ERROR_MARKERS
            ):
                raise EngineError(f"engine error: {line}")
            if predicate is not None:
                if predicate(line):
                    return line
            elif prefix.strip() == "bestmove":
                # Любой whitespace после bestmove (пробел/таб) и ведущий
                # whitespace перед ним: строгий парсер после strip()
                # принимает ``\s+``, а ожидание ``"bestmove "`` ждало бы
                # полный timeout на ``bestmove\te2e4``/``" bestmove e2e4"``.
                # ``bestmovefoo`` и ``info ... bestmove`` не матчим —
                # строка уходит в seen дальше. Для остальных префиксов
                # (uciok/readyok) семантика startswith прежняя; строку
                # возвращаем как есть (парсер сам делает strip()).
                lstripped = line.lstrip()
                if lstripped.startswith("bestmove") and (
                    len(lstripped) == len("bestmove")
                    or lstripped[len("bestmove")].isspace()
                ):
                    return line
            elif line.startswith(prefix):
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


# Строгая форма строки bestmove от движка: главный ход (или 0000) и
# опциональный ponder-ход, без лишних токенов/мусора. Регистр строгий
# lowercase, как печатает UCI-движок.
BESTMOVE_RE = re.compile(
    r"^bestmove\s+([a-h][1-8][a-h][1-8][qrbn]?|0000)"
    r"(?:\s+ponder\s+([a-h][1-8][a-h][1-8][qrbn]?))?\s*$"
)


def _parse_bestmove_line(line: str) -> tuple[str, str | None] | None:
    """Разобрать всю строку bestmove; None — если форма не та.

    Принимает только ``bestmove <move>`` и ``bestmove <move> ponder <move>``
    (и ``0000`` вместо главного хода); любой мусор после главного хода
    (``junk``, битый ponder, ``ponderd7d5``) даёт None.
    """
    match = BESTMOVE_RE.match(line.strip())
    if match is None:
        return None
    return match.group(1), match.group(2)


def _is_noncanonical_castling(board: chess.Board, move_text: str) -> bool:
    """True для рокировочного алиаса на клетку ладьи (``e1h1``/``e1a1`` и т.п.).

    python-chess считает ``e1h1`` легальной рокировкой, но Pike принимает
    только канонические ``e1g1``/``e1c1``/``e8g8``/``e8c8`` — такой ход в
    ``position ... moves`` рассинхронизирует партию. Признак: король с
    домашней клетки ``e`` идёт по горизонтали дальше чем на 2 файла
    (на ``a``/``h``). Проверка клетки начала — король — по возможности
    через доску; у стаб-Board без ``piece_at`` остаётся текстовый признак.
    """
    if len(move_text) < 4:
        return False
    frm, to = move_text[:2], move_text[2:4]
    if (
        frm[0] != "e"
        or frm[1] not in "18"
        or to[1] != frm[1]
        or abs((ord(to[0]) - ord("a")) - (ord(frm[0]) - ord("a"))) <= 2
    ):
        return False
    try:
        piece = board.piece_at(chess.parse_square(frm))
    except Exception:  # noqa: BLE001 — стаб chess в тестах
        piece = None
    if piece is not None:
        try:
            if piece.piece_type() != chess.KING:
                return False
        except Exception:  # noqa: BLE001
            pass
    return True


@dataclass
class GameResult:
    plies: int = 0
    illegal: str | None = None
    error: str | None = None
    termination: str = "unfinished"
    max_move_ms: float = 0.0
    moves: list[str] | None = None


def play_game(engine_path: str, game_index: int, args: argparse.Namespace) -> GameResult:
    # До запуска движков: битый movetime/timeout — ValueError вызывающему,
    # а не OverflowError из movetime_ms / 1000.0 + timeout в каждой партии.
    movetime_ms = _validate_movetime_ms(getattr(args, "movetime_ms", None))
    timeout = _validate_timeout(getattr(args, "timeout", None))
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
            engine.send(f"go movetime {movetime_ms}")
            started = time.perf_counter()
            # --timeout — запас поверх movetime (как tactics.WorkerEngine.solve):
            # при movetime 10 с и дефолтном timeout 5 с движок иначе получал
            # ложный timeout, хотя честно думал положенные 10 с.
            line = engine.read_until(
                "bestmove ", movetime_ms / 1000.0 + timeout
            )
            result.max_move_ms = max(result.max_move_ms, (time.perf_counter() - started) * 1000.0)
            parsed = _parse_bestmove_line(line)
            if parsed is None:
                result.illegal = (
                    f"bad bestmove line {line.strip()!r} in position {board.fen()}"
                )
                return result
            move_text, ponder = parsed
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
            if _is_noncanonical_castling(board, move_text):
                result.illegal = (
                    f"non-canonical castling move {move_text!r} "
                    f"in position {board.fen()}: castling must be "
                    "e1g1/e1c1/e8g8/e8c8"
                )
                return result
            if ponder is not None:
                # Ponder обязан быть легальным ответом в позиции после
                # основного хода; на мате/пате легальных ответов нет,
                # и любой ponder там нелегален.
                try:
                    ponder_move = chess.Move.from_uci(ponder)
                except ValueError:
                    result.illegal = (
                        f"bad ponder uci {ponder!r} in position {board.fen()}"
                    )
                    return result
                after_move = board.copy()
                after_move.push(move)
                if ponder_move not in after_move.legal_moves:
                    result.illegal = (
                        f"illegal ponder move {ponder!r} after {move_text} "
                        f"in position {board.fen()}"
                    )
                    return result
                if _is_noncanonical_castling(after_move, ponder):
                    result.illegal = (
                        f"non-canonical castling ponder move {ponder!r} "
                        f"after {move_text} in position {board.fen()}: "
                        "castling must be e1g1/e1c1/e8g8/e8c8"
                    )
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
    parser.add_argument(
        "--timeout",
        type=float,
        default=5.0,
        help="запас в секундах поверх --movetime-ms при ожидании bestmove",
    )
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    if args.games < 1 or args.jobs < 1:
        parser.error("--games и --jobs должны быть положительными")
    if args.max_plies < 1:
        parser.error("--max-plies должен быть положительным")
    try:
        _validate_movetime_ms(args.movetime_ms)
    except ValueError as exc:
        parser.error(str(exc))
    if not (math.isfinite(args.timeout) and args.timeout > 0):
        parser.error(
            f"--timeout должен быть конечным положительным числом, получено {args.timeout!r}"
        )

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
