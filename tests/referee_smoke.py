#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Дымовые тесты referee.py (stdlib-only)."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from smoke_common import _write_python_executable


def test_referee_timeout_nonfinite_cli() -> None:
    import os
    import subprocess

    repo_root = Path(__file__).resolve().parents[1]
    referee = repo_root / "tools" / "referee.py"

    with tempfile.TemporaryDirectory() as tmp:
        fake_dir = Path(tmp)
        # Пустой fake-модуль chess: импорт в referee проходит без python-chess,
        # а main умирает по parser.error(--timeout) раньше запуска движка.
        (fake_dir / "chess.py").write_text("", encoding="utf-8")
        env = dict(os.environ)
        existing = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = str(fake_dir) + (os.pathsep + existing if existing else "")
        for bad in ("nan", "inf", "0", "-1"):
            proc = subprocess.run(
                [sys.executable, str(referee), "--timeout", bad],
                capture_output=True,
                text=True,
                env=env,
                timeout=15,
            )
            assert proc.returncode == 2, (bad, proc.returncode, proc.stdout, proc.stderr)
            assert "--timeout" in proc.stderr, (bad, proc.stderr)
            assert "конечным положительным" in proc.stderr, (bad, proc.stderr)


def test_referee_info_string_error() -> None:
    import os
    import subprocess

    repo_root = Path(__file__).resolve().parents[1]
    tools_dir = repo_root / "tools"

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # Пустой fake-модуль chess (как в test_referee_timeout_nonfinite_cli):
        # read_until тестируется без настоящего python-chess и без движка.
        (root / "chess.py").write_text("", encoding="utf-8")
        script = root / "check_read_until.py"
        script.write_text(
            "\n".join(
                [
                    "import queue",
                    "import sys",
                    f"sys.path.insert(0, {str(tools_dir)!r})",
                    "import referee",
                    "",
                    "class FakeProc:",
                    "    returncode = None",
                    "    def poll(self):",
                    "        return None",
                    "",
                    "def make_engine(lines):",
                    "    engine = referee.Engine.__new__(referee.Engine)",
                    "    engine.queue = queue.Queue()",
                    "    for line in lines:",
                    "        engine.queue.put(line)",
                    "    engine.proc = FakeProc()",
                    "    engine.stderr_lines = []",
                    "    return engine",
                    "",
                    "# Ошибочный info string до bestmove — EngineError, партия не маскируется.",
                    "engine = make_engine(['info string illegal move e2e5', 'bestmove e2e4'])",
                    "try:",
                    "    engine.read_until('bestmove ', 1.0)",
                    "except referee.EngineError as exc:",
                    "    assert 'engine error: info string illegal move' in str(exc), exc",
                    "else:",
                    "    raise AssertionError('read_until должен падать на info string illegal move')",
                    "",
                    "# Нейтральные info string без маркеров пропускаются как раньше.",
                    "engine = make_engine(['info string ready', 'info depth 1 seldepth 1', 'bestmove e2e4'])",
                    "assert engine.read_until('bestmove ', 1.0) == 'bestmove e2e4'",
                    "print('ok')",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        env = dict(os.environ)
        existing = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = str(root) + (os.pathsep + existing if existing else "")
        proc = subprocess.run(
            [sys.executable, str(script)],
            capture_output=True,
            text=True,
            env=env,
            timeout=15,
        )
        assert proc.returncode == 0, (proc.returncode, proc.stdout, proc.stderr)
        assert "ok" in proc.stdout, proc.stdout


def test_referee_bestmove_wait_movetime_plus_timeout() -> None:
    import os
    import subprocess

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- referee: ожидание bestmove = movetime + timeout ---
        repo_root = Path(__file__).resolve().parents[1]
        tools_dir = repo_root / "tools"
        (root / "chess.py").write_text(
            "\n".join(
                [
                    "WHITE = True",
                    "BLACK = False",
                    "",
                    "class Move:",
                    "    def __init__(self, uci):",
                    "        self.uci = uci",
                    "    @classmethod",
                    "    def from_uci(cls, uci):",
                    "        return cls(uci)",
                    "    def __eq__(self, other):",
                    "        return isinstance(other, Move) and other.uci == self.uci",
                    "    def __hash__(self):",
                    "        return hash(self.uci)",
                    "",
                    "class Board:",
                    "    after_legal = None",
                    "    def __init__(self):",
                    "        self.turn = WHITE",
                    "        self.move_stack = []",
                    "        self.legal_moves = [Move('e2e4'), Move('e7e5')]",
                    "    def copy(self):",
                    "        other = Board.__new__(Board)",
                    "        other.turn = not self.turn",
                    "        other.move_stack = list(self.move_stack)",
                    "        after = Board.after_legal",
                    "        other.legal_moves = list(after) if after is not None else [Move('d7d5'), Move('e7e5')]",
                    "        return other",
                    "    def is_game_over(self, claim_draw=False):",
                    "        return False",
                    "    def fen(self):",
                    "        return 'stub-fen'",
                    "    def push(self, move):",
                    "        self.move_stack.append(move)",
                    "        self.turn = not self.turn",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        script = root / "r21_check_referee_timeout.py"
        script.write_text(
            "\n".join(
                [
                    "import argparse",
                    "import sys",
                    f"sys.path.insert(0, {str(tools_dir)!r})",
                    "import referee",
                    "",
                    "class RecordingEngine:",
                    "    recorded = []",
                    "    def __init__(self, path):",
                    "        self.path = path",
                    "    def start(self):",
                    "        pass",
                    "    def send(self, command):",
                    "        pass",
                    "    def read_until(self, prefix, timeout):",
                    "        RecordingEngine.recorded.append((prefix, timeout))",
                    "        return 'bestmove e2e4'",
                    "    def quit(self):",
                    "        return (0, [])",
                    "",
                    "referee.Engine = RecordingEngine",
                    "args = argparse.Namespace(movetime_ms=1000, timeout=0.05, max_plies=1)",
                    "result = referee.play_game('fake-engine', 0, args)",
                    "assert result.error is None, result",
                    "assert result.illegal is None, result",
                    "assert result.plies == 1, result",
                    "best = [t for p, t in RecordingEngine.recorded if p == 'bestmove ']",
                    "assert len(best) == 1, RecordingEngine.recorded",
                    "assert best[0] > 0.05 + 0.5, best",
                    "assert abs(best[0] - (1000 / 1000.0 + 0.05)) < 1e-9, best",
                    "print('ok', best[0])",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        env = dict(os.environ)
        existing = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = str(root) + (os.pathsep + existing if existing else "")
        proc = subprocess.run(
            [sys.executable, str(script)],
            capture_output=True,
            text=True,
            env=env,
            timeout=15,
        )
        assert proc.returncode == 0, (proc.returncode, proc.stdout, proc.stderr)
        assert "ok" in proc.stdout, proc.stdout


def test_referee_parse_bestmove_strict() -> None:
    import os
    import subprocess

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- referee: строгий разбор bestmove (stub chess, как R21) ---
        repo_root = Path(__file__).resolve().parents[1]
        tools_dir = repo_root / "tools"
        (root / "chess.py").write_text(
            "\n".join([
                "WHITE = True",
                "BLACK = False",
                "",
                "class Move:",
                "    def __init__(self, uci):",
                "        self.uci = uci",
                "    @classmethod",
                "    def from_uci(cls, uci):",
                "        return cls(uci)",
                "    def __eq__(self, other):",
                "        return isinstance(other, Move) and other.uci == self.uci",
                "    def __hash__(self):",
                "        return hash(self.uci)",
                "",
                "class Board:",
                "    after_legal = None",
                "    def __init__(self):",
                "        self.turn = WHITE",
                "        self.move_stack = []",
                "        self.legal_moves = [Move('e2e4'), Move('e7e5')]",
                "    def copy(self):",
                "        other = Board.__new__(Board)",
                "        other.turn = not self.turn",
                "        other.move_stack = list(self.move_stack)",
                "        after = Board.after_legal",
                "        other.legal_moves = list(after) if after is not None else [Move('d7d5'), Move('e7e5')]",
                "        return other",
                "    def is_game_over(self, claim_draw=False):",
                "        return False",
                "    def fen(self):",
                "        return 'stub-fen'",
                "    def push(self, move):",
                "        self.move_stack.append(move)",
                "        self.turn = not self.turn",
                "",
            ]),
            encoding="utf-8",
        )
        referee_script = root / "r22_check_referee.py"
        referee_script.write_text(
            "\n".join([
                "import argparse",
                "import sys",
                f"sys.path.insert(0, {str(tools_dir)!r})",
                "import referee",
                "",
                "assert callable(getattr(referee, '_parse_bestmove_line', None))",
                "valid = {",
                "    'bestmove e2e4': ('e2e4', None),",
                "    'bestmove e7e8q ponder d7d5': ('e7e8q', 'd7d5'),",
                "    'bestmove e2e4 ponder d7d5': ('e2e4', 'd7d5'),",
                "    'bestmove 0000': ('0000', None),",
                "}",
                "for line, expected in valid.items():",
                "    got = referee._parse_bestmove_line(line)",
                "    assert got == expected, (line, got, expected)",
                "for line in ('bestmove e2e4 junk', 'bestmove e2e4 ponder garbage',",
                "             'bestmove e2e4 ponder d7d5 extra', 'bestmove e2e4 ponderd7d5',",
                "             'bestmove', 'bestmove   ', 'bestmove e2e4 ponder'):",
                "    assert referee._parse_bestmove_line(line) is None, line",
                "",
                "class StubEngine:",
                "    line = 'bestmove e2e4'",
                "    prefixes = []",
                "    def __init__(self, path):",
                "        self.path = path",
                "    def start(self):",
                "        pass",
                "    def send(self, command):",
                "        pass",
                "    def read_until(self, prefix, timeout):",
                "        StubEngine.prefixes.append(prefix)",
                "        return StubEngine.line",
                "    def quit(self):",
                "        return (0, [])",
                "",
                "referee.Engine = StubEngine",
                "args = argparse.Namespace(movetime_ms=10, timeout=0.05, max_plies=1)",
                # read_until-совместимый префикс "bestmove " принимается.
                "StubEngine.line = 'bestmove e2e4 ponder d7d5'",
                "result = referee.play_game('fake-engine', 0, args)",
                "assert result.error is None and result.illegal is None, result",
                "assert result.plies == 1, result",
                "assert StubEngine.prefixes and all(p == 'bestmove ' for p in StubEngine.prefixes)",
                "for bad_line, part in (('bestmove e2e4 junk', 'bad bestmove line'),",
                "                       ('bestmove 0000', '0000')):",
                "    StubEngine.line = bad_line",
                "    result = referee.play_game('fake-engine', 0, args)",
                "    assert result.error is None, result",
                "    assert result.illegal is not None and part in result.illegal, result",
                "print('ok')",
                "",
            ]),
            encoding="utf-8",
        )
        env = dict(os.environ)
        existing_path = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = str(root) + (os.pathsep + existing_path if existing_path else "")
        proc = subprocess.run(
            [sys.executable, str(referee_script)],
            capture_output=True, text=True, env=env, timeout=15,
        )
        assert proc.returncode == 0, (proc.returncode, proc.stdout, proc.stderr)
        assert "ok" in proc.stdout, proc.stdout


def test_referee_ponder_legality_and_eof_code() -> None:
    import os
    import subprocess

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- referee: ponder-легальность и EOF-код через stub chess ---
        repo_root = Path(__file__).resolve().parents[1]
        tools_dir = repo_root / "tools"
        (root / "chess.py").write_text(
            "\n".join([
                "WHITE = True",
                "BLACK = False",
                "",
                "class Move:",
                "    def __init__(self, uci):",
                "        self.uci = uci",
                "    @classmethod",
                "    def from_uci(cls, uci):",
                "        return cls(uci)",
                "    def __eq__(self, other):",
                "        return isinstance(other, Move) and other.uci == self.uci",
                "    def __hash__(self):",
                "        return hash(self.uci)",
                "",
                "class Board:",
                "    after_legal = None",
                "    def __init__(self):",
                "        self.turn = WHITE",
                "        self.move_stack = []",
                "        self.legal_moves = [Move('e2e4'), Move('e7e5')]",
                "    def copy(self):",
                "        other = Board.__new__(Board)",
                "        other.turn = not self.turn",
                "        other.move_stack = list(self.move_stack)",
                "        after = Board.after_legal",
                "        other.legal_moves = list(after) if after is not None else [Move('d7d5'), Move('e7e5')]",
                "        return other",
                "    def is_game_over(self, claim_draw=False):",
                "        return False",
                "    def fen(self):",
                "        return 'stub-fen'",
                "    def push(self, move):",
                "        self.move_stack.append(move)",
                "        self.turn = not self.turn",
                "",
            ]),
            encoding="utf-8",
        )
        referee_script = root / "r23_check_referee.py"
        referee_script.write_text(
            "\n".join([
                "import argparse",
                "import queue",
                "import sys",
                f"sys.path.insert(0, {str(tools_dir)!r})",
                "import referee",
                "",
                "class StubEngine:",
                "    line = 'bestmove e2e4'",
                "    def __init__(self, path):",
                "        self.path = path",
                "    def start(self):",
                "        pass",
                "    def send(self, command):",
                "        pass",
                "    def read_until(self, prefix, timeout):",
                "        return StubEngine.line",
                "    def quit(self):",
                "        return (0, [])",
                "",
                "RealEngine = referee.Engine",
                "referee.Engine = StubEngine",
                "args = argparse.Namespace(movetime_ms=10, timeout=0.05, max_plies=1)",
                "# Валидный ponder — легальный ответ после e2e4: ok.",
                "StubEngine.line = 'bestmove e2e4 ponder d7d5'",
                "result = referee.play_game('fake-engine', 0, args)",
                "assert result.error is None and result.illegal is None, result",
                "assert result.plies == 1, result",
                "# Нелегальный ponder a1a8 — illegal (не error).",
                "StubEngine.line = 'bestmove e2e4 ponder a1a8'",
                "result = referee.play_game('fake-engine', 0, args)",
                "assert result.error is None, result",
                "assert result.illegal is not None and 'ponder' in result.illegal, result",
                "# Ponder на мате (нет легальных ответов) — illegal.",
                "import chess as _chess_stub",
                "_chess_stub.Board.after_legal = []",
                "StubEngine.line = 'bestmove e2e4 ponder d7d5'",
                "result = referee.play_game('fake-engine', 0, args)",
                "assert result.error is None, result",
                "assert result.illegal is not None and 'ponder' in result.illegal, result",
                "_chess_stub.Board.after_legal = None",
                "# EOF движка с кодом 7: сообщение содержит 'code 7', не 'code None'.",
                "eng = object.__new__(RealEngine)",
                "class StubProc:",
                "    def poll(self):",
                "        return None",
                "    def wait(self, timeout=None):",
                "        return 7",
                "eng.proc = StubProc()",
                "eng.queue = queue.Queue()",
                "eng.queue.put(None)",
                "eng.stderr_lines = []",
                "try:",
                "    eng.read_until('bestmove ', 1.0)",
                "except referee.EngineError as exc:",
                "    msg = str(exc)",
                "    assert 'code 7' in msg and 'code None' not in msg, msg",
                "else:",
                "    raise AssertionError('EOF с кодом 7 должен давать EngineError')",
                "print('ok')",
                "",
            ]),
            encoding="utf-8",
        )
        env = dict(os.environ)
        existing_path = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = str(root) + (os.pathsep + existing_path if existing_path else "")
        proc = subprocess.run(
            [sys.executable, str(referee_script)],
            capture_output=True, text=True, env=env, timeout=15,
        )
        assert proc.returncode == 0, (proc.returncode, proc.stdout, proc.stderr)
        assert "ok" in proc.stdout, proc.stdout


def test_referee_castling_aliases_utf8_eof() -> None:
    import os
    import subprocess

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- 10-11. referee: castling aliases, invalid UTF-8, EOF code ---
        repo_root = Path(__file__).resolve().parents[1]
        tools_dir = repo_root / "tools"
        (root / "chess.py").write_text(
            "\n".join([
                "WHITE = True",
                "BLACK = False",
                "",
                "class Move:",
                "    def __init__(self, uci):",
                "        self.uci = uci",
                "    @classmethod",
                "    def from_uci(cls, uci):",
                "        return cls(uci)",
                "    def __eq__(self, other):",
                "        return isinstance(other, Move) and other.uci == self.uci",
                "    def __hash__(self):",
                "        return hash(self.uci)",
                "",
                "class Board:",
                "    after_legal = None",
                "    def __init__(self):",
                "        self.turn = WHITE",
                "        self.move_stack = []",
                "        self.legal_moves = [Move('e2e4'), Move('e1h1'), Move('e1a1'), Move('e1g1'), Move('e1c1'), Move('e8h8'), Move('e8a8'), Move('e8g8'), Move('e8c8')]",
                "    def copy(self):",
                "        other = Board.__new__(Board)",
                "        other.turn = not self.turn",
                "        other.move_stack = list(self.move_stack)",
                "        after = Board.after_legal",
                "        other.legal_moves = list(after) if after is not None else [Move('d7d5'), Move('e7e5')]",
                "        return other",
                "    def is_game_over(self, claim_draw=False):",
                "        return False",
                "    def fen(self):",
                "        return 'stub-fen'",
                "    def push(self, move):",
                "        self.move_stack.append(move)",
                "        self.turn = not self.turn",
                "",
            ]),
            encoding="utf-8",
        )
        badutf_ref = root / "r24_badutf_referee"
        _write_python_executable(
            badutf_ref,
            "import sys, time\n"
            "sys.stdout.buffer.write(b'\\xff\\xfe garbage\\n')\n"
            "sys.stdout.buffer.flush()\n"
            "time.sleep(10)\n",
        )
        eof_ref = root / "r24_eof_referee"
        eof_marker = root / "r24_eof.marker"
        _write_python_executable(
            eof_ref,
            "import os, sys, time\n"
            "os.close(1)\n"
            f"open({str(eof_marker)!r}, 'w', encoding='utf-8').write('closed\\n')\n"
            "time.sleep(0.7)\n"
            "sys.exit(3)\n",
        )
        referee_script = root / "r24_check_referee.py"
        referee_script.write_text(
            "\n".join([
                "import argparse",
                "import os",
                "import sys",
                "import time",
                f"sys.path.insert(0, {str(tools_dir)!r})",
                "import chess",
                "import referee",
                "",
                "# 10. Прямой helper неканонических рокировок.",
                "board = chess.Board()",
                "for move, expected in [",
                "    ('e1h1', True), ('e1a1', True), ('e8h8', True), ('e8a8', True),",
                "    ('e1g1', False), ('e1c1', False), ('e8g8', False), ('e8c8', False),",
                "    ('e1e2', False), ('e1f1', False), ('g1f3', False), ('a1a8', False),",
                "]:",
                "    got = referee._is_noncanonical_castling(board, move)",
                "    assert got is expected, (move, got, expected)",
                "assert referee._parse_bestmove_line('bestmove e1h1') == ('e1h1', None)",
                "assert referee._parse_bestmove_line('bestmove e1g1 ponder e8g8') == ('e1g1', 'e8g8')",
                "",
                "class StubEngine:",
                "    line = 'bestmove e1h1'",
                "    def __init__(self, path):",
                "        self.path = path",
                "    def start(self):",
                "        pass",
                "    def send(self, command):",
                "        pass",
                "    def read_until(self, prefix, timeout):",
                "        return StubEngine.line",
                "    def quit(self):",
                "        return (0, [])",
                "",
                "RealEngine = referee.Engine",
                "referee.Engine = StubEngine",
                "args = argparse.Namespace(movetime_ms=10, timeout=0.05, max_plies=1)",
                "# bestmove-алиас рокировки — illegal/non-canonical, не error.",
                "StubEngine.line = 'bestmove e1h1'",
                "result = referee.play_game('fake-engine', 0, args)",
                "assert result.error is None, result",
                "assert result.illegal is not None and 'non-canonical' in result.illegal and 'e1h1' in result.illegal, result",
                "# Каноническая рокировка проходит.",
                "StubEngine.line = 'bestmove e1g1'",
                "result = referee.play_game('fake-engine', 0, args)",
                "assert result.error is None and result.illegal is None and result.plies == 1, result",
                "# Ponder-алиас после основного хода — illegal/non-canonical ponder.",
                "chess.Board.after_legal = [chess.Move('e8a8'), chess.Move('e8g8')]",
                "StubEngine.line = 'bestmove e2e4 ponder e8a8'",
                "result = referee.play_game('fake-engine', 0, args)",
                "assert result.error is None, result",
                "assert result.illegal is not None and 'ponder' in result.illegal and 'non-canonical' in result.illegal, result",
                "# Канонический ponder проходит.",
                "StubEngine.line = 'bestmove e2e4 ponder e8g8'",
                "result = referee.play_game('fake-engine', 0, args)",
                "assert result.error is None and result.illegal is None and result.plies == 1, result",
                "chess.Board.after_legal = None",
                "referee.Engine = RealEngine",
                "",
                "# 9. referee invalid UTF-8: decode-ошибка быстро, не timeout.",
                f"eng = RealEngine({str(badutf_ref)!r})",
                "started = time.perf_counter()",
                "try:",
                "    eng.read_until('uciok', 10.0)",
                "    raise AssertionError('битый UTF-8 должен давать EngineError')",
                "except referee.EngineError as exc:",
                "    elapsed = time.perf_counter() - started",
                "    msg = str(exc)",
                "    assert elapsed < 2.0, (elapsed, msg)",
                "    assert 'decode' in msg or 'UnicodeDecodeError' in msg or 'read' in msg, msg",
                "    assert 'timeout' not in msg.lower(), msg",
                "finally:",
                "    eng.kill()",
                "",
                "# 11. EOF после close(stdout)+sleep: синхронизация через marker,",
                "# а не стартом таймера после Popen (планировщик мог съесть sleep).",
                f"eng = RealEngine({str(eof_ref)!r})",
                "_marker_deadline = time.perf_counter() + 5.0",
                f"while not os.path.exists({str(eof_marker)!r}):",
                "    assert time.perf_counter() < _marker_deadline, 'marker EOF fake не появился за 5 с'",
                "    time.sleep(0.01)",
                "started = time.perf_counter()",
                "try:",
                "    eng.read_until('bestmove ', 5.0)",
                "    raise AssertionError('EOF с кодом 3 должен давать EngineError')",
                "except referee.EngineError as exc:",
                "    elapsed = time.perf_counter() - started",
                "    msg = str(exc)",
                "    assert 'code 3' in msg and 'code None' not in msg, msg",
                "    assert 0.3 <= elapsed < 4.0, (elapsed, msg)",
                "finally:",
                "    try:",
                "        eng.kill()",
                "    except Exception:",
                "        pass",
                "print('r24 referee ok')",
                "",
            ]),
            encoding="utf-8",
        )
        env = dict(os.environ)
        existing_path = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = str(root) + (os.pathsep + existing_path if existing_path else "")
        proc = subprocess.run(
            [sys.executable, str(referee_script)],
            capture_output=True, text=True, env=env, timeout=30,
        )
        assert proc.returncode == 0, (proc.returncode, proc.stdout, proc.stderr)
        assert "r24 referee ok" in proc.stdout, proc.stdout
        assert eof_marker.is_file(), "EOF fake обязан был создать marker после close(1)"


def test_referee_bestmove_tab_and_garbage() -> None:
    import os
    import subprocess

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- 12. referee: таб после bestmove, bestmovefoo, голое/мусор ---
        repo_root = Path(__file__).resolve().parents[1]
        tools_dir = repo_root / "tools"
        (root / "chess.py").write_text(
            "\n".join(
                [
                    "WHITE = True",
                    "BLACK = False",
                    "",
                    "class Move:",
                    "    def __init__(self, uci):",
                    "        self.uci = uci",
                    "    @classmethod",
                    "    def from_uci(cls, uci):",
                    "        return cls(uci)",
                    "    def __eq__(self, other):",
                    "        return isinstance(other, Move) and other.uci == self.uci",
                    "    def __hash__(self):",
                    "        return hash(self.uci)",
                    "",
                    "class Board:",
                    "    after_legal = None",
                    "    def __init__(self):",
                    "        self.turn = WHITE",
                    "        self.move_stack = []",
                    "        self.legal_moves = [Move('e2e4'), Move('e7e5')]",
                    "    def copy(self):",
                    "        other = Board.__new__(Board)",
                    "        other.turn = not self.turn",
                    "        other.move_stack = list(self.move_stack)",
                    "        after = Board.after_legal",
                    "        other.legal_moves = list(after) if after is not None else [Move('d7d5'), Move('e7e5')]",
                    "        return other",
                    "    def is_game_over(self, claim_draw=False):",
                    "        return False",
                    "    def fen(self):",
                    "        return 'stub-fen'",
                    "    def push(self, move):",
                    "        self.move_stack.append(move)",
                    "        self.turn = not self.turn",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        referee_script = root / "r25_check_referee.py"
        referee_script.write_text(
            "\n".join(
                [
                    "import argparse",
                    "import queue",
                    "import sys",
                    f"sys.path.insert(0, {str(tools_dir)!r})",
                    "import referee",
                    "",
                    "# Строгий парсер: таб после bestmove легален.",
                    "assert referee._parse_bestmove_line('bestmove\\te2e4') == ('e2e4', None)",
                    "assert referee._parse_bestmove_line('bestmove e2e4') == ('e2e4', None)",
                    "assert referee._parse_bestmove_line('bestmove') is None",
                    "assert referee._parse_bestmove_line('bestmovefoo e2e4') is None",
                    "",
                    "class StubProc:",
                    "    def poll(self):",
                    "        return 0",
                    "    def wait(self, timeout=None):",
                    "        return 0",
                    "",
                    "def queued_engine(lines):",
                    "    eng = object.__new__(referee.Engine)",
                    "    eng.queue = queue.Queue()",
                    "    for line in lines:",
                    "        eng.queue.put(line)",
                    "    eng.stderr_lines = []",
                    "    eng.read_error = None",
                    "    eng.proc = StubProc()",
                    "    return eng",
                    "",
                    "# read_until: bestmove<TAB> принимается, bestmovefoo пропускается.",
                    "eng = queued_engine(['bestmovefoo e2e4', 'bestmove\\te2e4'])",
                    "assert eng.read_until('bestmove ', 1.0) == 'bestmove\\te2e4'",
                    "# uciok/readyok не сломаны.",
                    "eng = queued_engine(['id name stub', 'uciok'])",
                    "assert eng.read_until('uciok', 1.0) == 'uciok'",
                    "eng = queued_engine(['readyok'])",
                    "assert eng.read_until('readyok', 1.0) == 'readyok'",
                    "",
                    "class StubEngine:",
                    "    line = 'bestmove e2e4'",
                    "    def __init__(self, path):",
                    "        self.path = path",
                    "    def start(self):",
                    "        pass",
                    "    def send(self, command):",
                    "        pass",
                    "    def read_until(self, prefix, timeout):",
                    "        return StubEngine.line",
                    "    def quit(self):",
                    "        return (0, [])",
                    "",
                    "RealEngine = referee.Engine",
                    "referee.Engine = StubEngine",
                    "args = argparse.Namespace(movetime_ms=10, timeout=0.05, max_plies=1)",
                    "# Таб-форма в play_game: легальный ход.",
                    "StubEngine.line = 'bestmove\\te2e4'",
                    "result = referee.play_game('fake-engine', 0, args)",
                    "assert result.error is None and result.illegal is None and result.plies == 1, result",
                    "# Голое bestmove и мусор — illegal, не error.",
                    "for bad_line in ('bestmove', 'garbage', 'bestmovefoo e2e4'):",
                    "    StubEngine.line = bad_line",
                    "    result = referee.play_game('fake-engine', 0, args)",
                    "    assert result.error is None, (bad_line, result)",
                    "    assert result.illegal is not None, (bad_line, result)",
                    "referee.Engine = RealEngine",
                    "print('r25 referee ok')",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        env = dict(os.environ)
        existing_path = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = str(root) + (os.pathsep + existing_path if existing_path else "")
        proc = subprocess.run(
            [sys.executable, str(referee_script)],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        assert proc.returncode == 0, (proc.returncode, proc.stdout, proc.stderr)
        assert "r25 referee ok" in proc.stdout, proc.stdout


def test_referee_leading_whitespace_bestmove() -> None:
    import os
    import subprocess

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- 5. referee leading-whitespace bestmove (стаб chess, подпроцесс) ---
        repo_root = Path(__file__).resolve().parents[1]
        tools_dir = repo_root / "tools"
        (root / "chess.py").write_text(
            '''WHITE = True
BLACK = False

class Move:
    def __init__(self, uci):
        self.uci = uci
    @classmethod
    def from_uci(cls, uci):
        return cls(uci)
    def __eq__(self, other):
        return isinstance(other, Move) and other.uci == self.uci
    def __hash__(self):
        return hash(self.uci)

class Board:
    after_legal = None
    def __init__(self):
        self.turn = WHITE
        self.move_stack = []
        self.legal_moves = [Move('e2e4'), Move('e7e5')]
    def copy(self):
        other = Board.__new__(Board)
        other.turn = not self.turn
        other.move_stack = list(self.move_stack)
        after = Board.after_legal
        other.legal_moves = list(after) if after is not None else [Move('d7d5'), Move('e7e5')]
        return other
    def is_game_over(self, claim_draw=False):
        return False
    def fen(self):
        return 'stub-fen'
    def push(self, move):
        self.move_stack.append(move)
        self.turn = not self.turn
''',
            encoding="utf-8",
        )
        referee_script = root / "r26_check_referee.py"
        referee_script.write_text(
            "import argparse\n"
            "import queue\n"
            "import sys\n"
            "import time\n"
            f"sys.path.insert(0, {str(tools_dir)!r})\n"
            "import referee\n"
            "\n"
            "# Строгий парсер: ведущий whitespace и таб после bestmove легальны.\n"
            "assert referee._parse_bestmove_line(' bestmove e2e4') == ('e2e4', None)\n"
            "assert referee._parse_bestmove_line('  bestmove\\te2e4') == ('e2e4', None)\n"
            "assert referee._parse_bestmove_line('bestmove') is None\n"
            "assert referee._parse_bestmove_line('bestmove ') is None\n"
            "assert referee._parse_bestmove_line('bestmove garbage') is None\n"
            "assert referee._parse_bestmove_line('bestmovefoo e2e4') is None\n"
            "assert referee._parse_bestmove_line('info bestmove e2e4') is None\n"
            "\n"
            "class StubProc:\n"
            "    def poll(self):\n"
            "        return 0\n"
            "    def wait(self, timeout=None):\n"
            "        return 0\n"
            "\n"
            "def queued_engine(lines):\n"
            "    eng = object.__new__(referee.Engine)\n"
            "    eng.queue = queue.Queue()\n"
            "    for line in lines:\n"
            "        eng.queue.put(line)\n"
            "    eng.stderr_lines = []\n"
            "    eng.read_error = None\n"
            "    eng.proc = StubProc()\n"
            "    return eng\n"
            "\n"
            "# read_until: ведущие пробелы/таб принимаются сразу, foo/info пропускаются.\n"
            "for lines, expected in (\n"
            "    ([' bestmove e2e4'], ' bestmove e2e4'),\n"
            "    (['  bestmove\\te2e4'], '  bestmove\\te2e4'),\n"
            "    (['bestmovefoo e2e4', 'info depth 1 bestmove e2e4', ' bestmove e2e4'], ' bestmove e2e4'),\n"
            "):\n"
            "    started = time.monotonic()\n"
            "    got = queued_engine(lines).read_until('bestmove ', 2.0)\n"
            "    assert got == expected, (lines, got)\n"
            "    assert time.monotonic() - started < 2.0, lines\n"
            "# Голое bestmove матчится сразу (дальше парсер даст illegal), не по timeout.\n"
            "started = time.monotonic()\n"
            "assert queued_engine(['bestmove']).read_until('bestmove ', 5.0) == 'bestmove'\n"
            "assert time.monotonic() - started < 2.0\n"
            "\n"
            "class StubEngine:\n"
            "    line = 'bestmove e2e4'\n"
            "    def __init__(self, path):\n"
            "        self.path = path\n"
            "    def start(self):\n"
            "        pass\n"
            "    def send(self, command):\n"
            "        pass\n"
            "    def read_until(self, prefix, timeout):\n"
            "        return StubEngine.line\n"
            "    def quit(self):\n"
            "        return (0, [])\n"
            "\n"
            "RealEngine = referee.Engine\n"
            "referee.Engine = StubEngine\n"
            "args = argparse.Namespace(movetime_ms=10, timeout=0.05, max_plies=1)\n"
            "for good_line in (' bestmove e2e4', '  bestmove\\te2e4'):\n"
            "    StubEngine.line = good_line\n"
            "    result = referee.play_game('fake-engine', 0, args)\n"
            "    assert result.error is None and result.illegal is None and result.plies == 1, (good_line, result)\n"
            "for bad_line in ('bestmove', 'bestmove ', 'bestmove garbage', 'bestmovefoo e2e4', 'info bestmove e2e4'):\n"
            "    StubEngine.line = bad_line\n"
            "    result = referee.play_game('fake-engine', 0, args)\n"
            "    assert result.error is None, (bad_line, result)\n"
            "    assert result.illegal is not None and result.plies == 0, (bad_line, result)\n"
            "referee.Engine = RealEngine\n"
            "print('r26 referee ok')\n",
            encoding="utf-8",
        )
        env = dict(os.environ)
        existing_path = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = str(root) + (os.pathsep + existing_path if existing_path else "")
        proc = subprocess.run(
            [sys.executable, str(referee_script)],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        assert proc.returncode == 0, (proc.returncode, proc.stdout, proc.stderr)
        assert "r26 referee ok" in proc.stdout, proc.stdout


def test_referee_movetime_and_info_string() -> None:
    import os
    import subprocess

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- 5. referee movetime + leading-whitespace info string ---
        repo_root = Path(__file__).resolve().parents[1]
        tools_dir = repo_root / "tools"
        ref_root = root / "r27_referee"
        ref_root.mkdir()
        (ref_root / "chess.py").write_text("", encoding="utf-8")
        ref_env = dict(os.environ)
        existing_path = ref_env.get("PYTHONPATH", "")
        ref_env["PYTHONPATH"] = str(ref_root) + (os.pathsep + existing_path if existing_path else "")
        for bad_cli in ("100000000000000000000", "9" * 401, str(2**31), "-1"):
            proc_bad = subprocess.run(
                [sys.executable, str(tools_dir / "referee.py"), "--movetime-ms", bad_cli],
                capture_output=True,
                text=True,
                env=ref_env,
                timeout=15,
            )
            assert proc_bad.returncode == 2, (bad_cli, proc_bad.returncode, proc_bad.stderr)
            assert "--movetime-ms" in proc_bad.stderr, (bad_cli, proc_bad.stderr)

        (ref_root / "chess.py").write_text(
            '''WHITE = True
BLACK = False

class Move:
    def __init__(self, uci):
        self.uci = uci
    @classmethod
    def from_uci(cls, uci):
        return cls(uci)
    def __eq__(self, other):
        return isinstance(other, Move) and other.uci == self.uci
    def __hash__(self):
        return hash(self.uci)

class Board:
    after_legal = None
    def __init__(self):
        self.turn = WHITE
        self.move_stack = []
        self.legal_moves = [Move('e2e4'), Move('e7e5')]
    def copy(self):
        other = Board.__new__(Board)
        other.turn = not self.turn
        other.move_stack = list(self.move_stack)
        after = Board.after_legal
        other.legal_moves = list(after) if after is not None else [Move('d7d5'), Move('e7e5')]
        return other
    def is_game_over(self, claim_draw=False):
        return False
    def fen(self):
        return 'stub-fen'
    def push(self, move):
        self.move_stack.append(move)
        self.turn = not self.turn
''',
            encoding="utf-8",
        )
        referee_script = ref_root / "r27_check_referee.py"
        referee_script.write_text(
            "import argparse\n"
            "import queue\n"
            "import sys\n"
            "import time\n"
            f"sys.path.insert(0, {str(tools_dir)!r})\n"
            "import referee\n"
            "\n"
            "# movetime: битые значения — ValueError (не OverflowError);\n"
            "# 0/1/100/INT_MAX допустимы.\n"
            "for bad in (10**20, 10**400, 2**31, -1, True, 100.0, '100'):\n"
            "    try:\n"
            "        referee._validate_movetime_ms(bad)\n"
            "    except OverflowError as exc:\n"
            "        raise AssertionError(f'movetime {bad!r}: OverflowError: {exc}') from exc\n"
            "    except ValueError as exc:\n"
            "        assert '--movetime-ms' in str(exc), exc\n"
            "    else:\n"
            "        raise AssertionError(f'movetime {bad!r} должен отвергаться')\n"
            "for good in (0, 1, 100, 2**31 - 1):\n"
            "    assert referee._validate_movetime_ms(good) == good, good\n"
            "\n"
            "class StubProc:\n"
            "    def poll(self):\n"
            "        return 0\n"
            "    def wait(self, timeout=None):\n"
            "        return 0\n"
            "\n"
            "def queued_engine(lines):\n"
            "    eng = object.__new__(referee.Engine)\n"
            "    eng.queue = queue.Queue()\n"
            "    for line in lines:\n"
            "        eng.queue.put(line)\n"
            "    eng.stderr_lines = []\n"
            "    eng.read_error = None\n"
            "    eng.proc = StubProc()\n"
            "    return eng\n"
            "\n"
            "# Ведущий пробел/таб перед ошибочным info string: EngineError\n"
            "# сразу, а не пропуск к bestmove и не timeout.\n"
            "for lines in ([' info string invalid fen: bad', 'bestmove e2e4'], ['\\tinfo string invalid fen: bad', 'bestmove e2e4']):\n"
            "    started = time.monotonic()\n"
            "    try:\n"
            "        queued_engine(lines).read_until('bestmove ', 5.0)\n"
            "    except referee.EngineError as exc:\n"
            "        assert time.monotonic() - started < 2.0, (lines, exc)\n"
            "        assert 'info string invalid fen: bad' in str(exc), exc\n"
            "    else:\n"
            "        raise AssertionError(f'read_until должен падать: {lines!r}')\n"
            "# Нейтральный info string с ведущим пробелом пропускается.\n"
            "started = time.monotonic()\n"
            "got = queued_engine([' info string ready', 'bestmove e2e4']).read_until('bestmove ', 5.0)\n"
            "assert got == 'bestmove e2e4', got\n"
            "assert time.monotonic() - started < 2.0\n"
            "\n"
            "starts = []\n"
            "class StubEngine:\n"
            "    line = 'bestmove e2e4'\n"
            "    def __init__(self, path):\n"
            "        starts.append(path)\n"
            "        self.path = path\n"
            "    def start(self):\n"
            "        pass\n"
            "    def send(self, command):\n"
            "        pass\n"
            "    def read_until(self, prefix, timeout):\n"
            "        return StubEngine.line\n"
            "    def quit(self):\n"
            "        return (0, [])\n"
            "\n"
            "RealEngine = referee.Engine\n"
            "referee.Engine = StubEngine\n"
            "# Программный play_game с битым movetime: ValueError до запуска\n"
            "# движков (StubEngine ни разу не создан).\n"
            "for bad in (10**20, 10**400, 2**31, -1, True, '100'):\n"
            "    starts.clear()\n"
            "    bad_args = argparse.Namespace(movetime_ms=bad, timeout=0.05, max_plies=1)\n"
            "    try:\n"
            "        referee.play_game('fake-engine', 0, bad_args)\n"
            "    except ValueError as exc:\n"
            "        assert '--movetime-ms' in str(exc), exc\n"
            "        assert starts == [], starts\n"
            "    else:\n"
            "        raise AssertionError(f'play_game movetime={bad!r} должен падать ValueError')\n"
            "# Валидные 0 и INT_MAX в play_game со стабом работают.\n"
            "for good in (0, 1, 100, 2**31 - 1):\n"
            "    good_args = argparse.Namespace(movetime_ms=good, timeout=0.05, max_plies=1)\n"
            "    result = referee.play_game('fake-engine', 0, good_args)\n"
            "    assert result.error is None and result.illegal is None and result.plies == 1, (good, result)\n"
            "referee.Engine = RealEngine\n"
            "print('r27 referee ok')\n",
            encoding="utf-8",
        )
        proc_ref = subprocess.run(
            [sys.executable, str(referee_script)],
            capture_output=True,
            text=True,
            env=ref_env,
            timeout=30,
        )
        assert proc_ref.returncode == 0, (proc_ref.returncode, proc_ref.stdout, proc_ref.stderr)
        assert "r27 referee ok" in proc_ref.stdout, proc_ref.stdout


def main() -> int:
    test_referee_timeout_nonfinite_cli()
    test_referee_info_string_error()
    test_referee_bestmove_wait_movetime_plus_timeout()
    test_referee_parse_bestmove_strict()
    test_referee_ponder_legality_and_eof_code()
    test_referee_castling_aliases_utf8_eof()
    test_referee_bestmove_tab_and_garbage()
    test_referee_leading_whitespace_bestmove()
    test_referee_movetime_and_info_string()
    print("referee smoke ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
