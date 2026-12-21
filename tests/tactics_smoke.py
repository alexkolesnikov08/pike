#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Дымовые тесты tactics.py (stdlib-only)."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import measure
import tactics
from smoke_common import (
    STS_SMOKE_FIXTURE,
    _write_python_executable,
    expect_value_error,
)


def test_tactics_parse_epd() -> None:

    fen = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"

    def rejected(root: Path, name: str, line: str) -> None:
        path = root / f"{name}.epd"
        path.write_text(line + "\n", encoding="utf-8")
        try:
            tactics.parse_epd(path)
        except ValueError:
            pass
        else:
            raise AssertionError(f"EPD должен отвергаться: {line!r}")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        def accepted(name: str, line: str) -> dict:
            path = root / f"{name}.epd"
            path.write_text(line + "\n", encoding="utf-8")
            positions = tactics.parse_epd(path)
            assert len(positions) == 1, positions
            return positions[0]

        # BOM (utf-8-sig): первое поле FEN без \ufeff, позиция парсится.
        bom_path = root / "bom.epd"
        bom_path.write_bytes(b"\xef\xbb\xbf" + f'{fen} ; c9 "e2e4"; id "bom";\n'.encode())
        bom_positions = tactics.parse_epd(bom_path)
        assert len(bom_positions) == 1, bom_positions
        assert bom_positions[0]["fen"] == fen + " 0 1", bom_positions[0]
        assert "\ufeff" not in bom_positions[0]["fen"], bom_positions[0]
        assert bom_positions[0]["bestmove"] == "e2e4", bom_positions[0]

        # c9 с UCI-ходом принимается; промоушен в верхнем регистре -> lower.
        # (R20: промоушен легален только с белой пешкой на 7-й горизонтали.)
        fen_promo = "7k/4P3/8/8/8/8/8/4K3 w - -"
        pos = accepted("c9_uci", f'{fen} ; c9 "e2e4"; id "a";')
        assert pos["bestmove"] == "e2e4" and pos["fen"] == fen + " 0 1", pos
        pos = accepted("c9_promo", f'{fen_promo} ; c9 "e7e8Q"; id "b";')
        assert pos["bestmove"] == "e7e8q", pos

        # bm с UCI/LAN-ходом без c9 принимается (и операцией, и STS-стилем в первом сегменте).
        pos = accepted("bm_uci_op", f"{fen} ; bm e2e4; id \"c\";")
        assert pos["bestmove"] == "e2e4", pos
        pos = accepted("bm_lan_sts", f"{fen} bm g1f3 ; id \"d\";")
        assert pos["bestmove"] == "g1f3", pos

        # Битый FEN (структура четырёх полей) отвергается с путём/строкой:
        # раньше «garbage tokens here stuff» проходил как FEN, движок его
        # отклонял, а воркер молча считал предыдущую позицию.
        rejected(root, "fen_garbage", 'garbage tokens here stuff ; c9 "e2e4";')
        rejected(
            root, "fen_board9",
            f'{fen.replace("8/8/8/8/PPPPPPPP", "9/8/8/8/PPPPPPPP")} ; c9 "e2e4";',
        )
        rejected(
            root, "fen_board_short_row",
            f'{fen.replace("pppppppp/8/", "ppppppp/8/", 1)} ; c9 "e2e4";',
        )
        rejected(
            root, "fen_board_bad_piece",
            f'{fen.replace("rnbqkbnr", "rnbqkbxr")} ; c9 "e2e4";',
        )
        rejected(
            root, "fen_side_bad",
            f'{fen.replace(" w KQkq", " x KQkq")} ; c9 "e2e4";',
        )
        rejected(
            root, "fen_castling_dup",
            f'{fen.replace("KQkq", "KKkq")} ; c9 "e2e4";',
        )
        rejected(
            root, "fen_castling_bad",
            f'{fen.replace("KQkq", "KXkq")} ; c9 "e2e4";',
        )
        rejected(root, "fen_ep_bad_file", f'{fen[:-2]} i3 ; c9 "e2e4";')
        rejected(root, "fen_ep_bad_rank", f'{fen[:-2]} e9 ; c9 "e2e4";')
        # Валидные EP: реально достижимые позиции (пешка соперника позади
        # ep, ep-клетка и клетка старта двойного хода пусты) — ранг 6 при
        # ходе белых, ранг 3 при ходе чёрных.
        fen_ep_w = "rnbqkbnr/pppp1ppp/8/4p3/8/8/PPPPPPPP/RNBQKBNR w KQkq e6"
        pos_ep = accepted("fen_ep_ok_w", f'{fen_ep_w} ; c9 "e2e4";')
        assert pos_ep["fen"] == fen_ep_w + " 0 1", pos_ep
        fen_ep_b = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3"
        # При ходе чёрных легальный c9 — двойной ход чёрной пешки e7e5.
        pos_ep_b = accepted("fen_ep_ok_b", f'{fen_ep_b} ; c9 "e7e5";')
        assert pos_ep_b["fen"] == fen_ep_b + " 0 1", pos_ep_b
        assert pos_ep_b["bestmove"] == "e7e5", pos_ep_b
        # EP любого другого ранга семантически невозможна: e1/e3 при
        # ходе белых и e6 при ходе чёрных отвергаются.
        rejected(root, "fen_ep_e1_w", f'{fen[:-2]} e1 ; c9 "e2e4";')
        rejected(root, "fen_ep_e3_w", f'{fen[:-2]} e3 ; c9 "e2e4";')
        fen_b = fen.replace(" w KQkq -", " b KQkq -")
        rejected(root, "fen_ep_e6_b", f'{fen_b[:-2]} e6 ; c9 "e2e4";')
        # Семантика EP (как Position::parse_fen): одного ранга мало.
        # e6/e3 на стартовой доске отвергаются (нет пешки позади ep).
        rejected(root, "fen_ep_e6_start", f'{fen[:-2]} e6 ; c9 "e2e4";')
        rejected(root, "fen_ep_e3_start", f'{fen_b[:-2]} e3 ; c9 "e2e4";')
        # ep-клетка занята.
        rejected(
            root, "fen_ep_e6_occupied",
            'rnbqkbnr/pppp1ppp/4N3/4p3/8/8/PPPPPPPP/RNBQKBNR w KQkq e6 ; c9 "e2e4";',
        )
        rejected(
            root, "fen_ep_e3_occupied",
            'rnbqkbnr/pppppppp/8/8/4P3/4N3/PPPP1PPP/RNBQKBNR b KQkq e3 ; c9 "e2e4";',
        )
        # Нет пешки соперника позади ep (e5/e4 пустые).
        rejected(
            root, "fen_ep_e6_no_pawn",
            'rnbqkbnr/pppp1ppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq e6 ; c9 "e2e4";',
        )
        rejected(
            root, "fen_ep_e3_no_pawn",
            'rnbqkbnr/pppppppp/8/8/8/8/PPPP1PPP/RNBQKBNR b KQkq e3 ; c9 "e2e4";',
        )
        # Клетка старта двойного хода занята (e7/e2).
        rejected(
            root, "fen_ep_e6_start_occupied",
            'rnbqkbnr/pppppppp/8/4p3/8/8/PPPPPPPP/RNBQKBNR w KQkq e6 ; c9 "e2e4";',
        )
        rejected(
            root, "fen_ep_e3_start_occupied",
            'rnbqkbnr/pppppppp/8/8/4P3/8/PPPPPPPP/RNBQKBNR b KQkq e3 ; c9 "e2e4";',
        )
        # Соседние цифры пустых клеток (11111111) запрещены, как в Position::set.
        rejected(
            root, "fen_adjacent_digits",
            f'{fen.replace("8/8/8/8/", "11111111/8/8/8/")} ; c9 "e2e4";',
        )
        # Ровно один король каждого цвета: пустая доска, нет чёрного,
        # два белых — отвергаются.
        rejected(root, "fen_no_kings", '8/8/8/8/8/8/8/8 w - - ; c9 "e2e4";')
        rejected(
            root, "fen_no_black_king",
            f'{fen.replace("rnbqkbnr", "rnbq1bnr")} ; c9 "e2e4";',
        )
        rejected(
            root, "fen_two_white_kings",
            f'{fen.replace("RNBQKBNR", "RNBKKBNR")} ; c9 "e2e4";',
        )
        # Пешки на 1-й/8-й горизонталях невозможны.
        rejected(
            root, "fen_pawn_rank8",
            f'{fen.replace("rnbqkbnr", "Pnbqkbnr")} ; c9 "e2e4";',
        )
        rejected(
            root, "fen_pawn_rank1",
            f'{fen.replace("RNBQKBNR", "PNBQKBNR")} ; c9 "e2e4";',
        )
        # Права рокировки согласованы с фигурами: KQkq без королей/ладей
        # на стартовых полях (и K без ладьи h1 при наличии короля) — ошибка;
        # стартовая позиция с KQkq выше принимается как позитивный контроль.
        rejected(
            root, "fen_castling_empty_board",
            '4k3/8/8/8/8/8/8/4K3 w KQkq - ; c9 "e2e4";',
        )
        rejected(
            root, "fen_castling_no_rook_h1",
            f'{fen.replace("RNBQKBNR", "RNBQKBN1")} ; c9 "e2e4";',
        )
        # Невозможный материал и шах неходящего короля (зеркало
        # Position::parse_fen): чёрный король под ферзём/пешкой/конём/
        # слоном при ходе белых, белый король под чёрной пешкой при
        # ходе чёрных, соседние короли, >16 фигур, 9 пешек, лишний
        # ферзь сверх бюджета превращений — всё отвергается.
        for name, bad_fen_board in (
            ("fen_bk_in_check_queen_w", "4k3/4Q3/8/8/8/8/8/4K3 w - -"),
            ("fen_bk_in_check_pawn_w", "8/8/8/4k3/3P4/8/8/4K3 w - -"),
            ("fen_bk_in_check_knight_w", "8/8/8/4k3/8/3N4/8/4K3 w - -"),
            ("fen_bk_in_check_bishop_w", "1B6/8/8/4k3/8/8/8/4K3 w - -"),
            ("fen_wk_in_check_pawn_b", "4k3/8/8/3p4/4K3/8/8/8 b - -"),
            ("fen_adjacent_kings_w", "8/8/8/8/8/8/3kK3/8 w - -"),
            ("fen_adjacent_kings_b", "8/8/8/8/8/8/3kK3/8 b - -"),
            ("fen_too_many_pieces", "4k3/8/8/8/8/1N6/PPPPPPPP/RNBQKBNR w - -"),
            ("fen_nine_pawns", "4k3/8/8/8/8/P7/PPPPPPPP/4K3 w - -"),
            ("fen_extra_queen_budget", "4k3/8/8/8/8/8/PPPPPPPP/QQ2K3 w - -"),
        ):
            rejected(root, name, f'{bad_fen_board} ; c9 "e2e4";')
        # Ходящая сторона под шахом — допустимо (белый король e1 под
        # ладьёй e2, чёрный король чист); ферзь за своей пешкой не бьёт
        # короля; второй ферзь при 7 пешках укладывается в бюджет
        # превращений (extra=1 <= 8-7).
        for name, ok_fen_board, ok_move in (
            ("fen_stm_in_check_ok", "4k3/8/8/8/8/8/4r3/4K3 w - -", "e1e2"),
            ("fen_blocked_queen_ok", "4k3/4P3/4Q3/8/8/8/8/4K3 w - -", "e1e2"),
            ("fen_promo_budget_ok", "4k3/8/8/8/8/8/1PPPPPPP/QQ2K3 w - -", "e2e4"),
        ):
            pos_ok = accepted(name, f'{ok_fen_board} ; c9 "{ok_move}";')
            assert pos_ok["fen"] == ok_fen_board + " 0 1", pos_ok
            assert pos_ok["bestmove"] == ok_move, pos_ok

        # Реальная STS-сюита (1188 позиций) проходит структурную проверку.
        if tactics.DEFAULT_SUITE.is_file():
            assert len(tactics.parse_epd(tactics.DEFAULT_SUITE)) == 1188

        rejected(root, "c9_san", f'{fen} ; c9 "Nf6"; id "e";')
        rejected(root, "bm_san_op", f'{fen} ; bm Nf6; id "f";')
        rejected(root, "bm_san_sts", f"{fen} bm Nf6 ; id \"g\";")
        rejected(root, "no_c9_bm", f'{fen} ; id "h";')

        # LAN-разделители x/-/=(промоушен) нормализуются в lower UCI
        # и в c9, и в bm (операцией и STS-стилем в первом сегменте).
        # (R20: взятия/промоушены — в позициях, где они легальны.)
        fen_capture = "rnbqkbnr/ppp1pppp/8/3p4/4P3/8/PPPP1PPP/RNBQKBNR w KQkq -"
        # После нормализации e7xe8=Q/E7-e8=Q -> e7e8q это ход вперёд, поэтому
        # e8 обязана быть пустой (разделитель x/- при нормализации теряется).
        fen_promo_empty = "7k/4P3/8/8/8/8/8/4K3 w - -"
        for name, line, expected in (
            ("c9_x", f'{fen_capture} ; c9 "e4xd5"; id "i";', "e4d5"),
            ("c9_dash", f'{fen} ; c9 "e2-e4"; id "j";', "e2e4"),
            ("c9_x_promo_eq", f'{fen_promo_empty} ; c9 "e7xe8=Q"; id "k";', "e7e8q"),
            ("c9_dash_promo_eq", f'{fen_promo_empty} ; c9 "e7-e8=Q"; id "l";', "e7e8q"),
            ("bm_x_op", f"{fen_capture} ; bm e4xd5; id \"m\";", "e4d5"),
            ("bm_dash_op", f"{fen} ; bm e2-e4; id \"n\";", "e2e4"),
            ("bm_x_promo_sts", f"{fen_promo_empty} bm e7xe8=Q ; id \"o\";", "e7e8q"),
            ("bm_dash_promo_sts", f"{fen_promo_empty} bm e7-e8=Q ; id \"p\";", "e7e8q"),
        ):
            pos_lan = accepted(name, line)
            assert pos_lan["bestmove"] == expected, (name, pos_lan)

        # SAN по-прежнему отвергается с понятным сообщением: Nf6, exd5, e4.
        for name, line in (
            ("c9_san_pawn_capture", f'{fen} ; c9 "exd5"; id "q";'),
            ("c9_san_pawn", f'{fen} ; c9 "e4"; id "r";'),
            ("bm_san_pawn_capture", f"{fen} ; bm exd5; id \"s\";"),
        ):
            path = root / f"{name}.epd"
            path.write_text(line + "\n", encoding="utf-8")
            try:
                tactics.parse_epd(path)
            except ValueError as exc:
                assert "UCI" in str(exc) or "SAN" in str(exc), exc
            else:
                raise AssertionError(f"SAN должен отвергаться: {line!r}")

        # Ход из клетки в ту же (from == to) — не ход ни в UCI, ни в LAN:
        # _normalized_uci_move возвращает None, parse_epd на c9/bm падает.
        for bad_move in ("a1a1", "a1-a1", "a1xa1", "e2e2", "e2-e2", "a1a1q"):
            assert tactics._normalized_uci_move(bad_move) is None, bad_move
        assert tactics._normalized_uci_move("e2-e4") == "e2e4"
        assert tactics._normalized_uci_move("e7xe8=Q") == "e7e8q"
        rejected(root, "c9_same_square", f'{fen} ; c9 "a1a1"; id "t";')
        rejected(root, "c9_same_square_dash", f'{fen} ; c9 "a1-a1"; id "u";')
        rejected(root, "c9_same_square_x", f'{fen} ; c9 "e2xe2"; id "v";')
        rejected(root, "bm_same_square_op", f'{fen} ; bm a1a1; id "w";')
        rejected(root, "bm_same_square_sts", f"{fen} bm e2-e2 ; id \"x\";")


