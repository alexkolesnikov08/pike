#!/usr/bin/env python3
"""Дымовой тест UCI-протокола. Только стандартная библиотека."""

from __future__ import annotations

import queue
import re
import subprocess
import sys
import threading
import time

MOVE_RE = re.compile(r"^bestmove ([a-h][1-8][a-h][1-8][qrbn]?|0000)$")


class Engine:
    def __init__(self, path: str) -> None:
        self.proc = subprocess.Popen(
            [path],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self.queue: queue.Queue[str] = queue.Queue()
        self.stderr_lines: list[str] = []
        self.stdout_thread = threading.Thread(target=self._read_stdout, daemon=True)
        self.stderr_thread = threading.Thread(target=self._read_stderr, daemon=True)
        self.stdout_thread.start()
        self.stderr_thread.start()

    def _read_stdout(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self.queue.put(line.rstrip("\n"))

    def _read_stderr(self) -> None:
        assert self.proc.stderr is not None
        for line in self.proc.stderr:
            self.stderr_lines.append(line.rstrip("\n"))

    def send(self, command: str) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(command + "\n")
        self.proc.stdin.flush()

    def wait_line(self, predicate, timeout: float, context: str) -> tuple[str, list[str]]:
        deadline = time.monotonic() + timeout
        seen: list[str] = []
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AssertionError(f"timeout waiting for {context}; seen={seen!r}")
            try:
                line = self.queue.get(timeout=remaining)
            except queue.Empty:
                continue
            seen.append(line)
            if predicate(line):
                return line, seen

    def expect_prefix(self, prefix: str, timeout: float = 2.0) -> str:
        line, _ = self.wait_line(lambda s: s.startswith(prefix), timeout, prefix)
        return line

    def wait_exit(self, timeout: float) -> int:
        code = self.proc.wait(timeout=timeout)
        self.stdout_thread.join(timeout=1.0)
        self.stderr_thread.join(timeout=1.0)
        return code

    def assert_no_extra_bestmove(self, timeout: float = 0.1) -> None:
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            try:
                line = self.queue.get(timeout=remaining)
            except queue.Empty:
                return
            if line.startswith("bestmove "):
                raise AssertionError(f"duplicate bestmove: {line!r}")

    def assert_quiet(self, timeout: float = 0.02) -> None:
        deadline = time.monotonic() + timeout
        seen: list[str] = []
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            try:
                line = self.queue.get(timeout=remaining)
            except queue.Empty:
                return
            seen.append(line)
            if line.startswith("bestmove ") or line.startswith("info depth "):
                raise AssertionError(f"unexpected search output: {seen!r}")

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=2)
        self.stdout_thread.join(timeout=1.0)
        self.stderr_thread.join(timeout=1.0)


def bestmove_predicate(line: str) -> bool:
    return line.startswith("bestmove ")


def current_fen(engine: Engine) -> str:
    engine.send("d")
    line, seen = engine.wait_line(lambda s: s.startswith("fen: "), 2.0, "display fen")
    assert not any(s.startswith("bestmove ") for s in seen), seen
    _, key_seen = engine.wait_line(lambda s: s.startswith("key: "), 2.0, "display key")
    assert not any(s.startswith("bestmove ") for s in key_seen), key_seen
    return line


def expect_go_rejected(engine: Engine, command: str, needle: str) -> None:
    engine.send(command)
    line, seen = engine.wait_line(
        lambda s: s.startswith("info string "), 2.0, f"error message for {command!r}"
    )
    assert needle in line, f"{command}: {line!r}"
    assert not any(s.startswith("info depth ") for s in seen), (command, seen)
    engine.send("isready")
    _, after = engine.wait_line(lambda s: s == "readyok", 5.0, "readyok after rejected go")
    combined = seen + after
    assert not any(s.startswith("info depth ") for s in combined), (command, combined)
    assert not any(s.startswith("bestmove ") for s in combined), (command, combined)
    engine.assert_quiet(0.03)


def info_depths(lines: list[str]) -> list[int]:
    return [int(m.group(1)) for s in lines for m in [re.search(r"^info depth (\d+)", s)] if m]


def main() -> int:
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} /path/to/pike", file=sys.stderr)
        return 2

    engine = Engine(sys.argv[1])
    try:
        engine.send("uci")
        # ASan/Debug на CI медленно строит магические таблицы.
        name = engine.expect_prefix("id name ", 30.0)
        assert "Pike" in name, name
        _, uci_seen = engine.wait_line(lambda s: s == "uciok", 30.0, "uciok")
        assert any(
            s == "option name Hash type spin default 32 min 1 max 512" for s in uci_seen
        ), uci_seen

        engine.send("isready")
        engine.expect_prefix("readyok", 10.0)

        # setoption Hash: валидное значение, затем строгий отказ на мусор.
        engine.send("setoption name Hash value 8")
        engine.send("isready")
        engine.expect_prefix("readyok", 10.0)
        for bad in ("0", "513", "64abc", "abc"):
            engine.send(f"setoption name Hash value {bad}")
            line, _ = engine.wait_line(
                lambda s: "invalid Hash value" in s, 2.0, "invalid Hash value message"
            )
            assert line == "info string invalid Hash value", line
        engine.send("ucinewgame")
        engine.send("isready")
        engine.expect_prefix("readyok", 10.0)

        # setoption/ucinewgame во время go infinite не должны гоняться с TT:
        # поток поиска обязан остановиться до изменения таблицы.
        engine.send("position startpos")
        engine.send("go infinite")
        time.sleep(0.15)
        engine.send("setoption name Hash value 4")
        engine.send("isready")
        engine.expect_prefix("readyok", 10.0)
        engine.assert_no_extra_bestmove(0.02)
        engine.send("position startpos")
        engine.send("go depth 3")
        line, _ = engine.wait_line(bestmove_predicate, 5.0, "bestmove after setoption during infinite")
        assert MOVE_RE.match(line) and line != "bestmove 0000", line
        engine.assert_no_extra_bestmove()

        engine.send("position startpos")
        engine.send("go infinite")
        time.sleep(0.15)
        engine.send("ucinewgame")
        engine.send("isready")
        engine.expect_prefix("readyok", 10.0)
        engine.assert_no_extra_bestmove(0.02)
        engine.send("position startpos")
        engine.send("go movetime 50")
        line, _ = engine.wait_line(bestmove_predicate, 5.0, "bestmove after ucinewgame during infinite")
        assert MOVE_RE.match(line) and line != "bestmove 0000", line
        engine.assert_no_extra_bestmove()

        # U6: ошибочная position/perft не останавливает go infinite и не меняет pos_.
        engine.send("position startpos")
        engine.send("go infinite")
        time.sleep(0.15)
        engine.send("position startpos moves e2e5")
        line, _ = engine.wait_line(lambda s: "illegal move" in s, 2.0, "illegal move during infinite")
        assert "e2e5" in line, line
        engine.assert_no_extra_bestmove(0.02)
        engine.send("position fen bad")
        line, _ = engine.wait_line(lambda s: "invalid fen" in s, 2.0, "bad fen during infinite")
        assert line == "info string invalid fen", line
        engine.assert_no_extra_bestmove(0.02)
        engine.send("position fen 8/8/8/8/8/8/8/8 w - - 0 1")
        line, _ = engine.wait_line(lambda s: "invalid fen" in s, 2.0, "empty fen during infinite")
        assert line == "info string invalid fen", line
        engine.assert_no_extra_bestmove(0.02)
        engine.send("perft 7")
        engine.wait_line(lambda s: "must be 1..6" in s, 2.0, "perft 7 rejected during infinite")
        engine.assert_no_extra_bestmove(0.02)
        engine.send("perft 1 extra")
        engine.wait_line(lambda s: "unexpected token" in s, 2.0, "perft extra rejected")
        engine.assert_no_extra_bestmove(0.02)
        assert current_fen(engine) == (
            "fen: rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
        )
        engine.assert_no_extra_bestmove(0.02)
        engine.send("stop")
        line, _ = engine.wait_line(bestmove_predicate, 2.0, "bestmove after rejected commands")
        assert MOVE_RE.match(line) and line != "bestmove 0000", line
        engine.assert_no_extra_bestmove(0.02)

        # Валидные position/perft по-прежнему останавливают поиск без bestmove.
        engine.send("position startpos")
        engine.send("go infinite")
        time.sleep(0.15)
        engine.send("position startpos moves e2e4")
        engine.send("isready")
        engine.expect_prefix("readyok", 5.0)
        engine.assert_no_extra_bestmove(0.02)
        assert current_fen(engine) == (
            "fen: rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1"
        )
        engine.send("go infinite")
        time.sleep(0.15)
        engine.send("perft 1")
        engine.wait_line(lambda s: "nodes 20" in s, 5.0, "perft 1 during infinite")
        engine.assert_no_extra_bestmove(0.02)

        # go nodes: лимит узлов в info не превышен.
        engine.send("position startpos")
        engine.send("go nodes 100")
        line, seen = engine.wait_line(bestmove_predicate, 5.0, "bestmove nodes 100")
        nodes_values = [
            int(m.group(1)) for s in seen for m in [re.search(r" nodes (\d+)", s)] if m
        ]
        assert nodes_values and max(nodes_values) <= 100, nodes_values
        assert MOVE_RE.match(line), line
        engine.assert_no_extra_bestmove(0.02)

        # T14: go depth 3 — максимальная глубина info <= 3; bench signature.
        engine.send("position startpos")
        engine.send("go depth 3")
        line, seen = engine.wait_line(bestmove_predicate, 5.0, "bestmove depth 3")
        depth_values = info_depths(seen)
        assert depth_values and max(depth_values) <= 3, depth_values
        assert MOVE_RE.match(line) and line != "bestmove 0000", line
        engine.assert_no_extra_bestmove(0.02)

        bench_started = time.perf_counter()
        engine.send("bench")
        sig, _ = engine.wait_line(
            lambda s: s.startswith("Nodes searched : "), 45.0, "bench signature"
        )
        assert sig == "Nodes searched : 4900724", sig
        time_line, _ = engine.wait_line(
            lambda s: s.startswith("time_ms : "), 5.0, "bench time"
        )
        print(
            f"bench: {sig} ({time_line}, "
            f"{(time.perf_counter() - bench_started) * 1000:.1f} ms wall)"
        )
        engine.assert_no_extra_bestmove(0.02)

        engine.send("position startpos")
        engine.send("perft 3")
        line, _ = engine.wait_line(lambda s: "nodes 8902" in s, 10.0, "perft 3 = 8902")
        print("perft:", line)

        engine.send("perft 7")
        engine.wait_line(lambda s: "must be 1..6" in s, 5.0, "perft depth limit")

        engine.send("position startpos moves e2e4 e7e5 g1f3")
        engine.send("go movetime 50")
        line, _ = engine.wait_line(bestmove_predicate, 2.0, "bestmove movetime")
        match = MOVE_RE.match(line)
        assert match, f"bad bestmove line: {line!r}"
        assert match.group(1) != "0000", "no move in a playable position"
        print("movetime:", line)
        engine.assert_no_extra_bestmove()

        # stop должен отвечать быстро, в том числе в режиме infinite (METRICS: <50 мс).
        engine.send("go infinite")
        time.sleep(0.15)
        started = time.perf_counter()
        engine.send("stop")
        line, _ = engine.wait_line(bestmove_predicate, 1.0, "bestmove after stop")
        latency_ms = (time.perf_counter() - started) * 1000.0
        print(f"stop latency: {latency_ms:.1f} ms ({line})")
        assert MOVE_RE.match(line), line
        assert latency_ms < 50.0, f"stop too slow: {latency_ms:.1f} ms"
        engine.assert_no_extra_bestmove()

        # T5: ошибочные position не меняют позицию и не принимают плохой FEN/хвост.
        engine.send("position startpos moves e2e4 e7e5 g1f3")
        base_fen = current_fen(engine)
        assert base_fen == (
            "fen: rnbqkbnr/pppp1ppp/8/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R b KQkq - 1 2"
        ), base_fen
        for cmd, needle in [
            ("position startpos moves e2e5", "illegal move: e2e5"),
            ("position startpos moves e2e4x", "illegal move: e2e4x"),
            ("position startpos moves e2e4q", "illegal move: e2e4q"),
            ("position fen bad", "invalid fen"),
            ("position fen 8/8/8/8/8/8/8/8 w - - 0 1", "invalid fen"),
            (
                "position fen r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/"
                "PPPBBPPP/R3K2R w KQkq - 0 1 extra",
                "invalid fen",
            ),
            ("position startpos moves e2e4 extra", "illegal move: extra"),
            ("position startpos extra", "unexpected token after startpos: extra"),
        ]:
            engine.send(cmd)
            line, _ = engine.wait_line(
                lambda s: s.startswith("info string "), 2.0, f"position error for {cmd!r}"
            )
            assert needle in line, (cmd, line)
            if needle == "invalid fen":
                assert line == "info string invalid fen", line
            fen_after = current_fen(engine)
            assert fen_after == base_fen, (cmd, fen_after, base_fen)

        # Валидная position startpos moves ... всё ещё работает.
        engine.send("position startpos moves e2e4")
        assert current_fen(engine) == (
            "fen: rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1"
        )
        engine.send("perft 1")
        engine.wait_line(lambda s: "nodes 20" in s, 5.0, "perft 1 = 20 after valid move")

        # В мате/пате движок обязан отдать bestmove 0000.
        engine.send("position fen 7k/6Q1/6K1/8/8/8/8/8 b - - 0 1")
        engine.send("go movetime 1")
        line, _ = engine.wait_line(bestmove_predicate, 2.0, "bestmove in terminal position")
        assert line == "bestmove 0000", line
        engine.assert_no_extra_bestmove()

        # go infinite не должен присылать bestmove до stop, даже если мат найден.
        engine.send("position fen 7k/8/6K1/8/8/8/8/1Q6 w - - 0 1")
        engine.send("go infinite")
        time.sleep(0.2)
        engine.assert_no_extra_bestmove(0.1)
        engine.send("stop")
        line, _ = engine.wait_line(bestmove_predicate, 2.0, "bestmove after infinite mate")
        assert line == "bestmove b1b8", line
        engine.assert_no_extra_bestmove()

        # Ponder не поддержан: команда не должна запускать поиск.
        engine.send("position startpos")
        engine.send("go ponder movetime 1")
        engine.expect_prefix("info string ponder not supported", 2.0)
        engine.send("isready")
        engine.expect_prefix("readyok", 2.0)
        engine.assert_no_extra_bestmove()

        # U3/U5: строгий разбор go; mate/searchmoves отклоняются явно.
        engine.send("position startpos")
        for cmd, needle in [
            ("go wtime abc movetime 20", "invalid value for wtime"),
            ("go wtime 100abc", "invalid value for wtime"),
            ("go movetime 20x", "invalid value for movetime"),
            ("go depth 1abc", "invalid value for depth"),
            ("go nodes 10x", "invalid value for nodes"),
            ("go wtime -1", "invalid value for wtime"),
            ("go btime -1", "invalid value for btime"),
            ("go winc -1", "invalid value for winc"),
            ("go binc -1", "invalid value for binc"),
            ("go movetime -1", "invalid value for movetime"),
            ("go depth -1", "invalid value for depth"),
            ("go depth 0", "invalid value for depth"),
            ("go nodes -1", "invalid value for nodes"),
            ("go nodes 0", "invalid value for nodes"),
            ("go movestogo 0", "invalid value for movestogo"),
            ("go movestogo -2", "invalid value for movestogo"),
            ("go depth 4294967297", "invalid value for depth"),
            ("go depth 2147483648", "invalid value for depth"),
            ("go movestogo 4294967296", "invalid value for movestogo"),
            ("go movestogo 2147483648", "invalid value for movestogo"),
            ("go wtime 9223372036854775808", "invalid value for wtime"),
            ("go nodes 9223372036854775808", "invalid value for nodes"),
            ("go depth", "missing value for depth"),
            ("go wtime 100 btime", "missing value for btime"),
            ("go wtime 100 depth 4294967297 movetime 20", "invalid value for depth"),
            ("go mate 3", "mate not supported"),
            ("go mate 1 wtime 100", "mate not supported"),
            ("go searchmoves e2e4", "searchmoves not supported"),
            ("go searchmoves e2e4 d2d4 wtime 100", "searchmoves not supported"),
        ]:
            expect_go_rejected(engine, cmd, needle)

        # Неизвестные токены по-прежнему игнорируются, лимиты после них работают.
        engine.send("go unknown_token depth 1")
        line, seen = engine.wait_line(bestmove_predicate, 5.0, "bestmove unknown token")
        assert MOVE_RE.match(line) and line != "bestmove 0000", line
        assert info_depths(seen) and max(info_depths(seen)) == 1, seen
        engine.assert_no_extra_bestmove(0.02)

        # T4/U1: управление временем. Проверяем и нижнюю (movetime не режется
        # вдвое), и верхнюю границу времени хода.
        engine.send("position startpos")
        started = time.perf_counter()
        engine.send("go wtime 1000 btime 1000 winc 100 binc 100")
        line, _ = engine.wait_line(bestmove_predicate, 3.0, "bestmove wtime/btime")
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert MOVE_RE.match(line) and line != "bestmove 0000", line
        assert elapsed_ms < 1500.0, f"wtime/btime too slow: {elapsed_ms:.1f} ms"
        engine.assert_no_extra_bestmove(0.02)

        engine.send("position startpos")
        started = time.perf_counter()
        engine.send("go wtime 1000 btime 1000 movestogo 2")
        line, _ = engine.wait_line(bestmove_predicate, 3.0, "bestmove movestogo 2")
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert MOVE_RE.match(line) and line != "bestmove 0000", line
        assert elapsed_ms < 2000.0, f"movestogo 2 too slow: {elapsed_ms:.1f} ms"
        engine.assert_no_extra_bestmove(0.02)

        engine.send("position startpos")
        started = time.perf_counter()
        engine.send("go wtime 0 btime 0")
        line, _ = engine.wait_line(bestmove_predicate, 3.0, "bestmove zero clock")
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert MOVE_RE.match(line) and line != "bestmove 0000", line
        assert elapsed_ms < 1000.0, f"zero clock too slow: {elapsed_ms:.1f} ms"
        engine.assert_no_extra_bestmove(0.02)

        engine.send("position startpos")
        engine.send(
            "go wtime 9223372036854775807 btime 9223372036854775807 "
            "winc 9223372036854775807 binc 9223372036854775807"
        )
        time.sleep(0.05)
        started = time.perf_counter()
        engine.send("stop")
        line, _ = engine.wait_line(bestmove_predicate, 3.0, "bestmove after huge clock stop")
        stop_ms = (time.perf_counter() - started) * 1000.0
        assert MOVE_RE.match(line) and line != "bestmove 0000", line
        assert stop_ms < 1000.0, f"huge clock stop too slow: {stop_ms:.1f} ms"
        engine.assert_no_extra_bestmove(0.02)

        engine.send("position startpos")
        engine.send("go movetime 9223372036854775807")
        time.sleep(0.05)
        started = time.perf_counter()
        engine.send("stop")
        line, _ = engine.wait_line(bestmove_predicate, 3.0, "bestmove after huge movetime stop")
        stop_ms = (time.perf_counter() - started) * 1000.0
        assert MOVE_RE.match(line) and line != "bestmove 0000", line
        assert stop_ms < 1000.0, f"huge movetime stop too slow: {stop_ms:.1f} ms"
        engine.assert_no_extra_bestmove(0.02)

        engine.send("position startpos")
        started = time.perf_counter()
        engine.send("go movetime 100")
        line, _ = engine.wait_line(bestmove_predicate, 3.0, "bestmove movetime 100")
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert MOVE_RE.match(line) and line != "bestmove 0000", line
        assert 80.0 <= elapsed_ms < 1000.0, f"movetime 100 вне окна: {elapsed_ms:.1f} ms"
        engine.assert_no_extra_bestmove(0.02)

        # Чёрные на очереди: должен использоваться btime, а не wtime.
        engine.send("position startpos moves e2e4")
        started = time.perf_counter()
        engine.send("go wtime 600000 btime 100 depth 16")
        line, _ = engine.wait_line(bestmove_predicate, 5.0, "bestmove black btime")
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert MOVE_RE.match(line) and line != "bestmove 0000", line
        assert elapsed_ms < 1000.0, f"btime для чёрных не сработал: {elapsed_ms:.1f} ms"
        engine.assert_no_extra_bestmove(0.02)

        engine.send("position fen rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR b KQkq - 0 1")
        started = time.perf_counter()
        engine.send("go btime 100 depth 16")
        line, _ = engine.wait_line(bestmove_predicate, 5.0, "bestmove black FEN btime")
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert MOVE_RE.match(line) and line != "bestmove 0000", line
        assert elapsed_ms < 1000.0, f"btime по FEN не сработал: {elapsed_ms:.1f} ms"
        engine.assert_no_extra_bestmove(0.02)

        # U1: TM при наличии depth: малые часы ограничивают поиск, а не depth 16.
        engine.send("position startpos")
        started = time.perf_counter()
        engine.send("go wtime 100 btime 100 depth 16")
        line, _ = engine.wait_line(bestmove_predicate, 5.0, "bestmove TM with depth")
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert MOVE_RE.match(line) and line != "bestmove 0000", line
        assert elapsed_ms < 1000.0, f"TM не ограничил depth 16: {elapsed_ms:.1f} ms"
        engine.assert_no_extra_bestmove(0.02)

        # FEN + ходы.
        engine.send(
            "position fen r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1 "
            "moves e1g1"
        )
        line = current_fen(engine)
        expected = "fen: r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R4RK1 b kq - 1 1"
        assert line == expected, line
        assert engine.proc.poll() is None, "engine crashed on castling move"

        # U7: регистронезависимость команд/опций, ключевые слова go и setoption;
        # FEN-часть (фигуры/права рокировки) не должна портиться.
        engine.send("UCI")
        name, uci_seen = engine.wait_line(lambda s: s == "uciok", 30.0, "uciok after UCI")
        assert any(s.startswith("id name Pike") for s in uci_seen), uci_seen
        assert name == "uciok"
        engine.send("IsReady")
        engine.expect_prefix("readyok", 5.0)
        engine.send("UCINEWGAME")
        engine.send("IsReady")
        engine.expect_prefix("readyok", 5.0)
        engine.send("SETOPTION NAME HASH VALUE 8")
        engine.send("SETOPTION name hash value 4")
        engine.send("IsReady")
        engine.expect_prefix("readyok", 5.0)
        engine.send("SETOPTION NAME HASH VALUE 0")
        line, _ = engine.wait_line(
            lambda s: "invalid Hash value" in s, 2.0, "invalid Hash value uppercase"
        )
        assert line == "info string invalid Hash value", line

        engine.send("POSITION STARTPOS MOVES e2e4")
        assert current_fen(engine) == (
            "fen: rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1"
        )
        engine.send("PERFT 1")
        engine.wait_line(lambda s: "nodes 20" in s, 5.0, "PERFT 1")

        engine.send(
            "POSITION FEN r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/"
            "PPPBBPPP/R3K2R w KQkq - 0 1"
        )
        assert current_fen(engine) == (
            "fen: r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/"
            "PPPBBPPP/R3K2R w KQkq - 0 1"
        )

        engine.send("GO DEPTH 1")
        line, seen = engine.wait_line(bestmove_predicate, 5.0, "bestmove GO DEPTH 1")
        assert MOVE_RE.match(line), line
        assert info_depths(seen) and max(info_depths(seen)) <= 1, seen
        engine.assert_no_extra_bestmove(0.02)

        engine.send("GO MOVETIME 20")
        line, _ = engine.wait_line(bestmove_predicate, 3.0, "bestmove GO MOVETIME")
        assert MOVE_RE.match(line), line
        engine.assert_no_extra_bestmove(0.02)

        engine.send("GO WTIME 100 BTIME 100 WINC 10 BINC 10 MOVETOGO 2 DEPTH 16")
        line, _ = engine.wait_line(bestmove_predicate, 5.0, "bestmove uppercase TM keywords")
        assert MOVE_RE.match(line), line
        engine.assert_no_extra_bestmove(0.02)

        engine.send("position startpos")
        engine.send("GO NODES 100")
        line, seen = engine.wait_line(bestmove_predicate, 5.0, "bestmove GO NODES 100")
        nodes_values = [
            int(m.group(1)) for s in seen for m in [re.search(r" nodes (\d+)", s)] if m
        ]
        assert nodes_values and max(nodes_values) <= 100, nodes_values
        assert MOVE_RE.match(line), line
        engine.assert_no_extra_bestmove(0.02)

        engine.send("GO INFINITE")
        time.sleep(0.1)
        engine.assert_no_extra_bestmove(0.02)
        started = time.perf_counter()
        engine.send("STOP")
        line, _ = engine.wait_line(bestmove_predicate, 2.0, "bestmove after STOP")
        stop_ms = (time.perf_counter() - started) * 1000.0
        assert MOVE_RE.match(line), line
        assert stop_ms < 50.0, f"STOP too slow: {stop_ms:.1f} ms"
        engine.assert_no_extra_bestmove(0.02)

        # U4: стресс на гонку suppress_bestmove при естественном завершении
        # конечного поиска: go depth 1 + немедленные position/ucinewgame.
        # Если поиск успел завершиться до команды, один bestmove допустим;
        # после readyok и дублей быть не должно.
        start_fen = "fen: rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
        e2e4_fen = "fen: rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1"
        for i in range(30):
            use_position = i % 2 == 0
            cmd = "position startpos moves e2e4" if use_position else "ucinewgame"
            expected_fen = e2e4_fen if use_position else start_fen
            engine.send("position startpos")
            engine.send(f"go depth 1\n{cmd}\nisready")
            _, seen = engine.wait_line(lambda s: s == "readyok", 5.0, "readyok in U4 stress")
            best = [s for s in seen if s.startswith("bestmove ")]
            assert len(best) <= 1, (i, cmd, seen)
            if best:
                assert MOVE_RE.match(best[0]), (i, cmd, best)
            assert current_fen(engine) == expected_fen, (i, cmd)
            engine.assert_no_extra_bestmove(0.02)

        # Детерминированно активный конечный поиск глушится position/ucinewgame.
        for cmd in ("position startpos moves e2e4", "ucinewgame"):
            engine.send("position startpos")
            engine.send(f"go depth 6\n{cmd}\nisready")
            _, seen = engine.wait_line(
                lambda s: s == "readyok", 5.0, f"readyok finite active {cmd}"
            )
            assert not any(s.startswith("bestmove ") for s in seen), (cmd, seen)
            engine.assert_no_extra_bestmove(0.02)

        # U4: go depth 1 + немедленные quit/EOF — без bestmove после выхода.
        for mode in ("quit", "eof"):
            stress = Engine(sys.argv[1])
            try:
                stress.send("uci")
                stress.expect_prefix("uciok", 30.0)
                stress.send("position startpos")
                if mode == "quit":
                    stress.send("go depth 1\nquit")
                else:
                    stress.send("go depth 1")
                    assert stress.proc.stdin is not None
                    stress.proc.stdin.close()
                code = stress.wait_exit(5.0)
                assert code == 0, f"{mode} stress exit code {code}"
                stress.assert_no_extra_bestmove(0.02)
                assert not stress.stderr_lines, (
                    f"{mode} stderr not empty: {stress.stderr_lines!r}"
                )
            finally:
                stress.close()

        # QUIT (регистронезависимо) во время infinite: процесс должен завершиться
        # чисто и быстро, без bestmove.
        engine.send("position startpos")
        engine.send("GO INFINITE")
        time.sleep(0.1)
        engine.send("QUIT")
        try:
            code = engine.wait_exit(2.0)
        except subprocess.TimeoutExpired:
            raise AssertionError("engine did not exit on QUIT during search") from None
        assert code == 0, f"exit code {code}"
        engine.assert_no_extra_bestmove(0.1)
        assert not engine.stderr_lines, f"stderr not empty: {engine.stderr_lines!r}"

        # EOF во время поиска: выход без bestmove и без зависания.
        eof_engine = Engine(sys.argv[1])
        try:
            eof_engine.send("uci")
            eof_engine.expect_prefix("uciok", 30.0)
            eof_engine.send("go infinite")
            time.sleep(0.1)
            assert eof_engine.proc.stdin is not None
            eof_engine.proc.stdin.close()
            code = eof_engine.wait_exit(3.0)
            assert code == 0, f"EOF exit code {code}"
            eof_engine.assert_no_extra_bestmove(0.2)
            assert not eof_engine.stderr_lines, f"stderr not empty: {eof_engine.stderr_lines!r}"
        finally:
            eof_engine.close()
    finally:
        engine.close()

    print("uci smoke ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
