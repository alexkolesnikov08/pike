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

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=2)
        self.stdout_thread.join(timeout=1.0)
        self.stderr_thread.join(timeout=1.0)


def bestmove_predicate(line: str) -> bool:
    return line.startswith("bestmove ")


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
        engine.assert_no_extra_bestmove(0.05)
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
        engine.assert_no_extra_bestmove(0.05)
        engine.send("position startpos")
        engine.send("go movetime 50")
        line, _ = engine.wait_line(bestmove_predicate, 5.0, "bestmove after ucinewgame during infinite")
        assert MOVE_RE.match(line) and line != "bestmove 0000", line
        engine.assert_no_extra_bestmove()

        # go nodes: лимит узлов в info не превышен.
        engine.send("position startpos")
        engine.send("go nodes 100")
        line, seen = engine.wait_line(bestmove_predicate, 5.0, "bestmove nodes 100")
        nodes_values = [
            int(m.group(1)) for s in seen for m in [re.search(r" nodes (\d+)", s)] if m
        ]
        assert nodes_values and max(nodes_values) <= 100, nodes_values
        assert MOVE_RE.match(line), line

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

        # stop должен отвечать быстро, в том числе в режиме infinite.
        engine.send("go infinite")
        time.sleep(0.15)
        started = time.perf_counter()
        engine.send("stop")
        line, _ = engine.wait_line(bestmove_predicate, 1.0, "bestmove after stop")
        latency_ms = (time.perf_counter() - started) * 1000.0
        print(f"stop latency: {latency_ms:.1f} ms ({line})")
        assert MOVE_RE.match(line), line
        assert latency_ms < 100.0, f"stop too slow: {latency_ms:.1f} ms"
        engine.assert_no_extra_bestmove()

        # Нелегальный ход не должен менять позицию и ронять движок.
        for bad in ("e2e5", "e2e4x", "e2e4q"):
            engine.send(f"position startpos moves {bad}")
            answer, _ = engine.wait_line(lambda s: "illegal move" in s, 2.0, "illegal move message")
            assert bad in answer, answer
        engine.send("position startpos")
        engine.send("perft 1")
        engine.wait_line(lambda s: "nodes 20" in s, 5.0, "perft 1 = 20 after rejected move")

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

        # Управление временем: часы, нулевой остаток, огромные часы (UBSan),
        # огромный movetime, явный movetime не должен резаться 50%-гейтом soft.
        engine.send("position startpos")
        engine.send("go wtime 1000 btime 1000 winc 100 binc 100")
        line, _ = engine.wait_line(bestmove_predicate, 5.0, "bestmove wtime/btime")
        assert MOVE_RE.match(line) and line != "bestmove 0000", line
        engine.assert_no_extra_bestmove()

        engine.send("position startpos")
        engine.send("go wtime 0 btime 0")
        line, _ = engine.wait_line(bestmove_predicate, 3.0, "bestmove zero clock")
        assert MOVE_RE.match(line) and line != "bestmove 0000", line
        engine.assert_no_extra_bestmove()

        engine.send("position startpos")
        engine.send(
            "go wtime 9223372036854775807 btime 9223372036854775807 "
            "winc 9223372036854775807 binc 9223372036854775807"
        )
        time.sleep(0.05)
        engine.send("stop")
        line, _ = engine.wait_line(bestmove_predicate, 3.0, "bestmove after huge clock stop")
        assert MOVE_RE.match(line) and line != "bestmove 0000", line
        engine.assert_no_extra_bestmove()

        engine.send("position startpos")
        engine.send("go movetime 9223372036854775807")
        time.sleep(0.05)
        engine.send("stop")
        line, _ = engine.wait_line(bestmove_predicate, 3.0, "bestmove after huge movetime stop")
        assert MOVE_RE.match(line) and line != "bestmove 0000", line
        engine.assert_no_extra_bestmove()

        engine.send("position startpos")
        started = time.perf_counter()
        engine.send("go movetime 100")
        line, _ = engine.wait_line(bestmove_predicate, 3.0, "bestmove movetime 100")
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert MOVE_RE.match(line) and line != "bestmove 0000", line
        assert elapsed_ms >= 50.0, f"movetime 100 вернулся слишком рано: {elapsed_ms:.1f} ms"
        engine.assert_no_extra_bestmove()

        # FEN + ходы.
        engine.send(
            "position fen r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1 "
            "moves e1g1"
        )
        engine.send("d")
        line, _ = engine.wait_line(lambda s: s.startswith("fen: "), 2.0, "display fen")
        expected = "fen: r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R4RK1 b kq - 1 1"
        assert line == expected, line
        assert engine.proc.poll() is None, "engine crashed on castling move"

        # quit во время infinite: процесс должен завершиться чисто и быстро.
        engine.send("go infinite")
        time.sleep(0.1)
        engine.send("quit")
        try:
            code = engine.wait_exit(2.0)
        except subprocess.TimeoutExpired:
            raise AssertionError("engine did not exit on quit during search") from None
        assert code == 0, f"exit code {code}"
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