def test_tactics_engine_opts() -> None:

    assert tactics.parse_engine_opt("option.Hash=32") == ("Hash", "32")
    assert tactics.parse_engine_opt("option.Threads=1") == ("Threads", "1")
    assert tactics.validate_engine_opts(["option.Hash=32", "option.Threads=1"]) == [
        ("Hash", "32"),
        ("Threads", "1"),
    ]

    for bad in ("depth=1", "option.Hash", "option.=32", "option.Hash=", "option.Hash=  "):
        for func in (tactics.parse_engine_opt, lambda o: tactics.validate_engine_opts([o])):
            try:
                func(bad)
            except ValueError:
                pass
            else:
                raise AssertionError(f"опция должна отвергаться: {bad!r}")


def test_tactics_empty_sha256_rejected() -> None:
    import argparse


    # Пустой/пробельный SHA не отключает проверку, а отвергается;
    # не-hex и короткая строка — тоже.
    for bad in ("", "   ", "xyz", "a" * 63, "g" * 64, None):
        try:
            tactics.validate_sha256_arg(bad)
        except ValueError as exc:
            assert "--sha256" in str(exc), exc
            assert "не отключает" in str(exc), exc
        else:
            raise AssertionError(f"sha256={bad!r} должен отвергаться")

    # Дефолт и фактический SHA своей сюиты проходят валидацию арг-та.
    assert tactics.validate_sha256_arg(tactics.EXPECTED_SHA) == tactics.EXPECTED_SHA
    assert tactics.validate_sha256_arg("A" * 64) == "a" * 64

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        suite = root / "suite.epd"
        suite.write_text("not-an-epd\n", encoding="utf-8")
        actual_sha = measure.sha256_file(suite)
        assert tactics.validate_sha256_arg(actual_sha) == actual_sha

        def run_args(sha256: str, out_dir: Path) -> argparse.Namespace:
            return argparse.Namespace(
                engine_opt=[],
                engine_cmd="./engine",
                engine_name="E",
                engine_args="",
                timeout=10.0,
                movetime_ms=100,
                suite=str(suite),
                sha256=sha256,
                jobs=1,
                out_dir=str(out_dir),
                allow_small=True,
            )

        # Пустой --sha256 через cmd_run: ValueError до создания out_dir,
        # движок не запускается.
        out_empty = root / "out_empty"
        try:
            tactics.cmd_run(run_args("", out_empty))
        except ValueError as exc:
            assert "--sha256" in str(exc) and "не отключает" in str(exc), exc
        else:
            raise AssertionError("пустой --sha256 должен отвергаться в cmd_run")
        assert not out_empty.exists(), out_empty

        # Фактический SHA своей сюиты проверку SHA проходит: дальше
        # падение уже на разборе EPD, а не на несовпадении SHA, и без out_dir.
        out_actual = root / "out_actual"
        try:
            tactics.cmd_run(run_args(actual_sha, out_actual))
        except ValueError as exc:
            assert "SHA256 сюиты не совпадает" not in str(exc), exc
        else:
            raise AssertionError("битый EPD должен падать на разборе")
        assert not out_actual.exists(), out_actual

        # Дефолтный EXPECTED_SHA против чужой сюиты — несовпадение SHA.
        out_default = root / "out_default"
        try:
            tactics.cmd_run(run_args(tactics.EXPECTED_SHA, out_default))
        except ValueError as exc:
            assert "SHA256 сюиты не совпадает" in str(exc), exc
        else:
            raise AssertionError("чужой SHA должен отвергаться в cmd_run")
        assert not out_default.exists(), out_default


def test_tactics_jobs_guard() -> None:
    import argparse


    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # jobs проверяются до out_dir (и до чтения сюиты): даже с
        # несуществующей сюитой ошибка именно про --jobs.
        for bad_jobs in (0, -1, -8):
            out_dir = root / f"out_jobs_{bad_jobs}"
            args = argparse.Namespace(
                jobs=bad_jobs,
                engine_opt=[],
                engine_cmd="./engine",
                engine_name="E",
                engine_args="",
                timeout=10.0,
                movetime_ms=100,
                suite=str(root / "missing.epd"),
                sha256=tactics.EXPECTED_SHA,
                out_dir=str(out_dir),
                allow_small=True,
            )
            try:
                tactics.cmd_run(args)
            except ValueError as exc:
                assert "--jobs" in str(exc) and ">= 1" in str(exc), exc
            else:
                raise AssertionError(f"jobs={bad_jobs!r} должен отвергаться")
            assert not out_dir.exists(), out_dir


def test_tactics_worker_bad_timeout() -> None:

    with tempfile.TemporaryDirectory() as tmp:
        missing = str(Path(tmp) / "no-such-engine")
        for bad in (float("inf"), float("-inf"), float("nan"), 0, 0.0, -1, -0.5):
            try:
                tactics.WorkerEngine(missing, "", [], bad)
            except ValueError as exc:
                # Ошибка именно про timeout и до запуска процесса:
                # несуществующий cmd не должен превращать её в FileNotFoundError.
                assert "timeout" in str(exc), exc
            else:
                raise AssertionError(f"timeout={bad!r} должен отвергаться")


def test_tactics_run_worker_start_and_bad_bestmove() -> None:
    import shlex


    fen = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"

    def pos(index: int) -> dict[str, str]:
        return {"index": str(index), "id": f"p{index}", "fen": fen + " 0 1", "bestmove": "e2e4"}

    broken_body = "\n".join(
        [
            "import sys",
            'mode = sys.argv[1] if len(sys.argv) > 1 else "garbage"',
            "for line in sys.stdin:",
            "    command = line.strip()",
            '    if command == "uci":',
            '        print("uciok", flush=True)',
            '    elif command == "isready":',
            '        print("readyok", flush=True)',
            '    elif command.startswith("go"):',
            '        print(f"bestmove {mode}", flush=True)',
            '    elif command == "quit":',
            "        break",
            "",
        ]
    )

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        # (а) Движок не стартует: без исключения, записи с ошибкой на все позиции чанка.
        results = tactics.run_worker(
            [pos(1), pos(2)], str(root / "missing-engine"), "", [], 50, 2.0
        )
        assert len(results) == 2, results
        for res in results:
            assert res["move"] == "?" and res["solved"] is False, res
            assert res["error"], res

        # (б) Битый bestmove: запись с непустым error, а не error=None.
        script = root / "broken_engine.py"
        script.write_text(broken_body, encoding="utf-8")
        for mode in ("garbage", "0000", "a1a1"):
            results = tactics.run_worker(
                [pos(1)],
                sys.executable,
                f"{shlex.quote(str(script))} {mode}",
                [],
                50,
                2.0,
            )
            assert len(results) == 1, results
            assert results[0]["move"] == "?" and results[0]["solved"] is False, results[0]
            assert results[0]["error"], results[0]


def test_tactics_run_worker_restart() -> None:
    import shlex


    fen = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"

    def pos(index: int) -> dict[str, str]:
        return {"index": str(index), "id": f"p{index}", "fen": fen + " 0 1", "bestmove": "e2e4"}

    # Первый процесс завершается на первом go (EOF без bestmove), второй отвечает ходом.
    restart_body = "\n".join(
        [
            "import sys",
            "from pathlib import Path",
            "counter = Path(sys.argv[1])",
            "move = sys.argv[2]",
            "for line in sys.stdin:",
            "    command = line.strip()",
            '    if command == "uci":',
            '        print("uciok", flush=True)',
            '    elif command == "isready":',
            '        print("readyok", flush=True)',
            '    elif command.startswith("go"):',
            '        count = int(counter.read_text(encoding="utf-8").strip() or "0") if counter.exists() else 0',
            "        count += 1",
            '        counter.write_text(str(count), encoding="utf-8")',
            "        if count == 1:",
            "            sys.exit(0)",
            '        print(f"bestmove {move}", flush=True)',
            '    elif command == "quit":',
            "        break",
            "",
        ]
    )

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        script = root / "restart_engine.py"
        script.write_text(restart_body, encoding="utf-8")
        counter = root / "counter.txt"
        results = tactics.run_worker(
            [pos(1), pos(2)],
            sys.executable,
            f"{shlex.quote(str(script))} {shlex.quote(str(counter))} e2e4",
            [],
            50,
            2.0,
        )
        # Исключение/EOF первого движка не уносит весь чанк: первая позиция
        # с ошибкой, вторая решена перезапущенным движком.
        assert len(results) == 2, results
        assert results[0]["move"] == "?" and results[0]["solved"] is False, results[0]
        assert results[0]["error"], results[0]
        assert results[1]["move"] == "e2e4" and results[1]["solved"] is True, results[1]
        assert results[1]["error"] is None, results[1]
        assert counter.read_text(encoding="utf-8") == "2"


def test_tactics_move_re_and_ponder_suffix() -> None:
    import shlex


    fen = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"

    # Напрямую MOVE_RE: валидный ponder-суффикс (и промоушен) принимается,
    # возвращается основной ход; битый ponder/лишний мусор/0000 — нет.
    # MOVE_RE проверяет только синтаксис: легальность ponder в позиции
    # после основного хода WorkerEngine.solve проверяет отдельно ниже
    # (например, e1d1q после e7e8q синтаксически проходит, но нелегален).
    valid = {
        "bestmove e2e4": ("e2e4", None),
        "bestmove e2e4 ponder d7d5": ("e2e4", "d7d5"),
        "bestmove e7e8q": ("e7e8q", None),
        "bestmove e7e8q ponder h8h7": ("e7e8q", "h8h7"),
    }
    for line, (main_move, ponder) in valid.items():
        match = tactics.MOVE_RE.match(line)
        assert match is not None, line
        assert match.group(1) == main_move, (line, match.groups())
        assert match.group(2) == ponder, (line, match.groups())

    invalid = [
        "bestmove e2e4 ponder garbage",
        "bestmove e2e4 ponder zzzz",
        "bestmove e2e4 ponder d7d5 junk",
        "bestmove e2e4 ponder d7d5 extra",
        "bestmove e2e4 junk",
        "bestmove e2e4 ponder",
        "bestmove 0000",
        "bestmove 0000 ponder d7d5",
        "bestmove garbage",
    ]
    for line in invalid:
        assert tactics.MOVE_RE.match(line) is None, line

    # Фейковый движок в стиле test_tactics_run_worker_*: mode — весь хвост
    # после "bestmove ", печатается как есть.
    ponder_body = "\n".join(
        [
            "import sys",
            'mode = sys.argv[1] if len(sys.argv) > 1 else "garbage"',
            "for line in sys.stdin:",
            "    command = line.strip()",
            '    if command == "uci":',
            '        print("uciok", flush=True)',
            '    elif command == "isready":',
            '        print("readyok", flush=True)',
            '    elif command.startswith("go"):',
            '        print(f"bestmove {mode}", flush=True)',
            '    elif command == "quit":',
            "        break",
            "",
        ]
    )

    def pos(bestmove: str, pos_fen: str | None = None) -> dict[str, str]:
        return {"index": "1", "id": "p1", "fen": pos_fen or fen + " 0 1", "bestmove": bestmove}

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        script = root / "ponder_engine.py"
        script.write_text(ponder_body, encoding="utf-8")

        def run_one(
            bestmove_tail: str, expected_bestmove: str, pos_fen: str | None = None
        ) -> dict:
            results = tactics.run_worker(
                [pos(expected_bestmove, pos_fen)],
                sys.executable,
                f"{shlex.quote(str(script))} {shlex.quote(bestmove_tail)}",
                [],
                50,
                2.0,
            )
            assert len(results) == 1, results
            return results[0]

        # Валидный ponder: основной ход возвращается, позиция решена.
        res = run_one("e2e4 ponder d7d5", "e2e4")
        assert res["move"] == "e2e4" and res["solved"] is True, res
        assert res["error"] is None, res
        # Промоушен с ponder: чёрный король после e8q обязан уйти (h8h7).
        promo_fen = "7k/4P3/8/8/8/8/8/4K3 w - - 0 1"
        res = run_one("e7e8q ponder h8h7", "e7e8q", promo_fen)
        assert res["move"] == "e7e8q" and res["solved"] is True, res
        assert res["error"] is None, res
        # Прежняя фикстура R20/R21: e1d1q после промоушена нелегален
        # (белый король не ходящая сторона) -> RuntimeError в solve,
        # через run_worker — move "?" и ошибка с "ponder".
        res = run_one("e7e8q ponder e1d1q", "e7e8q", promo_fen)
        assert res["move"] == "?" and res["solved"] is False, res
        assert res["error"] and "ponder" in res["error"], res
        # Нелегальные ponder на старте: a1a8 (чужая фигура), e7e8q
        # (промоушен не с той клетки/взятие своего короля), e1d1q.
        for tail in ("e2e4 ponder a1a8", "e2e4 ponder e7e8q", "e2e4 ponder e1d1q"):
            res = run_one(tail, "e2e4")
            assert res["move"] == "?" and res["solved"] is False, res
            assert res["error"] and "ponder" in res["error"], res
        # Легальный ponder после рокировки: e8c8 проходит, e8g8 — нет
        # (ладья f1 после рокировки белых бьёт f8).
        castle_fen = "r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1"
        res = run_one("e1g1 ponder e8c8", "e1g1", castle_fen)
        assert res["move"] == "e1g1" and res["solved"] is True, res
        assert res["error"] is None, res
        res = run_one("e1g1 ponder e8g8", "e1g1", castle_fen)
        assert res["move"] == "?" and res["solved"] is False, res
        assert res["error"] and "ponder" in res["error"], res
        # Легальный ponder после взятия на проходе как основного хода.
        ep_fen = "rnbqkbnr/ppp1pppp/8/3pP3/8/8/PPPP1PPP/RNBQKBNR w KQkq d6 0 1"
        res = run_one("e5d6 ponder a7a5", "e5d6", ep_fen)
        assert res["move"] == "e5d6" and res["solved"] is True, res
        assert res["error"] is None, res
        res = run_one("e5d6 ponder d7d5", "e5d6", ep_fen)
        assert res["move"] == "?" and res["solved"] is False, res
        assert res["error"] and "ponder" in res["error"], res
        # Сам ponder — взятие на проходе: после d2d4 чёрная пешка e4
        # легально берёт e4d3 EP; e4d2 без EP-основания нелегален.
        ep_ponder_fen = "rnbqkbnr/pppppppp/8/8/4p3/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
        res = run_one("d2d4 ponder e4d3", "d2d4", ep_ponder_fen)
        assert res["move"] == "d2d4" and res["solved"] is True, res
        assert res["error"] is None, res
        res = run_one("d2d4 ponder e4d2", "d2d4", ep_ponder_fen)
        assert res["move"] == "?" and res["solved"] is False, res
        assert res["error"] and "ponder" in res["error"], res
        # Сам ponder — промоушен: c2c1q легален, c2c1 без суффикса — нет.
        promo_ponder_fen = "8/8/8/8/8/8/k1p5/4K3 w - - 0 1"
        res = run_one("e1f1 ponder c2c1q", "e1f1", promo_ponder_fen)
        assert res["move"] == "e1f1" and res["solved"] is True, res
        assert res["error"] is None, res
        res = run_one("e1f1 ponder c2c1", "e1f1", promo_ponder_fen)
        assert res["move"] == "?" and res["solved"] is False, res
        assert res["error"] and "ponder" in res["error"], res
        # Битый ponder / лишний мусор: через WorkerEngine.solve — ошибка.
        for tail in (
            "e2e4 ponder garbage",
            "e2e4 ponder zzzz",
            "e2e4 ponder d7d5 junk",
            "0000",
            "a1a1",
            "a1a1 ponder e2e4",
            "e2e4 ponder a1a1",
        ):
            res = run_one(tail, "e2e4")
            assert res["move"] == "?" and res["solved"] is False, res
            assert res["error"], res

        # Напрямую WorkerEngine.solve возвращает основной ход при ponder.
        engine = tactics.WorkerEngine(
            sys.executable,
            f"{shlex.quote(str(script))} {shlex.quote('e2e4 ponder d7d5')}",
            [],
            2.0,
        )
        try:
            assert engine.solve(fen + " 0 1", 50) == "e2e4"
        finally:
            engine.close()

        # Прямо WorkerEngine.solve на bestmove a1a1 бросает RuntimeError
        # (не возвращает ход из клетки в неё же как валидный).
        same_engine = tactics.WorkerEngine(
            sys.executable,
            f"{shlex.quote(str(script))} {shlex.quote('a1a1')}",
            [],
            2.0,
        )
        try:
            try:
                same_engine.solve(fen + " 0 1", 50)
            except RuntimeError as exc:
                assert "a1a1" in str(exc), exc
            else:
                raise AssertionError("bestmove a1a1 должен давать RuntimeError")
        finally:
            same_engine.close()

        # Прямо WorkerEngine.solve: нелегальный ponder — RuntimeError
        # с "ponder", легальный ponder после промоушена — основной ход.
        bad_ponder_engine = tactics.WorkerEngine(
            sys.executable,
            f"{shlex.quote(str(script))} {shlex.quote('e7e8q ponder e1d1q')}",
            [],
            2.0,
        )
        try:
            try:
                bad_ponder_engine.solve(promo_fen, 50)
            except RuntimeError as exc:
                assert "ponder" in str(exc) and "e1d1q" in str(exc), exc
            else:
                raise AssertionError("нелегальный ponder должен давать RuntimeError")
        finally:
            bad_ponder_engine.close()
        good_ponder_engine = tactics.WorkerEngine(
            sys.executable,
            f"{shlex.quote(str(script))} {shlex.quote('e7e8q ponder h8h7')}",
            [],
            2.0,
        )
        try:
            assert good_ponder_engine.solve(promo_fen, 50) == "e7e8q"
        finally:
            good_ponder_engine.close()


def test_tactics_cmd_compare_rejects_errors() -> None:
    import argparse
    import contextlib
    import io
    import json


    def write_payload(
        root: Path,
        name: str,
        engine_name: str,
        solved_flags: list[bool],
        error_indices=(),
        *,
        indices=None,
        fens=None,
        bestmoves=None,
        solved_header="auto",
        score_header="auto",
        positions_header="auto",
        moves=None,
        drop_record_fields=(),
        drop_fields=(),
        suite_sha256="a" * 64,
        errors_header="auto",
    ) -> Path:
        results = []
        for pos, solved in enumerate(solved_flags):
            i = pos + 1
            error = "RuntimeError: boom" if i in error_indices else None
            record = {
                "index": str(indices[pos]) if indices is not None else str(i),
                "id": f"p{i}",
                "fen": (
                    fens[pos]
                    if fens is not None
                    else "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
                ),
                "bestmove": bestmoves[pos] if bestmoves is not None else "e2e4",
                # Инвариант честной записи: solved == (move == bestmove).
                "move": (
                    moves[pos]
                    if moves is not None
                    else ("e2e4" if solved else "d2d4")
                ),
                "solved": solved,
                "elapsed_ms": 1.0,
                "error": error,
            }
            for field in drop_record_fields:
                record.pop(field, None)
            results.append(record)
        solved_count = sum(1 for solved in solved_flags if solved)
        payload = {
            "schema": "pike.tactics.result/1",
            "suite_sha256": suite_sha256,
            "movetime_ms": 100,
            "engine_name": engine_name,
            "errors": (
                sum(1 for r in results if r.get("error") is not None)
                if errors_header == "auto"
                else errors_header
            ),
            "positions": len(results) if positions_header == "auto" else positions_header,
            "solved": solved_count if solved_header == "auto" else solved_header,
            "score": (
                solved_count / len(solved_flags)
                if score_header == "auto"
                else score_header
            ),
            "results": results,
        }
        for field in drop_fields:
            payload.pop(field, None)
        path = root / name
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def expect_value_error(a_path: Path, b_path: Path, *parts: str) -> str:
        try:
            tactics.cmd_compare(
                argparse.Namespace(a=str(a_path), b=str(b_path), json=None)
            )
        except ValueError as exc:
            msg = str(exc)
            for part in parts:
                assert part in msg, (part, exc)
            return msg
        raise AssertionError(f"cmd_compare должен падать: {a_path} vs {b_path}")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        clean_a = write_payload(root, "a_clean.json", "A", [True, True, False])
        clean_b = write_payload(root, "b_clean.json", "B", [True, False, False])

        # (а) Чистый vs чистый: возвращает 0, корректная печать и solved_a/solved_b в JSON.
        compare_json = root / "compare.json"
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            rc = tactics.cmd_compare(
                argparse.Namespace(a=str(clean_a), b=str(clean_b), json=str(compare_json))
            )
        assert rc == 0, rc
        out_text = printed.getvalue()
        assert "A=A 2/3" in out_text and "B=B 1/3" in out_text, out_text
        compare_payload = json.loads(compare_json.read_text(encoding="utf-8"))
        assert compare_payload["solved_a"] == 2, compare_payload
        assert compare_payload["solved_b"] == 1, compare_payload
        assert compare_payload["positions"] == 3, compare_payload

        # (а1) Дублирующиеся index -> ValueError.
        dup_a = write_payload(
            root, "a_dup.json", "A", [True, True, False], indices=[1, 1, 2]
        )
        expect_value_error(dup_a, clean_b, "дублирующиеся index", "1")

        # (а2) Поддельные заголовки solved/score/positions -> ValueError.
        expect_value_error(
            write_payload(root, "a_bad_solved.json", "A", [True, True, False], solved_header=99),
            clean_b,
            "solved в заголовке",
            "99",
            "2",
        )
        expect_value_error(
            clean_a,
            write_payload(root, "b_bad_score.json", "B", [True, False, False], score_header=0.99),
            "score в заголовке",
        )
        expect_value_error(
            write_payload(root, "a_bad_positions.json", "A", [True, True, False], positions_header=99),
            clean_b,
            "positions в заголовке",
            "99",
        )

        # (а3) Расхождение fen/bestmove по одному индексу между A и B -> ValueError.
        expect_value_error(
            write_payload(
                root, "a_bad_fen.json", "A", [True, True, False],
                fens=[
                    "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
                    "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1",
                    "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
                ],
                # Вторая запись: ход чёрных, легальный ход — e7e5 (а не
                # дефолтный e2e4 белых): иначе payload падал бы на
                # проверке легальности хода, а не на расхождении fen.
                bestmoves=["e2e4", "e7e5", "e2e4"],
                moves=["e2e4", "e7e5", "d2d4"],
            ),
            clean_b,
            "index=2",
            "fen",
        )
        expect_value_error(
            clean_a,
            write_payload(
                root, "b_bad_bestmove.json", "B", [True, False, False],
                bestmoves=["e2e4", "e2e4", "d2d4"],
            ),
            "index=3",
            "bestmove",
        )

        # (а4) Подделка solved относительно move/bestmove -> ValueError.
        # solved=True при move != bestmove.
        expect_value_error(
            write_payload(
                root, "a_forged_solved.json", "A", [True, True, False],
                moves=["d2d4", "e2e4", "d2d4"],
            ),
            clean_b,
            "index=1",
            "solved",
            "move",
        )
        # move == bestmove при solved=False.
        expect_value_error(
            write_payload(
                root, "a_forged_unsolved.json", "A", [True, False, False],
                moves=["e2e4", "e2e4", "d2d4"],
            ),
            clean_b,
            "index=2",
            "solved",
            "move",
        )

        # (а5) Отсутствие поля move в записях -> ValueError (не KeyError).
        expect_value_error(
            write_payload(
                root, "a_no_move.json", "A", [True, True, False],
                drop_record_fields=("move",),
            ),
            clean_b,
            "move",
        )

        # (а6) Отсутствие обязательных верхнеуровневых полей по одному ->
        # ValueError с именем поля (не KeyError/AttributeError из .get()).
        for field in ("suite_sha256", "movetime_ms", "engine_name", "results"):
            expect_value_error(
                write_payload(
                    root,
                    f"a_no_{field}.json",
                    "A",
                    [True, True, False],
                    drop_fields=(field,),
                ),
                clean_b,
                field,
            )

        # (а7) Пустые/не того типа обязательные заголовки и не-список
        # results -> ValueError.
        def mutated(source: Path, name: str, mutate) -> Path:
            data = json.loads(source.read_text(encoding="utf-8"))
            mutate(data)
            path = root / name
            path.write_text(json.dumps(data), encoding="utf-8")
            return path

        for name, mutate, part in (
            (
                "a_empty_suite.json",
                lambda d: d.__setitem__("suite_sha256", ""),
                "suite_sha256",
            ),
            (
                "a_empty_engine.json",
                lambda d: d.__setitem__("engine_name", ""),
                "engine_name",
            ),
            (
                "a_str_movetime.json",
                lambda d: d.__setitem__("movetime_ms", "100"),
                "movetime_ms",
            ),
            (
                "a_results_dict.json",
                lambda d: d.__setitem__("results", {}),
                "results",
            ),
        ):
            expect_value_error(mutated(clean_a, name, mutate), clean_b, part)

        # (а8) Payload не dict (список) -> ValueError, а не AttributeError.
        list_path = root / "a_list_payload.json"
        list_path.write_text(json.dumps([{"index": "1"}]), encoding="utf-8")
        expect_value_error(list_path, clean_b)

        # (а9) movetime_ms строго положительный int (продюсер пишет только
        # такой): -5/0/100.5/100.0/строка/bool -> ValueError.
        for bad_mt in (-5, 0, 100.5, 100.0, "100", True, False, None):
            bad_path = mutated(
                clean_a,
                f"a_bad_movetime_{abs(hash(repr(bad_mt))) % 10**8}.json",
                lambda d, v=bad_mt: d.__setitem__("movetime_ms", v),
            )
            expect_value_error(bad_path, clean_b, "movetime_ms")
        # Корректный положительный int по-прежнему принимается (clean выше).

        # (а10) positions обязателен: отсутствие -> ValueError; неверный
        # (не равен len(results), отрицательный, bool, float, строка) ->
        # ValueError. Продюсер всегда пишет positions.
        expect_value_error(
            write_payload(
                root, "a_no_positions.json", "A", [True, True, False],
                drop_fields=("positions",),
            ),
            clean_b,
            "positions",
        )
        for bad_pos in (99, -1, True, 3.0, "3", None):
            bad_path = mutated(
                clean_a,
                f"a_bad_positions_{abs(hash(repr(bad_pos))) % 10**8}.json",
                lambda d, v=bad_pos: d.__setitem__("positions", v),
            )
            expect_value_error(bad_path, clean_b, "positions")

        # (б) Записи с непустым error в любом файле: ValueError с упоминанием
        # файла/индекса, статистика не считается.
        for label, a_path, b_path, bad_index in (
            (
                "a",
                write_payload(root, "a_err.json", "A", [True, False, False], {2}),
                clean_b,
                2,
            ),
            (
                "b",
                clean_a,
                write_payload(root, "b_err.json", "B", [True, False, False], {3}),
                3,
            ),
        ):
            try:
                tactics.cmd_compare(
                    argparse.Namespace(a=str(a_path), b=str(b_path), json=None)
                )
            except ValueError as exc:
                msg = str(exc)
                bad_path = a_path if label == "a" else b_path
                assert str(bad_path) in msg, exc
                assert str(bad_index) in msg, exc
                assert "error" in msg, exc
            else:
                raise AssertionError(f"cmd_compare с error в {label} должен падать")

        # (в) Формат move/bestmove: чистые записи обязаны нести валидные
        # UCI-ходы. Равенство move==bestmove само по себе пропускало
        # "?"/"banana"/"" с solved=true.
        for name, moves, bestmoves, solved_flags, field in (
            (
                "a_move_question_both",
                ["?", "e2e4", "d2d4"],
                ["?", "e2e4", "e2e4"],
                [True, True, False],
                "bestmove",
            ),
            (
                "a_move_banana_both",
                ["banana", "e2e4", "d2d4"],
                ["banana", "e2e4", "e2e4"],
                [True, True, False],
                "bestmove",
            ),
            (
                "a_move_empty_both",
                ["", "e2e4", "d2d4"],
                ["", "e2e4", "e2e4"],
                [True, True, False],
                "bestmove",
            ),
            (
                "a_move_question_only",
                ["?", "e2e4", "d2d4"],
                ["e2e4", "e2e4", "e2e4"],
                [False, True, False],
                "move",
            ),
            (
                "a_bestmove_banana_only",
                ["e2e4", "e2e4", "d2d4"],
                ["banana", "e2e4", "e2e4"],
                [False, True, False],
                "bestmove",
            ),
        ):
            expect_value_error(
                write_payload(
                    root, f"{name}.json", "A", solved_flags,
                    moves=moves, bestmoves=bestmoves,
                ),
                clean_b,
                "index=1",
                field,
            )

        # Корректные UCI-ходы, включая промоушен, по-прежнему принимаются.
        # Промоушен легален только в своей позиции: первая запись — пешка
        # e7 при ходе белых на пустой e8; остальные — стартовая позиция.
        promo_moves = ["e7e8q", "e2e4", "d2d4"]
        promo_bestmoves = ["e7e8q", "e2e4", "e2e4"]
        promo_fens = [
            "k7/4P3/8/8/8/8/8/4K3 w - - 0 1",
            "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
            "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
        ]
        promo_a = write_payload(
            root, "a_promo.json", "A", [True, True, False],
            moves=promo_moves, bestmoves=promo_bestmoves, fens=promo_fens,
        )
        promo_b = write_payload(
            root, "b_promo.json", "B", [True, False, False],
            moves=["e7e8q", "d2d4", "d2d4"], bestmoves=promo_bestmoves,
            fens=promo_fens,
        )
        with contextlib.redirect_stdout(io.StringIO()):
            assert tactics.cmd_compare(
                argparse.Namespace(a=str(promo_a), b=str(promo_b), json=None)
            ) == 0

        # Ход из клетки в ту же клетку (from == to) в move/bestmove —
        # невалидный UCI-ход, даже при move == bestmove и solved=True.
        expect_value_error(
            write_payload(
                root, "a_same_square_both.json", "A", [True, True, False],
                moves=["a1a1", "e2e4", "d2d4"],
                bestmoves=["a1a1", "e2e4", "e2e4"],
            ),
            clean_b,
            "index=1",
            "bestmove",
        )
        expect_value_error(
            write_payload(
                root, "a_same_square_move.json", "A", [False, True, False],
                moves=["e2e2", "e2e4", "d2d4"],
            ),
            clean_b,
            "index=1",
            "move",
        )

        # (г) error строго: любое значение, не являющееся None, — ошибка
        # сравнения, включая falsy ""/0/False. None и отсутствие ключа — ок.
        for i, bad_error in enumerate(("", 0, False)):
            bad_path = mutated(
                clean_a,
                f"a_falsy_error{i}.json",
                lambda d, v=bad_error: d["results"][1].__setitem__("error", v),
            )
            expect_value_error(bad_path, clean_b, "index=2", "error")
        for name, mutate in (
            ("a_error_none.json", lambda d: d["results"][1].__setitem__("error", None)),
            ("a_error_absent.json", lambda d: [r.pop("error", None) for r in d["results"]]),
        ):
            ok_path = mutated(clean_a, name, mutate)
            with contextlib.redirect_stdout(io.StringIO()):
                assert tactics.cmd_compare(
                    argparse.Namespace(a=str(ok_path), b=str(clean_b), json=None)
                ) == 0, name

        # (д) Строгий index: продюсер пишет 1..n строкой; -1/0/"-3"/"01"/"+1"
        # и прочие неканонические формы отвергаются, а не канонизируются int().
        for bad_index in (-1, 0, "-3", "01", "+1", " 1", "1 ", 1.0, True, None, ""):
            bad_path = mutated(
                clean_a,
                f"a_bad_index_{abs(hash(repr(bad_index))) % 10**8}.json",
                lambda d, v=bad_index: d["results"][0].__setitem__("index", v),
            )
            expect_value_error(bad_path, clean_b, "index")
        # Дыры/вне диапазона: индексы обязательно ровно {1..len(results)}.
        expect_value_error(
            write_payload(
                root, "a_hole.json", "A", [True, False], indices=[1, 3]
            ),
            clean_b,
            "индексы",
        )
        expect_value_error(
            write_payload(
                root, "a_hole2.json", "A", [True, True, False], indices=[1, 2, 4]
            ),
            clean_b,
            "индексы",
        )
        # Канонические [1,2,3] по-прежнему ок (clean_a/clean_b выше).

        # (е) Заголовок suite_sha256: ровно 64 lowercase hex.
        for bad_sha in ("x", "a" * 63, "a" * 65, "A" * 64, "g" * 64, 123):
            bad_path = mutated(
                clean_a,
                f"a_bad_sha_{abs(hash(repr(bad_sha))) % 10**8}.json",
                lambda d, v=bad_sha: d.__setitem__("suite_sha256", v),
            )
            expect_value_error(bad_path, clean_b, "suite_sha256")
        # Расхождение SHA между файлами при валидных в обоих — по-прежнему ошибка.
        other_sha = mutated(
            clean_a, "a_other_sha.json", lambda d: d.__setitem__("suite_sha256", "b" * 64)
        )
        expect_value_error(other_sha, clean_b, "SHA256")

        # (ж) Заголовок errors: обязательный неотрицательный int (не bool),
        # совпадающий с фактическим числом записей с error (при чистых — 0).
        for bad_errors in (99, 1, -1, "-1", "0", True, False, 1.0, None):
            bad_path = mutated(
                clean_a,
                f"a_bad_errors_{abs(hash(repr(bad_errors))) % 10**8}.json",
                lambda d, v=bad_errors: d.__setitem__("errors", v),
            )
            expect_value_error(bad_path, clean_b, "errors")
        expect_value_error(
            write_payload(
                root, "a_no_errors.json", "A", [True, True, False],
                drop_fields=("errors",),
            ),
            clean_b,
            "errors",
        )
        # Честный errors=1 при записи с error: падение — по записи с error
        # (индекс), а не по заголовку.
        expect_value_error(
            write_payload(root, "a_err_honest.json", "A", [True, False, False], {2}),
            clean_b,
            "index=2",
            "error",
        )

        # (з) fen строго шестипольный FEN: продюсер пишет "... 0 1".
        # Пустой/пробельный, не 6 полей, битая доска и нецелые счётчики
        # отвергаются с label/index/полем fen; корректные записи (clean
        # выше, с валидным FEN по умолчанию) проходят.
        valid_fen = (
            "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
        )
        for i, bad_fen in enumerate(
            (
                "",
                "   ",
                "fen",
                "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0",
                valid_fen + " extra",
                "8/8/8/8/8/8/8/8 w - - 0 1",
                "11111111/8/8/8/8/8/8/4K2k w - - 0 1",
                valid_fen.replace(" w KQkq - 0 1", " w KQkq - -1 1"),
                valid_fen.replace(" w KQkq - 0 1", " w KQkq - 0 x"),
                valid_fen.replace(" w KQkq -", " w KQkq e3"),
                "4k3/4Q3/8/8/8/8/8/4K3 w - - 0 1",
                "8/8/8/8/8/8/3kK3/8 w - - 0 1",
                "4k3/8/8/8/8/P7/PPPPPPPP/4K3 w - - 0 1",
            )
        ):
            bad_path = mutated(
                clean_a,
                f"a_bad_fen_{i}.json",
                lambda d, v=bad_fen: d["results"][0].__setitem__("fen", v),
            )
            expect_value_error(bad_path, clean_b, "index=1", "fen")

        # (з2) Счётчики halfmove/fullmove каноничны и в int-диапазоне:
        # halfmove в [0, INT_MAX], fullmove в [1, INT_MAX], без ведущих
        # нулей. Длина <= 10 недостаточна: 2147483648/9999999999 —
        # ValueError с полем/index/fen; «0 1» (продюсер), «7 23» и
        # INT_MAX проходят.
        board4 = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"
        for i, counters in enumerate(
            (
                "0 0",
                "0 01",
                "0 -1",
                "0 x",
                "0 12345678901",
                "01 1",
                "00 1",
                "-1 1",
                "x 1",
                "12345678901 1",
                "2147483648 1",
                "9999999999 1",
                "0 2147483648",
                "0 9999999999",
            )
        ):
            bad_path = mutated(
                clean_a,
                f"a_bad_fen_counters_{i}.json",
                lambda d, v=counters: d["results"][0].__setitem__(
                    "fen", f"{board4} {v}"
                ),
            )
            expect_value_error(
                bad_path, clean_b, "index=1", "fen", "halfmove" if counters.split()[0] in ("01", "00", "-1", "x", "12345678901", "2147483648", "9999999999") else "fullmove"
            )
        for name, counters in (
            ("fresh", "0 1"),
            ("mid", "7 23"),
            ("intmax", "2147483647 2147483647"),
        ):
            ok_fen = f"{board4} {counters}"
            ok_a = write_payload(
                root, f"a_fen_counters_{name}.json", "A", [True, True, False],
                fens=[ok_fen] * 3,
            )
            ok_b = write_payload(
                root, f"b_fen_counters_{name}.json", "B", [True, False, False],
                fens=[ok_fen] * 3,
            )
            with contextlib.redirect_stdout(io.StringIO()):
                assert tactics.cmd_compare(
                    argparse.Namespace(a=str(ok_a), b=str(ok_b), json=None)
                ) == 0, name


def test_tactics_worker_info_string_error() -> None:
    import shlex


    fen = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
    body = "\n".join(
        [
            "import sys",
            'mode = sys.argv[1] if len(sys.argv) > 1 else "okfen"',
            "for line in sys.stdin:",
            "    command = line.strip()",
            '    if command == "uci":',
            '        print("uciok", flush=True)',
            '    elif command == "isready":',
            '        print("readyok", flush=True)',
            '    elif command.startswith("setoption"):',
            '        if mode == "resize":',
            '            print("info string Hash resize failed", flush=True)',
            '    elif command.startswith("position fen"):',
            '        if mode == "badfen":',
            '            print("info string invalid fen", flush=True)',
            '        elif mode == "failedpos":',
            '            print("info string failed to set position", flush=True)',
            '        elif mode == "okfen":',
            '            print("info string ready", flush=True)',
            '    elif command.startswith("go"):',
            '        print("bestmove e2e4", flush=True)',
            '    elif command == "quit":',
            "        break",
            "",
        ]
    )

    def pos() -> dict[str, str]:
        return {"index": "1", "id": "p1", "fen": fen, "bestmove": "e2e4"}

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        script = root / "info_engine.py"
        script.write_text(body, encoding="utf-8")

        def run_mode(mode: str, opts: list[str] | None = None) -> list[dict]:
            return tactics.run_worker(
                [pos()],
                sys.executable,
                f"{shlex.quote(str(script))} {mode}",
                opts or [],
                50,
                2.0,
            )

        # Движок отклоняет позицию («info string invalid fen») и всё равно
        # отвечает bestmove: позиция обязана стать error, а не solved.
        bad = run_mode("badfen")
        assert len(bad) == 1, bad
        assert bad[0]["move"] == "?" and bad[0]["solved"] is False, bad[0]
        assert bad[0]["error"] and "invalid fen" in bad[0]["error"], bad[0]

        # Напрямую WorkerEngine.solve тоже поднимает ошибку с текстом строки.
        engine = tactics.WorkerEngine(
            sys.executable,
            f"{shlex.quote(str(script))} badfen",
            [],
            2.0,
        )
        try:
            try:
                engine.solve(fen, 50)
            except RuntimeError as exc:
                assert "invalid fen" in str(exc), exc
            else:
                raise AssertionError("solve должен падать на info string с ошибкой")
        finally:
            engine.close()

        # Pike-формулировка отказа позиции: «failed to set position» +
        # bestmove предыдущей позиции — тоже ошибка, а не solved.
        failed_pos = run_mode("failedpos")
        assert len(failed_pos) == 1, failed_pos
        assert failed_pos[0]["move"] == "?" and failed_pos[0]["solved"] is False, failed_pos[0]
        assert failed_pos[0]["error"] and "failed to set position" in failed_pos[0]["error"], failed_pos[0]

        # Отказ опции в handshake («Hash resize failed» в ответ на
        # setoption): WorkerEngine.__init__ обязан упасть, а run_worker —
        # вернуть ошибку по позиции, а не молча работать без опции.
        try:
            tactics.WorkerEngine(
                sys.executable,
                f"{shlex.quote(str(script))} resize",
                ["option.Hash=32"],
                2.0,
            )
        except RuntimeError as exc:
            assert "resize failed" in str(exc), exc
        else:
            raise AssertionError("resize failed в handshake должен отвергать старт движка")
        resize_res = run_mode("resize", ["option.Hash=32"])
        assert len(resize_res) == 1, resize_res
        assert resize_res[0]["move"] == "?" and resize_res[0]["solved"] is False, resize_res[0]
        assert resize_res[0]["error"] and "resize failed" in resize_res[0]["error"], resize_res[0]

        # Нормальный движок («info string ready» без ошибок) работает.
        ok = run_mode("okfen")
        assert len(ok) == 1, ok
        assert ok[0]["move"] == "e2e4" and ok[0]["solved"] is True, ok[0]
        assert ok[0]["error"] is None, ok[0]


def test_tactics_compare_move_legality() -> None:
    import argparse
    import contextlib
    import io
    import json


    def detail(fen: str, move: str) -> str | None:
        return tactics._fen_move_legality_detail(fen.split(), move)

    startpos = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
    castle = "r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1"
    castle_b = "r3k2r/8/8/8/8/8/8/R3K2R b KQkq - 0 1"
    ep_white = "rnbqkbnr/ppp1pppp/8/3pP3/8/8/PPPP1PPP/RNBQKBNR w KQkq d6 0 1"
    ep_black = "rnbqkbnr/pppppppp/8/8/3Pp3/8/PPP1PPPP/RNBQKBNR b KQkq d3 0 1"
    promo = "k7/4P3/8/8/8/8/8/4K3 w - - 0 1"
    promo_capture = "3rk3/4P3/8/8/8/8/8/4K3 w - - 0 1"
    pinned_rook = "4r3/8/8/8/8/8/4R3/4K2k w - - 0 1"

    # Легальные ходы проходят (включая рокировку, EP и промоушен).
    for fen, move in (
        (startpos, "e2e4"), (startpos, "d2d4"), (startpos, "g1f3"),
        (startpos, "b1c3"), (startpos, "e2e3"),
        (castle, "e1g1"), (castle, "e1c1"),
        (castle_b, "e8g8"), (castle_b, "e8c8"),
        (ep_white, "e5d6"), (ep_black, "e4d3"),
        (promo, "e7e8q"), (promo_capture, "e7d8q"),
        (pinned_rook, "e2e8"),
        ("r3k2r/8/8/8/8/8/5r2/R3K2R w KQkq - 0 1", "e1c1"),
    ):
        assert detail(fen, move) is None, (fen, move, detail(fen, move))

    # Нелегальные ходы отвергаются с понятной причиной.
    for fen, move, part in (
        (startpos, "a1a8", "перекрыт"),          # путь ладьи закрыт пешкой a2
        (startpos, "e3e4", "нет фигуры"),       # пустая клетка начала
        (startpos, "e7e5", "не ходящей"),        # фигура не ходящей стороны
        (startpos, "a1a2", "своей фигуры"),      # взятие своей фигуры
        (startpos, "e2d3", "только с взятием"),  # диагональ пешки на пустую
        (startpos, "e2e5", "пешки"),             # тройной ход пешки
        (startpos, "g1f3q", "только для пешки"),  # промоушен у коня
        (startpos, "e2e4q", "последнюю горизонталь"),  # ранний промоушен
        (startpos, "c1h6", "перекрыт"),          # путь слона закрыт
        (promo, "e7e8", "требует суффикса"),     # промоушен без суффикса
        ("4k3/4P3/8/8/8/8/8/4K3 w - - 0 1", "e7e8q", "чужого короля"),
        ("r3k2r/8/8/8/8/8/8/R3K2R w - - 0 1", "e1g1", "без права"),
        # Рокировка через битое поле f1 (ладья f2) и из-под шаха (ладья e8).
        ("r3k2r/8/8/8/8/8/5r2/R3K2R w KQkq - 0 1", "e1g1", "под шахом"),
        ("4r2k/8/8/8/8/8/8/R3K2R w KQ - 0 1", "e1g1", "под шахом"),
        # Король уходит на клетку под боем ладьи a2.
        ("4k3/8/8/8/8/8/r7/4K3 w - - 0 1", "e1e2", "под шахом"),
        # Уход с линии прикрытия своего короля (прикрытая ладья e2).
        (pinned_rook, "e2d2", "под шахом"),
        # EP без соответствующего флага ep в FEN — обычный диагональный ход.
        ("rnbqkbnr/ppp1pppp/8/3pP3/8/8/PPPP1PPP/RNBQKBNR w KQkq - 0 1", "e5d6", "только с взятием"),
        # EP-пин: обе пешки уходят с 4-й горизонтали, король a4 под ладьёй h4.
        ("8/8/8/8/k2pP2R/8/8/5K2 b - e3 0 1", "d4e3", "под шахом"),
        # Двойной ход через занятую клетку e3.
        ("4k3/8/8/8/8/4p3/4P3/4K3 w - - 0 1", "e2e4", "двойной ход"),
    ):
        found = detail(fen, move)
        assert found is not None, (fen, move)
        assert part in found, (fen, move, found)

    def write_payload(
        root: Path,
        name: str,
        engine_name: str,
        *,
        fen: str,
        bestmove: str,
        move: str,
    ) -> Path:
        solved = move == bestmove
        payload = {
            "schema": "pike.tactics.result/1",
            "suite_sha256": "a" * 64,
            "movetime_ms": 100,
            "engine_name": engine_name,
            "errors": 0,
            "positions": 1,
            "solved": 1 if solved else 0,
            "score": 1.0 if solved else 0.0,
            "results": [
                {
                    "index": "1",
                    "id": "p1",
                    "fen": fen,
                    "bestmove": bestmove,
                    "move": move,
                    "solved": solved,
                    "elapsed_ms": 1.0,
                    "error": None,
                }
            ],
        }
        path = root / name
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def compare(a_path: Path, b_path: Path) -> int:
        with contextlib.redirect_stdout(io.StringIO()):
            return tactics.cmd_compare(
                argparse.Namespace(a=str(a_path), b=str(b_path), json=None)
            )

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        # Главная находка: startpos + move==bestmove=="a1a8" — нелегально.
        bad_a = write_payload(
            root, "a_a1a8.json", "A", fen=startpos, bestmove="a1a8", move="a1a8"
        )
        bad_b = write_payload(
            root, "b_a1a8.json", "B", fen=startpos, bestmove="a1a8", move="a1a8"
        )
        try:
            compare(bad_a, bad_b)
        except ValueError as exc:
            msg = str(exc)
            assert "index=1" in msg, exc
            assert "a1a8" in msg, exc
            assert "fen=" in msg and startpos in msg, exc
        else:
            raise AssertionError("compare с нелегальным a1a8 должен падать")

        # Нелегальный move при легальном bestmove (solved=False) — тоже.
        bad_move_a = write_payload(
            root, "a_bad_move.json", "A", fen=startpos, bestmove="e2e4", move="a1a8"
        )
        ok_b = write_payload(
            root, "b_ok.json", "B", fen=startpos, bestmove="e2e4", move="d2d4"
        )
        try:
            compare(bad_move_a, ok_b)
        except ValueError as exc:
            msg = str(exc)
            assert "index=1" in msg and "move" in msg and "a1a8" in msg, exc
        else:
            raise AssertionError("compare с нелегальным move должен падать")

        # Легальные рокировка/EP/промоушен в compare принимаются.
        for tag, fen, bestmove, move_a, move_b in (
            ("castle", castle, "e1g1", "e1g1", "e1c1"),
            ("ep", ep_white, "e5d6", "e5d6", "e5d6"),
            ("promo", promo, "e7e8q", "e7e8q", "e7e8q"),
        ):
            pa = write_payload(
                root, f"a_{tag}.json", "A", fen=fen, bestmove=bestmove, move=move_a
            )
            pb = write_payload(
                root, f"b_{tag}.json", "B", fen=fen, bestmove=bestmove, move=move_b
            )
            assert compare(pa, pb) == 0, tag


def test_r20_tactics_1() -> None:

    start_fen = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- tactics.parse_epd: нелегальный c9/bm на старте -> ValueError ---
        for i, bad_move in enumerate(("a1a8", "e2e5", "e7e8q")):
            path = root / f"r20_bad_epd_{i}.epd"
            path.write_text(f'{start_fen} ; c9 "{bad_move}";\n', encoding="utf-8")
            try:
                tactics.parse_epd(path)
            except ValueError as exc:
                msg = str(exc)
                assert "нелегален" in msg and bad_move in msg, exc
            else:
                raise AssertionError(f"parse_epd должен отвергать {bad_move} на старте")
        # Та же нелегальность — в bm-ветке (операцией и STS-стилем).
        for i, bad_move in enumerate(("a1a8", "e2e5", "e7e8q")):
            for style, line in (
                ("op", f"{start_fen} ; bm {bad_move};"),
                ("sts", f"{start_fen} bm {bad_move} ;"),
            ):
                path = root / f"r20_bad_epd_bm_{style}_{i}.epd"
                path.write_text(line + "\n", encoding="utf-8")
                try:
                    tactics.parse_epd(path)
                except ValueError as exc:
                    assert "нелегален" in str(exc) and bad_move in str(exc), exc
                else:
                    raise AssertionError(f"parse_epd/bm ({style}) должен отвергать {bad_move}")
        # Легальные промоушен/рокировка/EP в parse_epd проходят.
        for name, line in (
            ("r20_epd_promo", '7k/4P3/8/8/8/8/8/4K3 w - - ; c9 "e7e8Q";'),
            ("r20_epd_castle", 'r3k2r/8/8/8/8/8/8/R3K2R w KQkq - ; c9 "e1g1";'),
            (
                "r20_epd_ep",
                'rnbqkbnr/ppp1pppp/8/3pP3/8/8/PPPP1PPP/RNBQKBNR w KQkq d6 ; c9 "e5d6";',
            ),
        ):
            path = root / f"{name}.epd"
            path.write_text(line + "\n", encoding="utf-8")
            assert len(tactics.parse_epd(path)) == 1, name


def test_r20_tactics_2() -> None:
    import shlex

    start_fen = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- tactics WorkerEngine/run_worker: нелегальный bestmove -> error ---
        engine_body = "\n".join(
            [
                "import sys",
                'mode = sys.argv[1] if len(sys.argv) > 1 else "garbage"',
                "for line in sys.stdin:",
                "    command = line.strip()",
                '    if command == "uci":',
                '        print("uciok", flush=True)',
                '    elif command == "isready":',
                '        print("readyok", flush=True)',
                '    elif command.startswith("go"):',
                '        print(f"bestmove {mode}", flush=True)',
                '    elif command == "quit":',
                "        break",
                "",
            ]
        )
        script = root / "r20_engine.py"
        script.write_text(engine_body, encoding="utf-8")
        pos = {
            "index": "1",
            "id": "p1",
            "fen": start_fen + " 0 1",
            "bestmove": "e2e4",
        }
        results = tactics.run_worker(
            [pos], sys.executable, f"{shlex.quote(str(script))} a1a8", [], 50, 2.0
        )
        assert len(results) == 1, results
        assert results[0]["move"] == "?" and results[0]["solved"] is False, results[0]
        assert results[0]["error"] and "a1a8" in results[0]["error"], results[0]
        direct = tactics.WorkerEngine(
            sys.executable, f"{shlex.quote(str(script))} a1a8", [], 2.0
        )
        try:
            try:
                direct.solve(start_fen + " 0 1", 50)
            except RuntimeError as exc:
                assert "a1a8" in str(exc), exc
            else:
                raise AssertionError("solve с bestmove a1a8 на старте должен падать")
        finally:
            direct.close()


def test_r20_tactics_3() -> None:

    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp)
        # --- tactics compare payload: управляющие символы в engine_name ---
        def compare_payload(engine_name):
            return {
                "suite_sha256": "a" * 64,
                "engine_name": engine_name,
                "movetime_ms": 100,
                "results": [],
                "positions": 0,
                "errors": 0,
            }

        for bad_name in ("A\x01B", "A\x7fB", "A\nB", "A\tB"):
            try:
                tactics._validate_compare_payload("a", "a.json", compare_payload(bad_name))
            except ValueError as exc:
                msg = str(exc)
                assert "engine_name" in msg and "a.json" in msg, exc
            else:
                raise AssertionError(f"engine_name={bad_name!r} должен отвергаться")
        # Старые проверки пустоты/крайних пробелов — с прежними сообщениями;
        # нормальное имя с пробелами внутри проходит.
        tactics._validate_compare_payload("a", "a.json", compare_payload("My Engine 2"))
        for bad_name in ("", " Pike", "Pike "):
            try:
                tactics._validate_compare_payload("a", "a.json", compare_payload(bad_name))
            except ValueError as exc:
                assert "непустой строкой без ведущих/хвостовых пробелов" in str(exc), exc
            else:
                raise AssertionError(f"engine_name={bad_name!r} должен отвергаться")


def test_r21_tactics_1() -> None:

    start_fen4 = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- tactics.parse_epd: шестипольный FEN и строгие счётчики ---
        def epd_ok(name: str, line: str) -> dict:
            path = root / f"{name}.epd"
            path.write_text(line + "\n", encoding="utf-8")
            positions = tactics.parse_epd(path)
            assert len(positions) == 1, positions
            return positions[0]

        def epd_bad(name: str, line: str) -> None:
            path = root / f"{name}.epd"
            path.write_text(line + "\n", encoding="utf-8")
            try:
                tactics.parse_epd(path)
            except ValueError as exc:
                assert f"{path}:1:" in str(exc), exc
            else:
                raise AssertionError(f"EPD должен отвергаться: {line!r}")

        pos6 = epd_ok("r21_epd_6field", f'{start_fen4} 7 42 ; c9 "e2e4"')
        assert pos6["fen"].endswith(" 7 42"), pos6
        assert pos6["bestmove"] == "e2e4", pos6
        for i, (hm, fm) in enumerate(
            [
                ("xyz", "abc"), ("-1", "1"), ("0", "0"),
                ("2147483648", "1"), ("0", "2147483648"),
                ("01", "1"), ("1", "01"),
            ]
        ):
            epd_bad(f"r21_epd_bad_counter_{i}", f'{start_fen4} {hm} {fm} ; c9 "e2e4"')
        epd_bad("r21_epd_5field", f'{start_fen4} 7 ; c9 "e2e4"')
        epd_bad("r21_epd_7field", f'{start_fen4} 7 42 extra ; c9 "e2e4"')
        # STS bm без счётчиков и с валидными счётчиками — как раньше.
        pos_bm = epd_ok("r21_epd_bm_plain", f"{start_fen4} bm e2e4 ;")
        assert pos_bm["fen"].endswith(" 0 1") and pos_bm["bestmove"] == "e2e4", pos_bm
        pos_bm6 = epd_ok("r21_epd_bm_6field", f"{start_fen4} 7 42 bm e2e4 ;")
        assert pos_bm6["fen"].endswith(" 7 42"), pos_bm6
        assert pos_bm6["bestmove"] == "e2e4", pos_bm6


def test_r22_tactics_1() -> None:

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- tactics.parse_epd: шестипольные счётчики (R21) целы ---
        start_fen4 = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"
        epd_path = root / "r22_epd_6field.epd"
        epd_path.write_text(f'{start_fen4} 7 42 ; c9 "e2e4";\n', encoding="utf-8")
        assert tactics.parse_epd(epd_path)[0]["fen"].endswith(" 7 42")
        for tag, line in (
            ("xyz", f'{start_fen4} xyz abc ; c9 "e2e4";'),
            ("five", f'{start_fen4} 7 ; c9 "e2e4";'),
            ("seven", f'{start_fen4} 7 42 extra ; c9 "e2e4";'),
        ):
            bad_epd = root / f"r22_epd_bad_{tag}.epd"
            bad_epd.write_text(line + "\n", encoding="utf-8")
            try:
                tactics.parse_epd(bad_epd)
            except ValueError as exc:
                assert f"{bad_epd}:1:" in str(exc), exc
            else:
                raise AssertionError(f"EPD {tag} должен отвергаться")
        bm_epd = root / "r22_epd_bm.epd"
        bm_epd.write_text(f"{start_fen4} 3 9 bm e2e4 ;\n", encoding="utf-8")
        bm_pos = tactics.parse_epd(bm_epd)[0]
        assert bm_pos["fen"].endswith(" 3 9") and bm_pos["bestmove"] == "e2e4", bm_pos


def test_r23_tactics_1() -> None:
    import argparse

    start_fen4 = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- tactics.parse_epd: кавычки/дубли операций ---
        def epd_parse(name: str, line: str) -> list[dict[str, str]]:
            path = root / f"{name}.epd"
            path.write_text(line + "\n", encoding="utf-8")
            return tactics.parse_epd(path)

        def epd_reject(name: str, line: str, *parts: str) -> None:
            path = root / f"{name}.epd"
            path.write_text(line + "\n", encoding="utf-8")
            try:
                tactics.parse_epd(path)
            except ValueError as exc:
                msg = str(exc)
                assert f"{path}:1:" in msg, msg
                for part in parts:
                    assert part in msg, (part, msg)
            else:
                raise AssertionError(f"EPD должен отвергаться: {line!r}")

        pos = epd_parse("r23_epd_semicolon_id", f'{start_fen4} ; c9 "e2e4"; id "a;b";')[0]
        assert pos["id"] == "a;b", pos
        pos = epd_parse("r23_epd_semicolon_multi", f'{start_fen4} ; id "a;b;c"; c9 "e2e4";')[0]
        assert pos["id"] == "a;b;c" and pos["bestmove"] == "e2e4", pos
        pos = epd_parse("r23_epd_escaped_quote", f'{start_fen4} ; c9 "e2e4"; id "a\\"b;c";')[0]
        assert pos["id"] == 'a\\"b;c', pos
        pos = epd_parse(
            "r23_epd_multi_ops",
            f'{start_fen4} 7 42 ; c9 "e2e4"; id "ok"; bm e2e4; foo "x;y";',
        )[0]
        assert pos["fen"].endswith(" 7 42") and pos["bestmove"] == "e2e4" and pos["id"] == "ok", pos

        epd_reject("r23_epd_dup_c9", f"{start_fen4} ; c9 d2d4; c9 e2e4;", "дублирующаяся", "c9")
        epd_reject("r23_epd_dup_id", f'{start_fen4} ; c9 "e2e4"; id "a"; id "b";', "дублирующаяся", "id")
        epd_reject("r23_epd_dup_bm_ops", f"{start_fen4} ; bm e2e4; bm g1f3;", "дублирующаяся", "bm")
        epd_reject("r23_epd_dup_bm_sts", f"{start_fen4} bm e2e4 bm g1f3 ; id \"x\";", "дублирующаяся", "bm")
        epd_reject("r23_epd_bm_sts_plus_ops", f"{start_fen4} bm e2e4 ; bm e2e4;", "дублирующаяся", "bm")
        epd_reject("r23_epd_unclosed", f'{start_fen4} ; c9 "e2e4; id "x";', "незакрытая")
        if tactics.DEFAULT_SUITE.is_file():
            assert len(tactics.parse_epd(tactics.DEFAULT_SUITE)) == 1188

        # tactics cmd_run: engine_cmd=None / битый opts до out_dir.
        tiny_suite = root / "r23_tiny.epd"
        tiny_suite.write_text(f'{start_fen4} ; c9 "e2e4";\n', encoding="utf-8")
        tiny_sha = measure.sha256_file(tiny_suite)

        def tactics_run_args_r23(out_path: Path, **overrides):
            values = dict(
                engine_name="Pike", engine_cmd="./engine", engine_args="",
                engine_opt=[], timeout=10.0, movetime_ms=100,
                suite=str(tiny_suite), sha256=tiny_sha,
                jobs=1, out_dir=str(out_path), allow_small=True,
            )
            values.update(overrides)
            return argparse.Namespace(**values)

        for i, overrides in enumerate((
            dict(engine_cmd=None),
            dict(engine_cmd=""),
            dict(engine_cmd=123),
            dict(engine_opt=["badformat"]),
            dict(engine_opt="option.Hash=16"),
        )):
            bad_out = root / f"r23_tactics_spec_{i}"
            try:
                tactics.cmd_run(tactics_run_args_r23(bad_out, **overrides))
            except TypeError as exc:
                raise AssertionError(f"tactics cmd_run {overrides}: TypeError вместо ValueError: {exc}") from exc
            except ValueError:
                pass
            else:
                raise AssertionError(f"tactics cmd_run с {overrides} должен падать")
            assert not bad_out.exists(), (overrides, bad_out)


def test_r24_tactics_1() -> None:

    start_fen4 = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- 7. tactics parse_epd: пустые/дублирующиеся операции ---
        def epd_parse(name: str, line: str) -> list:
            path = root / f"{name}.epd"
            path.write_text(line + "\n", encoding="utf-8")
            return tactics.parse_epd(path)

        def epd_reject(name: str, line: str) -> None:
            path = root / f"{name}.epd"
            path.write_text(line + "\n", encoding="utf-8")
            try:
                tactics.parse_epd(path)
            except ValueError as exc:
                msg = str(exc)
                assert f"{path}:1:" in msg, msg
                assert "некорректная" in msg or "дублирующаяся" in msg, msg
            else:
                raise AssertionError(f"EPD должен отвергаться: {line!r}")

        epd_reject("r24_epd_bm_empty", f"{start_fen4} ; bm;")
        epd_reject("r24_epd_c9_empty", f"{start_fen4} ; c9;")
        epd_reject("r24_epd_id_empty", f"{start_fen4} ; id;")
        epd_reject("r24_epd_c9_then_empty", f'{start_fen4} ; c9 "e2e4"; c9;')
        epd_reject("r24_epd_bm_then_empty", f"{start_fen4} ; bm e2e4; bm;")
        epd_reject("r24_epd_dup_id", f'{start_fen4} ; c9 "e2e4"; id "a"; id "b";')
        epd_reject("r24_epd_dup_bm", f"{start_fen4} ; bm e2e4; bm g1f3;")

        pos = epd_parse("r24_epd_id_semi", f'{start_fen4} ; c9 "e2e4"; id "a;b";')[0]
        assert pos["id"] == "a;b" and pos["bestmove"] == "e2e4", pos
        pos = epd_parse("r24_epd_id_escaped", f'{start_fen4} ; c9 "e2e4"; id "a\\"b;c";')[0]
        assert pos["id"] == 'a\\"b;c', pos
        pos = epd_parse("r24_epd_sts_bm", f"{start_fen4} bm e2e4 ; id \"sts\";")[0]
        assert pos["bestmove"] == "e2e4" and pos["id"] == "sts", pos
        assert pos["fen"].endswith(" 0 1"), pos
        pos = epd_parse(
            "r24_epd_six_fields",
            f'{start_fen4} 7 42 ; c9 "e2e4"; id "six"; bm e2e4;',
        )[0]
        assert pos["fen"].endswith(" 7 42") and pos["id"] == "six", pos
        pos = epd_parse(
            "r24_epd_legal_ops",
            f'{start_fen4} ; c9 "e2e4"; id "ok"; foo "x;y";',
        )[0]
        assert pos["bestmove"] == "e2e4" and pos["id"] == "ok", pos
        if tactics.DEFAULT_SUITE.is_file():
            assert len(tactics.parse_epd(tactics.DEFAULT_SUITE)) == 1188


def test_r24_tactics_2() -> None:
    import argparse

    start_fen4 = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"
    start_fen6 = start_fen4 + " 0 1"

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        tiny_suite = root / "r24_tiny.epd"
        tiny_suite.write_text(f'{start_fen4} ; c9 "e2e4";\n', encoding="utf-8")
        tiny_sha = measure.sha256_file(tiny_suite)
        def tactics_run_args(out_path: Path, **overrides):
            values = dict(
                engine_name="Pike", engine_cmd="./engine", engine_args="",
                engine_opt=[], timeout=10.0, movetime_ms=100,
                suite=str(tiny_suite), sha256=tiny_sha,
                jobs=1, out_dir=str(out_path), allow_small=True,
            )
            values.update(overrides)
            return argparse.Namespace(**values)
        def expect_tactics_value_error(tag: str, **overrides) -> str:
            bad_out = root / f"r24_tactics_{tag}"
            try:
                tactics.cmd_run(tactics_run_args(bad_out, **overrides))
            except TypeError as exc:
                raise AssertionError(f"tactics cmd_run {overrides}: TypeError вместо ValueError: {exc}") from exc
            except ValueError as exc:
                assert not bad_out.exists(), (overrides, bad_out)
                return str(exc)
            raise AssertionError(f"tactics cmd_run с {overrides} должен падать")

        # --- 8. tactics timeout strict ---
        bad_timeouts = [True, False, "10", None, [1], float("nan"), float("inf"), 0, -1]
        for bad_timeout in bad_timeouts:
            try:
                tactics._validate_timeout(bad_timeout)
            except ValueError as exc:
                assert "timeout" in str(exc), exc
            else:
                raise AssertionError(f"timeout={bad_timeout!r} должен отвергаться")
            try:
                tactics.WorkerEngine("./nonexistent-engine-r24", "", [], bad_timeout)  # type: ignore[arg-type]
            except ValueError as exc:
                assert "timeout" in str(exc), exc
            else:
                raise AssertionError(f"WorkerEngine timeout={bad_timeout!r} должен отвергаться")
        assert tactics._validate_timeout(10) == 10.0
        assert tactics._validate_timeout(2.5) == 2.5
        for i, bad_timeout in enumerate((True, "10", None, float("nan"), 0, -1)):
            msg = expect_tactics_value_error(f"timeout_{i}", timeout=bad_timeout)
            assert "timeout" in msg, msg
        worker_pos = {"index": "1", "id": "r24", "fen": start_fen6, "bestmove": "e2e4"}
        worker_res = tactics.run_worker(
            [worker_pos], "./nonexistent-engine-r24", "", [], 100, "10"  # type: ignore[arg-type]
        )
        assert worker_res[0]["solved"] is False and "timeout" in worker_res[0]["error"], worker_res


def test_r24_tactics_3() -> None:
    import time

    start_fen4 = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"
    start_fen6 = start_fen4 + " 0 1"

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        worker_pos = {"index": "1", "id": "r24", "fen": start_fen6, "bestmove": "e2e4"}

        # --- 9. tactics invalid UTF-8: быстрая ошибка чтения, не timeout ---
        badutf_fake = root / "r24_badutf_engine.py"
        _write_python_executable(
            badutf_fake,
            "import sys, time\n"
            "sys.stdout.buffer.write(b'\\xff\\xfe garbage\\n')\n"
            "sys.stdout.buffer.flush()\n"
            "time.sleep(10)\n",
        )
        # Этот фейк запускается через [sys.executable, script]: нужен .py.
        badutf_py = Path(f"{badutf_fake}.py")
        start = time.perf_counter()
        try:
            tactics.WorkerEngine(sys.executable, str(badutf_py), [], 10.0)
        except RuntimeError as exc:
            elapsed = time.perf_counter() - start
            assert elapsed < 2.0, elapsed
            msg = str(exc)
            assert "UnicodeDecodeError" in msg or "decode" in msg or "ошибка вывода" in msg, msg
            assert "timeout" not in msg.lower(), msg
        else:
            raise AssertionError("WorkerEngine с битым UTF-8 должен падать быстро")
        start = time.perf_counter()
        utf_results = tactics.run_worker(
            [worker_pos], sys.executable, str(badutf_py), [], 100, 10.0
        )
        elapsed = time.perf_counter() - start
        assert elapsed < 2.0, elapsed
        assert utf_results[0]["solved"] is False, utf_results
        utf_error = utf_results[0]["error"]
        assert "UnicodeDecodeError" in utf_error or "decode" in utf_error or "ошибка вывода" in utf_error, utf_error


def test_r25_tactics_1() -> None:
    import argparse

    start_fen4 = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        tiny_suite = root / "r25_tiny.epd"
        tiny_suite.write_text(f'{start_fen4} ; c9 "e2e4";\n', encoding="utf-8")
        tiny_sha = measure.sha256_file(tiny_suite)
        def tactics_run_args(out_path: Path, **overrides):
            values = dict(
                engine_name="Pike", engine_cmd="./engine", engine_args="",
                engine_opt=[], timeout=10.0, movetime_ms=100,
                suite=str(tiny_suite), sha256=tiny_sha,
                jobs=1, out_dir=str(out_path), allow_small=True,
            )
            values.update(overrides)
            return argparse.Namespace(**values)
        def expect_tactics_value_error(tag: str, **overrides) -> str:
            bad_out = root / f"r25_tactics_{tag}"
            try:
                tactics.cmd_run(tactics_run_args(bad_out, **overrides))
            except TypeError as exc:
                raise AssertionError(f"tactics cmd_run {overrides}: TypeError вместо ValueError: {exc}") from exc
            except ValueError as exc:
                assert not bad_out.exists(), (overrides, bad_out)
                return str(exc)
            raise AssertionError(f"tactics cmd_run с {overrides} должен падать")
        huge_int = 10**400
        expect_tactics_value_error("timeout_huge", timeout=huge_int)

        # --- 6. tactics parse_epd: пустые сегменты, лишние токены, дубли id ---
        def epd_parse(name: str, text: str) -> list:
            path = root / f"{name}.epd"
            path.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
            return tactics.parse_epd(path)

        def epd_reject(name: str, text: str, *parts: str) -> str:
            path = root / f"{name}.epd"
            path.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
            try:
                tactics.parse_epd(path)
            except ValueError as exc:
                msg = str(exc)
                assert f"{path}:" in msg, msg
                for part in parts:
                    assert part in msg, (part, msg)
                return msg
            raise AssertionError(f"EPD должен отвергаться: {text!r}")

        epd_reject("r25_empty_mid_space", f"{start_fen4}; ; c9 e2e4;", "пустой сегмент")
        epd_reject("r25_empty_mid", f"{start_fen4};; c9 e2e4;", "пустой сегмент")
        epd_reject("r25_empty_leading", f";{start_fen4}; c9 e2e4;")
        epd_reject("r25_empty_leading2", f";;{start_fen4}; c9 e2e4;")
        epd_reject("r25_empty_tail2", f"{start_fen4}; c9 e2e4;;", "пустой сегмент")
        assert epd_parse("r25_tail_ok", f"{start_fen4}; c9 e2e4;")[0]["bestmove"] == "e2e4"
        assert epd_parse("r25_no_tail_ok", f"{start_fen4}; c9 e2e4")[0]["bestmove"] == "e2e4"
        assert epd_parse("r25_id_semi", f'{start_fen4}; c9 "e2e4"; id "a;b";')[0]["id"] == "a;b"
        assert epd_parse("r25_id_escape", f'{start_fen4}; c9 "e2e4"; id "a\\"b;c";')[0]["id"] == 'a\\"b;c'
        pos = epd_parse("r25_sts_bm", f'{start_fen4} bm e2e4 ; id "sts";')[0]
        assert pos["bestmove"] == "e2e4" and pos["id"] == "sts", pos
        pos = epd_parse("r25_six_fields", f'{start_fen4} 7 42 ; c9 "e2e4"; id "six"; bm e2e4;')[0]
        assert pos["fen"].endswith(" 7 42"), pos

        # Реальные STS-строки из герметичной фикстуры tests/data/sts_smoke.epd
        # (по одной на каждый STS-раздел): безусловно проверяем реальные форматы
        # EPD (bm/кавычки/PV-списки/разные FEN) и легальность эталонных ходов,
        # не завися от локального bench/ (он в .gitignore).
        real_sts = tactics.parse_epd(STS_SMOKE_FIXTURE)
        assert len(real_sts) == 15, len(real_sts)
        assert len({p["id"] for p in real_sts}) == 15, real_sts[:2]
        assert len({p["fen"] for p in real_sts}) == 15, real_sts[:2]
        assert all("STS(v" in p["id"] for p in real_sts), real_sts[:2]
        for p in real_sts:
            detail = tactics._fen_move_legality_detail(
                p["fen"].split(), p["bestmove"]
            )
            assert detail is None, (p, detail)

        # Синтетическая сюита на 1188 позиций: разнообразные реальные FEN/ходы
        # (циклически из фикстуры), а не одна стартовая позиция; проверяем
        # масштаб, уникальность id и разнообразие позиций/ходов.
        base_positions = [
            (" ".join(p["fen"].split()[:4]), p["bestmove"]) for p in real_sts
        ]
        synth_lines = []
        for i in range(1188):
            fen4, move = base_positions[i % len(base_positions)]
            synth_lines.append(f'{fen4}; c9 "{move}"; id "syn-{i + 1}";')
        synth = epd_parse("r25_synth1188", "\n".join(synth_lines))
        assert len(synth) == 1188, len(synth)
        assert len({p["id"] for p in synth}) == 1188, synth[:3]
        assert len({p["fen"] for p in synth}) == len(base_positions) >= 15, synth[:3]
        assert len({p["bestmove"] for p in synth}) == len(base_positions) >= 15, synth[:3]
        assert all(p["fen"].split()[1] in ("w", "b") for p in synth), synth[:3]
        if tactics.DEFAULT_SUITE.is_file():
            assert len(tactics.parse_epd(tactics.DEFAULT_SUITE)) == 1188

        epd_reject("r25_c9_junk", f"{start_fen4}; c9 e2e4 junk;", "c9", "ровно один ход")
        epd_reject("r25_bm_junk", f"{start_fen4}; bm e2e4 garbage;", "bm", "ровно один ход")
        epd_reject("r25_c9_quoted_junk", f'{start_fen4}; c9 "e2e4 junk";', "c9", "ровно один ход")
        assert epd_parse("r25_c9_quoted_ok", f'{start_fen4}; c9 "e2e4";')[0]["bestmove"] == "e2e4"
        assert epd_parse("r25_c9_bare_ok", f"{start_fen4}; c9 e2e4;")[0]["bestmove"] == "e2e4"
        assert epd_parse("r25_bm_bare_ok", f"{start_fen4}; bm g1f3;")[0]["bestmove"] == "g1f3"
        pv = epd_parse("r25_c9_pv_ok", f'{start_fen4}; c9 "e2e4 e7e5 g1f3 b8c6";')[0]
        assert pv["bestmove"] == "e2e4", pv
        pv_lan = epd_parse("r25_c9_pv_lan", f'{start_fen4}; c9 "e2-e4 e7-e5";')[0]
        assert pv_lan["bestmove"] == "e2e4", pv_lan
        epd_reject("r25_c9_pv_junk", f'{start_fen4}; c9 "e2e4 junk";', "c9")

        dup_text = (
            f'{start_fen4}; c9 "e2e4"; id "dup";\n'
            f'{start_fen4}; c9 "e2e4"; id "dup";\n'
        )
        dup_msg = epd_reject("r25_dup_id_lines", dup_text, "дублирующийся id", "dup")
        assert ":2:" in dup_msg and "строке 1" in dup_msg, dup_msg
        ok_two = epd_parse(
            "r25_diff_ids",
            f'{start_fen4}; c9 "e2e4"; id "one";\n{start_fen4}; c9 "e2e4"; id "two";\n',
        )
        assert [p["id"] for p in ok_two] == ["one", "two"], ok_two
        epd_reject(
            "r25_dup_c9_in_line",
            f'{start_fen4}; c9 "e2e4"; c9 "g1f3";',
            "дублирующаяся",
            "c9",
        )


def test_r25_tactics_2() -> None:
    import argparse

    start_fen4 = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"
    start_fen6 = start_fen4 + " 0 1"

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        tiny_suite = root / "r25_tiny.epd"
        tiny_suite.write_text(f'{start_fen4} ; c9 "e2e4";\n', encoding="utf-8")
        tiny_sha = measure.sha256_file(tiny_suite)
        def tactics_run_args(out_path: Path, **overrides):
            values = dict(
                engine_name="Pike", engine_cmd="./engine", engine_args="",
                engine_opt=[], timeout=10.0, movetime_ms=100,
                suite=str(tiny_suite), sha256=tiny_sha,
                jobs=1, out_dir=str(out_path), allow_small=True,
            )
            values.update(overrides)
            return argparse.Namespace(**values)
        def expect_tactics_value_error(tag: str, **overrides) -> str:
            bad_out = root / f"r25_tactics_{tag}"
            try:
                tactics.cmd_run(tactics_run_args(bad_out, **overrides))
            except TypeError as exc:
                raise AssertionError(f"tactics cmd_run {overrides}: TypeError вместо ValueError: {exc}") from exc
            except ValueError as exc:
                assert not bad_out.exists(), (overrides, bad_out)
                return str(exc)
            raise AssertionError(f"tactics cmd_run с {overrides} должен падать")

        # --- 7. tactics timeout: огромный int -> ValueError с timeout ---
        huge_int = 10**400
        for bad_timeout in (huge_int, True, "10", None, float("nan"), float("inf"), 0, -1):
            try:
                tactics._validate_timeout(bad_timeout)
            except OverflowError as exc:
                raise AssertionError(f"timeout={bad_timeout!r}: OverflowError вместо ValueError") from exc
            except TypeError as exc:
                raise AssertionError(f"timeout={bad_timeout!r}: TypeError вместо ValueError") from exc
            except ValueError as exc:
                assert "timeout" in str(exc), exc
            else:
                raise AssertionError(f"timeout={bad_timeout!r} должен отвергаться")
            try:
                tactics.WorkerEngine("./nonexistent-engine-r25", "", [], bad_timeout)  # type: ignore[arg-type]
            except ValueError as exc:
                assert "timeout" in str(exc), exc
            else:
                raise AssertionError(f"WorkerEngine timeout={bad_timeout!r} должен отвергаться")
        msg = expect_tactics_value_error("timeout_huge", timeout=huge_int)
        assert "timeout" in msg, msg
        worker_pos = {"index": "1", "id": "r25", "fen": start_fen6, "bestmove": "e2e4"}
        worker_res = tactics.run_worker(
            [worker_pos], "./nonexistent-engine-r25", "", [], 100, huge_int  # type: ignore[arg-type]
        )
        assert worker_res[0]["solved"] is False and "timeout" in worker_res[0]["error"], worker_res


def test_r25_tactics_3() -> None:
    import argparse
    import contextlib
    import io
    import json

    start_fen4 = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"
    start_fen6 = start_fen4 + " 0 1"

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        huge_int = 10**400

        # --- 8. tactics cmd_compare: заголовок score = 10**400 ---
        def compare_payload(engine_name: str, solved_flag: bool) -> dict:
            return {
                "schema": "pike.tactics.result/1",
                "suite_sha256": "a" * 64,
                "movetime_ms": 100,
                "engine_name": engine_name,
                "errors": 0,
                "positions": 1,
                "solved": 1 if solved_flag else 0,
                "score": 1.0 if solved_flag else 0.0,
                "results": [
                    {
                        "index": "1",
                        "id": "p1",
                        "fen": start_fen6,
                        "bestmove": "e2e4",
                        "move": "e2e4" if solved_flag else "d2d4",
                        "solved": solved_flag,
                        "elapsed_ms": 1.0,
                        "error": None,
                    }
                ],
            }

        clean_a = root / "r25_compare_a.json"
        clean_b = root / "r25_compare_b.json"
        clean_a.write_text(json.dumps(compare_payload("A", True)), encoding="utf-8")
        clean_b.write_text(json.dumps(compare_payload("B", False)), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            assert tactics.cmd_compare(argparse.Namespace(a=str(clean_a), b=str(clean_b), json=None)) == 0
        huge_payload = compare_payload("A", True)
        huge_payload["score"] = huge_int
        huge_a = root / "r25_compare_huge_score.json"
        huge_a.write_text(json.dumps(huge_payload), encoding="utf-8")
        try:
            tactics._validated_compare_results("a", str(huge_a), huge_payload)
        except OverflowError as exc:
            raise AssertionError(f"score=10**400: OverflowError вместо ValueError: {exc}") from exc
        except ValueError as exc:
            assert "score" in str(exc), exc
        else:
            raise AssertionError("score=10**400 должен отвергаться")
        try:
            tactics.cmd_compare(argparse.Namespace(a=str(huge_a), b=str(clean_b), json=None))
        except OverflowError as exc:
            raise AssertionError(f"cmd_compare score huge: OverflowError вместо ValueError: {exc}") from exc
        except ValueError as exc:
            assert "score" in str(exc), exc
        else:
            raise AssertionError("cmd_compare с score=10**400 должен падать")


def test_r25_tactics_4() -> None:
    import shlex
    import time

    start_fen4 = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"
    start_fen6 = start_fen4 + " 0 1"

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        worker_pos = {"index": "1", "id": "r25", "fen": start_fen6, "bestmove": "e2e4"}

        # --- 10. tactics WorkerEngine: таб после bestmove, bestmovefoo, голое ---
        tab_script = root / "r25_tab_engine.py"
        tab_script.write_text(
            "\n".join(
                [
                    "import sys",
                    'mode = sys.argv[1] if len(sys.argv) > 1 else ""',
                    "for line in sys.stdin:",
                    "    command = line.strip()",
                    '    if command == "uci":',
                    '        print("uciok", flush=True)',
                    '    elif command == "isready":',
                    '        print("readyok", flush=True)',
                    '    elif command.startswith("go"):',
                    '        if mode == "foo_then_valid":',
                    '            print("bestmovefoo e2e4", flush=True)',
                    '            print("bestmove e2e4", flush=True)',
                    "        else:",
                    "            print(mode, flush=True)",
                    '        if mode == "bestmove":',
                    "            break",
                    '    elif command == "quit":',
                    "        break",
                    "",
                ]
            ),
            encoding="utf-8",
        )

        def tab_engine_args(line: str) -> str:
            return f"{shlex.quote(str(tab_script))} {shlex.quote(line)}"

        # bestmove<TAB>e2e4: прямой WorkerEngine.solve и run_worker.
        tab_engine = tactics.WorkerEngine(sys.executable, tab_engine_args("bestmove\te2e4"), [], 2.0)
        try:
            assert tab_engine.solve(start_fen6, 50) == "e2e4"
        finally:
            tab_engine.close()
        tab_res = tactics.run_worker([worker_pos], sys.executable, tab_engine_args("bestmove\te2e4"), [], 50, 2.0)
        assert tab_res[0]["move"] == "e2e4" and tab_res[0]["solved"] is True, tab_res
        assert tab_res[0]["error"] is None, tab_res
        # bestmovefoo не считается bestmove: следующий валидный принимается.
        foo_res = tactics.run_worker([worker_pos], sys.executable, tab_engine_args("foo_then_valid"), [], 50, 2.0)
        assert foo_res[0]["move"] == "e2e4" and foo_res[0]["solved"] is True, foo_res
        # Голое bestmove -> RuntimeError из разбора, не timeout.
        bare_engine = tactics.WorkerEngine(sys.executable, tab_engine_args("bestmove"), [], 2.0)
        try:
            bare_started = time.perf_counter()
            try:
                bare_engine.solve(start_fen6, 50)
            except RuntimeError as exc:
                assert time.perf_counter() - bare_started < 2.0, exc
                assert "bestmove" in str(exc), exc
                assert "timeout" not in str(exc).lower(), exc
            else:
                raise AssertionError("голое bestmove должно давать RuntimeError")
        finally:
            bare_engine.close()


def test_r26_tactics_1() -> None:
    import shlex
    import time

    start_fen4 = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"
    start_fen6 = start_fen4 + " 0 1"
    worker_pos = {"index": "1", "id": "r26", "fen": start_fen6, "bestmove": "e2e4"}

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- 4. tactics leading-whitespace bestmove (прямой WorkerEngine) ---
        # Скрипт движка исполняется напрямую: wrapper от _write_python_executable.
        engine_script = root / "r26_engine"
        _write_python_executable(
            engine_script,
            r'''import sys
mode = sys.argv[1] if len(sys.argv) > 1 else ""
outputs = {
    "leading_space": [" bestmove e2e4"],
    "leading_ws_tab": ["  bestmove\te2e4"],
    "foo_then_valid": ["bestmovefoo e2e4", "bestmove e2e4"],
    "info_then_valid": ["info depth 1 bestmove e2e4", "bestmove e2e4"],
    "bare": ["bestmove"],
    "bare_space": ["bestmove "],
    "garbage": ["bestmove garbage"],
}
for line in sys.stdin:
    command = line.strip()
    if command == "uci":
        print("uciok", flush=True)
    elif command == "isready":
        print("readyok", flush=True)
    elif command.startswith("go"):
        for out in outputs.get(mode, ["bestmove e2e4"]):
            print(out, flush=True)
    elif command == "quit":
        break
''',
        )

        def direct_solve(mode: str) -> tuple[str, float]:
            engine = tactics.WorkerEngine(str(engine_script), shlex.quote(mode), [], 5.0)
            try:
                started = time.perf_counter()
                move = engine.solve(start_fen6, 50)
                return move, time.perf_counter() - started
            finally:
                engine.close()

        for mode in ("leading_space", "leading_ws_tab"):
            move, elapsed = direct_solve(mode)
            assert move == "e2e4" and elapsed < 2.0, (mode, move, elapsed)
        tab_res = tactics.run_worker(
            [worker_pos], str(engine_script), shlex.quote("leading_ws_tab"), [], 50, 5.0
        )
        assert tab_res[0]["move"] == "e2e4" and tab_res[0]["solved"] is True, tab_res
        assert tab_res[0]["error"] is None, tab_res
        # bestmovefoo/info с bestmove внутри не матчатся: берётся следующий.
        for mode in ("foo_then_valid", "info_then_valid"):
            res = tactics.run_worker(
                [worker_pos], str(engine_script), shlex.quote(mode), [], 50, 5.0
            )
            assert res[0]["move"] == "e2e4" and res[0]["solved"] is True, res
            assert res[0]["error"] is None, res
        # Голое bestmove / bestmove с мусором: быстрый RuntimeError, не timeout.
        for mode in ("bare", "bare_space", "garbage"):
            engine = tactics.WorkerEngine(str(engine_script), shlex.quote(mode), [], 5.0)
            try:
                started = time.perf_counter()
                try:
                    engine.solve(start_fen6, 50)
                except RuntimeError as exc:
                    elapsed = time.perf_counter() - started
                    assert elapsed < 2.0, (mode, elapsed, exc)
                    assert "bestmove" in str(exc), (mode, exc)
                    assert "timeout" not in str(exc).lower(), (mode, exc)
                else:
                    raise AssertionError(f"mode={mode}: solve должен падать RuntimeError")
            finally:
                engine.close()


def test_r27_tactics_1() -> None:
    import argparse
    import contextlib
    import io
    import json
    import shlex
    import time

    start_fen4 = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"
    start_fen6 = start_fen4 + " 0 1"

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- 4. tactics movetime / out_dir / json / EPD BOM / info string ---
        tiny_suite = root / "r27_tiny.epd"
        tiny_suite.write_text(f'{start_fen4} ; c9 "e2e4";\n', encoding="utf-8")
        tiny_sha = measure.sha256_file(tiny_suite)
        worker_pos = {"index": "1", "id": "r27", "fen": start_fen6, "bestmove": "e2e4"}

        def tactics_run_args(out_path, **overrides):
            values = dict(
                engine_name="Pike",
                engine_cmd="./engine",
                engine_args="",
                engine_opt=[],
                timeout=10.0,
                movetime_ms=100,
                suite=str(tiny_suite),
                sha256=tiny_sha,
                jobs=1,
                out_dir=str(out_path),
                allow_small=True,
            )
            values.update(overrides)
            return argparse.Namespace(**values)

        bad_movetimes = (10**20, 10**400, 2**31, 0, -1, True, 100.0, "100")
        for bad_mt in bad_movetimes:
            expect_value_error(
                f"tactics _validate_movetime_ms({bad_mt!r})",
                lambda v=bad_mt: tactics._validate_movetime_ms(v),
                "--movetime-ms",
            )
            expect_value_error(
                f"tactics run_worker movetime={bad_mt!r}",
                lambda v=bad_mt: tactics.run_worker(
                    [worker_pos], "./nonexistent-engine-r27", "", [], v, 2.0  # type: ignore[arg-type]
                ),
                "--movetime-ms",
            )
        # cmd_run: movetime проверяется до сюиты/out_dir (сюита намеренно
        # отсутствующая — ошибка именно про movetime, каталог не создан).
        for i, bad_mt in enumerate(bad_movetimes):
            bad_out = root / f"r27_tactics_mt_{i}"
            expect_value_error(
                f"tactics cmd_run movetime={bad_mt!r}",
                lambda v=bad_mt, o=bad_out: tactics.cmd_run(
                    tactics_run_args(o, movetime_ms=v, suite=str(root / "missing-r27.epd"))
                ),
                "--movetime-ms",
            )
            assert not bad_out.exists(), (bad_mt, bad_out)
        for good_mt in (1, 50, 2**31 - 1):
            assert tactics._validate_movetime_ms(good_mt) == good_mt

        # Фейковый движок: info string при position, bestmove при go.
        info_engine = root / "r27_info_engine.py"
        info_engine.write_text(
            "\n".join(
                [
                    "import sys",
                    'mode = sys.argv[1] if len(sys.argv) > 1 else "valid"',
                    "for line in sys.stdin:",
                    "    command = line.strip()",
                    '    if command == "uci":',
                    '        print("uciok", flush=True)',
                    '    elif command == "isready":',
                    '        print("readyok", flush=True)',
                    '    elif command.startswith("position fen"):',
                    '        if mode == "bad_space":',
                    '            print(" info string invalid fen: bad", flush=True)',
                    '        elif mode == "bad_tab":',
                    '            print("\\tinfo string invalid fen: bad", flush=True)',
                    '        elif mode == "ready_space":',
                    '            print(" info string ready", flush=True)',
                    '    elif command.startswith("go"):',
                    '        if mode == "zero":',
                    '            print("bestmove 0000", flush=True)',
                    "        else:",
                    '            print("bestmove e2e4", flush=True)',
                    '    elif command == "quit":',
                    "        break",
                    "",
                ]
            ),
            encoding="utf-8",
        )

        def info_engine_args(mode: str) -> str:
            return f"{shlex.quote(str(info_engine))} {mode}"

        # Прямой WorkerEngine.solve: movetime-валидация до отправки,
        # валидные 1/50/INT_MAX доходят до bestmove.
        valid_engine = tactics.WorkerEngine(
            sys.executable, info_engine_args("valid"), [], 2.0
        )
        try:
            for bad_mt in bad_movetimes:
                expect_value_error(
                    f"solve movetime={bad_mt!r}",
                    lambda v=bad_mt: valid_engine.solve(start_fen6, v),  # type: ignore[arg-type]
                    "--movetime-ms",
                )
            for good_mt in (1, 50, 2**31 - 1):
                assert valid_engine.solve(start_fen6, good_mt) == "e2e4", good_mt
        finally:
            valid_engine.close()
        for good_mt in (1, 50, 2**31 - 1):
            res_good = tactics.run_worker(
                [worker_pos], sys.executable, info_engine_args("valid"), [], good_mt, 2.0
            )
            assert res_good[0]["move"] == "e2e4" and res_good[0]["solved"] is True, res_good
            assert res_good[0]["error"] is None, res_good
        # Ведущий пробел/таб перед info string с ошибкой: RuntimeError
        # сразу (не пропуск к bestmove), run_worker — запись с error.
        for mode in ("bad_space", "bad_tab"):
            bad_engine = tactics.WorkerEngine(
                sys.executable, info_engine_args(mode), [], 2.0
            )
            try:
                started = time.perf_counter()
                try:
                    bad_engine.solve(start_fen6, 50)
                except RuntimeError as exc:
                    assert time.perf_counter() - started < 2.0, (mode, exc)
                    assert "info string invalid fen: bad" in str(exc), (mode, exc)
                else:
                    raise AssertionError(f"solve ({mode}) должен падать на info string")
            finally:
                bad_engine.close()
            res_bad_info = tactics.run_worker(
                [worker_pos], sys.executable, info_engine_args(mode), [], 50, 2.0
            )
            assert res_bad_info[0]["move"] == "?" and res_bad_info[0]["solved"] is False, res_bad_info
            assert res_bad_info[0]["error"] and "info string invalid fen: bad" in res_bad_info[0]["error"], res_bad_info
        # Нейтральный info string с ведущим пробелом пропускается.
        ready_engine = tactics.WorkerEngine(
            sys.executable, info_engine_args("ready_space"), [], 2.0
        )
        try:
            assert ready_engine.solve(start_fen6, 50) == "e2e4"
        finally:
            ready_engine.close()
        res_ready = tactics.run_worker(
            [worker_pos], sys.executable, info_engine_args("ready_space"), [], 50, 2.0
        )
        assert res_ready[0]["move"] == "e2e4" and res_ready[0]["solved"] is True, res_ready
        # bestmove 0000: ветки пропуска в null-ход нет — reject.
        zero_engine = tactics.WorkerEngine(
            sys.executable, info_engine_args("zero"), [], 2.0
        )
        try:
            try:
                zero_engine.solve(start_fen6, 50)
            except RuntimeError as exc:
                assert "невалидная строка bestmove" in str(exc), exc
            else:
                raise AssertionError("bestmove 0000 должен отвергаться")
        finally:
            zero_engine.close()
        res_zero = tactics.run_worker(
            [worker_pos], sys.executable, info_engine_args("zero"), [], 50, 2.0
        )
        assert res_zero[0]["move"] == "?" and res_zero[0]["solved"] is False, res_zero
        assert res_zero[0]["error"] and "невалидная строка bestmove" in res_zero[0]["error"], res_zero

        # out_dir: falsy-нестроковое — ValueError до каталога; None/""
        # — дефолт (helper; реальный дефолт в тесте не создаём).
        for bad_out_value in (0, False, [], 123):
            expect_value_error(
                f"_optional_path_arg out_dir={bad_out_value!r}",
                lambda v=bad_out_value: tactics._optional_path_arg(v, "--out-dir"),
                "--out-dir",
            )
            expect_value_error(
                f"cmd_run out_dir={bad_out_value!r}",
                lambda v=bad_out_value: tactics.cmd_run(
                    tactics_run_args(
                        root / "r27_tactics_out_bad",
                        out_dir=v,
                        suite=str(root / "missing-r27.epd"),
                    )
                ),
                "--out-dir",
            )
            assert not (root / "r27_tactics_out_bad").exists()
        assert tactics._optional_path_arg(None, "--out-dir") is None
        assert tactics._optional_path_arg("", "--out-dir") is None
        assert tactics._optional_path_arg(Path("x"), "--out-dir") == Path("x")
        # Один cmd_run с валидным временным out_dir (движок отсутствует:
        # rc=2, манифест записан).
        tactics_ok_out = root / "r27_tactics_ok_out"
        with contextlib.redirect_stdout(io.StringIO()):
            rc_tactics_ok = tactics.cmd_run(
                tactics_run_args(
                    tactics_ok_out, engine_cmd="./nonexistent-engine-r27", timeout=2.0
                )
            )
        assert rc_tactics_ok == 2, rc_tactics_ok
        assert (tactics_ok_out / "manifest.json").is_file(), list(tactics_ok_out.iterdir())

        # cmd_compare json: falsy-нестроковое — ValueError; None/"" — без файла.
        def compare_payload_r27(engine_name: str, solved_flag: bool) -> dict:
            return {
                "schema": "pike.tactics.result/1",
                "suite_sha256": "a" * 64,
                "movetime_ms": 100,
                "engine_name": engine_name,
                "errors": 0,
                "positions": 1,
                "solved": 1 if solved_flag else 0,
                "score": 1.0 if solved_flag else 0.0,
                "results": [
                    {
                        "index": "1",
                        "id": "p1",
                        "fen": start_fen6,
                        "bestmove": "e2e4",
                        "move": "e2e4" if solved_flag else "d2d4",
                        "solved": solved_flag,
                        "elapsed_ms": 1.0,
                        "error": None,
                    }
                ],
            }

        cmp_a = root / "r27_compare_a.json"
        cmp_b = root / "r27_compare_b.json"
        cmp_a.write_text(json.dumps(compare_payload_r27("A", True)), encoding="utf-8")
        cmp_b.write_text(json.dumps(compare_payload_r27("B", False)), encoding="utf-8")
        for bad_json_value in (0, False, []):
            expect_value_error(
                f"cmd_compare json={bad_json_value!r}",
                lambda v=bad_json_value: tactics.cmd_compare(
                    argparse.Namespace(a=str(cmp_a), b=str(cmp_b), json=v)
                ),
                "--json",
            )
        for no_json_value in (None, ""):
            with contextlib.redirect_stdout(io.StringIO()):
                assert tactics.cmd_compare(
                    argparse.Namespace(a=str(cmp_a), b=str(cmp_b), json=no_json_value)
                ) == 0, no_json_value
        cmp_json_out = root / "r27_compare_out.json"
        with contextlib.redirect_stdout(io.StringIO()):
            assert tactics.cmd_compare(
                argparse.Namespace(a=str(cmp_a), b=str(cmp_b), json=str(cmp_json_out))
            ) == 0
        assert cmp_json_out.is_file()

        # EPD glued BOM: вторая/третья строки с BOM парсятся, id "a;b" цел.
        glued_epd = root / "r27_glued.epd"
        glued_epd.write_text(
            f'{start_fen4} ; c9 "e2e4"; id "a;b";\n'
            + "\ufeff"
            + f'{start_fen4} ; c9 "g1f3"; id "b";\n'
            + "\ufeff\ufeff"
            + f'{start_fen4} ; c9 "d2d4"; id "c";\n',
            encoding="utf-8",
        )
        glued_positions = tactics.parse_epd(glued_epd)
        assert len(glued_positions) == 3, glued_positions
        assert [p["id"] for p in glued_positions] == ["a;b", "b", "c"], glued_positions
        assert [p["bestmove"] for p in glued_positions] == ["e2e4", "g1f3", "d2d4"], glued_positions
        assert all("\ufeff" not in p["fen"] for p in glued_positions), glued_positions
        first_bom_epd = root / "r27_first_bom.epd"
        first_bom_epd.write_bytes(
            b"\xef\xbb\xbf" + f'{start_fen4} ; c9 "e2e4"; id "first";\n'.encode()
        )
        first_positions = tactics.parse_epd(first_bom_epd)
        assert len(first_positions) == 1 and first_positions[0]["id"] == "first", first_positions


def test_r28_tactics_1() -> None:

    start_fen4 = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"
    start_fen6 = start_fen4 + " 0 1"

    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp)
        # --- tactics compare: movetime_ms верхняя граница 2**31-1 ---
        def compare_payload(movetime_ms: int) -> dict:
            return {
                "schema": "pike.tactics.result/1",
                "suite_sha256": "a" * 64,
                "movetime_ms": movetime_ms,
                "engine_name": "A",
                "errors": 0,
                "positions": 1,
                "solved": 1,
                "score": 1.0,
                "results": [
                    {
                        "index": "1",
                        "id": "p1",
                        "fen": start_fen6,
                        "bestmove": "e2e4",
                        "move": "e2e4",
                        "solved": True,
                        "elapsed_ms": 1.0,
                        "error": None,
                    }
                ],
            }

        tactics._validate_compare_payload("a", "a.json", compare_payload(1))
        tactics._validate_compare_payload("a", "a.json", compare_payload(2**31 - 1))
        for bad_mt in (10**20, 10**400):
            try:
                tactics._validate_compare_payload("a", "a.json", compare_payload(bad_mt))
            except ValueError as exc:
                assert "movetime_ms" in str(exc), exc
            else:
                raise AssertionError(f"compare movetime_ms={bad_mt!r} должен отвергаться")


def main() -> int:
    test_tactics_parse_epd()
    test_tactics_engine_opts()
    test_tactics_empty_sha256_rejected()
    test_tactics_jobs_guard()
    test_tactics_worker_bad_timeout()
    test_tactics_run_worker_start_and_bad_bestmove()
    test_tactics_run_worker_restart()
    test_tactics_move_re_and_ponder_suffix()
    test_tactics_cmd_compare_rejects_errors()
    test_tactics_worker_info_string_error()
    test_tactics_compare_move_legality()
    test_r20_tactics_1()
    test_r20_tactics_2()
    test_r20_tactics_3()
    test_r21_tactics_1()
    test_r22_tactics_1()
    test_r23_tactics_1()
    test_r24_tactics_1()
    test_r24_tactics_2()
    test_r24_tactics_3()
    test_r25_tactics_1()
    test_r25_tactics_2()
    test_r25_tactics_3()
    test_r25_tactics_4()
    test_r26_tactics_1()
    test_r27_tactics_1()
    test_r28_tactics_1()
    print("tactics smoke ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
