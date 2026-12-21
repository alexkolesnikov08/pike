#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Дымовые тесты measure.py (stdlib-only)."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import measure
from smoke_common import (
    BytesPath,
    _fake_fastchess_script,
    _p65_log_lines,
    _p65_pgn,
    _write_python_executable,
    engine_pair,
    expect_value_error,
    failed_names,
    fraction_ok,
    make_game,
    make_game_with_moves,
    make_tags_only_game,
    mutate,
    run_log_case,
    run_measurement_case,
)


def test_summary_parser() -> None:
    sample = """
Results of A vs B:
Elo: 10.00 +/- 5.00, nElo: 11.00 +/- 6.00
LOS: 99.00 %, DrawRatio: 50.00 %
Games: 20, Wins: 10, Losses: 5, Draws: 5, Points: 12.5 (62.50 %)
Ptnml(0-2): [1, 2, 3, 4, 5], WL/DD Ratio: 1.00
LLR: 1.00 (50.0%) (-2.94, 2.94) [0.00, 10.00]
Results of A vs B:
Elo: 20.00 +/- 3.00, nElo: 22.00 +/- 4.00
LOS: 100.00 %, DrawRatio: 40.00 %
Games: 40, Wins: 24, Losses: 10, Draws: 6, Points: 27.0 (67.50 %)
Ptnml(0-2): [1, 1, 2, 3, 13], WL/DD Ratio: 2.00
LLR: 2.95 (100.0%) (-2.94, 2.94) [0.00, 10.00]
SPRT ([0.00, 10.00]) completed - H1 was accepted
"""
    s = measure.parse_fastchess_summary(sample)
    assert s["games"] == 40 and s["wins"] == 24 and s["losses"] == 10 and s["draws"] == 6
    assert abs(s["elo"] - 20.0) < 1e-9
    assert abs(s["elo_error_half"] - 3.0) < 1e-9
    assert abs(s["nelo"] - 22.0) < 1e-9
    assert abs(s["nelo_error_half"] - 4.0) < 1e-9
    assert abs(s["los"] - 100.0) < 1e-9
    assert abs(s["points"] - 27.0) < 1e-9
    assert s["ptnml"] == [1, 1, 2, 3, 13]
    assert abs(s["llr"] - 2.95) < 1e-9
    assert abs(s["llr_lower"] + 2.94) < 1e-9 and abs(s["llr_upper"] - 2.94) < 1e-9
    assert abs(s["sprt_elo0"] - 0.0) < 1e-9 and abs(s["sprt_elo1"] - 10.0) < 1e-9
    assert s["sprt_decision"] == "H1"

    # -inf/±nan от fastchess при 100%/0% не должны ломать парсер.
    extreme = """
Elo: -inf +/- nan, nElo: -inf +/- nan
Games: 20, Wins: 0, Losses: 20, Draws: 0, Points: 0.0 (0.00 %)
Ptnml(0-2): [10, 0, 0, 0, 0], WL/DD Ratio: nan
"""
    ex = measure.parse_fastchess_summary(extreme)
    assert "elo" in ex and ex["elo"] is None and ex["elo_error_half"] is None
    assert "nelo" in ex and ex["nelo"] is None and ex["nelo_error_half"] is None
    assert ex["games"] == 20 and ex["ptnml"] == [10, 0, 0, 0, 0]
    assert "los" not in ex
    # Легитимные nan/inf — не мусор: invalid_fields пуст/отсутствует.
    assert not ex.get("invalid_fields"), ex

    # Битые числовые токены (1.2.3, --1) не бросают ValueError:
    # поля получают None (как Elo выше), остальные поля парсятся.
    broken = """
Elo: 10.00 +/- 5.00, nElo: 11.00 +/- 6.00
LOS: 1.2.3 %, DrawRatio: 50.00 %
Games: 20, Wins: 10, Losses: 5, Draws: 5, Points: 1.2.3 (62.50 %)
Ptnml(0-2): [1, 2, 3, 4, 5], WL/DD Ratio: 1.00
LLR: --1 (50.0%) (-2.94, 2.94) [0.00, 10.00]
"""
    br = measure.parse_fastchess_summary(broken)  # без исключения
    assert br["los"] is None, br
    assert br["points"] is None, br
    assert br["llr"] is None, br
    assert abs(br["elo"] - 10.0) < 1e-9, br
    assert br["games"] == 20 and br["wins"] == 10, br
    assert abs(br["llr_lower"] + 2.94) < 1e-9 and abs(br["llr_upper"] - 2.94) < 1e-9, br
    assert abs(br["sprt_elo0"] - 0.0) < 1e-9 and abs(br["sprt_elo1"] - 10.0) < 1e-9, br
    # Мусорные токены отмечены в invalid_fields (los/points/llr), валидные — нет.
    assert {"los", "points", "llr"} <= set(br.get("invalid_fields") or []), br
    assert "elo" not in (br.get("invalid_fields") or []), br

    # Граничный счёт с мусором в Elo/nElo: все поля None, но invalid_fields
    # перечисляет их — не легитимная граница.
    boundary_garbage = measure.parse_fastchess_summary(
        "Elo: 1.2.3 +/- --1, nElo: 1.2.3 +/- --1\n"
        "LOS: 0.00 %\n"
        "Games: 2, Wins: 0, Losses: 2, Draws: 0, Points: 0.0 (0.00 %)\n"
        "Ptnml(0-2): [1, 0, 0, 0, 0], WL/DD Ratio: nan\n"
    )
    assert boundary_garbage["elo"] is None and boundary_garbage["nelo"] is None, boundary_garbage
    assert {
        "elo", "elo_error_half", "nelo", "nelo_error_half"
    } <= set(boundary_garbage.get("invalid_fields") or []), boundary_garbage
    # А легитимный -inf +/- nan на той же границе invalid_fields не даёт.
    boundary_legit = measure.parse_fastchess_summary(
        "Elo: -inf +/- nan, nElo: -inf +/- nan\n"
    )
    assert boundary_legit["elo"] is None and boundary_legit["nelo"] is None, boundary_legit
    assert not boundary_legit.get("invalid_fields"), boundary_legit

    # Только финальный блок: валидный ранний блок не подставляется, когда
    # финальный битый (раньше LLR 1.0/LOS/Points раннего блока давали
    # ложный вердикт вместо VOID). Огромные целые (5000 цифр) не роняют
    # парсер на лимите int(): поле становится None.
    huge = "9" * 5000
    final_broken = f"""
Results of A vs B:
Elo: 10.00 +/- 5.00, nElo: 11.00 +/- 6.00
LOS: 99.00 %, DrawRatio: 50.00 %
Games: 20, Wins: 10, Losses: 5, Draws: 5, Points: 12.5 (62.50 %)
Ptnml(0-2): [1, 2, 3, 4, 5], WL/DD Ratio: 1.00
LLR: 1.00 (50.0%) (-2.94, 2.94) [0.00, 10.00]
Results of A vs B:
Elo: -inf +/- nan, nElo: -inf +/- nan
LOS: nan %, DrawRatio: nan %
Games: {huge}, Wins: 7, Losses: 3, Draws: 2, Points: nan (nan %)
Ptnml(0-2): [{huge}, 1, 2, 3, 4], WL/DD Ratio: nan
LLR: inf (nan%) (nan, inf) [0.00, 10.00]
"""
    fb = measure.parse_fastchess_summary(final_broken)  # без исключения
    assert fb["elo"] is None and fb["elo_error_half"] is None, fb
    assert fb["nelo"] is None and fb["nelo_error_half"] is None, fb
    assert fb.get("los") is None, fb
    assert fb["games"] is None, fb
    assert fb["wins"] == 7 and fb["losses"] == 3 and fb["draws"] == 2, fb
    assert fb["points"] is None, fb
    assert fb["ptnml"][0] is None and fb["ptnml"][1:] == [1, 2, 3, 4], fb
    assert fb["llr"] is None and fb["llr_lower"] is None and fb["llr_upper"] is None, fb
    assert fb["sprt_elo0"] == 0.0 and fb["sprt_elo1"] == 10.0, fb
    assert "sprt_decision" not in fb, fb

    # Вариант из находки: LLR 1.2.3 / LOS 1.2.3 / Points 1.2.3 в финальном
    # блоке не дают значений раннего блока.
    final_broken2 = """
Results of A vs B:
LOS: 99.00 %
Games: 20, Wins: 10, Losses: 5, Draws: 5, Points: 12.5 (62.50 %)
LLR: 1.00 (50.0%) (-2.94, 2.94) [0.00, 10.00]
Results of A vs B:
LOS: 1.2.3 %
Games: 40, Wins: 20, Losses: 10, Draws: 10, Points: 1.2.3 (62.50 %)
LLR: nan (nan%) (-2.94, 2.94) [0.00, 10.00]
"""
    fb2 = measure.parse_fastchess_summary(final_broken2)
    assert fb2["los"] is None and fb2["points"] is None and fb2["llr"] is None, fb2
    assert fb2["games"] == 40 and fb2["wins"] == 20, fb2


def test_run_measurement_broken_fastchess_log() -> None:
    import json

    # Битый лог fastchess (LOS/Points/LLR нечисловые) не должен ронять
    # run_measurement после прогона: формируется VOID result/report.
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        fake = root / "fake-fastchess"
        fake.write_text(
            "#!/bin/sh\n"
            'if [ "$1" = "--version" ]; then echo "fake-fastchess 0"; exit 0; fi\n'
            "pgn=\"\"\n"
            "for a in \"$@\"; do\n"
            "  case \"$a\" in file=*) pgn=\"${a#file=}\";; esac\n"
            "done\n"
            "printf ' \\n\\n' > \"$pgn\"\n"
            "cat <<'EOF'\n"
            "Elo: 10.00 +/- 5.00, nElo: 11.00 +/- 6.00\n"
            "LOS: 1.2.3 %, DrawRatio: 50.00 %\n"
            "Games: 20, Wins: 10, Losses: 5, Draws: 5, Points: 1.2.3 (62.50 %)\n"
            "Ptnml(0-2): [1, 2, 3, 4, 5], WL/DD Ratio: 1.00\n"
            "LLR: --1 (50.0%) (-2.94, 2.94) [0.00, 10.00]\n"
            "EOF\n"
            "exit 0\n",
            encoding="utf-8",
        )
        fake.chmod(0o755)
        out_dir = root / "out_broken_log"
        result = measure.run_measurement(
            a=measure.EngineSpec(name="A", cmd="./a"),
            b=measure.EngineSpec(name="B", cmd="./b"),
            profile_name="calibration",
            profile=measure.resolve_profile("calibration"),
            mode="fixed",
            pairs=1,
            max_pairs=None,
            sprt=None,
            fastchess=fake,
            out_dir=out_dir,
            srand_override=None,
            quiet=True,
        )
        assert result["verdict"] == "VOID" and not result["ok"], result
        assert result["fastchess_summary"]["los"] is None, result["fastchess_summary"]
        assert result["fastchess_summary"]["points"] is None, result["fastchess_summary"]
        assert result["fastchess_summary"]["llr"] is None, result["fastchess_summary"]
        assert (out_dir / "result.json").is_file(), list(out_dir.iterdir())
        assert (out_dir / "report.md").is_file(), list(out_dir.iterdir())
        saved = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
        assert saved["verdict"] == "VOID", saved


def test_run_measurement_final_block_broken_void() -> None:
    import json

    # Валидная PGN-пара + валидный ранний блок лога + битый финальный блок
    # (LOS/Points нечисловые, LLR inf) -> VOID с result.json/report.md,
    # а не вердикт по раннему блоку.
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        pgn_text = make_game("1", "A", "B", "1-0") + make_game("1", "B", "A", "0-1")
        fake = root / "fake-fastchess"
        _write_python_executable(
            fake,
            "import sys\n"
            "pgn = ''\n"
            "for a in sys.argv[1:]:\n"
            "    if a.startswith('file=') and a.endswith('.pgn'):\n"
            "        pgn = a[5:]\n"
            f"open(pgn, 'w', encoding='utf-8').write({pgn_text!r})\n"
            "print('Results of A vs B:')\n"
            "print('Elo: 10.00 +/- 5.00, nElo: 11.00 +/- 6.00')\n"
            "print('LOS: 99.00 %, DrawRatio: 50.00 %')\n"
            "print('Games: 20, Wins: 10, Losses: 5, Draws: 5, Points: 12.5 (62.50 %)')\n"
            "print('Ptnml(0-2): [1, 2, 3, 4, 5], WL/DD Ratio: 1.00')\n"
            "print('LLR: 1.00 (50.0%) (-2.94, 2.94) [0.00, 10.00]')\n"
            "print('Results of A vs B:')\n"
            "print('Elo: -inf +/- nan, nElo: -inf +/- nan')\n"
            "print('LOS: 1.2.3 %, DrawRatio: 0.00 %')\n"
            "print('Games: 2, Wins: 2, Losses: 0, Draws: 0, Points: 1.2.3 (100.00 %)')\n"
            "print('Ptnml(0-2): [0, 0, 0, 0, 1], WL/DD Ratio: nan')\n"
            "print('LLR: inf (nan%) (nan, inf) [0.00, 10.00]')\n",
        )
        out_dir = root / "out_final_broken"
        result = measure.run_measurement(
            a=measure.EngineSpec(name="A", cmd="./a"),
            b=measure.EngineSpec(name="B", cmd="./b"),
            profile_name="calibration",
            profile=measure.resolve_profile("calibration"),
            mode="fixed",
            pairs=1,
            max_pairs=None,
            sprt=None,
            fastchess=fake,
            out_dir=out_dir,
            srand_override=None,
            quiet=True,
        )
        assert result["verdict"] == "VOID" and not result["ok"], result
        assert result["analysis"] is not None and result["analysis"]["games"] == 2, result
        summary = result["fastchess_summary"]
        assert summary.get("los") is None, summary
        assert summary.get("points") is None, summary
        assert summary.get("llr") is None, summary
        failed = {c["name"] for c in result["checks"] if not c["ok"]}
        assert "fastchess_los_points_valid" in failed, result["checks"]
        assert (out_dir / "result.json").is_file(), list(out_dir.iterdir())
        assert (out_dir / "report.md").is_file(), list(out_dir.iterdir())
        saved = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
        assert saved["verdict"] == "VOID", saved


def test_run_measurement_forged_summary_void() -> None:
    # Финальный блок с неверными LOS/nElo/границами LLR при верных
    # Elo/WDL/Ptnml обязан давать VOID (раньше проходил по одним
    # диапазону/порядку); легитимные значения — успешный вердикт.
    penta = measure.penta_stats({"LL": 0, "LD": 0, "WL": 7, "DD": 0, "WD": 0, "WW": 3})
    pgn_text = _p65_pgn()

    def run_case(root: Path, tag: str, log_lines: list[str], *, mode: str = "fixed"):
        fake = _fake_fastchess_script(root, f"fake-{tag}", pgn_text, log_lines)
        return measure.run_measurement(
            a=measure.EngineSpec(name="A", cmd="./a"),
            b=measure.EngineSpec(name="B", cmd="./b"),
            profile_name="calibration",
            profile=measure.resolve_profile("calibration"),
            mode=mode,
            pairs=10 if mode == "fixed" else None,
            max_pairs=10 if mode == "sprt" else None,
            sprt={"elo0": 0.0, "elo1": 10.0, "alpha": 0.05, "beta": 0.05}
            if mode == "sprt"
            else None,
            fastchess=fake,
            out_dir=root / f"out-{tag}",
            srand_override=None,
            quiet=True,
        )

    def failed_names(result: dict) -> set[str]:
        return {c["name"] for c in result["checks"] if not c["ok"]}

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        # Базовый легитимный fixed-лог: CI не накрывает 0 (ci_low > 0).
        ok_result = run_case(root, "fixed-ok", _p65_log_lines(penta))
        assert ok_result["ok"] and ok_result["verdict"] == "A_HIGHER", ok_result["checks"]

        # Подделанный LOS (0.01 при наших ~98.08).
        los_bad = run_case(root, "fixed-los", _p65_log_lines(penta, los_override=0.01))
        assert los_bad["verdict"] == "VOID" and not los_bad["ok"], los_bad
        assert "fastchess_los_match" in failed_names(los_bad), los_bad["checks"]

        # Подделанный nElo (-555 при наших ~+160.83).
        nelo_bad = run_case(
            root, "fixed-nelo", _p65_log_lines(penta, nelo_override=-555.0)
        )
        assert nelo_bad["verdict"] == "VOID" and not nelo_bad["ok"], nelo_bad
        assert "fastchess_nelo_match" in failed_names(nelo_bad), nelo_bad["checks"]

        # Подделанный nEloError при верном nElo.
        nelo_err_bad = run_case(
            root, "fixed-neloerr", _p65_log_lines(penta, nelo_err_override=1.0)
        )
        assert nelo_err_bad["verdict"] == "VOID", nelo_err_bad
        assert "fastchess_nelo_match" in failed_names(nelo_err_bad), nelo_err_bad["checks"]

        # SPRT на капе (LLR внутри границ): легитимный лог -> CAP_INCONCLUSIVE.
        sprt_ok = run_case(
            root, "sprt-ok", _p65_log_lines(penta, include_llr=True), mode="sprt"
        )
        assert sprt_ok["ok"] and sprt_ok["verdict"] == "CAP_INCONCLUSIVE", sprt_ok["checks"]

        # SPRT с подделанными границами LLR (порядок сохранён).
        sprt_bounds_bad = run_case(
            root,
            "sprt-bounds",
            _p65_log_lines(
                penta,
                include_llr=True,
                llr_line_override="LLR: 0.28 (28.0%) (-1.00, 1.00) [0.00, 10.00]",
            ),
            mode="sprt",
        )
        assert sprt_bounds_bad["verdict"] == "VOID", sprt_bounds_bad
        assert "fastchess_sprt_bounds_match" in failed_names(sprt_bounds_bad), sprt_bounds_bad["checks"]

        # SPRT с подделанными elo0/elo1 в LLR-строке.
        sprt_elo_bad = run_case(
            root,
            "sprt-elo",
            _p65_log_lines(
                penta,
                include_llr=True,
                llr_line_override="LLR: 0.28 (9.5%) (-2.94, 2.94) [5.00, 50.00]",
            ),
            mode="sprt",
        )
        assert sprt_elo_bad["verdict"] == "VOID", sprt_elo_bad
        assert "fastchess_sprt_elo_match" in failed_names(sprt_elo_bad), sprt_elo_bad["checks"]

        # SPRT с битой Elo-строкой (Elo мусор, nElo верный) — VOID:
        # раньше Elo в SPRT-режиме не сверялся вообще.
        sprt_broken_elo = run_case(
            root,
            "sprt-broken-elo",
            _p65_log_lines(
                penta,
                include_llr=True,
                elo_line_override=(
                    f"Elo: 1.2.3 +/- --1, nElo: {penta['nelo']:.2f} +/- 152.27"
                ),
            ),
            mode="sprt",
        )
        assert sprt_broken_elo["verdict"] == "VOID", sprt_broken_elo
        assert "fastchess_elo_match" in failed_names(sprt_broken_elo), sprt_broken_elo["checks"]
        assert "fastchess_invalid_fields" in failed_names(sprt_broken_elo), sprt_broken_elo["checks"]


def test_run_measurement_boundary_garbage_vs_legit() -> None:
    # Граничный счёт 0-1 (score=0): мусорные Elo/nElo токены проходят как
    # None, но invalid_fields обязан дать VOID; легитимный -inf +/- nan —
    # boundary без invalid, вердикт A_LOWER_UNBOUNDED.
    pgn_text = make_game("1", "A", "B", "0-1") + make_game("1", "B", "A", "1-0")

    def run_case(root: Path, tag: str, elo_line: str):
        log_lines = [
            "Results of A vs B:",
            elo_line,
            "LOS: 0.00 %, DrawRatio: 0.00 %",
            "Games: 2, Wins: 0, Losses: 2, Draws: 0, Points: 0.0 (0.00 %)",
            "Ptnml(0-2): [1, 0, 0, 0, 0], WL/DD Ratio: nan",
        ]
        fake = _fake_fastchess_script(root, f"fake-{tag}", pgn_text, log_lines)
        return measure.run_measurement(
            a=measure.EngineSpec(name="A", cmd="./a"),
            b=measure.EngineSpec(name="B", cmd="./b"),
            profile_name="calibration",
            profile=measure.resolve_profile("calibration"),
            mode="fixed",
            pairs=1,
            max_pairs=None,
            sprt=None,
            fastchess=fake,
            out_dir=root / f"out-{tag}",
            srand_override=None,
            quiet=True,
        )

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        garbage = run_case(
            root, "boundary-garbage", "Elo: 1.2.3 +/- --1, nElo: 1.2.3 +/- --1"
        )
        assert garbage["verdict"] == "VOID" and not garbage["ok"], garbage["checks"]
        assert garbage["fastchess_summary"]["elo"] is None, garbage["fastchess_summary"]
        assert {
            "elo", "elo_error_half", "nelo", "nelo_error_half"
        } <= set(garbage["fastchess_summary"].get("invalid_fields") or []), garbage["fastchess_summary"]
        failed = {c["name"] for c in garbage["checks"] if not c["ok"]}
        assert "fastchess_invalid_fields" in failed, garbage["checks"]

        legit = run_case(root, "boundary-legit", "Elo: -inf +/- nan, nElo: -inf +/- nan")
        assert legit["fastchess_summary"]["elo"] is None, legit["fastchess_summary"]
        assert not legit["fastchess_summary"].get("invalid_fields"), legit["fastchess_summary"]
        assert legit["ok"] and legit["verdict"] == "A_LOWER_UNBOUNDED", legit["checks"]


def test_fastchess_argv() -> None:
    a = measure.EngineSpec(name="A", cmd="./a", args="--flag 1", opts=["option.Hash=32"])
    b = measure.EngineSpec(name="B", cmd="./b", opts=["option.Threads=1"])
    profile = measure.resolve_profile("ab-10+0.1")
    pgn = Path("/tmp/pike-test/games.pgn")
    argv = measure.build_fastchess_argv(
        Path("/opt/fastchess"), profile, a, b, pgn, rounds=7
    )
    assert argv[0] == "/opt/fastchess"
    assert argv.count("-engine") == 2
    for token in (
        "cmd=./a",
        "name=A",
        "args=--flag 1",
        "tc=10+0.1",
        "timemargin=200",
        "restart=on",
        "option.Hash=32",
        "cmd=./b",
        "name=B",
        "option.Threads=1",
    ):
        assert token in argv, token

    def value_after(flag: str) -> str:
        assert flag in argv, flag
        return argv[argv.index(flag) + 1]

    assert value_after("-rounds") == "7"
    assert "-repeat" in argv
    assert value_after("-concurrency") == "8"
    assert value_after("-maxmoves") == "300"
    assert value_after("-pgnout") == "file=/tmp/pike-test/games.pgn"
    for token in ("append=false", "notation=uci", "penta=true"):
        assert token in argv, token
    assert "-openings" in argv
    for token in (
        f"file={profile['book']['path']}",
        "format=pgn",
        "order=random",
        "plies=8",
        "start=1",
    ):
        assert token in argv, token
    assert value_after("-srand") == "20261215"
    assert not any("recover" in token.lower() for token in argv)
    assert "-sprt" not in argv

    # Без книги: нет -openings и -srand.
    calib = measure.resolve_profile("calibration")
    calib_argv = measure.build_fastchess_argv(
        Path("/opt/fastchess"), calib, a, b, pgn, rounds=1
    )
    assert "-openings" not in calib_argv and "-srand" not in calib_argv
    assert calib_argv[calib_argv.index("-rounds") + 1] == "1"

    sprt = {"elo0": 0.0, "elo1": 10.0, "alpha": 0.05, "beta": 0.05}
    sprt_argv = measure.build_fastchess_argv(
        Path("/opt/fastchess"), profile, a, b, pgn, rounds=200, sprt=sprt
    )
    i = sprt_argv.index("-sprt")
    assert sprt_argv[i + 1 : i + 6] == [
        "elo0=0.0",
        "elo1=10.0",
        "alpha=0.05",
        "beta=0.05",
        "model=logistic",
    ]
    assert sprt_argv[sprt_argv.index("-rounds") + 1] == "200"
    assert not any("recover" in token.lower() for token in sprt_argv)


def test_validation_errors() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "ok.pgn"
        two = make_game("1", "A", "B", "1-0") + make_game("1", "B", "A", "0-1")
        p.write_text(two, encoding="utf-8")
        res = measure.analyze_pgn(p, "A", "B", book_plies=4, expected_pairs=1)
        assert res["validation"]["ok"], res["validation"]
        assert res["pair_counts"] == {"LL": 0, "LD": 0, "WL": 0, "DD": 0, "WD": 0, "WW": 1}
        assert res["penta"]["score"] == 1.0 and res["penta"]["elo"] is None

        bad = Path(tmp) / "bad.pgn"
        bad.write_text(make_game("1", "A", "B", "1-0"), encoding="utf-8")
        assert not measure.analyze_pgn(bad, "A", "B")["validation"]["ok"]

        forfeit = Path(tmp) / "forfeit.pgn"
        forfeit.write_text(
            make_game("1", "A", "B", "1-0", "time forfeit") + make_game("1", "B", "A", "0-1"),
            encoding="utf-8",
        )
        assert not measure.analyze_pgn(forfeit, "A", "B")["validation"]["ok"]

        # Разные дебютные ходы в паре.
        mismatch = Path(tmp) / "mismatch.pgn"
        mismatch.write_text(
            make_game("1", "A", "B", "1-0").replace("1. e2e4", "1. d2d4")
            + make_game("1", "B", "A", "0-1"),
            encoding="utf-8",
        )
        assert not measure.analyze_pgn(mismatch, "A", "B", book_plies=4)["validation"]["ok"]

        # Третий игрок в паре (раньше проверялся только White) — ошибка.
        third = Path(tmp) / "third.pgn"
        third.write_text(
            make_game("1", "A", "C", "1-0") + make_game("1", "B", "A", "0-1"),
            encoding="utf-8",
        )
        assert not measure.analyze_pgn(third, "A", "B", expected_pairs=1)["validation"]["ok"]

        # Отсутствующий Termination — ошибка, а не warning.
        no_term = Path(tmp) / "no_term.pgn"
        no_term.write_text(
            make_game("1", "A", "B", "1-0").replace('[Termination "normal"]\n', "")
            + make_game("1", "B", "A", "0-1").replace('[Termination "normal"]\n', ""),
            encoding="utf-8",
        )
        res_no_term = measure.analyze_pgn(no_term, "A", "B", expected_pairs=1)
        assert not res_no_term["validation"]["ok"]

        # Точные границы penta p=0.65 на 100 парах.
        p65 = measure.penta_stats({"LL": 0, "LD": 0, "WL": 70, "DD": 0, "WD": 0, "WW": 30})
        assert abs(p65["ci_low"] - 74.13) < 0.02
        assert abs(p65["ci_high"] - 143.00) < 0.02
        assert abs(p65["se_elo_approx"] - 17.496) < 0.01


def test_pgn_negative_fixtures() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        def rejected(
            name: str,
            text: str,
            *,
            engine: str = "A",
            opponent: str | None = "B",
            book_plies: int = 0,
            expected_pairs: int | None = None,
            error_part: str | None = None,
        ) -> dict:
            path = root / f"{name}.pgn"
            path.write_text(text, encoding="utf-8")
            res = measure.analyze_pgn(
                path,
                engine,
                opponent,
                book_plies=book_plies,
                expected_pairs=expected_pairs,
            )
            assert not res["validation"]["ok"], (name, res["validation"])
            if error_part is not None:
                assert any(
                    error_part in err for err in res["validation"]["errors"]
                ), (name, res["validation"]["errors"])
            return res

        valid_pair = make_game("1", "A", "B", "1-0") + make_game("1", "B", "A", "0-1")

        rejected("empty", "", error_part="PGN пуст")
        rejected(
            "no_round",
            valid_pair.replace('[Round "1"]\n', ""),
            expected_pairs=1,
            error_part="Round",
        )
        rejected(
            "same_colors",
            make_game("1", "A", "B", "1-0") + make_game("1", "A", "B", "1-0"),
            expected_pairs=1,
            error_part="цвета не поменяны",
        )
        rejected(
            "round_split",
            make_game("1", "A", "B", "1-0") + make_game("2", "B", "A", "0-1"),
            expected_pairs=2,
            error_part="1 партий вместо 2",
        )
        rejected(
            "unknown_termination",
            make_game("1", "A", "B", "1-0", "weird")
            + make_game("1", "B", "A", "0-1"),
            expected_pairs=1,
            error_part="неизвестная терминация",
        )
        rejected(
            "abandoned",
            make_game("1", "A", "B", "1-0", "abandoned")
            + make_game("1", "B", "A", "0-1"),
            expected_pairs=1,
            error_part="фатальная терминация",
        )
        rejected(
            "bad_result",
            make_game("1", "A", "B", "*") + make_game("1", "B", "A", "0-1"),
            expected_pairs=1,
            error_part="не определён",
        )
        rejected(
            "expected_pairs",
            valid_pair,
            expected_pairs=2,
            error_part="ожидалось пар: 2",
        )
        # Пустой opening (ходы не в UCI): проверить дебют нельзя даже по
        # общему префиксу. Идентичная короткая пара — не этот случай,
        # см. test_short_opening_pair.
        rejected(
            "book_unavailable",
            make_game_with_moves("1", "A", "B", "1-0", "1. e4 e5 1-0")
            + make_game_with_moves("1", "B", "A", "0-1", "1. e4 e5 0-1"),
            book_plies=6,
            expected_pairs=1,
            error_part="не удалось проверить дебютные 6 полуходов",
        )
        rejected(
            "odd_games",
            valid_pair + make_game("2", "A", "B", "1-0"),
            error_part="нечётное число партий",
        )
        rejected(
            "missing_engine",
            valid_pair,
            engine="C",
            opponent="B",
            error_part="не найден в PGN",
        )
        rejected(
            "same_opponent",
            valid_pair,
            engine="A",
            opponent="A",
            expected_pairs=1,
            error_part="должны различаться",
        )
        rejected(
            "opponent_missing",
            valid_pair,
            engine="A",
            opponent="C",
            expected_pairs=1,
            error_part="не найден в PGN",
        )

        # Разные стартовые позиции (FEN) в паре при одинаковых ходах/тегах.
        def with_fen(text: str, fen: str) -> str:
            return text.replace(
                '[Termination "normal"]\n',
                f'[FEN "{fen}"]\n[Termination "normal"]\n',
            )

        fen_start = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"
        fen_other = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
        rejected(
            "fen_mismatch",
            with_fen(make_game("1", "A", "B", "1-0"), fen_start)
            + with_fen(make_game("1", "B", "A", "0-1"), fen_other),
            expected_pairs=1,
            error_part="разные стартовые позиции (FEN) в паре",
        )
        # Один FEN задан не-startpos, второй — пустой (= стартовая
        # позиция): разные стартовые позиции.
        rejected(
            "fen_one_missing",
            with_fen(make_game("1", "A", "B", "1-0"), fen_start)
            + make_game("1", "B", "A", "0-1"),
            expected_pairs=1,
            error_part="разные стартовые позиции (FEN) в паре",
        )
        # Одинаковые FEN (с точностью до trim по краям) — пара валидна,
        # как и пара вовсе без FEN (существующие тесты выше).
        same_fen = root / "same_fen.pgn"
        same_fen.write_text(
            with_fen(make_game("1", "A", "B", "1-0"), fen_start)
            + with_fen(make_game("1", "B", "A", "0-1"), f"  {fen_start}  "),
            encoding="utf-8",
        )
        res_same_fen = measure.analyze_pgn(same_fen, "A", "B", expected_pairs=1)
        assert res_same_fen["validation"]["ok"], res_same_fen["validation"]
        games_same_fen = measure.parse_pgn(same_fen)
        assert games_same_fen[0]["fen"] == fen_start, games_same_fen[0]
        assert games_same_fen[1]["fen"] == fen_start, games_same_fen[1]

        # Пустой/отсутствующий FEN — это стартовая позиция: явный
        # startpos FEN в одной партии и отсутствие FEN в другой —
        # одна стартовая позиция, пара валидна. Номер полного хода
        # игнорируется, а halfmove counter входит в сравнение: разные
        # счётчики — разные состояния (правило 50 ходов). Права
        # рокировки сравниваются как множество букв, клетка ep без
        # легального взятия неотличима от "-".
        fen_startpos = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
        fen_startpos_fullmove = (
            "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 23"
        )
        fen_startpos_castling_reordered = (
            "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w QKkq - 0 1"
        )
        fen_startpos_ep_useless = (
            "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq e3 0 1"
        )
        fen_ep_real = (
            "rnbqkbnr/ppp1pppp/8/8/3pP3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1"
        )
        fen_ep_real_none = (
            "rnbqkbnr/ppp1pppp/8/8/3pP3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"
        )
        # Пин взятия на проходе: чёрный король на a4, пешки d4/e4 и
        # белая ладья h4 на одной горизонтали. Взятие dxe3 e.p. уводит
        # обе пешки с 4-й горизонтали и открывает короля под ладью —
        # легального взятия нет, ep неотличима от "-".
        fen_ep_pinned = "8/8/8/8/k2pP2R/8/8/5K2 b - e3 0 1"
        fen_ep_pinned_none = "8/8/8/8/k2pP2R/8/8/5K2 b - - 0 1"
        # Неканоническая запись пустых клеток: «11111111» вместо «8» —
        # та же доска, пара валидна.
        fen_startpos_ones = (
            "rnbqkbnr/pppppppp/11111111/11111111/11111111/11111111"
            "/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
        )
        for name, text in (
            (
                "fen_startpos_vs_missing",
                with_fen(make_game("1", "A", "B", "1-0"), fen_startpos)
                + make_game("1", "B", "A", "0-1"),
            ),
            (
                "fen_startpos_missing_first",
                make_game("1", "A", "B", "1-0")
                + with_fen(make_game("1", "B", "A", "0-1"), fen_startpos),
            ),
            (
                "fen_fullmove_differ",
                with_fen(make_game("1", "A", "B", "1-0"), fen_startpos)
                + with_fen(make_game("1", "B", "A", "0-1"), fen_startpos_fullmove),
            ),
            (
                "fen_castling_reordered",
                with_fen(make_game("1", "A", "B", "1-0"), fen_startpos)
                + with_fen(
                    make_game("1", "B", "A", "0-1"),
                    fen_startpos_castling_reordered,
                ),
            ),
            (
                "fen_ep_no_capture",
                with_fen(make_game("1", "A", "B", "1-0"), fen_startpos_ep_useless)
                + with_fen(make_game("1", "B", "A", "0-1"), fen_startpos),
            ),
            (
                "fen_ep_pinned",
                with_fen(make_game("1", "A", "B", "1-0"), fen_ep_pinned)
                + with_fen(make_game("1", "B", "A", "0-1"), fen_ep_pinned_none),
            ),
            (
                "fen_board_ones_vs_eight",
                with_fen(make_game("1", "A", "B", "1-0"), fen_startpos)
                + with_fen(make_game("1", "B", "A", "0-1"), fen_startpos_ones),
            ),
        ):
            fen_pair_path = root / f"{name}.pgn"
            fen_pair_path.write_text(text, encoding="utf-8")
            res_fen_pair = measure.analyze_pgn(
                fen_pair_path, "A", "B", expected_pairs=1
            )
            assert res_fen_pair["validation"]["ok"], (name, res_fen_pair["validation"])
            assert res_fen_pair["valid_pairs"] == 1, (name, res_fen_pair)

        # Разный halfmove counter при прочих равных — разные стартовые
        # состояния: пара невалидна.
        rejected(
            "fen_halfmove_differ",
            with_fen(make_game("1", "A", "B", "1-0"), fen_startpos)
            + with_fen(
                make_game("1", "B", "A", "0-1"),
                "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 99 1",
            ),
            expected_pairs=1,
            error_part="разные стартовые позиции (FEN) в паре",
        )
        # EP с реальным легальным взятием vs "-" — разные состояния.
        rejected(
            "fen_ep_legal",
            with_fen(make_game("1", "A", "B", "1-0"), fen_ep_real)
            + with_fen(make_game("1", "B", "A", "0-1"), fen_ep_real_none),
            expected_pairs=1,
            error_part="разные стартовые позиции (FEN) в паре",
        )
        # Разные права рокировки (потеряно одно право) — ошибка.
        rejected(
            "fen_castling_differ",
            with_fen(make_game("1", "A", "B", "1-0"), fen_startpos)
            + with_fen(
                make_game("1", "B", "A", "0-1"),
                "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQk - 0 1",
            ),
            expected_pairs=1,
            error_part="разные стартовые позиции (FEN) в паре",
        )
        # Разная сторона хода при той же доске — ошибка.
        rejected(
            "fen_side_differ",
            with_fen(make_game("1", "A", "B", "1-0"), fen_startpos)
            + with_fen(
                make_game("1", "B", "A", "0-1"),
                "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR b KQkq - 0 1",
            ),
            expected_pairs=1,
            error_part="разные стартовые позиции (FEN) в паре",
        )
        # Лишнее седьмое поле — мусорный хвост: пара с валидным FEN не
        # должна проходить как равная.
        rejected(
            "fen_extra_field",
            with_fen(make_game("1", "A", "B", "1-0"), fen_startpos)
            + with_fen(
                make_game("1", "B", "A", "0-1"),
                fen_startpos + " extra",
            ),
            expected_pairs=1,
            error_part="разные стартовые позиции (FEN) в паре",
        )
        # Канонизация доски и хвоста на уровне ключа; битая доска
        # остаётся сырой и не склеивается с валидной.
        assert measure._fen_pair_key(fen_startpos_ones) == measure._fen_pair_key(
            fen_startpos
        )
        assert measure._fen_pair_key(fen_startpos + " extra") != measure._fen_pair_key(
            fen_startpos
        )
        assert measure._fen_pair_key(
            "rnbqkbnr/pppppppp/9/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
        ) != measure._fen_pair_key(fen_startpos)
        # Битый FEN (<4 полей) не роняет разбор и сравнивается как есть.
        assert measure._fen_pair_key("broken") == ("broken",)
        assert measure._fen_pair_key("broken") != measure._fen_pair_key("other")


def test_api_guards() -> None:
    # srand неприменим к профилю без книги; override не мутирует PROFILES.
    try:
        measure.resolve_profile("calibration", srand=1)
    except ValueError as exc:
        assert "нет книги" in str(exc), exc
    else:
        raise AssertionError("srand на профиле без книги должен падать")
    overridden = measure.resolve_profile("ab-10+0.1", srand=42)
    assert overridden["book"]["srand"] == 42
    assert measure.PROFILES["ab-10+0.1"]["book"]["srand"] == 20261215

    # srand — uint64: 0, обычный seed и 2^64-1 проходят; отрицательные,
    # >= 2^64, bool и не-int отвергаются ValueError (до out_dir в CLI).
    for good in (0, 20261215, measure.UINT64_MAX):
        resolved_profile = measure.resolve_profile("ab-10+0.1", srand=good)
        assert resolved_profile["book"]["srand"] == good, good
        assert measure.validate_srand(good) == good
    for bad in (-1, 2**64, True, False, 1.5, "42"):
        try:
            measure.resolve_profile("ab-10+0.1", srand=bad)  # type: ignore[arg-type]
        except ValueError as exc:
            assert "--srand" in str(exc) and "uint64" in str(exc), exc
        else:
            raise AssertionError(f"srand={bad!r} должен отвергаться")
    assert measure.PROFILES["ab-10+0.1"]["book"]["srand"] == 20261215

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        book = tmp_path / "book.pgn"
        book.write_text("[Event \"t\"]\n", encoding="utf-8")
        digest = measure.sha256_file(book)
        resolved = measure.check_book(
            {"book": {"path": str(book), "sha256": digest, "plies": 8}}
        )
        assert resolved is not None
        assert resolved["actual_sha256"] == digest
        assert resolved["path"] == str(book.resolve())
        assert measure.check_book({"book": None}) is None

        try:
            measure.check_book({"book": {"path": str(book), "sha256": "0" * 64}})
        except ValueError as exc:
            assert "SHA256" in str(exc), exc
        else:
            raise AssertionError("несовпадение SHA256 книги должно падать")

        try:
            measure.check_book(
                {"book": {"path": str(tmp_path / "missing.pgn"), "sha256": digest}}
            )
        except FileNotFoundError:
            pass
        else:
            raise AssertionError("отсутствующая книга должна падать")

        # run_measurement отказывается писать в непустой каталог до запуска fastchess.
        fake_fastchess = tmp_path / "fastchess"
        fake_fastchess.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        fake_fastchess.chmod(0o755)
        out_dir = tmp_path / "out"
        out_dir.mkdir()
        (out_dir / "old.txt").write_text("x", encoding="utf-8")
        a = measure.EngineSpec(name="A", cmd="./a")
        b = measure.EngineSpec(name="B", cmd="./b")
        calib = measure.resolve_profile("calibration")
        try:
            measure.run_measurement(
                a=a,
                b=b,
                profile_name="calibration",
                profile=calib,
                mode="fixed",
                pairs=1,
                max_pairs=None,
                sprt=None,
                fastchess=fake_fastchess,
                out_dir=out_dir,
                srand_override=None,
                quiet=True,
            )
        except FileExistsError as exc:
            assert "не пуст" in str(exc), exc
        else:
            raise AssertionError("непустой out_dir должен отвергаться")

        file_out = tmp_path / "not_dir"
        file_out.write_text("x", encoding="utf-8")
        try:
            measure.run_measurement(
                a=a,
                b=b,
                profile_name="calibration",
                profile=calib,
                mode="fixed",
                pairs=1,
                max_pairs=None,
                sprt=None,
                fastchess=fake_fastchess,
                out_dir=file_out,
                srand_override=None,
                quiet=True,
            )
        except FileExistsError as exc:
            assert "не является каталогом" in str(exc), exc
        else:
            raise AssertionError("out_dir-файл должен отвергаться")


def test_srand_override_applied() -> None:
    import json
    from unittest import mock

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        argv_log = root / "argv.txt"
        fake_fastchess = root / "fake-fastchess"
        fake_fastchess.write_text(
            "#!/bin/sh\n"
            'if [ "$1" = "--version" ]; then echo "fake-fastchess 0"; exit 0; fi\n'
            f"printf '%s\\n' \"$@\" > {argv_log}\n"
            "exit 1\n",
            encoding="utf-8",
        )
        fake_fastchess.chmod(0o755)
        # Герметичность: временная книга вместо bench/books/... (bench/
        # в .gitignore, в CI отсутствует). check_book проверяет только
        # exists+sha256, содержимое не важно. resolve_profile возвращает
        # deepcopy, поэтому подмена полей глобальный PROFILES не мутирует.
        temp_book = root / "temp_book.pgn"
        temp_book.write_text('[Event "temp-book"]\n\n1. e2e4 e7e5 *\n', encoding="utf-8")
        temp_book_sha = measure.sha256_file(temp_book)
        profile = measure.resolve_profile("ab-10+0.1")
        profile["book"]["path"] = str(temp_book)
        profile["book"]["sha256"] = temp_book_sha
        assert profile["book"]["path"] == str(temp_book), profile
        assert profile["book"]["srand"] == 20261215
        out_dir = root / "out"
        result = measure.run_measurement(
            a=measure.EngineSpec(name="A", cmd="./a"),
            b=measure.EngineSpec(name="B", cmd="./b"),
            profile_name="ab-10+0.1",
            profile=profile,
            mode="fixed",
            pairs=1,
            max_pairs=None,
            sprt=None,
            fastchess=fake_fastchess,
            out_dir=out_dir,
            srand_override=999,
            quiet=True,
        )
        # run_measurement не падает на rc!=1 фейка, но argv обязан нести
        # override-seed, а не seed профиля.
        argv_lines = argv_log.read_text(encoding="utf-8").splitlines()
        assert "-srand" in argv_lines, argv_lines
        assert argv_lines[argv_lines.index("-srand") + 1] == "999", argv_lines
        assert "20261215" not in argv_lines, argv_lines
        # Используется именно временная книга, а не bench-путь профиля.
        # run_measurement/check_book резолвит путь книги: на macOS
        # TemporaryDirectory даёт /var/..., а resolve() — /private/var/...
        resolved_book = temp_book.resolve()
        assert f"file={resolved_book}" in argv_lines, argv_lines
        assert not any("bench/books" in line for line in argv_lines), argv_lines
        manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["profile"]["book"]["path"] == str(resolved_book), manifest
        assert manifest["book"]["path"] == str(resolved_book), manifest
        assert manifest["profile"]["book"]["srand"] == 999, manifest
        assert manifest["book"]["srand"] == 999, manifest
        assert manifest["srand_override"] == 999, manifest
        manifest_argv = manifest["fastchess"]["argv"]
        assert manifest_argv[manifest_argv.index("-srand") + 1] == "999", manifest_argv
        # Переданный профиль и глобальный реестр не мутируют.
        assert profile["book"]["srand"] == 20261215, profile
        assert profile["book"]["path"] == str(temp_book), profile
        assert measure.PROFILES["ab-10+0.1"]["book"]["srand"] == 20261215
        assert measure.PROFILES["ab-10+0.1"]["book"]["path"] == str(
            measure.DEFAULT_BOOK
        ), measure.PROFILES["ab-10+0.1"]
        assert not result["ok"], result

        # srand_override на профиле без книги -> ValueError до out_dir
        # (а не молча в манифест без применения к fastchess).
        out_no_book = root / "out_no_book"
        try:
            measure.run_measurement(
                a=measure.EngineSpec(name="A", cmd="./a"),
                b=measure.EngineSpec(name="B", cmd="./b"),
                profile_name="calibration",
                profile=measure.resolve_profile("calibration"),
                mode="fixed",
                pairs=1,
                max_pairs=None,
                sprt=None,
                fastchess=fake_fastchess,
                out_dir=out_no_book,
                srand_override=999,
                quiet=True,
            )
        except ValueError as exc:
            assert "нет книги" in str(exc), exc
        else:
            raise AssertionError("srand_override без книги должен падать")
        assert not out_no_book.exists(), out_no_book

        # Mock-вариант той же проверки согласованности манифест/argv:
        # subprocess.run подменён, реальный fastchess не запускается.
        def fake_subprocess_run(argv, **_kwargs):
            class _Proc:
                returncode = 1
                stdout = ""
                stderr = ""

            proc = _Proc()
            if "--version" in argv:
                proc.returncode = 0
                proc.stdout = "fake-fastchess 0\n"
            elif argv and argv[0] == "git":
                proc.returncode = 0
                proc.stdout = "deadbeef\n" if "rev-parse" in argv else ""
            return proc

        with mock.patch(
            "measure.subprocess.run", side_effect=fake_subprocess_run
        ) as m_run:
            out_mock = root / "out_mock"
            mock_profile = measure.resolve_profile("ab-10+0.1")
            mock_profile["book"]["path"] = str(temp_book)
            mock_profile["book"]["sha256"] = temp_book_sha
            measure.run_measurement(
                a=measure.EngineSpec(name="A", cmd="./a"),
                b=measure.EngineSpec(name="B", cmd="./b"),
                profile_name="ab-10+0.1",
                profile=mock_profile,
                mode="fixed",
                pairs=1,
                max_pairs=None,
                sprt=None,
                fastchess=fake_fastchess,
                out_dir=out_mock,
                srand_override=999,
                quiet=True,
            )
            fastchess_calls = [
                call.args[0]
                for call in m_run.call_args_list
                if call.args and call.args[0] and "-srand" in call.args[0]
            ]
            assert len(fastchess_calls) == 1, m_run.call_args_list
            mock_argv = fastchess_calls[0]
            assert mock_argv[mock_argv.index("-srand") + 1] == "999", mock_argv
            assert f"file={temp_book.resolve()}" in mock_argv, mock_argv
            assert not any("bench/books" in tok for tok in mock_argv), mock_argv
            assert mock_profile["book"]["srand"] == 20261215
            assert mock_profile["book"]["path"] == str(temp_book), mock_profile
            assert measure.PROFILES["ab-10+0.1"]["book"]["path"] == str(
                measure.DEFAULT_BOOK
            ), measure.PROFILES["ab-10+0.1"]


def test_profiles() -> None:
    p = measure.resolve_profile("ab-10+0.1")
    assert p["book"]["srand"] == 20261215
    assert p["book"]["sha256"] == measure.BOOK_8MOVES_SHA256
    p2 = measure.resolve_profile("calibration")
    assert p2["book"] is None and p2["concurrency"] == 1 and p2["restart"] == "off"
    try:
        measure.resolve_profile("nope")
    except ValueError:
        pass
    else:
        raise AssertionError("неизвестный профиль должен падать")
    # Относительный путь в манифесте считается от REPO_ROOT, а не от cwd.
    ident = measure.engine_identity(measure.EngineSpec(name="x", cmd="tools/measure.py"))
    assert any(path.endswith("/tools/measure.py") for path in ident["file_sha256"]), ident


def test_los_scale() -> None:
    # LOS в penta_stats — доля 0..1 (render_report умножает на 100).
    perfect = measure.penta_stats({"LL": 0, "LD": 0, "WL": 0, "DD": 0, "WD": 0, "WW": 20})
    assert perfect["score"] == 1.0 and perfect["se_score"] == 0.0
    assert perfect["los"] == 1.0, perfect["los"]
    worst = measure.penta_stats({"LL": 20, "LD": 0, "WL": 0, "DD": 0, "WD": 0, "WW": 0})
    assert worst["score"] == 0.0 and worst["los"] == 0.0, worst["los"]
    drawn = measure.penta_stats({"LL": 0, "LD": 0, "WL": 0, "DD": 20, "WD": 0, "WW": 0})
    assert drawn["score"] == 0.5 and drawn["los"] == 0.5, drawn["los"]

    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "perfect.pgn"
        p.write_text(make_game("1", "A", "B", "1-0") + make_game("1", "B", "A", "0-1"), encoding="utf-8")
        report = measure.render_report(measure.analyze_pgn(p, "A", "B"))
        assert "LOS: 100.00%" in report, report
        assert "10000" not in report, report


def test_pgn_without_movetext() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        # Партия только с тегами в середине файла не сливается со следующей
        # и видна валидации, но пара с ней НЕ валидна: у неё нет ходов.
        middle = root / "middle.pgn"
        middle.write_text(
            make_tags_only_game("1", "A", "B", "1-0")
            + make_game("1", "B", "A", "0-1")
            + make_game("2", "A", "B", "1/2-1/2")
            + make_game("2", "B", "A", "1/2-1/2"),
            encoding="utf-8",
        )
        games = measure.parse_pgn(middle)
        assert len(games) == 4, games
        assert games[0]["round"] == "1" and games[0]["white"] == "A" and games[0]["opening"] == []
        assert games[0]["move_count"] == 0 and games[0]["plies"] == 0, games[0]
        assert games[1]["round"] == "1" and games[1]["white"] == "B" and games[1]["opening"]
        assert games[1]["move_count"] > 0, games[1]
        res = measure.analyze_pgn(middle, "A", "B", expected_pairs=2)
        assert res["games"] == 4 and res["pairs"] == 2, res["validation"]
        assert not res["validation"]["ok"], res["validation"]
        assert any(
            "игра 1" in e and "пустой movetext" in e and "нет ходов" in e
            for e in res["validation"]["errors"]
        ), res["validation"]["errors"]
        # Изоляция теста: ошибка именно про пустой movetext игры 1.
        # Фоновая пара раунда 2 (ничьи в тегах и movetext) валидна и
        # засчитывается; mismatch-ошибок по остальным играм нет.
        assert res["valid_pairs"] == 1, res
        assert not any(
            "игра 3" in e or "игра 4" in e for e in res["validation"]["errors"]
        ), res["validation"]["errors"]
        assert not any(
            "не совпадает с тегом Result" in e
            for e in res["validation"]["errors"]
        ), res["validation"]["errors"]

        # То же с пустой строкой после тегов бессходовой партии.
        blanked = root / "blanked.pgn"
        blanked.write_text(
            make_tags_only_game("1", "A", "B", "1-0")
            + "\n"
            + make_game("1", "B", "A", "0-1"),
            encoding="utf-8",
        )
        assert len(measure.parse_pgn(blanked)) == 2
        res_blanked = measure.analyze_pgn(blanked, "A", "B", expected_pairs=1)
        assert not res_blanked["validation"]["ok"]
        assert any(
            "пустой movetext" in e for e in res_blanked["validation"]["errors"]
        ), res_blanked["validation"]["errors"]

        # Бессходовая партия в конце файла тоже попадает в список.
        trailing = root / "trailing.pgn"
        trailing.write_text(
            make_game("1", "A", "B", "1-0")
            + make_game("1", "B", "A", "0-1")
            + make_tags_only_game("2", "A", "B", "1-0"),
            encoding="utf-8",
        )
        games = measure.parse_pgn(trailing)
        assert len(games) == 3 and games[2]["round"] == "2", games
        res = measure.analyze_pgn(trailing, "A", "B")
        assert res["games"] == 3, res
        assert not res["validation"]["ok"], res["validation"]
        assert any(
            "игра 3" in e and "пустой movetext" in e
            for e in res["validation"]["errors"]
        ), res["validation"]["errors"]

        # Обычная пара парсится как раньше и валидна.
        normal = root / "normal.pgn"
        normal.write_text(make_game("1", "A", "B", "1-0") + make_game("1", "B", "A", "0-1"), encoding="utf-8")
        assert len(measure.parse_pgn(normal)) == 2
        res_normal = measure.analyze_pgn(normal, "A", "B", expected_pairs=1)
        assert res_normal["validation"]["ok"], res_normal["validation"]


def test_short_opening_pair() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        # Ранний конец короче book_plies, но префиксы идентичны — пара валидна.
        short = root / "short.pgn"
        short.write_text(
            make_game_with_moves("1", "A", "B", "1-0", "1. e2e4 e7e5 1-0")
            + make_game_with_moves("1", "B", "A", "0-1", "1. e2e4 e7e5 0-1"),
            encoding="utf-8",
        )
        res = measure.analyze_pgn(short, "A", "B", book_plies=8, expected_pairs=1)
        assert res["validation"]["ok"], res["validation"]
        assert res["pair_counts"] == {"LL": 0, "LD": 0, "WL": 0, "DD": 0, "WD": 0, "WW": 1}

        # Разная длина (2 против 4 при book_plies=8) — НЕ валидна, даже с
        # одинаковым общим префиксом: легитимная ранняя терминация в одной
        # книжной линии даёт одинаковую длину обеих партий.
        uneven = root / "uneven.pgn"
        uneven.write_text(
            make_game_with_moves("1", "A", "B", "1-0", "1. e2e4 e7e5 1-0")
            + make_game_with_moves("1", "B", "A", "0-1", "1. e2e4 e7e5 g1f3 b8c6 0-1"),
            encoding="utf-8",
        )
        res = measure.analyze_pgn(uneven, "A", "B", book_plies=8, expected_pairs=1)
        assert not res["validation"]["ok"], res["validation"]
        assert any(
            "разная длина" in e for e in res["validation"]["errors"]
        ), res["validation"]["errors"]

        # Одна партия короче книги, другая длиннее, — тоже разная длина.
        uneven_long = root / "uneven_long.pgn"
        uneven_long.write_text(
            make_game_with_moves("1", "A", "B", "1-0", "1. e2e4 e7e5 1-0")
            + make_game_with_moves(
                "1", "B", "A", "0-1",
                "1. e2e4 e7e5 g1f3 b8c6 f3g5 g8f6 f1b5 a7a6 0-1",
            ),
            encoding="utf-8",
        )
        res = measure.analyze_pgn(uneven_long, "A", "B", book_plies=8, expected_pairs=1)
        assert not res["validation"]["ok"], res["validation"]
        assert any(
            "разная длина" in e for e in res["validation"]["errors"]
        ), res["validation"]["errors"]

        # Различающиеся ходы в короткой паре — ошибка.
        differing = root / "differing.pgn"
        differing.write_text(
            make_game_with_moves("1", "A", "B", "1-0", "1. e2e4 e7e5 1-0")
            + make_game_with_moves("1", "B", "A", "0-1", "1. d2d4 e7e5 0-1"),
            encoding="utf-8",
        )
        res = measure.analyze_pgn(differing, "A", "B", book_plies=8, expected_pairs=1)
        assert not res["validation"]["ok"]
        assert any("разные дебютные ходы" in e for e in res["validation"]["errors"]), res["validation"]

        # Пустой opening хотя бы в одной партии — ошибка остаётся.
        empty = root / "empty_opening.pgn"
        empty.write_text(
            make_game_with_moves("1", "A", "B", "1-0", "1. e4 e5 1-0")
            + make_game_with_moves("1", "B", "A", "0-1", "1. e4 e5 0-1"),
            encoding="utf-8",
        )
        res = measure.analyze_pgn(empty, "A", "B", book_plies=8, expected_pairs=1)
        assert not res["validation"]["ok"]
        assert any(
            "не удалось проверить дебютные 8 полуходов" in e for e in res["validation"]["errors"]
        ), res["validation"]


def test_empty_pgn() -> None:
    import json

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, content in (("empty", ""), ("blank", " \n\n\t\n")):
            p = root / f"{name}.pgn"
            p.write_text(content, encoding="utf-8")
            res = measure.analyze_pgn(p, "A", "B", expected_pairs=1)
            # Полная схема, как у непустого результата: без KeyError ниже.
            assert res["games"] == 0 and res["pairs"] == 0 and res["valid_pairs"] == 0, res
            assert res["wins"] == 0 and res["losses"] == 0 and res["draws"] == 0, res
            assert res["points"] == 0.0 and res["score"] is None, res
            assert res["penta"] == {"pairs": 0}, res
            assert res["pair_counts"] == {
                "LL": 0, "LD": 0, "WL": 0, "DD": 0, "WD": 0, "WW": 0
            }, res
            assert res["terminations"] == {} and res["bad_terminations"] == [], res
            assert res["split"]["as_white"]["games"] == 0, res
            assert not res["validation"]["ok"], res["validation"]
            assert any(
                "PGN пуст" in e for e in res["validation"]["errors"]
            ), res["validation"]
            report = measure.render_report(res)
            assert "PGN пуст" in report, report

        # fastchess rc=0, но games.pgn пуст/пробельный: VOID, а result.json
        # и report.md всё равно записаны (раньше был KeyError до записи).
        for name, fill in (
            ("blank", "printf ' \\n\\n' > \"$pgn\""),
            ("empty", ": > \"$pgn\""),
        ):
            fake = root / f"fastchess_{name}"
            fake.write_text(
                "#!/bin/sh\n"
                "pgn=\"\"\n"
                "for a in \"$@\"; do\n"
                "  case \"$a\" in file=*) pgn=\"${a#file=}\";; esac\n"
                "done\n"
                f"if [ -n \"$pgn\" ]; then {fill}; fi\n"
                "exit 0\n",
                encoding="utf-8",
            )
            fake.chmod(0o755)
            out_dir = root / f"out_{name}"
            result = measure.run_measurement(
                a=measure.EngineSpec(name="A", cmd="./a"),
                b=measure.EngineSpec(name="B", cmd="./b"),
                profile_name="calibration",
                profile=measure.resolve_profile("calibration"),
                mode="fixed",
                pairs=1,
                max_pairs=None,
                sprt=None,
                fastchess=fake,
                out_dir=out_dir,
                srand_override=None,
                quiet=True,
            )
            assert result["verdict"] == "VOID" and not result["ok"], result
            assert result["analysis"] is not None, result
            assert result["analysis"]["games"] == 0, result["analysis"]
            assert result["analysis"]["pairs"] == 0, result["analysis"]
            assert result["analysis"]["penta"] == {"pairs": 0}, result["analysis"]
            assert (out_dir / "result.json").is_file(), list(out_dir.iterdir())
            assert (out_dir / "report.md").is_file(), list(out_dir.iterdir())
            saved = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
            assert saved["verdict"] == "VOID" and saved["analysis"]["games"] == 0, saved
            assert "PGN пуст" in (out_dir / "report.md").read_text(encoding="utf-8")


def test_parse_pgn_boundaries() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        def parse(name: str, text: str) -> list:
            p = root / f"{name}.pgn"
            p.write_text(text, encoding="utf-8")
            return measure.parse_pgn(p)

        # Пустая строка внутри незавершённой шапки одной партии — не граница:
        # [Event] [Round] пустая [White] [Black] [Result] — одна партия.
        games = parse(
            "blank_in_header",
            '[Event "test"]\n[Round "1"]\n\n[White "A"]\n[Black "B"]\n'
            '[Result "1-0"]\n[Termination "normal"]\n\n1. e2e4 e7e5 1-0\n\n'
            + make_game("1", "B", "A", "0-1"),
        )
        assert len(games) == 2, games
        assert games[0]["round"] == "1" and games[0]["white"] == "A", games[0]
        assert games[0]["black"] == "B" and games[0]["result"] == "1-0", games[0]
        assert games[1]["round"] == "1" and games[1]["white"] == "B", games[1]

        # Пустая строка сразу после [Event] — тоже одна партия.
        games = parse(
            "blank_after_event",
            '[Event "test"]\n\n[Round "1"]\n[White "A"]\n[Black "B"]\n'
            '[Result "1-0"]\n[Termination "normal"]\n\n1. e2e4 e7e5 1-0\n',
        )
        assert len(games) == 1 and games[0]["round"] == "1", games

        # tags-only партия без Round + партия, начинающаяся с [Round "1"]:
        # Round принадлежит второй партии, партии не склеиваются.
        tags_only_no_round = (
            '[Event "test"]\n[White "A"]\n[Black "B"]\n[Result "1-0"]\n'
            '[Termination "normal"]\n'
        )
        round_first = (
            '[Round "1"]\n[White "B"]\n[Black "A"]\n[Result "0-1"]\n'
            '[Termination "normal"]\n\n1. e2e4 e7e5 0-1\n\n'
        )
        for name, sep in (("no_round_round_first", ""), ("no_round_blank_round_first", "\n")):
            games = parse(name, tags_only_no_round + sep + round_first)
            assert len(games) == 2, (name, games)
            assert games[0]["round"] == "" and games[0]["white"] == "A", (name, games[0])
            assert games[1]["round"] == "1" and games[1]["white"] == "B", (name, games[1])

        # tags-only без Round + обычная партия с [Event ...] первой.
        games = parse(
            "no_round_event_first",
            tags_only_no_round + make_game("1", "B", "A", "0-1"),
        )
        assert len(games) == 2, games
        assert games[0]["round"] == "" and games[1]["round"] == "1", games

        # Существующие сценарии: tags-only с Round в середине без пустой
        # строки и с пустой строкой, tags-only в конце, обычная пара.
        games = parse(
            "tags_only_middle",
            make_tags_only_game("1", "A", "B", "1-0") + make_game("1", "B", "A", "0-1"),
        )
        assert [g["round"] for g in games] == ["1", "1"], games
        games = parse(
            "tags_only_middle_blank",
            make_tags_only_game("1", "A", "B", "1-0") + "\n" + make_game("1", "B", "A", "0-1"),
        )
        assert [g["round"] for g in games] == ["1", "1"], games
        games = parse(
            "tags_only_trailing",
            make_game("1", "A", "B", "1-0") + make_tags_only_game("2", "A", "B", "1-0"),
        )
        assert [g["round"] for g in games] == ["1", "2"], games
        games = parse(
            "normal_pair",
            make_game("1", "A", "B", "1-0") + make_game("1", "B", "A", "0-1"),
        )
        assert len(games) == 2 and all(g["move_count"] > 0 for g in games), games

        # Не-STR порядок тегов одной партии: [Round]/[Date] после [Result]
        # не начинают новую партию — партия остаётся одной, с полными тегами.
        games = parse(
            "non_str_order",
            '[Event "test"]\n[White "A"]\n[Black "B"]\n[Result "1-0"]\n'
            '[Round "1"]\n[Date "2026.01.01"]\n[Termination "normal"]\n\n'
            "1. e2e4 e7e5 1-0\n",
        )
        assert len(games) == 1, games
        assert games[0]["tags"] == {
            "Event": "test",
            "White": "A",
            "Black": "B",
            "Result": "1-0",
            "Round": "1",
            "Date": "2026.01.01",
            "Termination": "normal",
        }, games[0]["tags"]
        assert games[0]["round"] == "1" and games[0]["white"] == "A", games[0]
        assert games[0]["black"] == "B" and games[0]["result"] == "1-0", games[0]
        assert games[0]["move_count"] > 0, games[0]

        # Хвостовые [FEN]/[WhiteElo] после завершённой tags-only шапки
        # (White+Black+Result+Termination) остаются у предыдущей партии:
        # граница проходит перед стартовым [Event] следующей, а не перед
        # ведущими FEN/WhiteElo.
        fen_value = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"
        for name, prefix in (
            ("fen_tail", f'[FEN "{fen_value}"]\n[WhiteElo "2000"]\n'),
            ("whiteelo_tail", f'[WhiteElo "2000"]\n[FEN "{fen_value}"]\n'),
        ):
            games = parse(
                name,
                make_tags_only_game("1", "A", "B", "1-0")
                + prefix
                + make_game("1", "B", "A", "0-1"),
            )
            assert len(games) == 2, (name, games)
            assert games[0]["tags"]["FEN"] == fen_value, (name, games[0]["tags"])
            assert games[0]["tags"]["WhiteElo"] == "2000", (name, games[0]["tags"])
            assert games[0]["white"] == "A" and games[0]["round"] == "1", (name, games[0])
            assert "FEN" not in games[1]["tags"], (name, games[1]["tags"])
            assert "WhiteElo" not in games[1]["tags"], (name, games[1]["tags"])
            assert games[1]["white"] == "B" and games[1]["black"] == "A", (name, games[1])
            assert games[1]["move_count"] > 0, (name, games[1])

        # Ведущие [FEN]/[WhiteElo] в начале самой первой шапки фантомную
        # партию не начинают: одна партия целиком.
        games = parse(
            "fen_first_header",
            f'[FEN "{fen_value}"]\n[WhiteElo "2000"]\n' + make_game("1", "A", "B", "1-0"),
        )
        assert len(games) == 1, games
        assert games[0]["tags"]["FEN"] == fen_value, games[0]["tags"]
        assert games[0]["tags"]["WhiteElo"] == "2000", games[0]["tags"]
        assert games[0]["white"] == "A" and games[0]["move_count"] > 0, games[0]

        # Предыдущая шапка не закрыта Termination: [FEN]/[WhiteElo] —
        # ведущие теги следующей партии и достаются ей.
        games = parse(
            "fen_leading_unclosed",
            '[Event "test"]\n[Round "1"]\n[White "A"]\n[Black "B"]\n'
            '[Result "1-0"]\n'
            + f'[FEN "{fen_value}"]\n[WhiteElo "2000"]\n'
            + make_game("1", "B", "A", "0-1"),
        )
        assert len(games) == 2, games
        assert "FEN" not in games[0]["tags"], games[0]["tags"]
        assert "WhiteElo" not in games[0]["tags"], games[0]["tags"]
        assert games[1]["tags"]["FEN"] == fen_value, games[1]["tags"]
        assert games[1]["tags"]["WhiteElo"] == "2000", games[1]["tags"]
        assert games[1]["white"] == "B" and games[1]["move_count"] > 0, games[1]

        # [FEN]/[WhiteElo] как продолжение той же шапки (после [Result],
        # перед movetext) — одна партия, а не граница.
        games = parse(
            "fen_continuation",
            '[Event "test"]\n[Round "1"]\n[White "A"]\n[Black "B"]\n'
            '[Result "1-0"]\n[FEN "fen-x"]\n[WhiteElo "2100"]\n'
            '[Termination "normal"]\n\n1. e2e4 e7e5 1-0\n',
        )
        assert len(games) == 1, games
        assert games[0]["tags"]["FEN"] == "fen-x", games[0]["tags"]
        assert games[0]["tags"]["WhiteElo"] == "2100", games[0]["tags"]
        assert games[0]["white"] == "A" and games[0]["move_count"] > 0, games[0]

        # Хвостовой [Termination] tags-only партии остаётся у неё, а не
        # уходит следующей партии без своего [Termination]: раньше
        # самая ранняя граница при равных критериях отдавала
        # Termination второй партии (первая оставалась с '').
        games = parse(
            "termination_stays_with_first",
            make_tags_only_game("1", "A", "B", "1-0")
            + make_game("1", "B", "A", "0-1").replace('[Termination "normal"]\n', ""),
        )
        assert len(games) == 2, games
        assert games[0]["termination"] == "normal", games[0]
        assert games[1]["termination"] == "", games[1]
        assert "Termination" in games[0]["tags"], games[0]["tags"]
        assert "Termination" not in games[1]["tags"], games[1]["tags"]
        assert games[0]["white"] == "A" and games[0]["round"] == "1", games[0]
        assert games[1]["white"] == "B" and games[1]["black"] == "A", games[1]
        assert games[1]["move_count"] > 0, games[1]

        # Многострочный {...}-комментарий: строка [White "ZZZ"] внутри
        # него — не тег, фантомной партии нет; комментарий { e4 } в
        # movetext ходом не считается.
        games = parse(
            "multiline_comment",
            '[Event "test"]\n[Round "1"]\n[White "A"]\n[Black "B"]\n'
            '[Result "1-0"]\n[Termination "normal"]\n\n'
            "1. e2e4 {начало комментария\n"
            '[White "ZZZ"]\n'
            "продолжение комментария } e7e5 2. { e4 } g1f3 1-0\n",
        )
        assert len(games) == 1, games
        assert games[0]["white"] == "A" and games[0]["black"] == "B", games[0]
        assert games[0]["round"] == "1" and games[0]["result"] == "1-0", games[0]
        assert games[0]["tags"]["White"] == "A", games[0]["tags"]
        assert "ZZZ" not in games[0]["tags"].values(), games[0]["tags"]
        assert games[0]["move_count"] == 3, games[0]
        assert games[0]["plies"] == 3, games[0]

        # Комментарий, открытый до movetext и закрытый в нём, тегов не режет.
        games = parse(
            "comment_before_moves",
            '[Event "test"]\n[Round "1"]\n[White "A"]\n[Black "B"]\n'
            '[Result "1-0"]\n[Termination "normal"]\n'
            "{ многострочный\n"
            '[Black "ZZZ"]\n'
            "комментарий }\n"
            "1. e2e4 e7e5 1-0\n",
        )
        assert len(games) == 1, games
        assert games[0]["black"] == "B" and games[0]["move_count"] == 2, games[0]


def test_move_counting_and_garbage_movetext() -> None:
    # Прямой подсчёт: ходом считается только UCI/SAN-токен.
    assert measure._count_move_tokens("... 1-0") == 0
    assert measure._count_move_tokens("%eval 1.5 1-0") == 0
    assert measure._count_move_tokens("%eval -0.25 ... *") == 0
    assert measure._count_move_tokens("") == 0
    assert measure._count_move_tokens("1. e2e4 e7e5 g1f3 1-0") == 3
    assert measure._count_move_tokens("1. e4 e5 2. Nf3 Nc6 1-0") == 4
    assert measure._count_move_tokens("1. Nf3 Nc6 2. Bb5! a6# 1-0") == 4
    assert measure._count_move_tokens("1. O-O O-O-O exd8=Q+ Nbd7 R1e2 0-1") == 5
    # LAN/UCI-промоушен с «=» и без: все формы — ход.
    assert measure._count_move_tokens("1. a7-a8=Q 1-0") == 1
    assert measure._count_move_tokens("a7a8=Q") == 1
    assert measure._count_move_tokens("a7-a8Q") == 1
    assert measure._count_move_tokens("a7a8Q") == 1
    assert measure._count_move_tokens("exd8=Q") == 1
    assert measure._count_move_tokens("1. e2e4 e7e5 1-0") == 2
    assert measure._count_move_tokens("1. e4 e5 1-0") == 2
    # LAN-взятия с x распознаются как ходы (не теряются).
    assert measure._count_move_tokens("1. e2e4 d7d5 2. e4xd5 1-0") == 3
    assert measure._count_move_tokens("1. e7xe8=Q 1-0") == 1
    assert measure._count_move_tokens("1. e2-e4 d7-d5 2. e4xd5 a7xa8=Q 1-0") == 4
    assert measure._count_move_tokens("1. a7xa8=Q 1-0") == 1
    # Комментарии (в т.ч. многострочные) ходов не добавляют.
    assert measure._count_move_tokens("1. e2e4 { e5 } e7e5 1-0") == 2
    assert measure._count_move_tokens("1. e2e4 { e5\n d5 } g1f3 1-0") == 2
    # Мусор вокруг реальных ходов ходов не добавляет.
    assert measure._count_move_tokens("1. e4 {комментарий} $1 ... %eval 0.3 e5 1/2-1/2") == 2

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        def garbage_pair(name: str, moves_white: str, moves_black: str, part: str) -> None:
            path = root / f"{name}.pgn"
            path.write_text(
                make_game_with_moves("1", "A", "B", "1-0", moves_white)
                + make_game_with_moves("1", "B", "A", "0-1", moves_black),
                encoding="utf-8",
            )
            games = measure.parse_pgn(path)
            assert len(games) == 2, (name, games)
            assert all(g["move_count"] == 0 for g in games), (name, games)
            res = measure.analyze_pgn(path, "A", "B", book_plies=0, expected_pairs=1)
            assert not res["validation"]["ok"], (name, res["validation"])
            assert res["valid_pairs"] == 0, (name, res)
            assert any(part in e for e in res["validation"]["errors"]), (
                name,
                res["validation"]["errors"],
            )

        # «... 1-0» при book_plies=0 — не валидная партия/пара.
        garbage_pair("dots", "... 1-0", "... 0-1", "пустой movetext")
        # «%eval …» без ходов — тоже пустой movetext.
        garbage_pair("eval", "%eval 1.5 1-0", "%eval 0.25 0-1", "пустой movetext")

        # Обычная UCI-пара по-прежнему валидна при book_plies=0.
        uci = root / "uci_pair.pgn"
        uci.write_text(
            make_game("1", "A", "B", "1-0") + make_game("1", "B", "A", "0-1"),
            encoding="utf-8",
        )
        res = measure.analyze_pgn(uci, "A", "B", book_plies=0, expected_pairs=1)
        assert res["validation"]["ok"], res["validation"]
        assert res["valid_pairs"] == 1, res

        # SAN-пара: ходы > 0, пара валидна при book_plies=0.
        san = root / "san_pair.pgn"
        san.write_text(
            make_game_with_moves("1", "A", "B", "1-0", "1. e4 e5 2. Nf3 Nc6 1-0")
            + make_game_with_moves("1", "B", "A", "0-1", "1. e4 e5 2. Nf3 Nc6 0-1"),
            encoding="utf-8",
        )
        games = measure.parse_pgn(san)
        assert all(g["move_count"] == 4 for g in games), games
        res = measure.analyze_pgn(san, "A", "B", book_plies=0, expected_pairs=1)
        assert res["validation"]["ok"], res["validation"]
        assert res["valid_pairs"] == 1, res

        # Партия только с LAN-промоушеном «a7-a8=Q» — не пустой movetext.
        lan_promo = root / "lan_promo.pgn"
        lan_promo.write_text(
            make_game_with_moves("1", "A", "B", "1-0", "1. a7-a8=Q 1-0")
            + make_game_with_moves("1", "B", "A", "0-1", "1. a7-a8=Q 0-1"),
            encoding="utf-8",
        )
        games = measure.parse_pgn(lan_promo)
        assert all(g["move_count"] == 1 for g in games), games
        res = measure.analyze_pgn(lan_promo, "A", "B", book_plies=0, expected_pairs=1)
        assert res["validation"]["ok"], res["validation"]
        assert not any(
            "пустой movetext" in e for e in res["validation"]["errors"]
        ), res["validation"]["errors"]
        assert res["valid_pairs"] == 1, res

        # _extract_uci_moves: LAN/UCI с «-» и промоушеном (=Q/Q) нормализуется
        # в UCI lower; стандартные UCI как раньше; SAN-мусор не ловится.
        assert measure._extract_uci_moves("e7e8=Q") == ["e7e8q"]
        assert measure._extract_uci_moves("e7e8Q") == ["e7e8q"]
        assert measure._extract_uci_moves("e7-e8=Q") == ["e7e8q"]
        assert measure._extract_uci_moves("e7-e8Q") == ["e7e8q"]
        assert measure._extract_uci_moves("e2-e4") == ["e2e4"]
        assert measure._extract_uci_moves("e2e4") == ["e2e4"]
        assert measure._extract_uci_moves("e7e8q") == ["e7e8q"]
        # LAN-взятия с x нормализуются в UCI lower.
        assert measure._extract_uci_moves("1. e4xd5 e7xe8=Q") == ["e4d5", "e7e8q"]
        assert measure._extract_uci_moves("a7xa8=Q") == ["a7a8q"]
        assert measure._extract_uci_moves("e7xe8Q") == ["e7e8q"]
        assert measure._extract_uci_moves("1. e2e4 d7d5 e4xd5") == [
            "e2e4",
            "d7d5",
            "e4d5",
        ]
        assert measure._extract_uci_moves("1. e2e4 e7e5 1-0") == ["e2e4", "e7e5"]
        assert measure._extract_uci_moves("1. e4 e5 Nf3 Nc6 exd8=Q e8=Q 1-0") == []

        # Промоушен теперь различается в book_plies-сравнении пары:
        # e7e8q против e7e8n — разные дебютные ходы, пара невалидна.
        promo_mismatch = root / "promo_mismatch.pgn"
        promo_mismatch.write_text(
            make_game_with_moves("1", "A", "B", "1-0", "1. e7e8=Q e2e4 1-0")
            + make_game_with_moves("1", "B", "A", "0-1", "1. e7e8N e2e4 0-1"),
            encoding="utf-8",
        )
        res_promo = measure.analyze_pgn(
            promo_mismatch, "A", "B", book_plies=1, expected_pairs=1
        )
        assert not res_promo["validation"]["ok"], res_promo["validation"]
        assert any(
            "разные дебютные ходы" in e for e in res_promo["validation"]["errors"]
        ), res_promo["validation"]
        # Одинаковый промоушен (в разных записях) — пара валидна.
        promo_same = root / "promo_same.pgn"
        promo_same.write_text(
            make_game_with_moves("1", "A", "B", "1-0", "1. e7e8=Q e2e4 1-0")
            + make_game_with_moves("1", "B", "A", "0-1", "1. e7-e8Q e2-e4 0-1"),
            encoding="utf-8",
        )
        res_promo_same = measure.analyze_pgn(
            promo_same, "A", "B", book_plies=2, expected_pairs=1
        )
        assert res_promo_same["validation"]["ok"], res_promo_same["validation"]

        # Взятие в book_plies-сравнении: x-форма нормализуется в тот же
        # UCI-ход (e4xd5 == e4d5, e7xe8=Q == e7e8q) — пара валидна;
        # другая клетка назначения (e4d4) или промоушен (e7xf8=Q) —
        # разные дебютные ходы, пара невалидна.
        capture_same = root / "capture_same.pgn"
        capture_same.write_text(
            make_game_with_moves("1", "A", "B", "1-0", "1. e4xd5 e7e5 1-0")
            + make_game_with_moves("1", "B", "A", "0-1", "1. e4d5 e7e5 0-1"),
            encoding="utf-8",
        )
        res_capture_same = measure.analyze_pgn(
            capture_same, "A", "B", book_plies=1, expected_pairs=1
        )
        assert res_capture_same["validation"]["ok"], res_capture_same["validation"]
        capture_promo_same = root / "capture_promo_same.pgn"
        capture_promo_same.write_text(
            make_game_with_moves("1", "A", "B", "1-0", "1. e7xe8=Q e2e4 1-0")
            + make_game_with_moves("1", "B", "A", "0-1", "1. e7e8q e2e4 0-1"),
            encoding="utf-8",
        )
        assert measure.analyze_pgn(
            capture_promo_same, "A", "B", book_plies=1, expected_pairs=1
        )["validation"]["ok"]
        for name, moves_b in (
            ("capture_other_dest", "1. e4d4 e7e5 0-1"),
            ("capture_other_promo_dest", "1. e7xf8=Q e2e4 0-1"),
        ):
            moves_a = (
                "1. e4xd5 e7e5 1-0"
                if name == "capture_other_dest"
                else "1. e7xe8=Q e2e4 1-0"
            )
            path = root / f"{name}.pgn"
            path.write_text(
                make_game_with_moves("1", "A", "B", "1-0", moves_a)
                + make_game_with_moves("1", "B", "A", "0-1", moves_b),
                encoding="utf-8",
            )
            res_cap = measure.analyze_pgn(path, "A", "B", book_plies=1, expected_pairs=1)
            assert not res_cap["validation"]["ok"], (name, res_cap["validation"])
            assert any(
                "разные дебютные ходы" in e for e in res_cap["validation"]["errors"]
            ), (name, res_cap["validation"])


def test_movetext_cleaning_comments_variations_percent() -> None:
    # Многострочный {...}-комментарий: состояние не сбрасывается на строке,
    # «;» и «%» внутри комментария — не спецсимволы (раньше терялись ходы
    # после закрывающей «}» на следующей строке).
    assert measure._extract_uci_moves(
        "1. e2e4 {note\n; still comment } e7e5 g1f3 1-0"
    ) == ["e2e4", "e7e5", "g1f3"]
    assert measure._count_move_tokens("1. e4 { c\n; } e5 *") == 2
    assert measure._extract_uci_moves(
        "1. e2e4 {note\n%eval d2d4\n; e7e5 } g1f3 1-0"
    ) == ["e2e4", "g1f3"]
    assert measure._count_move_tokens("1. e4 {note\n%comment\nmore } e5 *") == 2
    # %-строка ВНЕ комментария игнорируется целиком (включая после ходов).
    assert measure._extract_uci_moves("%eval e2e4\nd2d4 e7e5 1-0") == ["d2d4", "e7e5"]
    assert measure._extract_uci_moves("1. e2e4\n%eval e7e5\ng1f3 1-0") == ["e2e4", "g1f3"]
    assert measure._count_move_tokens("1. e4\n%eval e5\ne5 *") == 2
    # Вложенные вариации: только главная линия.
    assert measure._extract_uci_moves(
        "1. e2e4 ((1... c7c5 (1... e7e5) d7d5) g1f3) e7e5 1-0"
    ) == ["e2e4", "e7e5"]
    assert measure._count_move_tokens("1. e4 (1. c5 (1... e5) d5) e5 *") == 2
    # «;...» до конца строки: ходы после «;» не считаются и не попадают
    # в UCI-поток/opening; следующая строка разбирается как обычно.
    assert measure._extract_uci_moves("1. d2d4 ; e2e4 e7e5\ng1f3") == ["d2d4", "g1f3"]
    assert measure._count_move_tokens("1. d2d4 ; e2e4 e7e5\ng1f3 1-0") == 2
    assert measure._extract_uci_moves(";e2e4\n1. d2d4") == ["d2d4"]
    assert measure._count_move_tokens("; e2e4") == 0
    # «%»-строка (escape) игнорируется целиком.
    assert measure._extract_uci_moves("%eval e2e4 1.5\n1. d2d4") == ["d2d4"]
    assert measure._count_move_tokens("%eval e2e4 1.5\n1. d2d4 1-0") == 1
    assert measure._count_move_tokens("%\n1. e2e4 1-0") == 1
    # Вложенные вариации удаляются стеком: хвост внутренней вариации
    # не должен оставаться в главной линии.
    assert measure._extract_uci_moves("(1. c2c4 (1... e7e5) e7e5) d2d4") == ["d2d4"]
    assert measure._extract_uci_moves("1. e2e4 (1. c2c4 (1... e7e5) d2d4) g1f3") == [
        "e2e4",
        "g1f3",
    ]
    assert measure._count_move_tokens("1. e2e4 (1. c2c4 (1... e7e5) d2d4) g1f3 1-0") == 2

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # Разные главные линии + комментарий/вариация-приманка: пара НЕ
        # проходит как одинаковый дебют (раньше давала ложный accept).
        decoy = root / "decoy.pgn"
        decoy.write_text(
            make_game_with_moves(
                "1", "A", "B", "1-0",
                "1. (1. c2c4 (1... e7e5) e7e5) d2d4 e7e5 1-0",
            )
            + make_game_with_moves(
                "1", "B", "A", "0-1",
                "1. ; e2e4\n1. e2e4 e7e5 0-1",
            ),
            encoding="utf-8",
        )
        games = measure.parse_pgn(decoy)
        assert len(games) == 2, games
        assert games[0]["opening"][:1] == ["d2d4"], games[0]
        assert games[1]["opening"][:1] == ["e2e4"], games[1]
        assert games[0]["move_count"] == 2 and games[1]["move_count"] == 2, games
        res = measure.analyze_pgn(decoy, "A", "B", book_plies=1, expected_pairs=1)
        assert not res["validation"]["ok"], res["validation"]
        assert any(
            "разные дебютные ходы" in e for e in res["validation"]["errors"]
        ), res["validation"]

        # «%»-строка и «;»-комментарий внутри movetext партии: opening и
        # move_count только по главной линии, партия валидна.
        clean = root / "clean.pgn"
        clean.write_text(
            make_game_with_moves(
                "1", "A", "B", "1-0",
                "%eval e7e5\n1. d2d4 ; c2c4 e2e4\nd7d5 2. c2c4 1-0",
            )
            + make_game_with_moves(
                "1", "B", "A", "0-1",
                "1. d2d4 d7d5 2. c2c4 0-1",
            ),
            encoding="utf-8",
        )
        games_clean = measure.parse_pgn(clean)
        assert games_clean[0]["opening"][:3] == ["d2d4", "d7d5", "c2c4"], games_clean[0]
        assert games_clean[0]["move_count"] == 3, games_clean[0]
        res_clean = measure.analyze_pgn(clean, "A", "B", book_plies=3, expected_pairs=1)
        assert res_clean["validation"]["ok"], res_clean["validation"]


def test_parse_pgn_bom_and_tag_lines() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        def parse_bytes(name: str, data: bytes) -> list:
            p = root / f"{name}.pgn"
            p.write_bytes(data)
            return measure.parse_pgn(p)

        def parse(name: str, text: str) -> list:
            return parse_bytes(name, text.encode("utf-8"))

        one_game = (
            '[Event "t"]\n[Round "1"]\n[White "A"]\n[Black "B"]\n'
            '[Result "1-0"]\n[Termination "normal"]\n\n1. e2e4 e7e5 1-0\n'
        )
        # BOM (utf-8-sig): одна партия, без фантома из BOM-строки.
        games = parse_bytes("bom", b"\xef\xbb\xbf" + one_game.encode("utf-8"))
        assert len(games) == 1, games
        assert games[0]["white"] == "A" and games[0]["move_count"] == 2, games[0]

        # Несколько тегов в одной строке парсятся все.
        games = parse(
            "multi_tags_line",
            '[Event "t"] [Round "1"]\n[White "A"] [Black "B"]\n'
            '[Result "1-0"] [Termination "normal"]\n\n1. e2e4 e7e5 1-0\n',
        )
        assert len(games) == 1, games
        assert games[0]["tags"]["Event"] == "t", games[0]["tags"]
        assert games[0]["tags"]["Round"] == "1", games[0]["tags"]
        assert games[0]["white"] == "A" and games[0]["black"] == "B", games[0]
        assert games[0]["round"] == "1" and games[0]["result"] == "1-0", games[0]
        assert games[0]["move_count"] == 2, games[0]

        # «{» внутри кавычек значения тега не начинает комментарий:
        # последующие строки и ходы парсятся нормально.
        games = parse(
            "brace_in_tag_value",
            '[Event "t"]\n[Round "1"]\n[White "A{B"]\n[Black "B"]\n'
            '[Result "1-0"]\n[Termination "normal"]\n\n1. e2e4 e7e5 1-0\n',
        )
        assert len(games) == 1, games
        assert games[0]["white"] == "A{B", games[0]
        assert games[0]["black"] == "B" and games[0]["move_count"] == 2, games[0]

        # «}» внутри кавычек значения тега — тоже не комментарий.
        games = parse(
            "close_brace_in_tag_value",
            '[White "A}B"] [Black "B"]\n[Round "1"]\n[Result "1-0"]\n'
            '[Termination "normal"]\n\n1. e2e4 e7e5 1-0\n',
        )
        assert len(games) == 1, games
        assert games[0]["white"] == "A}B", games[0]
        assert games[0]["move_count"] == 2, games[0]

        # Многострочный комментарий с тегоподобной строкой внутри —
        # по-прежнему без лишних игр (требование прошлого цикла).
        games = parse(
            "comment_with_fake_tag",
            one_game.replace(
                "1. e2e4 e7e5 1-0\n",
                '1. e2e4 {комментарий\n[White "ZZZ"]\nещё} e7e5 1-0\n',
            ),
        )
        assert len(games) == 1, games
        assert games[0]["white"] == "A", games[0]
        assert "ZZZ" not in games[0]["tags"].values(), games[0]["tags"]
        assert games[0]["move_count"] == 2, games[0]


def test_cli_mode_guards() -> None:
    parser = measure.build_parser()

    def cmd_ab(argv: list[str]) -> None:
        measure.cmd_ab(parser.parse_args(argv))

    base = ["ab", "--a-cmd", "./a", "--a-name", "A", "--b-cmd", "./b", "--b-name", "B"]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        cases = [
            (
                [*base, "--mode", "sprt", "--pairs", "5", "--max-pairs", "100"],
                "--pairs применим только",
            ),
            (
                [*base, "--mode", "fixed", "--pairs", "5", "--max-pairs", "100"],
                "--max-pairs применим только",
            ),
            ([*base, "--mode", "fixed"], "для fixed-N нужен --pairs"),
            ([*base, "--mode", "sprt"], "для SPRT нужен --max-pairs"),
            ([*base, "--mode", "fixed", "--pairs", "1", "--srand", "-1"], "--srand"),
            (
                [*base, "--mode", "fixed", "--pairs", "1", "--srand", str(2**64)],
                "--srand",
            ),
        ]
        for i, (argv, part) in enumerate(cases):
            out_dir = root / f"out{i}"
            try:
                cmd_ab([*argv, "--out-dir", str(out_dir)])
            except ValueError as exc:
                assert part in str(exc), (part, exc)
            else:
                raise AssertionError(f"CLI должен отвергать {argv}")
            assert not out_dir.exists(), out_dir

        # Дефолтные сценарии гарды не режут: fixed с --pairs и sprt с
        # --max-pairs доходят до проверки fastchess (его здесь нет).
        for i, argv in enumerate(
            [
                [*base, "--mode", "fixed", "--pairs", "1"],
                [*base, "--mode", "sprt", "--max-pairs", "5"],
                # Валидные границы uint64 доходят до проверки fastchess.
                [*base, "--mode", "fixed", "--pairs", "1", "--srand", "0"],
                [
                    *base,
                    "--mode", "fixed", "--pairs", "1",
                    "--srand", str(measure.UINT64_MAX),
                ],
            ]
        ):
            out_dir = root / f"default{i}"
            try:
                cmd_ab(
                    [
                        *argv,
                        "--fastchess",
                        str(root / "missing-fastchess"),
                        "--out-dir",
                        str(out_dir),
                    ]
                )
            except FileNotFoundError:
                pass
            else:
                raise AssertionError(f"дефолтный сценарий должен дойти до fastchess: {argv}")
            assert not out_dir.exists(), out_dir


def test_sprt_extreme_elo_rejected_early() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        fake_fastchess = root / "fastchess"
        fake_fastchess.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        fake_fastchess.chmod(0o755)
        a = measure.EngineSpec(name="A", cmd="./a")
        b = measure.EngineSpec(name="B", cmd="./b")
        calib = measure.resolve_profile("calibration")

        cases = [
            {"elo0": 0.0, "elo1": 10000.0, "alpha": 0.05, "beta": 0.05},
            {"elo0": -200000.0, "elo1": 0.0, "alpha": 0.05, "beta": 0.05},
            {"elo0": -1000000.0, "elo1": 0.0, "alpha": 0.05, "beta": 0.05},
            # score формально внутри (0,1), но насыщен (~1e-25): fastchess
            # виснет в MLE, такой Elo должен отвергаться на ранней проверке.
            {"elo0": -10000.0, "elo1": 0.0, "alpha": 0.05, "beta": 0.05},
            {"elo0": 0.0, "elo1": 10000.0, "alpha": 0.05, "beta": 0.05},
            {"elo0": -100000.0, "elo1": 0.0, "alpha": 0.05, "beta": 0.05},
        ]
        for i, sprt in enumerate(cases):
            out_dir = root / f"out{i}"
            try:
                measure.run_measurement(
                    a=a,
                    b=b,
                    profile_name="calibration",
                    profile=calib,
                    mode="sprt",
                    pairs=None,
                    max_pairs=10,
                    sprt=sprt,
                    fastchess=fake_fastchess,
                    out_dir=out_dir,
                    srand_override=None,
                    quiet=True,
                )
            except ValueError as exc:
                assert "SPRT" in str(exc) and "вне (0,1)" in str(exc), exc
            else:
                raise AssertionError(f"экстремальный SPRT должен отвергаться: {sprt}")
            # Отказ до запуска/создания прогона: каталог замера не появился.
            assert not out_dir.exists(), out_dir

        # Умеренный диапазон (0, 10) раннюю валидацию проходит и доходит
        # до проверки fastchess (его здесь нет) — без создания out_dir.
        out_dir = root / "out_moderate"
        try:
            measure.run_measurement(
                a=a,
                b=b,
                profile_name="calibration",
                profile=calib,
                mode="sprt",
                pairs=None,
                max_pairs=10,
                sprt={"elo0": 0.0, "elo1": 10.0, "alpha": 0.05, "beta": 0.05},
                fastchess=root / "missing-fastchess",
                out_dir=out_dir,
                srand_override=None,
                quiet=True,
            )
        except FileNotFoundError:
            pass
        else:
            raise AssertionError("умеренный SPRT (0, 10) должен дойти до fastchess")
        assert not out_dir.exists(), out_dir


def test_measure_book_plies_negative_guard() -> None:
    import argparse
    import contextlib
    import io

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        pgn = root / "ok.pgn"
        pgn.write_text(
            make_game("1", "A", "B", "1-0") + make_game("1", "B", "A", "0-1"),
            encoding="utf-8",
        )
        # Граница 0 по-прежнему разрешена.
        assert measure.analyze_pgn(
            pgn, "A", "B", book_plies=0, expected_pairs=1
        )["validation"]["ok"]

        for bad in (-1, -5):
            # API: analyze_pgn отвергает отрицательный book_plies.
            try:
                measure.analyze_pgn(pgn, "A", "B", book_plies=bad)
            except ValueError as exc:
                assert "--book-plies" in str(exc) or "book_plies" in str(exc), exc
            else:
                raise AssertionError(f"book_plies={bad} должен отвергаться")

            # cmd_analyze пробрасывает ValueError вызывающему (main ловит).
            try:
                measure.cmd_analyze(
                    argparse.Namespace(
                        pgn=str(pgn),
                        engine="A",
                        opponent="B",
                        book_plies=bad,
                        expected_pairs=None,
                        json=None,
                        strict=False,
                    )
                )
            except ValueError as exc:
                assert "--book-plies" in str(exc) or "book_plies" in str(exc), exc
            else:
                raise AssertionError(f"cmd_analyze с book_plies={bad} должен падать")

            # CLI: main ловит ValueError, печатает «ошибка: …» в stderr,
            # возвращает 1 и не печатает трейсбек.
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = measure.main(
                    [
                        "analyze",
                        "--pgn", str(pgn),
                        "--engine", "A",
                        "--opponent", "B",
                        "--book-plies", str(bad),
                    ]
                )
            assert rc == 1, rc
            err_text = err.getvalue()
            assert "ошибка:" in err_text, err_text
            assert "--book-plies" in err_text or "book_plies" in err_text, err_text
            assert "Traceback" not in err_text, err_text

        # expected_pairs < 0 — тоже ValueError до чтения (0/None допустимы):
        # раньше CLI без --strict молча возвращал rc=0 со строкой ошибки.
        for bad_pairs in (-1, -5):
            try:
                measure.analyze_pgn(pgn, "A", "B", expected_pairs=bad_pairs)
            except ValueError as exc:
                assert "--expected-pairs" in str(exc), exc
            else:
                raise AssertionError(f"expected_pairs={bad_pairs} должен отвергаться")
            try:
                measure.cmd_analyze(
                    argparse.Namespace(
                        pgn=str(pgn),
                        engine="A",
                        opponent="B",
                        book_plies=0,
                        expected_pairs=bad_pairs,
                        json=None,
                        strict=False,
                    )
                )
            except ValueError as exc:
                assert "--expected-pairs" in str(exc), exc
            else:
                raise AssertionError(f"cmd_analyze с expected_pairs={bad_pairs} должен падать")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = measure.main(
                    [
                        "analyze",
                        "--pgn", str(pgn),
                        "--engine", "A",
                        "--opponent", "B",
                        "--expected-pairs", str(bad_pairs),
                    ]
                )
            assert rc == 1, rc
            err_text = err.getvalue()
            assert "ошибка:" in err_text, err_text
            assert "--expected-pairs" in err_text, err_text
            assert "Traceback" not in err_text, err_text
        # Граница 0 допустима (без ValueError; валидация просто не сойдётся).
        res_zero = measure.analyze_pgn(pgn, "A", "B", expected_pairs=0)
        assert res_zero["validation"]["ok"] is False, res_zero


def test_summary_parser_tail_tokens() -> None:
    # Хвостовые токены («1e1», «12.5junk», «6.00junk») не парсятся по
    # префиксу: поле None, имя поля в invalid_fields.
    cases = [
        (
            "points_exp",
            "Games: 20, Wins: 5, Losses: 5, Draws: 10, Points: 1e1 (50.00 %)\n",
            "points",
        ),
        (
            "points_junk",
            "Games: 20, Wins: 5, Losses: 5, Draws: 10, Points: 12.5junk (50.00 %)\n",
            "points",
        ),
        (
            "elo_junk",
            "Elo: 1.00junk +/- 2.00, nElo: 6.00 +/- 3.00\n",
            "elo",
        ),
        (
            "nelo_junk",
            "Elo: 1.00 +/- 2.00, nElo: 6.00junk +/- nan\n",
            "nelo",
        ),
        (
            "games_junk",
            "Games: 123junk, Wins: 5, Losses: 5, Draws: 10, Points: 10.0 (50.00 %)\n",
            "games",
        ),
        (
            "llr_junk",
            "LLR: 1.0junk (50.0%) (-2.94, 2.94) [0.00, 10.00]\n",
            "llr",
        ),
    ]
    for name, text, field in cases:
        parsed = measure.parse_fastchess_summary(text)  # без исключения
        assert parsed.get(field) is None, (name, parsed)
        assert field in (parsed.get("invalid_fields") or []), (name, parsed)
    # «123junk» не превращается в 123.
    parsed_games = measure.parse_fastchess_summary(
        "Games: 123junk, Wins: 5, Losses: 5, Draws: 10, Points: 10.0 (50.00 %)\n"
    )
    assert parsed_games["games"] is None, parsed_games
    assert parsed_games["wins"] == 5, parsed_games

    # Легитимные nan/inf хвостами не считаются.
    legit = measure.parse_fastchess_summary(
        "Elo: -inf +/- nan, nElo: inf +/- nan\nLOS: nan %, DrawRatio: nan %\n"
    )
    assert legit["elo"] is None and legit["nelo"] is None and legit["los"] is None, legit
    assert not legit.get("invalid_fields"), legit

    # В run_measurement хвостовой мусор в Points -> VOID с result/report.
    pgn_text = make_game("1", "A", "B", "1-0") + make_game("1", "B", "A", "0-1")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        fake = _fake_fastchess_script(
            root,
            "fake-tail",
            pgn_text,
            [
                "Results of A vs B:",
                "Elo: -inf +/- nan, nElo: -inf +/- nan",
                "LOS: 100.00 %, DrawRatio: 0.00 %",
                "Games: 2, Wins: 2, Losses: 0, Draws: 0, Points: 1e1 (100.00 %)",
                "Ptnml(0-2): [0, 0, 0, 0, 1], WL/DD Ratio: nan",
            ],
        )
        result = measure.run_measurement(
            a=measure.EngineSpec(name="A", cmd="./a"),
            b=measure.EngineSpec(name="B", cmd="./b"),
            profile_name="calibration",
            profile=measure.resolve_profile("calibration"),
            mode="fixed",
            pairs=1,
            max_pairs=None,
            sprt=None,
            fastchess=fake,
            out_dir=root / "out-tail",
            srand_override=None,
            quiet=True,
        )
        assert result["verdict"] == "VOID" and not result["ok"], result["checks"]
        assert result["fastchess_summary"]["points"] is None, result["fastchess_summary"]
        assert "points" in (result["fastchess_summary"].get("invalid_fields") or []), result[
            "fastchess_summary"
        ]
        failed = {c["name"] for c in result["checks"] if not c["ok"]}
        assert "fastchess_invalid_fields" in failed, result["checks"]
        assert (root / "out-tail" / "result.json").is_file()


def test_run_measurement_zero_variance() -> None:
    # Легитимная нулевая дисперсия: fastchess печатает nan/inf для
    # LOS/nElo, а Elo±0 конечен. Раньше это ложно давало VOID.
    def run_case(root: Path, tag: str, pgn_text: str, log_lines: list[str], *, pairs: int = 5):
        fake = _fake_fastchess_script(root, f"fake-{tag}", pgn_text, log_lines)
        return measure.run_measurement(
            a=measure.EngineSpec(name="A", cmd="./a"),
            b=measure.EngineSpec(name="B", cmd="./b"),
            profile_name="calibration",
            profile=measure.resolve_profile("calibration"),
            mode="fixed",
            pairs=pairs,
            max_pairs=None,
            sprt=None,
            fastchess=fake,
            out_dir=root / f"out-{tag}",
            srand_override=None,
            quiet=True,
        )

    wl_pgn = "".join(
        make_game(str(r), "A", "B", "1-0") + make_game(str(r), "B", "A", "1-0")
        for r in range(1, 6)
    )
    ld_pgn = "".join(
        make_game_with_moves(
            str(r), "A", "B", "0-1", "1. e2e4 e7e5 g1f3 b8c6 0-1"
        )
        + make_game_with_moves(
            str(r), "B", "A", "1/2-1/2", "1. e2e4 e7e5 g1f3 b8c6 1/2-1/2"
        )
        for r in range(1, 6)
    )
    wd_pgn = "".join(
        make_game_with_moves(
            str(r), "A", "B", "1-0", "1. e2e4 e7e5 g1f3 b8c6 1-0"
        )
        + make_game_with_moves(
            str(r), "B", "A", "1/2-1/2", "1. e2e4 e7e5 g1f3 b8c6 1/2-1/2"
        )
        for r in range(1, 6)
    )
    # 18 пар WW + 2 пары WD: 38 побед, 2 ничьи, 0 поражений. WL=DD=0,
    # поэтому fastchess печатает WL/DD Ratio: -nan (0/0).
    ww_wd_pgn = "".join(
        make_game(str(r), "A", "B", "1-0") + make_game(str(r), "B", "A", "0-1")
        for r in range(1, 19)
    ) + "".join(
        make_game_with_moves(
            str(r), "A", "B", "1-0", "1. e2e4 e7e5 g1f3 b8c6 1-0"
        )
        + make_game_with_moves(
            str(r), "B", "A", "1/2-1/2", "1. e2e4 e7e5 g1f3 b8c6 1/2-1/2"
        )
        for r in range(19, 21)
    )

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        # No-op: 5 пар WL, penta [0,0,5,0,0], score 0.5, variance 0.
        noop = run_case(
            root,
            "noop",
            wl_pgn,
            [
                "Results of A vs B:",
                "Elo: -0.00 +/- 0.00, nElo: nan +/- nan",
                "LOS: nan %, DrawRatio: 100.00 %",
                "Games: 10, Wins: 5, Losses: 5, Draws: 0, Points: 5.0 (50.00 %)",
                "Ptnml(0-2): [0, 0, 5, 0, 0], WL/DD Ratio: inf",
            ],
        )
        assert noop["ok"], noop["checks"]
        assert noop["verdict"] == "INCONCLUSIVE", noop
        assert not [c for c in noop["checks"] if not c["ok"]], noop["checks"]
        assert noop["analysis"]["penta"]["penta"] == [0, 0, 5, 0, 0], noop["analysis"]
        assert noop["analysis"]["penta"]["variance_per_pair"] == 0.0, noop["analysis"]

        # Постоянная корзина LD: score 0.25, variance 0, nElo -inf±nan, LOS 0.
        ld = run_case(
            root,
            "ld",
            ld_pgn,
            [
                "Results of A vs B:",
                "Elo: -190.85 +/- 0.00, nElo: -inf +/- nan",
                "LOS: 0.00 %, DrawRatio: 0.00 %",
                "Games: 10, Wins: 0, Losses: 5, Draws: 5, Points: 2.5 (25.00 %)",
                "Ptnml(0-2): [0, 5, 0, 0, 0], WL/DD Ratio: nan",
            ],
        )
        assert ld["ok"], ld["checks"]
        assert ld["verdict"] == "A_LOWER", ld
        assert not [c for c in ld["checks"] if not c["ok"]], ld["checks"]

        # Постоянная корзина WD: score 0.75, variance 0, nElo inf±nan, LOS 100.
        wd = run_case(
            root,
            "wd",
            wd_pgn,
            [
                "Results of A vs B:",
                "Elo: 190.85 +/- 0.00, nElo: inf +/- nan",
                "LOS: 100.00 %, DrawRatio: 0.00 %",
                "Games: 10, Wins: 5, Losses: 0, Draws: 5, Points: 7.5 (75.00 %)",
                "Ptnml(0-2): [0, 0, 0, 5, 0], WL/DD Ratio: nan",
            ],
        )
        assert wd["ok"], wd["checks"]
        assert wd["verdict"] == "A_HIGHER", wd
        assert not [c for c in wd["checks"] if not c["ok"]], wd["checks"]

        # 100% побед с ничьими: WL=DD=0 -> fastchess печатает -nan.
        # Знак NaN не должен давать ложный VOID, но подмена на inf/число ловится.
        ww_wd_lines = [
            "Results of A vs B:",
            "Elo: 636.43 +/- nan, nElo: 1555.94 +/- 107.67",
            "LOS: 100.00 %, DrawRatio: 0.00 %",
            "Games: 40, Wins: 38, Losses: 0, Draws: 2, Points: 39.0 (97.50 %)",
            "Ptnml(0-2): [0, 0, 0, 2, 18], WL/DD Ratio: -nan",
        ]
        parsed_neg_nan = measure.parse_fastchess_summary(ww_wd_lines[-1] + "\n")
        assert parsed_neg_nan.get("wl_dd_ratio") is None, parsed_neg_nan
        assert (parsed_neg_nan.get("nonfinite_tokens") or {}).get("wl_dd_ratio") == "-nan", (
            parsed_neg_nan
        )
        assert not parsed_neg_nan.get("invalid_fields"), parsed_neg_nan
        ww_wd = run_case(root, "ww-wd-neg-nan", ww_wd_pgn, ww_wd_lines, pairs=20)
        assert ww_wd["ok"], ww_wd["checks"]
        assert ww_wd["verdict"] == "A_HIGHER", ww_wd
        assert not [c for c in ww_wd["checks"] if not c["ok"]], ww_wd["checks"]

        for tag, bad_token in (("wldd-inf", "inf"), ("wldd-number", "1.00")):
            bad_lines = [
                line.replace("WL/DD Ratio: -nan", f"WL/DD Ratio: {bad_token}")
                for line in ww_wd_lines
            ]
            bad = run_case(root, tag, ww_wd_pgn, bad_lines, pairs=20)
            assert bad["verdict"] == "VOID" and not bad["ok"], (tag, bad["checks"])
            failed = {c["name"] for c in bad["checks"] if not c["ok"]}
            assert "fastchess_wl_dd_ratio_match" in failed, (tag, bad["checks"])


def test_movetext_result_mismatch() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        # Нормальная пара: тег Result и финальный токен movetext совпадают.
        normal = root / "normal.pgn"
        normal.write_text(
            make_game("1", "A", "B", "1-0") + make_game("1", "B", "A", "0-1"),
            encoding="utf-8",
        )
        games = measure.parse_pgn(normal)
        assert [g["movetext_result"] for g in games] == ["1-0", "0-1"], games
        res = measure.analyze_pgn(normal, "A", "B", expected_pairs=1)
        assert res["validation"]["ok"], res["validation"]
        assert res["valid_pairs"] == 1, res

        # Подмена финального результата в movetext: пара не засчитывается.
        mismatch = root / "mismatch.pgn"
        mismatch.write_text(
            make_game_with_moves(
                "1", "A", "B", "1-0", "1. e2e4 e7e5 g1f3 b8c6 0-1"
            )
            + make_game("1", "B", "A", "0-1"),
            encoding="utf-8",
        )
        res_bad = measure.analyze_pgn(mismatch, "A", "B", expected_pairs=1)
        assert not res_bad["validation"]["ok"], res_bad["validation"]
        assert res_bad["valid_pairs"] == 0, res_bad
        assert any(
            "movetext" in e and "не совпадает" in e
            for e in res_bad["validation"]["errors"]
        ), res_bad["validation"]["errors"]

        # Result-токен внутри комментария/вариации — не результат партии.
        decoy = root / "decoy.pgn"
        decoy.write_text(
            make_game_with_moves(
                "1",
                "A",
                "B",
                "1-0",
                "1. e2e4 e7e5 { 0-1 } (1. g1f3 b8c6 0-1) g1f3 1-0",
            )
            + make_game("1", "B", "A", "0-1"),
            encoding="utf-8",
        )
        games_decoy = measure.parse_pgn(decoy)
        assert games_decoy[0]["movetext_result"] == "1-0", games_decoy[0]
        res_decoy = measure.analyze_pgn(decoy, "A", "B", expected_pairs=1)
        assert res_decoy["validation"]["ok"], res_decoy["validation"]
        assert res_decoy["valid_pairs"] == 1, res_decoy

        # Tags-only партия: movetext_result отсутствует (None) — не ошибка
        # сверки (остаётся только существующая ошибка пустого movetext).
        tags_only = root / "tags_only.pgn"
        tags_only.write_text(
            make_tags_only_game("1", "A", "B", "1-0")
            + make_game("1", "B", "A", "0-1"),
            encoding="utf-8",
        )
        games_tags = measure.parse_pgn(tags_only)
        assert games_tags[0]["movetext_result"] is None, games_tags[0]
        res_tags = measure.analyze_pgn(tags_only, "A", "B", expected_pairs=1)
        assert not any(
            "не совпадает с тегом Result" in e
            for e in res_tags["validation"]["errors"]
        ), res_tags["validation"]["errors"]

        # Обходы сверки результата: все обязаны давать невалидную пару.
        def bypass_rejected(name: str, moves: str, part: str, tag: str = "1-0") -> None:
            path = root / f"{name}.pgn"
            path.write_text(
                make_game_with_moves("1", "A", "B", tag, moves)
                + make_game("1", "B", "A", "0-1"),
                encoding="utf-8",
            )
            res_bypass = measure.analyze_pgn(path, "A", "B", expected_pairs=1)
            assert not res_bypass["validation"]["ok"], (name, res_bypass["validation"])
            assert res_bypass["valid_pairs"] == 0, (name, res_bypass)
            assert any(
                "movetext" in e and part in e
                for e in res_bypass["validation"]["errors"]
            ), (name, res_bypass["validation"]["errors"])

        # (а) Хвостовой «*» после решающего токена — не последний результат.
        bypass_rejected(
            "tail_star", "1. e2e4 e7e5 g1f3 b8c6 0-1 *", "несколько result"
        )
        # (б) Пунктуация вместо чистого токена результата.
        bypass_rejected(
            "punct_result", "1. e2e4 e7e5 g1f3 b8c6 0-1.", "нет финального result"
        )
        # (в) Лишняя закрывающая скобка сразу после результата.
        bypass_rejected(
            "stray_close", "1. e2e4 e7e5 g1f3 b8c6 0-1)", "дисбаланс скобок"
        )
        # (в) Незакрытая вариация поглощает результат.
        bypass_rejected(
            "unclosed_variation", "1. e2e4 e7e5 (1... g1f3 b8c6 0-1", "дисбаланс скобок"
        )
        # Незакрытая вариация после совпадающего результата — тоже ошибка.
        bypass_rejected(
            "unclosed_after_result", "1. e2e4 e7e5 1-0 (1... g1f3 b8c6", "дисбаланс скобок"
        )
        # Результат не последним токеном (мусор после него).
        bypass_rejected(
            "result_not_last", "1. e2e4 e7e5 1-0 junk", "не последний"
        )
        # Ходы без финального результата — ошибка, а не пропуск сверки.
        bypass_rejected("no_result", "1. e2e4 e7e5 g1f3 b8c6", "нет финального result")
        # Закрытая вариация после результата: _clean_movetext её вырезает,
        # но после финального result-токена ничего быть не должно.
        bypass_rejected(
            "variation_after_result",
            "1. e2e4 e7e5 1-0 (1. d2d4 d7d5)",
            "после result-токена",
        )
        # NAG после результата — тоже хвост после финального токена.
        bypass_rejected(
            "nag_after_result", "1. e2e4 e7e5 1-0 $1", "после result-токена"
        )
        # Незакрытый «{»-комментарий в последней игре пары (EOF внутри
        # комментария): пара/замер не засчитывается.
        unclosed = root / "unclosed_comment.pgn"
        unclosed.write_text(
            make_game("1", "A", "B", "1-0")
            + make_game_with_moves("1", "B", "A", "0-1", "1. e2e4 e7e5 0-1 {unclosed"),
            encoding="utf-8",
        )
        res_unclosed = measure.analyze_pgn(unclosed, "A", "B", expected_pairs=1)
        assert not res_unclosed["validation"]["ok"], res_unclosed["validation"]
        assert res_unclosed["valid_pairs"] == 0, res_unclosed
        assert any(
            "незакрытый комментарий" in e
            for e in res_unclosed["validation"]["errors"]
        ), res_unclosed["validation"]["errors"]
        games_unclosed = measure.parse_pgn(unclosed)
        assert games_unclosed[1]["movetext_unclosed_comment"] is True, games_unclosed

        # Вариация до результата и хвостовые комментарии/«;»/«%» после
        # результата допустимы: пара валидна.
        def accepted_pair(name: str, moves: str) -> None:
            path = root / f"{name}.pgn"
            path.write_text(
                make_game_with_moves("1", "A", "B", "1-0", moves)
                + make_game("1", "B", "A", "0-1"),
                encoding="utf-8",
            )
            res_ok = measure.analyze_pgn(path, "A", "B", expected_pairs=1)
            assert res_ok["validation"]["ok"], (name, res_ok["validation"])
            assert res_ok["valid_pairs"] == 1, (name, res_ok)

        accepted_pair(
            "variation_before_result",
            "(1. d2d4 d7d5) 1. e2e4 e7e5 g1f3 b8c6 1-0",
        )
        accepted_pair(
            "variation_mid_result",
            "1. e2e4 (1. d2d4 d7d5) e7e5 g1f3 b8c6 1-0",
        )
        accepted_pair(
            "comments_after_result",
            "1. e2e4 e7e5 g1f3 b8c6 1-0 {done} ; tail\n%eval 1.5",
        )
        accepted_pair(
            "multiline_comment_ok",
            "1. e2e4 {note\n; still comment\n% still comment } e7e5 g1f3 b8c6 1-0",
        )

        # Одиночный «*» с обеих сторон согласован: movetext-ошибок нет
        # (валидация всё равно падает по неопределённому результату игры 1).
        star = root / "star.pgn"
        star.write_text(
            make_game("1", "A", "B", "*") + make_game("1", "B", "A", "0-1"),
            encoding="utf-8",
        )
        games_star = measure.parse_pgn(star)
        assert games_star[0]["movetext_result"] == "*", games_star[0]
        assert games_star[0]["movetext_result_error"] is None, games_star[0]
        res_star = measure.analyze_pgn(star, "A", "B", expected_pairs=1)
        assert not any(
            "не совпадает с тегом Result" in e
            or "некорректный финальный результат" in e
            for e in res_star["validation"]["errors"]
        ), res_star["validation"]["errors"]


def test_r21_measure_1() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- measure.parse_pgn: %eval в середине строки не режет ходы,
        # а хвост после result-токена не скрывается ---
        def one_game(tag: str, moves: str) -> Path:
            path = root / f"{tag}.pgn"
            path.write_text(
                '[Event "t"]\n[Round "1"]\n[White "A"]\n[Black "B"]\n'
                '[Result "1-0"]\n[Termination "normal"]\n\n' + moves + "\n",
                encoding="utf-8",
            )
            return path

        tail_path = one_game("r21_eval_tail", "1. e2e4 e7e5 1-0 {} %eval 0-1")
        tail_game = measure.parse_pgn(tail_path)[0]
        assert tail_game["movetext_result_error"] is not None, tail_game
        assert "после result-токена" in tail_game["movetext_result_error"], tail_game
        mid_path = one_game("r21_eval_mid", "1. e2e4 {} %eval e7e5 1-0")
        mid_game = measure.parse_pgn(mid_path)[0]
        assert mid_game["plies"] == 2 and mid_game["move_count"] == 2, mid_game
        assert mid_game["movetext_result"] == "1-0", mid_game
        assert mid_game["movetext_result_error"] is None, mid_game
        # Пара с хвостом после результата невалидна для analyze_pgn.
        tail_pair = root / "r21_eval_tail_pair.pgn"
        tail_pair.write_text(
            tail_path.read_text(encoding="utf-8")
            + '[Event "t"]\n[Round "1"]\n[White "B"]\n[Black "A"]\n'
            '[Result "0-1"]\n[Termination "normal"]\n\n1. e2e4 e7e5 0-1\n',
            encoding="utf-8",
        )
        tail_res = measure.analyze_pgn(tail_pair, "A", "B", expected_pairs=1)
        assert not tail_res["validation"]["ok"], tail_res["validation"]
        assert tail_res["valid_pairs"] == 0, tail_res
        # Пара с %eval в середине строки валидна целиком.
        mid_pair = root / "r21_eval_mid_pair.pgn"
        mid_pair.write_text(
            mid_path.read_text(encoding="utf-8")
            + '[Event "t"]\n[Round "1"]\n[White "B"]\n[Black "A"]\n'
            '[Result "0-1"]\n[Termination "normal"]\n\n1. e2e4 e7e5 0-1\n',
            encoding="utf-8",
        )
        mid_res = measure.analyze_pgn(mid_pair, "A", "B", expected_pairs=1)
        assert mid_res["validation"]["ok"], mid_res["validation"]
        assert mid_res["valid_pairs"] == 1, mid_res


def test_r21_measure_2() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp)
        # --- measure.parse_fastchess_summary: только ASCII-числа;
        # легитимные nan/inf не в invalid_fields, токены сохраняются ---
        nonascii = measure.parse_fastchess_summary(
            "Elo: ١٢.٥ +/- ١.٠, nElo: 11.00 +/- 6.00\n"
            "LOS: 50.00 %\n"
            "Games: ١٢, Wins: 1, Losses: 1, Draws: 0, Points: 1.0 (50.00 %)\n"
        )
        assert nonascii["elo"] is None and nonascii["elo_error_half"] is None, nonascii
        assert nonascii["games"] is None, nonascii
        assert {"elo", "elo_error_half", "games"} <= set(
            nonascii.get("invalid_fields") or []
        ), nonascii
        assert nonascii["nelo"] == 11.00 and nonascii["wins"] == 1, nonascii
        underscore = measure.parse_fastchess_summary(
            "Elo: 1_0 +/- 5.0, nElo: 1_0 +/- 6.0\n"
            "Games: 1_0, Wins: 1, Losses: 1, Draws: 0, Points: 1.0 (50.00 %)\n"
        )
        assert underscore["elo"] is None and underscore["nelo"] is None, underscore
        assert underscore["games"] is None, underscore
        assert {"elo", "nelo", "games"} <= set(
            underscore.get("invalid_fields") or []
        ), underscore
        valid_ascii = measure.parse_fastchess_summary(
            "Elo: 12.5 +/- 1.0, nElo: -3.25 +/- 2.0\n"
            "LOS: 75.50 %\n"
            "Games: 12, Wins: 6, Losses: 3, Draws: 3, Points: 7.5 (62.50 %)\n"
        )
        assert valid_ascii["elo"] == 12.5 and valid_ascii["nelo"] == -3.25, valid_ascii
        assert valid_ascii["games"] == 12 and valid_ascii["los"] == 75.5, valid_ascii
        assert not valid_ascii.get("invalid_fields"), valid_ascii
        nonfinite = measure.parse_fastchess_summary(
            "Elo: nan +/- inf, nElo: -inf +/- nan\n"
            "LOS: inf %, DrawRatio: nan %\n"
            "Games: 2, Wins: 1, Losses: 1, Draws: 0, Points: 1.0 (50.00 %)\n"
        )
        assert nonfinite["elo"] is None and nonfinite["nelo"] is None, nonfinite
        assert nonfinite["los"] is None, nonfinite
        assert not nonfinite.get("invalid_fields"), nonfinite
        # Точное сравнение по ожидаемым ключам: R23 добавил draw_ratio.
        _expected_nonfinite = {
            "elo": "nan",
            "elo_error_half": "inf",
            "nelo": "-inf",
            "nelo_error_half": "nan",
            "los": "inf",
            "draw_ratio": "nan",
        }
        assert all(
            (nonfinite.get("nonfinite_tokens") or {}).get(k) == v
            for k, v in _expected_nonfinite.items()
        ), nonfinite
        assert nonfinite.get("nonfinite_tokens") == _expected_nonfinite, nonfinite
        assert nonfinite.get("draw_ratio") is None and "draw_ratio" in nonfinite, nonfinite
        plus_inf = measure.parse_fastchess_summary(
            "Elo: +inf +/- nan, nElo: inf +/- nan\n"
        )
        assert plus_inf["elo"] is None and not plus_inf.get("invalid_fields"), plus_inf
        assert plus_inf["nonfinite_tokens"]["elo"] == "+inf", plus_inf
        assert plus_inf["nonfinite_tokens"]["nelo"] == "inf", plus_inf


def test_r21_measure_3() -> None:
    start_fen4 = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"

    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp)
        # --- measure._fen_pair_key: halfmove как есть, fullmove игнор ---
        key10 = measure._fen_pair_key(f"{start_fen4} 10 1")
        assert key10 == measure._fen_pair_key(f"{start_fen4} 10 999")
        weird_keys = {
            measure._fen_pair_key(f"{start_fen4} {hm} 1")
            for hm in ("1_0", "+10", "١٠", "010")
        }
        assert len(weird_keys) == 4, weird_keys
        assert all(k != key10 for k in weird_keys), weird_keys
        assert measure._fen_pair_key(start_fen4) == measure._fen_pair_key(
            f"{start_fen4} 0 42"
        )


def test_r21_measure_4() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- measure.run_measurement: подделанные nonfinite-токены -> VOID ---
        wl_pgn = "".join(
            make_game(str(r), "A", "B", "1-0") + make_game(str(r), "B", "A", "1-0")
            for r in range(1, 6)
        )

        def noop_lines(elo_line: str, los_line: str = "LOS: nan %, DrawRatio: 100.00 %"):
            return [
                "Results of A vs B:",
                elo_line,
                los_line,
                "Games: 10, Wins: 5, Losses: 5, Draws: 0, Points: 5.0 (50.00 %)",
                "Ptnml(0-2): [0, 0, 5, 0, 0], WL/DD Ratio: inf",
            ]

        forged_noop = [
            (
                "noop-los-inf",
                noop_lines(
                    "Elo: -0.00 +/- 0.00, nElo: nan +/- nan",
                    "LOS: inf %, DrawRatio: 100.00 %",
                ),
                {"fastchess_los_points_valid", "fastchess_los_match"},
            ),
            (
                "noop-nelo-inf",
                noop_lines("Elo: -0.00 +/- 0.00, nElo: inf +/- nan"),
                {"fastchess_nelo_valid", "fastchess_nelo_match"},
            ),
            (
                "noop-nelo-neginf",
                noop_lines("Elo: -0.00 +/- 0.00, nElo: -inf +/- nan"),
                {"fastchess_nelo_valid", "fastchess_nelo_match"},
            ),
            (
                "noop-neloerr-inf",
                noop_lines("Elo: -0.00 +/- 0.00, nElo: nan +/- inf"),
                {"fastchess_nelo_valid", "fastchess_nelo_match"},
            ),
            (
                "noop-eloerr-inf",
                noop_lines("Elo: -0.00 +/- inf, nElo: nan +/- nan"),
                {"fastchess_ci_match"},
            ),
        ]
        for tag, lines, expected_failed in forged_noop:
            result = run_measurement_case(root, tag, wl_pgn, lines, pairs=5)
            assert result["verdict"] == "VOID" and not result["ok"], (tag, result["checks"])
            assert expected_failed <= failed_names(result), (tag, result["checks"])
        # Токен подделки сохраняется в summary для диагностики.
        assert result["fastchess_summary"]["nonfinite_tokens"]["elo_error_half"] == "inf", result

        boundary_pgn = make_game("1", "A", "B", "0-1") + make_game("1", "B", "A", "1-0")

        def boundary_lines(elo_line: str):
            return [
                "Results of A vs B:",
                elo_line,
                "LOS: 0.00 %, DrawRatio: 0.00 %",
                "Games: 2, Wins: 0, Losses: 2, Draws: 0, Points: 0.0 (0.00 %)",
                "Ptnml(0-2): [1, 0, 0, 0, 0], WL/DD Ratio: nan",
            ]

        forged_boundary = [
            (
                "bound-both-plusinf",
                "Elo: +inf +/- nan, nElo: +inf +/- nan",
                {"fastchess_nelo_valid", "fastchess_nelo_match", "fastchess_elo_match"},
            ),
            (
                "bound-elo-plusinf",
                "Elo: +inf +/- nan, nElo: -inf +/- nan",
                {"fastchess_elo_match"},
            ),
            (
                "bound-nelo-plusinf",
                "Elo: -inf +/- nan, nElo: +inf +/- nan",
                {"fastchess_nelo_valid", "fastchess_nelo_match"},
            ),
            (
                "bound-eloerr-inf",
                "Elo: -inf +/- inf, nElo: -inf +/- nan",
                {"fastchess_ci_match"},
            ),
            (
                "bound-neloerr-inf",
                "Elo: -inf +/- nan, nElo: -inf +/- inf",
                {"fastchess_nelo_valid", "fastchess_nelo_match"},
            ),
        ]
        for tag, elo_line, expected_failed in forged_boundary:
            result = run_measurement_case(
                root, tag, boundary_pgn, boundary_lines(elo_line), pairs=1
            )
            assert result["verdict"] == "VOID" and not result["ok"], (tag, result["checks"])
            assert expected_failed <= failed_names(result), (tag, result["checks"])
        # Легитимная граница -inf +/- nan по-прежнему ok (контроль).
        legit_boundary = run_measurement_case(
            root,
            "bound-legit-r21",
            boundary_pgn,
            boundary_lines("Elo: -inf +/- nan, nElo: -inf +/- nan"),
            pairs=1,
        )
        assert legit_boundary["ok"] and legit_boundary["verdict"] == "A_LOWER_UNBOUNDED", legit_boundary["checks"]


def test_r21_measure_5() -> None:
    import time

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- measure._segment_tag_block: 40k уникальных тегов быстро.
        # R22: при всех уникальных ключах один сегмент [block] (O(n)),
        # а не сегменты <=128; точный DP без капа — при n <= 2048 ---
        big_block = [(f"K{i}", "v") for i in range(40000)]
        seg_start = time.perf_counter()
        segments = measure._segment_tag_block(big_block)
        seg_elapsed = time.perf_counter() - seg_start
        assert seg_elapsed < 5.0, seg_elapsed
        assert len(segments) == 1 and segments[0] == big_block, len(segments)
        flat_tags = [tag for segment in segments for tag in segment]
        assert flat_tags == big_block, len(flat_tags)
        assert len({key for key, _ in flat_tags}) == 40000
        # Точный DP при n <= 2048 без капа 256: блок из 303 тегов с одним
        # повтором (K0 в конце) режется на 2 сегмента, завершённая шапка
        # White/Black/Result не теряется, покрытие ровно один раз.
        exact_block = (
            [(f"K{i}", "v") for i in range(300)]
            + [("White", "A"), ("Black", "B"), ("Result", "1-0"), ("K0", "v2")]
        )
        exact_segments = measure._segment_tag_block(exact_block)
        assert [t for s in exact_segments for t in s] == exact_block, exact_segments
        assert len(exact_segments) == 2, exact_segments
        for segment in exact_segments:
            assert len({k for k, _ in segment}) == len(segment), segment[:3]
        assert {"White", "Black", "Result"} <= {
            k for k, _ in exact_segments[-1]
        }, exact_segments[-1]
        # parse_pgn на том же объёме завершается и находит movetext:
        # все теги уникальны, поэтому ровно одна игра, а не фантомы.
        big_pgn = root / "r21_big_tags.pgn"
        big_pgn.write_text(
            "".join(f'[K{i} "v"]\n' for i in range(20000))
            + '[White "A"]\n[Black "B"]\n[Result "1-0"]\n1. e2e4 e7e5 1-0\n',
            encoding="utf-8",
        )
        parse_start = time.perf_counter()
        big_games = measure.parse_pgn(big_pgn)
        assert time.perf_counter() - parse_start < 5.0
        assert len(big_games) == 1, len(big_games)
        assert big_games[-1]["movetext_result"] == "1-0", big_games[-1:]
        assert big_games[-1]["plies"] == 2, big_games[-1]
        assert len(big_games[-1]["tags"]) == 20003, len(big_games[-1]["tags"])
        # Валидная шапка из 129 уникальных тегов: White/Black/Result/
        # Termination + 125 расширений (Round и Ext0..Ext123). Раньше
        # такая шапка резалась на фантомные фрагменты.
        def game_129(white: str, black: str, result: str) -> str:
            extensions = ['[Round "1"]'] + [
                f'[Ext{i} "v{i}"]' for i in range(124)
            ]
            assert len(extensions) == 125
            lines = [
                f'[White "{white}"]',
                f'[Black "{black}"]',
                f'[Result "{result}"]',
                '[Termination "normal"]',
                *extensions,
                "",
                f"1. e2e4 e7e5 {result}",
                "",
            ]
            return "\n".join(lines)

        single_129 = root / "r22_tags129_single.pgn"
        single_129.write_text(game_129("A", "B", "1-0"), encoding="utf-8")
        games_129 = measure.parse_pgn(single_129)
        assert len(games_129) == 1, len(games_129)
        assert games_129[0]["plies"] == 2 and games_129[0]["move_count"] == 2, games_129[0]
        assert games_129[0]["white"] == "A" and games_129[0]["black"] == "B", games_129[0]
        assert len(games_129[0]["tags"]) == 129, len(games_129[0]["tags"])
        assert games_129[0]["movetext_result"] == "1-0", games_129[0]
        pair_129 = root / "r22_tags129_pair.pgn"
        pair_129.write_text(
            game_129("A", "B", "1-0") + game_129("B", "A", "0-1"),
            encoding="utf-8",
        )
        assert len(measure.parse_pgn(pair_129)) == 2
        analysis_129 = measure.analyze_pgn(pair_129, "A", "B", expected_pairs=1)
        assert analysis_129["games"] == 2 and analysis_129["valid_pairs"] == 1, analysis_129
        assert analysis_129["validation"]["ok"], analysis_129["validation"]
        # Обычные DP-случаи: две завершённые шапки с хвостами и одна цепочка.
        header = [
            ("White", "A"), ("Black", "B"), ("Result", "1-0"), ("Termination", "normal"),
        ]
        two_headers = measure._segment_tag_block(header + header)
        assert len(two_headers) == 2 and all(len(s) == 4 for s in two_headers), two_headers
        one_header = measure._segment_tag_block(
            [("Event", "t")] + header + [("Round", "1")]
        )
        assert len(one_header) == 1, one_header


def test_r22_measure_1() -> None:
    calib_profile = measure.resolve_profile("calibration")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        a_spec, b_spec = engine_pair()

        # --- measure.run_measurement: fastchess X_OK до out_dir/манифеста ---
        nonexec_fastchess = root / "r22-fastchess-nonexec"
        nonexec_fastchess.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        nonexec_fastchess.chmod(0o644)
        out_dir = root / "r22_out_nonexec"
        try:
            measure.run_measurement(
                a=a_spec, b=b_spec, profile_name="calibration",
                profile=calib_profile, mode="fixed", pairs=1, max_pairs=None,
                sprt=None, fastchess=nonexec_fastchess, out_dir=out_dir,
                srand_override=None, quiet=True,
            )
        except PermissionError as exc:
            assert "не исполняемый" in str(exc), exc
        else:
            raise AssertionError("неисполняемый fastchess должен давать PermissionError")
        assert not out_dir.exists(), out_dir

        out_dir = root / "r22_out_missing_fastchess"
        try:
            measure.run_measurement(
                a=a_spec, b=b_spec, profile_name="calibration",
                profile=calib_profile, mode="fixed", pairs=1, max_pairs=None,
                sprt=None, fastchess=root / "r22-no-fastchess", out_dir=out_dir,
                srand_override=None, quiet=True,
            )
        except FileNotFoundError as exc:
            assert "не найден" in str(exc), exc
        else:
            raise AssertionError("отсутствующий fastchess должен давать FileNotFoundError")
        assert not out_dir.exists(), out_dir

        # Порядок в коде: непустой out_dir (FileExistsError) проверяется
        # раньше X_OK, поэтому с обоими нарушениями — FileExistsError,
        # а старый файл не тронут и манифест не создан.
        nonempty_out = root / "r22_out_nonempty"
        nonempty_out.mkdir()
        (nonempty_out / "old.txt").write_text("x", encoding="utf-8")
        try:
            measure.run_measurement(
                a=a_spec, b=b_spec, profile_name="calibration",
                profile=calib_profile, mode="fixed", pairs=1, max_pairs=None,
                sprt=None, fastchess=nonexec_fastchess, out_dir=nonempty_out,
                srand_override=None, quiet=True,
            )
        except FileExistsError as exc:
            assert "не пуст" in str(exc), exc
        else:
            raise AssertionError("непустой out_dir должен давать FileExistsError раньше X_OK")
        assert (nonempty_out / "old.txt").read_text(encoding="utf-8") == "x"
        assert not (nonempty_out / "manifest.json").exists(), list(nonempty_out.iterdir())


def test_r22_measure_2() -> None:
    calib_profile = measure.resolve_profile("calibration")
    sprt_params = {"elo0": 0.0, "elo1": 10.0, "alpha": 0.05, "beta": 0.05}

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        a_spec, b_spec = engine_pair()
        nonexec_fastchess = root / "r22-fastchess-nonexec"
        nonexec_fastchess.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        nonexec_fastchess.chmod(0o644)
        valid_out = root / "r22_tactics_num_valid"

        # --- measure: строгие типы pairs/max_pairs/srand_override ---
        dummy_fastchess = _fake_fastchess_script(root, "r22-dummy-fastchess", "", [])

        def expect_measure_value_error(tag: str, **overrides) -> str:
            kwargs = dict(
                a=a_spec, b=b_spec, profile_name="calibration",
                profile=calib_profile, mode="fixed", pairs=1, max_pairs=None,
                sprt=None, fastchess=dummy_fastchess, out_dir=root / f"r22_strict_{tag}",
                srand_override=None, quiet=True,
            )
            kwargs.update(overrides)
            try:
                measure.run_measurement(**kwargs)
            except TypeError as exc:
                raise AssertionError(f"{tag}: TypeError вместо ValueError: {exc}") from exc
            except ValueError as exc:
                assert not kwargs["out_dir"].exists(), (tag, kwargs["out_dir"])
                return str(exc)
            raise AssertionError(f"{tag}: ожидался ValueError")

        for i, bad_pairs in enumerate(("1", True, 1.0, 0, -1)):
            msg = expect_measure_value_error(f"pairs_{i}", pairs=bad_pairs)
            assert "--pairs" in msg, (bad_pairs, msg)
        for i, bad_max in enumerate(("10", True, 10.0, 0, -1)):
            msg = expect_measure_value_error(
                f"maxpairs_{i}", mode="sprt", pairs=None, max_pairs=bad_max,
                sprt=sprt_params,
            )
            assert "--max-pairs" in msg, (bad_max, msg)
        for i, bad_srand in enumerate(("1", True, 1.0, -1)):
            msg = expect_measure_value_error(f"srand_{i}", srand_override=bad_srand)
            assert "srand" in msg.lower(), (bad_srand, msg)
        # Валидные комбинации проходят строгую проверку и падают только
        # на X_OK ниже по порядку (неисполняемый fastchess): fixed с
        # max_pairs=None и sprt с целым max_pairs.
        for tag, overrides in (
            ("valid_fixed", dict(mode="fixed", pairs=1, max_pairs=None, sprt=None)),
            ("valid_sprt", dict(mode="sprt", pairs=None, max_pairs=10, sprt=sprt_params)),
        ):
            valid_out = root / f"r22_strict_{tag}"
            try:
                measure.run_measurement(
                    a=a_spec, b=b_spec, profile_name="calibration",
                    profile=calib_profile, fastchess=nonexec_fastchess,
                    out_dir=valid_out, srand_override=None, quiet=True, **overrides,
                )
            except PermissionError as exc:
                assert "не исполняемый" in str(exc), exc
            except ValueError as exc:
                raise AssertionError(f"{tag}: валидные параметры отвергнуты: {exc}") from exc
            else:
                raise AssertionError(f"{tag} должен дойти до проверки X_OK")
            assert not valid_out.exists(), valid_out


def test_r22_measure_3() -> None:
    calib_profile = measure.resolve_profile("calibration")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        a_spec, b_spec = engine_pair()

        # --- measure LOS: при нулевой дисперсии и score 0.5 легитимен
        # только "LOS: nan %"; конечный/inf/-inf LOS — подделка -> VOID ---
        wl_pgn = "".join(
            make_game(str(r), "A", "B", "1-0") + make_game(str(r), "B", "A", "1-0")
            for r in range(1, 6)
        )

        def noop_lines(los_line: str) -> list[str]:
            return [
                "Results of A vs B:",
                "Elo: -0.00 +/- 0.00, nElo: nan +/- nan",
                los_line,
                "Games: 10, Wins: 5, Losses: 5, Draws: 0, Points: 5.0 (50.00 %)",
                "Ptnml(0-2): [0, 0, 5, 0, 0], WL/DD Ratio: inf",
            ]

        def run_noop(tag: str, los_line: str) -> dict:
            fake = _fake_fastchess_script(root, f"r22-fake-{tag}", wl_pgn, noop_lines(los_line))
            return measure.run_measurement(
                a=a_spec, b=b_spec, profile_name="calibration",
                profile=calib_profile, mode="fixed", pairs=5, max_pairs=None,
                sprt=None, fastchess=fake, out_dir=root / f"r22_los_{tag}",
                srand_override=None, quiet=True,
            )

        legit_noop = run_noop("legit-nan", "LOS: nan %, DrawRatio: 100.00 %")
        assert legit_noop["ok"] and legit_noop["verdict"] == "INCONCLUSIVE", legit_noop["checks"]
        assert "fastchess_los_match" not in failed_names(legit_noop), legit_noop["checks"]
        assert "fastchess_los_points_valid" not in failed_names(legit_noop), legit_noop["checks"]
        for tag, los_line in (
            ("los-50", "LOS: 50.00 %, DrawRatio: 100.00 %"),
            ("los-4999", "LOS: 49.99 %, DrawRatio: 100.00 %"),
            ("los-inf", "LOS: inf %, DrawRatio: 100.00 %"),
            ("los-neginf", "LOS: -inf %, DrawRatio: 100.00 %"),
        ):
            forged = run_noop(tag, los_line)
            assert forged["verdict"] == "VOID" and not forged["ok"], (tag, forged["checks"])
            assert {"fastchess_los_match", "fastchess_los_points_valid"} <= failed_names(forged), (
                tag, forged["checks"],
            )


def test_r23_measure_1() -> None:
    import random
    import time

    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp)
        # --- measure._segment_tag_block: большие блоки без капа длины ---
        glued: list[tuple[str, str]] = []
        for h in range(8):
            glued.append(("White", f"A{h}"))
            glued.append(("Black", f"B{h}"))
            glued.append(("Result", "1-0"))
            glued.append(("Termination", "normal"))
            glued += [(f"K{i}", "v") for i in range(296)]
        assert len(glued) == 2400
        seg_start = time.perf_counter()
        glued_segments = measure._segment_tag_block(glued)
        assert time.perf_counter() - seg_start < 5.0
        assert len(glued_segments) == 8, [len(s) for s in glued_segments]
        assert [len(s) for s in glued_segments] == [300] * 8
        assert [t for s in glued_segments for t in s] == glued
        for h, segment in enumerate(glued_segments):
            assert segment[:2] == [("White", f"A{h}"), ("Black", f"B{h}")], segment[:2]
            assert len({k for k, _ in segment}) == len(segment)

        unique129 = [(f"K{i}", "v") for i in range(129)]
        assert measure._segment_tag_block(unique129) == [unique129]

        big_unique = [(f"K{i}", "v") for i in range(40000)]
        seg_start = time.perf_counter()
        big_segments = measure._segment_tag_block(big_unique)
        assert time.perf_counter() - seg_start < 5.0
        assert big_segments == [big_unique]

        mixed: list[tuple[str, str]] = []
        for h in range(20):
            mixed.append(("White", f"A{h}"))
            mixed.append(("Black", f"B{h}"))
            mixed.append(("Result", "1-0"))
            mixed.append(("Termination", "normal"))
            mixed += [(f"K{i}", "v") for i in range(146)]
        assert len(mixed) == 3000
        seg_start = time.perf_counter()
        mixed_segments = measure._segment_tag_block(mixed)
        assert time.perf_counter() - seg_start < 5.0
        assert [t for s in mixed_segments for t in s] == mixed
        assert len(mixed_segments) == 20, [len(s) for s in mixed_segments]
        for segment in mixed_segments:
            assert len({k for k, _ in segment}) == len(segment)

        # Независимый брутфорс-эталон для малых блоков: перебор всех
        # разбиений без повторов ключа, score как в docstring DP
        # (complete, -segments, boundary), NULL-я граница не судит тай-брейк.
        _start_tags = measure._START_TAGS
        _leading_tags = measure._LEADING_TAGS
        _tail_tags = measure._TAIL_TAGS

        def partition_score(segments: list[list[tuple[str, str]]]) -> tuple[int, int, int]:
            complete = sum(
                1 for s in segments if {"White", "Black", "Result"} <= {k for k, _ in s}
            )
            boundary = 0
            for prev, nxt in zip(segments, segments[1:], strict=False):
                prev_tail = any(k in _tail_tags for k, _ in prev)
                first = nxt[0][0]
                if first in _start_tags:
                    boundary += 2 if prev_tail else 1
                elif first in _leading_tags:
                    boundary += 1
                elif first in _tail_tags:
                    boundary += -1
            return (complete, -len(segments), boundary)

        def brute_best(block: list[tuple[str, str]]) -> tuple[int, int, int]:
            def rec(i: int, acc: list[list[tuple[str, str]]]):
                if i == len(block):
                    yield [list(s) for s in acc]
                    return
                seen: set[str] = set()
                for j in range(i, len(block)):
                    key = block[j][0]
                    if key in seen:
                        break
                    seen.add(key)
                    acc.append(block[i : j + 1])
                    yield from rec(j + 1, acc)
                    acc.pop()

            return max(partition_score(p) for p in rec(0, []))

        rng = random.Random(23)
        pool = ["White", "Black", "Result", "Termination", "Event", "FEN", "Round", "TimeControl", "K1", "K2"]
        for _ in range(200):
            block = [(rng.choice(pool), "v") for _ in range(rng.randrange(0, 12))]
            got = measure._segment_tag_block(block)
            assert [t for s in got for t in s] == block, block
            for segment in got:
                assert len({k for k, _ in segment}) == len(segment), segment
            if block:
                assert partition_score(got) == brute_best(block), (block, got)


def test_r23_measure_2() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp)
        # --- measure derived-поля: parse-only ---
        junk_draw = measure.parse_fastchess_summary("LOS: 50.00 %, DrawRatio: junk %\n")
        assert junk_draw.get("draw_ratio") is None, junk_draw
        assert "draw_ratio" in (junk_draw.get("invalid_fields") or []), junk_draw

        junk_pairs = measure.parse_fastchess_summary(
            "LOS: 50.00 %, DrawRatio: 10.00 %, PairsRatio: junk\n"
        )
        assert junk_pairs.get("pairs_ratio") is None, junk_pairs
        assert "pairs_ratio" in (junk_pairs.get("invalid_fields") or []), junk_pairs

        legit_pairs = measure.parse_fastchess_summary(
            "LOS: 50.00 %, DrawRatio: 10.00 %, PairsRatio: 3.50\n"
        )
        assert legit_pairs["pairs_ratio"] == 3.5, legit_pairs
        assert not legit_pairs.get("invalid_fields"), legit_pairs
        inf_pairs = measure.parse_fastchess_summary(
            "LOS: 50.00 %, DrawRatio: 10.00 %, PairsRatio: inf\n"
        )
        assert inf_pairs.get("pairs_ratio") is None, inf_pairs
        assert (inf_pairs.get("nonfinite_tokens") or {}).get("pairs_ratio") == "inf", inf_pairs
        assert not inf_pairs.get("invalid_fields"), inf_pairs
        nan_pairs = measure.parse_fastchess_summary(
            "LOS: 50.00 %, DrawRatio: 10.00 %, PairsRatio: nan\n"
        )
        assert nan_pairs.get("pairs_ratio") is None, nan_pairs
        assert (nan_pairs.get("nonfinite_tokens") or {}).get("pairs_ratio") == "nan", nan_pairs

        junk_pct = measure.parse_fastchess_summary(
            "Games: 2, Wins: 1, Losses: 1, Draws: 0, Points: 1.0 (junk %)\n"
        )
        assert junk_pct.get("points_percent") is None, junk_pct
        assert "points_percent" in (junk_pct.get("invalid_fields") or []), junk_pct
        ok_pct = measure.parse_fastchess_summary(
            "Games: 2, Wins: 1, Losses: 1, Draws: 0, Points: 1.0 (50.00 %)\n"
        )
        assert ok_pct["points_percent"] == 50.0, ok_pct

        junk_wldd = measure.parse_fastchess_summary(
            "Ptnml(0-2): [0, 0, 1, 0, 0], WL/DD Ratio: junk\n"
        )
        assert junk_wldd.get("wl_dd_ratio") is None, junk_wldd
        assert "wl_dd_ratio" in (junk_wldd.get("invalid_fields") or []), junk_wldd

        junk_llr_frac = measure.parse_fastchess_summary(
            "LLR: 1.00 (junk%) (-2.94, 2.94) [0.00, 10.00]\n"
        )
        assert junk_llr_frac.get("llr_fraction") is None, junk_llr_frac
        assert "llr_fraction" in (junk_llr_frac.get("invalid_fields") or []), junk_llr_frac
        ok_llr_frac = measure.parse_fastchess_summary(
            "LLR: 1.00 (34.0%) (-2.94, 2.94) [0.00, 10.00]\n"
        )
        assert ok_llr_frac["llr_fraction"] == 34.0, ok_llr_frac
        assert not ok_llr_frac.get("invalid_fields"), ok_llr_frac


def test_r23_measure_3() -> None:
    import re

    penta65 = measure.penta_stats({"LL": 0, "LD": 0, "WL": 7, "DD": 0, "WD": 0, "WW": 3})

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- measure derived-поля: forged -> VOID (не исключение) ---
        base_lines = _p65_log_lines(penta65)

        def expect_void(tag: str, lines: list, failed_part: str, *, mode: str = "fixed", pgn_text: str | None = None, pairs: int = 10) -> dict:
            result = run_log_case(root, tag, lines, mode=mode, pgn_text=pgn_text, pairs=pairs)
            assert result["verdict"] == "VOID" and not result["ok"], (tag, result["checks"])
            assert failed_part in failed_names(result), (tag, result["checks"])
            return result

        # Легитимный синтетический лог с PairsRatio=inf (3/0) проходит.
        legit_inf = run_log_case(
            root, "pairs-inf-ok", mutate(base_lines, "DrawRatio: 70.00 %", "DrawRatio: 70.00 %, PairsRatio: inf"), mode="fixed"
        )
        assert legit_inf["ok"] and legit_inf["verdict"] == "A_HIGHER", legit_inf["checks"]
        assert "fastchess_pairs_ratio_match" not in failed_names(legit_inf), legit_inf["checks"]

        expect_void(
            "draw-wrong",
            mutate(base_lines, "DrawRatio: 70.00 %", "DrawRatio: 99.99 %"),
            "fastchess_draw_ratio_match",
        )
        draw_junk = expect_void(
            "draw-junk",
            mutate(base_lines, "DrawRatio: 70.00 %", "DrawRatio: junk %"),
            "fastchess_draw_ratio_match",
        )
        assert "draw_ratio" in (draw_junk["fastchess_summary"].get("invalid_fields") or []), draw_junk["fastchess_summary"]
        assert "fastchess_invalid_fields" in failed_names(draw_junk), draw_junk["checks"]

        expect_void(
            "pairs-wrong",
            mutate(base_lines, "DrawRatio: 70.00 %", "DrawRatio: 70.00 %, PairsRatio: 9.99"),
            "fastchess_pairs_ratio_match",
        )

        expect_void(
            "points-pct-wrong",
            mutate(base_lines, "Points: 13.0 (65.00 %)", "Points: 13.0 (0.00 %)"),
            "fastchess_points_percent_match",
        )
        points_junk = expect_void(
            "points-pct-junk",
            mutate(base_lines, "Points: 13.0 (65.00 %)", "Points: 13.0 (junk %)"),
            "fastchess_points_percent_match",
        )
        assert "points_percent" in (points_junk["fastchess_summary"].get("invalid_fields") or []), points_junk["fastchess_summary"]

        expect_void(
            "wldd-wrong",
            mutate(base_lines, "WL/DD Ratio: inf", "WL/DD Ratio: 12345.67"),
            "fastchess_wl_dd_ratio_match",
        )
        wldd_junk = expect_void(
            "wldd-junk",
            mutate(base_lines, "WL/DD Ratio: inf", "WL/DD Ratio: junk"),
            "fastchess_wl_dd_ratio_match",
        )
        assert "wl_dd_ratio" in (wldd_junk["fastchess_summary"].get("invalid_fields") or []), wldd_junk["fastchess_summary"]

        sprt_lines = _p65_log_lines(penta65, include_llr=True)
        sprt_ok = run_log_case(root, "sprt-ok-r23", sprt_lines, mode="sprt")
        assert sprt_ok["ok"] and sprt_ok["verdict"] == "CAP_INCONCLUSIVE", sprt_ok["checks"]

        def mutate_llr_frac(lines: list, new_frac: str) -> list:
            out = []
            for line in lines:
                if line.startswith("LLR:"):
                    replaced = re.sub(r"\([\d.]+%\)", f"({new_frac}%)", line, count=1)
                    assert replaced != line, (line, new_frac)
                    out.append(replaced)
                else:
                    out.append(line)
            return out

        expect_void(
            "llr-frac-wrong",
            mutate_llr_frac(sprt_lines, "99.9"),
            "fastchess_llr_fraction_match",
            mode="sprt",
        )
        llr_junk = expect_void(
            "llr-frac-junk",
            mutate_llr_frac(sprt_lines, "junk"),
            "fastchess_llr_fraction_match",
            mode="sprt",
        )
        assert "llr_fraction" in (llr_junk["fastchess_summary"].get("invalid_fields") or []), llr_junk["fastchess_summary"]

        # Легитимный PairsRatio=nan: noop WL×5, (WW+WD)=0 и (LD+LL)=0.
        wl_pgn_noop = "".join(
            make_game(str(r), "A", "B", "1-0") + make_game(str(r), "B", "A", "1-0")
            for r in range(1, 6)
        )
        noop_nan_pairs = run_log_case(
            root,
            "noop-pairs-nan",
            [
                "Results of A vs B:",
                "Elo: -0.00 +/- 0.00, nElo: nan +/- nan",
                "LOS: nan %, DrawRatio: 100.00 %, PairsRatio: nan",
                "Games: 10, Wins: 5, Losses: 5, Draws: 0, Points: 5.0 (50.00 %)",
                "Ptnml(0-2): [0, 0, 5, 0, 0], WL/DD Ratio: inf",
            ],
            mode="fixed",
            pgn_text=wl_pgn_noop,
            pairs=5,
        )
        assert noop_nan_pairs["ok"] and noop_nan_pairs["verdict"] == "INCONCLUSIVE", noop_nan_pairs["checks"]
        assert "fastchess_pairs_ratio_match" not in failed_names(noop_nan_pairs), noop_nan_pairs["checks"]

        # Пример из задания: Points 2.0 при Games=2 с чужим процентом.
        ww_pgn = make_game("1", "A", "B", "1-0") + make_game("1", "B", "A", "0-1")
        ww_lines = [
            "Results of A vs B:",
            "Elo: inf +/- nan, nElo: inf +/- nan",
            "LOS: 100.00 %, DrawRatio: 0.00 %",
            "Games: 2, Wins: 2, Losses: 0, Draws: 0, Points: 2.0 (0.00 %)",
            "Ptnml(0-2): [0, 0, 0, 0, 1], WL/DD Ratio: nan",
        ]
        expect_void("ww-points-pct", ww_lines, "fastchess_points_percent_match", pgn_text=ww_pgn, pairs=1)


def test_r23_measure_4() -> None:
    calib_profile = measure.resolve_profile("calibration")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- measure SPRT strict: ValueError (не TypeError) до out_dir ---
        dummy_fastchess = _fake_fastchess_script(root, "r23-dummy-fastchess", "", [])
        a_spec = measure.EngineSpec(name="A", cmd="./a")
        b_spec = measure.EngineSpec(name="B", cmd="./b")

        def expect_measure_value_error(tag: str, **overrides) -> str:
            kwargs = dict(
                a=a_spec, b=b_spec, profile_name="calibration", profile=calib_profile,
                mode="sprt", pairs=None, max_pairs=10,
                sprt={"elo0": 0.0, "elo1": 10.0, "alpha": 0.05, "beta": 0.05},
                fastchess=dummy_fastchess, out_dir=root / f"r23_strict_{tag}",
                srand_override=None, quiet=True,
            )
            kwargs.update(overrides)
            try:
                measure.run_measurement(**kwargs)
            except TypeError as exc:
                raise AssertionError(f"{tag}: TypeError вместо ValueError: {exc}") from exc
            except ValueError as exc:
                assert not kwargs["out_dir"].exists(), (tag, kwargs["out_dir"])
                return str(exc)
            raise AssertionError(f"{tag}: ожидался ValueError")

        good_sprt = {"elo0": 0, "elo1": 10, "alpha": 0.05, "beta": 0.05}
        normalized = measure._normalize_sprt_params(good_sprt)
        assert normalized == {"elo0": 0.0, "elo1": 10.0, "alpha": 0.05, "beta": 0.05}, normalized
        bad_sprt_cases = [
            dict(good_sprt, elo0=True),
            dict(good_sprt, elo1=False),
            dict(good_sprt, alpha=None),
            dict(good_sprt, beta=[0.05]),
            dict(good_sprt, elo0="0"),
            dict(good_sprt, elo1=float("nan")),
            dict(good_sprt, alpha=float("inf")),
            dict(good_sprt, beta=float("-inf")),
            dict(good_sprt, alpha=0),
            dict(good_sprt, alpha=-0.1),
            dict(good_sprt, beta=1),
            dict(good_sprt, beta=1.5),
            dict(good_sprt, alpha=0.6, beta=0.5),
            {"elo0": 0, "elo1": 10, "alpha": 0.05},
            None,
        ]
        for i, bad_sprt in enumerate(bad_sprt_cases):
            expect_measure_value_error(f"sprt_{i}", sprt=bad_sprt)


def test_r23_measure_5() -> None:
    calib_profile = measure.resolve_profile("calibration")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        dummy_fastchess = _fake_fastchess_script(root, "r23-dummy-fastchess", "", [])
        a_spec = measure.EngineSpec(name="A", cmd="./a")
        b_spec = measure.EngineSpec(name="B", cmd="./b")
        def expect_measure_value_error(tag: str, **overrides) -> str:
            kwargs = dict(
                a=a_spec, b=b_spec, profile_name="calibration", profile=calib_profile,
                mode="sprt", pairs=None, max_pairs=10,
                sprt={"elo0": 0.0, "elo1": 10.0, "alpha": 0.05, "beta": 0.05},
                fastchess=dummy_fastchess, out_dir=root / f"r23_strict_{tag}",
                srand_override=None, quiet=True,
            )
            kwargs.update(overrides)
            try:
                measure.run_measurement(**kwargs)
            except TypeError as exc:
                raise AssertionError(f"{tag}: TypeError вместо ValueError: {exc}") from exc
            except ValueError as exc:
                assert not kwargs["out_dir"].exists(), (tag, kwargs["out_dir"])
                return str(exc)
            raise AssertionError(f"{tag}: ожидался ValueError")

        # --- validate_engine_name / validate_engine_spec ---
        for bad_name in ("x\ud800y", "y\udcff", "\ud800"):
            try:
                measure.validate_engine_name(bad_name)
            except ValueError as exc:
                assert "UTF-8" in str(exc), exc
            else:
                raise AssertionError(f"lone surrogate {bad_name!r} должен отвергаться")
        for ok_name in ("Движок", "Pike-2", "a b"):
            assert measure.validate_engine_name(ok_name) == ok_name
        try:
            measure.validate_engine_name("🚀")
        except ValueError as exc:
            raise AssertionError(f"эмодзи в имени не должен отвергаться: {exc}") from exc

        bad_specs = [
            measure.EngineSpec(name="A", cmd=None),
            measure.EngineSpec(name="A", cmd=""),
            measure.EngineSpec(name="A", cmd=123),
            measure.EngineSpec(name="A", cmd=True),
            measure.EngineSpec(name="A", cmd="./a", args=None),
            measure.EngineSpec(name="A", cmd="./a", args=123),
            measure.EngineSpec(name="A", cmd="./a", opts="option.Hash=16"),
            measure.EngineSpec(name="A", cmd="./a", opts=[123]),
            measure.EngineSpec(name="A", cmd="./a", opts=None),
            measure.EngineSpec(name="A", cmd="x\ud800y"),
            measure.EngineSpec(name="x\ud800y", cmd="./a"),
        ]
        for i, bad_spec in enumerate(bad_specs):
            try:
                measure.validate_engine_spec(bad_spec)
            except ValueError:
                pass
            except Exception as exc:
                raise AssertionError(f"spec {i}: {type(exc).__name__} вместо ValueError: {exc}") from exc
            else:
                raise AssertionError(f"битый EngineSpec {i} должен отвергаться: {bad_spec!r}")
        for ok_spec in (
            measure.EngineSpec(name="A", cmd="./a"),
            measure.EngineSpec(name="A", cmd=Path("./a")),
            measure.EngineSpec(name="A", cmd="./a", args="", opts=["option.Hash=16"]),
            measure.EngineSpec(name="Движок", cmd="./a", args="--flag", opts=()),
        ):
            assert measure.validate_engine_spec(ok_spec) is ok_spec

        # Через run_measurement: битый a/b spec — ValueError до out_dir.
        expect_measure_value_error(
            "spec_a_cmd_none", mode="fixed", pairs=1, max_pairs=None, sprt=None,
            a=measure.EngineSpec(name="A", cmd=None),
        )
        expect_measure_value_error(
            "spec_b_opts_bad", mode="fixed", pairs=1, max_pairs=None, sprt=None,
            b=measure.EngineSpec(name="B", cmd="./b", opts=[123]),
        )
        expect_measure_value_error(
            "name_surrogate", mode="fixed", pairs=1, max_pairs=None, sprt=None,
            a=measure.EngineSpec(name="x\ud800y", cmd="./a"),
        )


def test_r24_measure_1() -> None:
    penta65 = measure.penta_stats({"LL": 0, "LD": 0, "WL": 7, "DD": 0, "WD": 0, "WW": 3})

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- 1. measure LLR fraction: легитимные округления и подделки ---
        legit_llr_cases = [
            ("LLR: 2.63 (89.2%) (-2.94, 2.94) [0.00, 10.00]", "2.63", "89.2"),
            ("LLR: -2.95 (-100.1%) (-2.94, 2.94) [0.00, 10.00]", "-2.95", "-100.1"),
            ("LLR: -0.18 (-6.0%) (-2.94, 2.94) [0.00, 10.00]", "-0.18", "-6.0"),
        ]
        for line, llr_token, frac_token in legit_llr_cases:
            summary = measure.parse_fastchess_summary(line + "\n")
            assert fraction_ok(summary) is True, (line, summary)
            assert not summary.get("invalid_fields"), summary
            raw = summary["raw_tokens"]
            assert raw["llr"] == llr_token, raw
            assert raw["llr_fraction"] == frac_token, raw
            assert raw["llr_lower"] == "-2.94" and raw["llr_upper"] == "2.94", raw

        forged_frac_lines = [
            "LLR: 0.28 (50.0%) (-2.94, 2.94) [0.00, 10.00]",
            "LLR: 2.63 (89.9%) (-2.94, 2.94) [0.00, 10.00]",
            "LLR: -2.95 (100.1%) (-2.94, 2.94) [0.00, 10.00]",
            "LLR: 0.28 (-9.6%) (-2.94, 2.94) [0.00, 10.00]",
        ]
        for line in forged_frac_lines:
            summary = measure.parse_fastchess_summary(line + "\n")
            assert fraction_ok(summary) is False, (line, summary)

        # Через run_measurement на p65 (свой LLR 0.28, граница 2.94 -> ~9.5%):
        sprt_base = _p65_log_lines(penta65, include_llr=True)
        legit_96 = run_log_case(
            root,
            "llr-frac-96-ok",
            _p65_log_lines(
                penta65,
                include_llr=True,
                llr_line_override="LLR: 0.28 (9.6%) (-2.94, 2.94) [0.00, 10.00]",
            ),
        )
        assert legit_96["ok"] and legit_96["verdict"] == "CAP_INCONCLUSIVE", legit_96["checks"]
        assert "fastchess_llr_fraction_match" not in failed_names(legit_96), legit_96["checks"]
        assert legit_96["fastchess_summary"]["raw_tokens"]["llr_fraction"] == "9.6"

        for tag, llr_line in (
            ("frac50", "LLR: 0.28 (50.0%) (-2.94, 2.94) [0.00, 10.00]"),
            ("frac899", "LLR: 2.63 (89.9%) (-2.94, 2.94) [0.00, 10.00]"),
            ("fracsign", "LLR: -2.95 (100.1%) (-2.94, 2.94) [0.00, 10.00]"),
            ("fracnegsign", "LLR: 0.28 (-9.6%) (-2.94, 2.94) [0.00, 10.00]"),
        ):
            forged = run_log_case(
                root,
                tag,
                _p65_log_lines(penta65, include_llr=True, llr_line_override=llr_line),
            )
            assert forged["verdict"] == "VOID" and not forged["ok"], (tag, forged["checks"])
            assert "fastchess_llr_fraction_match" in failed_names(forged), (tag, forged["checks"])
        assert sprt_base[-1].startswith("LLR:")

        # Nonfinite LLR/границы: без падения и без ложного failed по fraction.
        nonfinite = measure.parse_fastchess_summary(
            "LLR: inf (nan%) (nan, inf) [0.00, 10.00]\n"
        )
        assert nonfinite["llr"] is None and nonfinite["llr_fraction"] is None, nonfinite
        assert nonfinite["raw_tokens"] == {
            "llr": "inf",
            "llr_fraction": "nan",
            "llr_lower": "nan",
            "llr_upper": "inf",
        }, nonfinite
        assert measure._llr_fraction_allowed_range(
            float("inf"), "inf", float("nan"), "nan", float("inf"), "inf"
        ) is None
        assert measure._llr_fraction_allowed_range(
            float("nan"), "nan", -2.94, "-2.94", 2.94, "2.94"
        ) is None
        nan_summary = measure.parse_fastchess_summary(
            "LLR: nan (inf%) (-2.94, 2.94) [0.00, 10.00]\n"
        )
        assert nan_summary["llr"] is None, nan_summary
        nonfinite_run = run_log_case(
            root,
            "llr-nonfinite",
            _p65_log_lines(
                penta65,
                include_llr=True,
                llr_line_override="LLR: inf (nan%) (nan, inf) [0.00, 10.00]",
            ),
        )
        assert nonfinite_run["verdict"] == "VOID", nonfinite_run["checks"]
        assert "fastchess_llr_fraction_match" not in failed_names(nonfinite_run), nonfinite_run["checks"]

        # ULP по фактическому токену: 1.0/-2.9/2.9 дают шаги 0.1, а не 0.01.
        coarse = measure.parse_fastchess_summary(
            "LLR: 1.0 (50%) (-2.9, 2.9) [0.0, 10.0]\n"
        )
        assert coarse["raw_tokens"] == {
            "llr": "1.0",
            "llr_fraction": "50",
            "llr_lower": "-2.9",
            "llr_upper": "2.9",
        }, coarse
        assert measure._decimal_ulp("1.0") == 0.1
        assert measure._decimal_ulp("-2.9") == 0.1
        assert measure._decimal_ulp("50") == 1.0
        coarse_allowed = measure._llr_fraction_allowed_range(
            coarse["llr"], "1.0", coarse["llr_lower"], "-2.9", coarse["llr_upper"], "2.9"
        )
        assert coarse_allowed is not None, coarse
        assert coarse_allowed[0] < 34.0 < coarse_allowed[1], coarse_allowed
        assert coarse_allowed[1] - coarse_allowed[0] > 4.0, coarse_allowed
        assert fraction_ok(coarse) is False, coarse
        coarse_ok = measure.parse_fastchess_summary(
            "LLR: 1.0 (34%) (-2.9, 2.9) [0.0, 10.0]\n"
        )
        assert fraction_ok(coarse_ok) is True, coarse_ok


def test_r24_measure_2() -> None:
    calib_profile = measure.resolve_profile("calibration")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        dummy_fastchess = _fake_fastchess_script(root, "r24-dummy-fastchess", "", [])

        # --- 2. measure SPRT Overflow: huge int -> ValueError до out_dir ---
        huge_int = 10**400
        good_sprt = {"elo0": 0, "elo1": 10, "alpha": 0.05, "beta": 0.05}
        for key in ("elo0", "elo1"):
            for huge_value in (huge_int, -huge_int):
                bad_sprt = dict(good_sprt, **{key: huge_value})
                try:
                    measure._normalize_sprt_params(bad_sprt)
                except OverflowError as exc:
                    raise AssertionError(f"{key}={huge_value}: OverflowError вместо ValueError") from exc
                except TypeError as exc:
                    raise AssertionError(f"{key}={huge_value}: TypeError вместо ValueError") from exc
                except ValueError:
                    pass
                else:
                    raise AssertionError(f"{key}={huge_value} должен отвергаться")
        for key in ("alpha", "beta"):
            bad_sprt = dict(good_sprt, **{key: huge_int})
            try:
                measure._normalize_sprt_params(bad_sprt)
            except (OverflowError, TypeError) as exc:
                raise AssertionError(f"{key}=huge: {type(exc).__name__} вместо ValueError") from exc
            except ValueError:
                pass
            else:
                raise AssertionError(f"{key}=huge должен отвергаться")

        def expect_measure_value_error(tag: str, **overrides) -> str:
            kwargs = dict(
                a=measure.EngineSpec(name="A", cmd="./a"),
                b=measure.EngineSpec(name="B", cmd="./b"),
                profile_name="calibration",
                profile=calib_profile,
                mode="sprt",
                pairs=None,
                max_pairs=10,
                sprt={"elo0": 0.0, "elo1": 10.0, "alpha": 0.05, "beta": 0.05},
                fastchess=dummy_fastchess,
                out_dir=root / f"r24_strict_{tag}",
                srand_override=None,
                quiet=True,
            )
            kwargs.update(overrides)
            try:
                measure.run_measurement(**kwargs)
            except (OverflowError, TypeError) as exc:
                raise AssertionError(f"{tag}: {type(exc).__name__} вместо ValueError: {exc}") from exc
            except ValueError as exc:
                assert not kwargs["out_dir"].exists(), (tag, kwargs["out_dir"])
                return str(exc)
            raise AssertionError(f"{tag}: ожидался ValueError")

        expect_measure_value_error("sprt_huge_elo0", sprt=dict(good_sprt, elo0=huge_int))
        expect_measure_value_error("sprt_huge_elo1", sprt=dict(good_sprt, elo1=-huge_int))
        expect_measure_value_error("sprt_huge_alpha", sprt=dict(good_sprt, alpha=huge_int))
        expect_measure_value_error("sprt_huge_beta", sprt=dict(good_sprt, beta=huge_int))


def test_r25_measure_1() -> None:
    penta65 = measure.penta_stats({"LL": 0, "LD": 0, "WL": 7, "DD": 0, "WD": 0, "WW": 3})

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- 1. measure LLR: знаковый ноль по сырому токену ---
        # Фактические интервалы: -0.00 -> [-0.1704, 0], 0.00 -> [0, 0.1704]
        # (плюс полшага 0.05 на печать процента), поэтому -0.1%/+0.1% на
        # своей ветви проходят, а противоположный знак — нет.
        for line in (
            "LLR: -0.00 (+0.1%) (-2.94, 2.94) [0.00, 10.00]",
            "LLR: 0.00 (-0.1%) (-2.94, 2.94) [0.00, 10.00]",
        ):
            assert fraction_ok(measure.parse_fastchess_summary(line + "\n")) is False, line
        for line in (
            "LLR: -0.00 (-0.1%) (-2.94, 2.94) [0.00, 10.00]",
            "LLR: -0.00 (-0.0%) (-2.94, 2.94) [0.00, 10.00]",
            "LLR: 0.00 (+0.1%) (-2.94, 2.94) [0.00, 10.00]",
            "LLR: 2.63 (89.2%) (-2.94, 2.94) [0.00, 10.00]",
            "LLR: -2.95 (-100.1%) (-2.94, 2.94) [0.00, 10.00]",
            "LLR: -0.18 (-6.0%) (-2.94, 2.94) [0.00, 10.00]",
        ):
            assert fraction_ok(measure.parse_fastchess_summary(line + "\n")) is True, line
        neg_range = measure._llr_fraction_allowed_range(-0.0, "-0.00", -2.94, "-2.94", 2.94, "2.94")
        pos_range = measure._llr_fraction_allowed_range(0.0, "0.00", -2.94, "-2.94", 2.94, "2.94")
        assert neg_range is not None and neg_range[1] <= 0.0, neg_range
        assert pos_range is not None and pos_range[0] >= 0.0, pos_range
        assert (
            measure._llr_fraction_allowed_range(
                float("inf"), "inf", float("nan"), "nan", float("inf"), "inf"
            )
            is None
        )

        for tag, llr_line in (
            ("llr-negzero-posfrac", "LLR: -0.00 (+0.1%) (-2.94, 2.94) [0.00, 10.00]"),
            ("llr-poszero-negfrac", "LLR: 0.00 (-0.1%) (-2.94, 2.94) [0.00, 10.00]"),
        ):
            forged = run_log_case(
                root,
                tag,
                _p65_log_lines(penta65, include_llr=True, llr_line_override=llr_line),
            )
            assert forged["verdict"] == "VOID" and not forged["ok"], (tag, forged["checks"])
            assert "fastchess_llr_fraction_match" in failed_names(forged), (tag, forged["checks"])

        # Обычный корректный fake fastchess по-прежнему работает.
        ok_fixed = run_log_case(root, "normal-ok", _p65_log_lines(penta65), mode="fixed")
        assert ok_fixed["ok"] and ok_fixed["verdict"] == "A_HIGHER", ok_fixed["checks"]


def test_r25_measure_2() -> None:
    import json
    import os

    calib_profile = measure.resolve_profile("calibration")
    is_root = hasattr(os, "geteuid") and os.geteuid() == 0

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- 3. execute-only fastchess (chmod 0111) ---
        xo = root / "r25_fastchess_xo"
        xo.write_text("#!/bin/sh\necho xo-fastchess 0\n", encoding="utf-8")
        xo.chmod(0o111)
        ident = measure.fastchess_identity(xo)  # без PermissionError
        assert ident["path"] == str(xo.resolve()), ident
        if not is_root:
            assert ident["sha256"] is None and ident["version"] is None, ident
        xo_out = root / "r25_out_xo"
        xo_result = measure.run_measurement(
            a=measure.EngineSpec(name="A", cmd="./a"),
            b=measure.EngineSpec(name="B", cmd="./b"),
            profile_name="calibration",
            profile=calib_profile,
            mode="fixed",
            pairs=1,
            max_pairs=None,
            sprt=None,
            fastchess=xo,
            out_dir=xo_out,
            srand_override=None,
            quiet=True,
        )
        assert (xo_out / "manifest.json").is_file(), list(xo_out.iterdir())
        assert (xo_out / "result.json").is_file(), list(xo_out.iterdir())
        assert (xo_out / "report.md").is_file(), list(xo_out.iterdir())
        assert xo_result["verdict"] == "VOID" and not xo_result["ok"], xo_result
        if not is_root:
            xo_manifest = json.loads((xo_out / "manifest.json").read_text(encoding="utf-8"))
            assert xo_manifest["fastchess"]["sha256"] is None, xo_manifest["fastchess"]


def test_r25_measure_3() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- 4. PGN BOM: двойной, склейка, внутри значения тега ---
        def parse_pgn_text(name: str, text: str) -> list:
            path = root / f"{name}.pgn"
            path.write_text(text, encoding="utf-8")
            return measure.parse_pgn(path)

        one_game = make_game("1", "A", "B", "1-0")
        two_game = make_game("1", "B", "A", "0-1")
        games = parse_pgn_text("r25_bom_double", "\ufeff\ufeff" + one_game)
        assert len(games) == 1 and games[0]["white"] == "A", games
        games = parse_pgn_text("r25_bom_glued", one_game + "\ufeff" + two_game)
        assert len(games) == 2, games
        assert games[1]["white"] == "B" and games[1]["black"] == "A", games
        glued_path = root / "r25_bom_glued.pgn"
        glued_analysis = measure.analyze_pgn(glued_path, "A", "B", expected_pairs=1)
        assert glued_analysis["validation"]["ok"], glued_analysis["validation"]
        games = parse_pgn_text("r25_bom_glued_double", one_game + "\ufeff\ufeff" + two_game)
        assert len(games) == 2, games
        inner = one_game.replace('[White "A"]', '[White "A\ufeffB"]')
        games = parse_pgn_text("r25_bom_inner", inner)
        assert len(games) == 1 and games[0]["white"] == "A\ufeffB", games


def test_r25_measure_4() -> None:
    import json
    import os

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- 5. относительная книга: argv/манифест несут resolved-путь ---
        rel_cwd = root / "relcwd"
        rel_cwd.mkdir()
        rel_book = rel_cwd / "book.pgn"
        rel_book.write_text('[Event "rel-book"]\n\n1. e2e4 e7e5 *\n', encoding="utf-8")
        rel_sha = measure.sha256_file(rel_book)
        rel_argv_log = root / "r25_rel_argv.txt"
        rel_fake = root / "r25_rel_fake_fastchess"
        rel_fake.write_text(
            "#!/bin/sh\n"
            'if [ "$1" = "--version" ]; then echo "fake-fastchess 0"; exit 0; fi\n'
            f"printf '%s\\n' \"$@\" > {rel_argv_log}\n"
            "exit 1\n",
            encoding="utf-8",
        )
        rel_fake.chmod(0o755)
        rel_profile = measure.resolve_profile("ab-10+0.1")
        rel_profile["book"]["path"] = "book.pgn"
        rel_profile["book"]["sha256"] = rel_sha
        rel_out = root / "r25_out_relbook"
        old_cwd = os.getcwd()
        try:
            os.chdir(rel_cwd)
            measure.run_measurement(
                a=measure.EngineSpec(name="A", cmd="./a"),
                b=measure.EngineSpec(name="B", cmd="./b"),
                profile_name="ab-10+0.1",
                profile=rel_profile,
                mode="fixed",
                pairs=1,
                max_pairs=None,
                sprt=None,
                fastchess=rel_fake,
                out_dir=rel_out,
                srand_override=None,
                quiet=True,
            )
        finally:
            os.chdir(old_cwd)
        resolved_rel = rel_book.resolve()
        rel_argv = rel_argv_log.read_text(encoding="utf-8").splitlines()
        assert f"file={resolved_rel}" in rel_argv, rel_argv
        rel_manifest = json.loads((rel_out / "manifest.json").read_text(encoding="utf-8"))
        assert rel_manifest["profile"]["book"]["path"] == str(resolved_rel), rel_manifest
        assert rel_manifest["book"]["path"] == str(resolved_rel), rel_manifest
        assert rel_manifest["book"]["actual_sha256"] == rel_sha, rel_manifest
        assert rel_manifest["book"]["actual_sha256"] == measure.sha256_file(resolved_rel), rel_manifest
        assert rel_profile["book"]["path"] == "book.pgn", rel_profile


def test_r26_measure_1() -> None:
    import argparse

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        dummy_fastchess = _fake_fastchess_script(root, "r26-dummy-fastchess", "", [])

        # --- 2. measure strict args CLI: parse_engine_cli/cmd_ab ---
        for prefix in ("a", "b"):
            for bad_args in (None, 0, False, [], 123):
                ns = argparse.Namespace(
                    **{
                        f"{prefix}_name": prefix.upper(),
                        f"{prefix}_cmd": "./eng",
                        f"{prefix}_args": bad_args,
                        f"{prefix}_opt": [],
                    }
                )
                try:
                    measure.parse_engine_cli(prefix, ns)
                except ValueError as exc:
                    assert f"--{prefix}-args" in str(exc), (prefix, bad_args, exc)
                else:
                    raise AssertionError(f"parse_engine_cli({prefix}_args={bad_args!r}) должен падать")
        # Отсутствующий атрибут, "" и строка — валидны.
        missing = measure.parse_engine_cli(
            "a", argparse.Namespace(a_name="A", a_cmd="./a")
        )
        assert missing.args == "" and missing.opts == [], missing
        for good_args in ("", "--x 1"):
            parsed = measure.parse_engine_cli(
                "a",
                argparse.Namespace(a_name="A", a_cmd="./a", a_args=good_args, a_opt=[]),
            )
            assert parsed.args == good_args, parsed
        parser = measure.build_parser()
        cli_ns = parser.parse_args(
            [
                "ab", "--a-cmd", "./a", "--a-name", "A", "--a-args", "",
                "--b-cmd", "./b", "--b-name", "B", "--b-args", "--x 1",
                "--mode", "fixed", "--pairs", "1",
            ]
        )
        assert measure.parse_engine_cli("a", cli_ns).args == "", cli_ns
        assert measure.parse_engine_cli("b", cli_ns).args == "--x 1", cli_ns
        # cmd_ab с битым a_args/b_args: ValueError до создания out_dir.
        for attr, bad_args, opt_name in (("a_args", None, "--a-args"), ("b_args", 123, "--b-args")):
            bad_out = root / f"r26_cli_bad_{attr}"
            ns = parser.parse_args(
                [
                    "ab", "--a-cmd", "./a", "--a-name", "A",
                    "--b-cmd", "./b", "--b-name", "B",
                    "--mode", "fixed", "--pairs", "1",
                    "--fastchess", str(dummy_fastchess),
                    "--out-dir", str(bad_out),
                ]
            )
            setattr(ns, attr, bad_args)
            try:
                measure.cmd_ab(ns)
            except ValueError as exc:
                assert opt_name in str(exc), exc
            else:
                raise AssertionError(f"cmd_ab с {attr}={bad_args!r} должен падать")
            assert not bad_out.exists(), bad_out


def test_r26_measure_2() -> None:
    penta65 = measure.penta_stats({"LL": 0, "LD": 0, "WL": 7, "DD": 0, "WD": 0, "WW": 3})

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- 3. LLR signed zero percent: parse/range + run_measurement ---
        for line in (
            "LLR: -0.00 (+0.0%) (-2.94, 2.94) [0.00, 10.00]",
            "LLR: 0.00 (-0.0%) (-2.94, 2.94) [0.00, 10.00]",
            "LLR: -0.00 (+0.1%) (-2.94, 2.94) [0.00, 10.00]",
            "LLR: 0.00 (-0.1%) (-2.94, 2.94) [0.00, 10.00]",
            "LLR: 0.28 (50.0%) (-2.94, 2.94) [0.00, 10.00]",
        ):
            assert fraction_ok(measure.parse_fastchess_summary(line + "\n")) is False, line
        for line in (
            "LLR: -0.00 (-0.0%) (-2.94, 2.94) [0.00, 10.00]",
            "LLR: 0.00 (+0.0%) (-2.94, 2.94) [0.00, 10.00]",
            "LLR: 0.00 (0.0%) (-2.94, 2.94) [0.00, 10.00]",
            "LLR: 2.63 (89.2%) (-2.94, 2.94) [0.00, 10.00]",
            "LLR: -2.95 (-100.1%) (-2.94, 2.94) [0.00, 10.00]",
            "LLR: -0.18 (-6.0%) (-2.94, 2.94) [0.00, 10.00]",
        ):
            assert fraction_ok(measure.parse_fastchess_summary(line + "\n")) is True, line
        neg_range = measure._llr_fraction_allowed_range(-0.0, "-0.00", -2.94, "-2.94", 2.94, "2.94")
        pos_range = measure._llr_fraction_allowed_range(0.0, "0.00", -2.94, "-2.94", 2.94, "2.94")
        assert neg_range is not None and neg_range[1] <= 0.0, neg_range
        assert pos_range is not None and pos_range[0] >= 0.0, pos_range
        for tag, llr_line in (
            ("llr-negzero-poszero", "LLR: -0.00 (+0.0%) (-2.94, 2.94) [0.00, 10.00]"),
            ("llr-poszero-negzero", "LLR: 0.00 (-0.0%) (-2.94, 2.94) [0.00, 10.00]"),
        ):
            forged = run_log_case(
                root,
                tag,
                _p65_log_lines(penta65, include_llr=True, llr_line_override=llr_line),
            )
            assert forged["verdict"] == "VOID" and not forged["ok"], (tag, forged["checks"])
            assert "fastchess_llr_fraction_match" in failed_names(forged), (tag, forged["checks"])


def test_r27_measure_1() -> None:
    import argparse
    import json
    import math
    import os

    calib_profile = measure.resolve_profile("calibration")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- 1. measure bytes PathLike ---
        bytes_spec = measure.EngineSpec(name="A", cmd=BytesPath(b"./engine"))
        assert measure.validate_engine_spec(bytes_spec) is bytes_spec
        identity = measure.engine_identity(bytes_spec)
        assert identity["cmd"] == "./engine" and isinstance(identity["cmd"], str), identity
        tokens = measure.build_engine_tokens(bytes_spec, calib_profile)
        assert tokens[1] == "cmd=./engine", tokens
        assert all(isinstance(t, str) for t in tokens), tokens
        argv = measure.build_fastchess_argv(
            BytesPath(b"/opt/fastchess"),
            calib_profile,
            bytes_spec,
            measure.EngineSpec(name="B", cmd=BytesPath(b"./b")),
            Path("/tmp/pike-test/games.pgn"),
            rounds=1,
        )
        assert argv[0] == "/opt/fastchess", argv
        assert "cmd=./engine" in argv and "cmd=./b" in argv, argv
        assert all(isinstance(t, str) for t in argv), argv
        # parse_engine_cli с программным namespace: bytes PathLike и raw
        # bytes нормализуются в str.
        for raw_cmd, expected_cmd in (
            (BytesPath(b"./engine"), "./engine"),
            (b"./engine", "./engine"),
            (Path("./engine"), str(Path("./engine"))),
        ):
            parsed = measure.parse_engine_cli(
                "a",
                argparse.Namespace(
                    a_name="A", a_cmd=raw_cmd, a_args="", a_opt=[]
                ),
            )
            assert parsed.cmd == expected_cmd and isinstance(parsed.cmd, str), parsed
        # _sanitize_json/write_json: bytes-значения и bytes-PathLike
        # ключи не падают, JSON валиден и строковый.
        assert measure._sanitize_json(BytesPath(b"./engine")) == "./engine"
        assert measure._sanitize_json(b"./engine") == "./engine"
        assert measure._sanitize_json(
            {BytesPath(b"k"): b"v", b"k2": BytesPath(b"./x")}
        ) == {"k": "v", "k2": "./x"}
        json_path = root / "r27_bytes.json"
        measure.write_json(
            json_path,
            {
                "identity": identity,
                BytesPath("ключ".encode()): b"./engine",
                "nested": [BytesPath(b"./x"), b"y", (BytesPath(b"./z"),)],
            },
        )
        loaded = json.loads(json_path.read_text(encoding="utf-8"))
        assert loaded["identity"]["cmd"] == "./engine", loaded
        assert loaded["ключ"] == "./engine", loaded
        assert loaded["nested"] == ["./x", "y", ["./z"]], loaded
        # Файловые helper'ы с bytes-PathLike.
        book = root / "r27_book.pgn"
        book.write_text('[Event "r27-book"]\n\n1. e2e4 e7e5 *\n', encoding="utf-8")
        book_bytes_path = BytesPath(os.fsencode(str(book)))
        digest = measure.sha256_file(book)
        assert measure.sha256_file(book_bytes_path) == digest
        resolved_book = measure.check_book(
            {"book": {"path": book_bytes_path, "sha256": digest, "plies": 8}}
        )
        assert resolved_book["path"] == str(book.resolve()), resolved_book
        assert resolved_book["actual_sha256"] == digest, resolved_book
        for path_value in (Path(book), str(book)):
            resolved_alt = measure.check_book(
                {"book": {"path": path_value, "sha256": digest}}
            )
            assert resolved_alt["path"] == str(book.resolve()), resolved_alt
        fc_ident = measure.fastchess_identity(book_bytes_path)
        assert fc_ident["path"] == str(book.resolve()), fc_ident
        assert fc_ident["sha256"] == digest, fc_ident
        pgn_pair = root / "r27_pair.pgn"
        pgn_pair.write_text(
            make_game("1", "A", "B", "1-0") + make_game("1", "B", "A", "0-1"),
            encoding="utf-8",
        )
        assert len(measure.parse_pgn(BytesPath(os.fsencode(str(pgn_pair))))) == 2
        pair_res = measure.analyze_pgn(
            BytesPath(os.fsencode(str(pgn_pair))), "A", "B", expected_pairs=1
        )
        assert pair_res["validation"]["ok"], pair_res["validation"]
        # Невалидные PathLike/cmd -> ValueError (не TypeError).
        for bad_cmd in (
            BytesPath(123),
            BytesPath(None),
            BytesPath(True),
            BytesPath(b""),
            None,
            123,
            True,
            False,
        ):
            expect_value_error(
                f"validate cmd={bad_cmd!r}",
                lambda v=bad_cmd: measure.validate_engine_spec(
                    measure.EngineSpec(name="A", cmd=v)  # type: ignore[arg-type]
                ),
                "cmd",
            )
        bad_parsed = measure.parse_engine_cli(
            "a",
            argparse.Namespace(
                a_name="A", a_cmd=BytesPath(123), a_args="", a_opt=[]
            ),
        )
        expect_value_error(
            "parse_engine_cli bad PathLike + validate",
            lambda: measure.validate_engine_spec(bad_parsed),
            "cmd",
        )

        # penta_stats с гигантскими счётчиками: без OverflowError,
        # конечные float-поля, score корректен; обычные значения прежние.
        def penta_huge(counts: dict, expected_score: float) -> dict:
            try:
                stats = measure.penta_stats(counts)
            except OverflowError as exc:
                raise AssertionError(f"penta_stats {counts}: OverflowError: {exc}") from exc
            assert stats["score"] == expected_score, stats
            for key in ("score", "variance_per_pair", "se_score", "los"):
                assert math.isfinite(stats[key]), (key, stats)
            if stats["elo"] is not None:
                assert math.isfinite(stats["elo"]), stats
            return stats

        base_zero = {"LD": 0, "WL": 0, "DD": 0, "WD": 0}
        s20 = penta_huge({**base_zero, "WW": 10**20, "LL": 10**20}, 0.5)
        assert s20["pairs"] == 2 * 10**20 and s20["los"] == 0.5, s20
        s400 = penta_huge({**base_zero, "WW": 10**400, "LL": 10**400}, 0.5)
        assert s400["pairs"] == 2 * 10**400 and s400["los"] == 0.5, s400
        asym = penta_huge({**base_zero, "WW": 3 * 10**30, "LL": 10**30}, 0.75)
        assert asym["pairs"] == 4 * 10**30, asym
        all_win = penta_huge({**base_zero, "WW": 10**400, "LL": 0}, 1.0)
        assert all_win["elo"] is None and all_win["los"] == 1.0, all_win
        ordinary = measure.penta_stats(
            {"LL": 0, "LD": 0, "WL": 7, "DD": 0, "WD": 0, "WW": 3}
        )
        assert ordinary["score"] == 0.65, ordinary
        assert abs(ordinary["elo"] - 107.54) < 0.1, ordinary


def test_r28_measure_1() -> None:
    import argparse

    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp)
        # --- measure: falsy нестроковые optional paths ---
        assert measure._optional_path(None, "--out-dir") is None
        assert measure._optional_path("", "--out-dir") is None
        for bad in (0, False, []):
            try:
                measure._optional_path(bad, "--out-dir")
            except ValueError as exc:
                assert "--out-dir" in str(exc), exc
            else:
                raise AssertionError(f"optional path {bad!r} должен отвергаться")
            try:
                measure.cmd_ab(argparse.Namespace(out_dir=bad))
            except ValueError as exc:
                assert "--out-dir" in str(exc), exc
            else:
                raise AssertionError(f"cmd_ab out_dir={bad!r} должен отвергаться")
            try:
                measure.cmd_analyze(argparse.Namespace(json=bad))
            except ValueError as exc:
                assert "--json" in str(exc), exc
            else:
                raise AssertionError(f"cmd_analyze json={bad!r} должен отвергаться")


def test_r28_measure_2() -> None:
    import os

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- measure.fastchess_identity: типы и bytes/PathLike ---
        fake_tool = root / "fake-tool"
        fake_tool.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake_tool.chmod(0o755)
        ident_str = measure.fastchess_identity(os.fsencode(str(fake_tool)))
        assert ident_str["path"] == str(fake_tool.resolve()), ident_str
        ident_pathlike = measure.fastchess_identity(BytesPath(os.fsencode(str(fake_tool))))
        assert ident_pathlike["path"] == str(fake_tool.resolve()), ident_pathlike
        for bad in (None, 0, True, 1.5, object()):
            try:
                measure.fastchess_identity(bad)
            except ValueError:
                pass
            else:
                raise AssertionError(f"fastchess_identity({bad!r}) должен давать ValueError")


def test_r28_measure_3() -> None:
    import math

    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp)
        # --- measure penta_stats/sprt_llr: огромные непропорциональные счётчики ---
        penta_huge = measure.penta_stats(
            {"WW": 10**400, "LD": 1, "LL": 0, "WL": 0, "DD": 0, "WD": 0}
        )
        assert math.isinf(penta_huge["pairs_ratio"]) and penta_huge["pairs_ratio"] > 0, penta_huge
        assert penta_huge["score"] == 1.0, penta_huge
        try:
            measure.sprt_llr([10**400, 0, 0, 0, 0], 0.0, 10.0)
        except ValueError:
            pass
        else:
            raise AssertionError("sprt_llr с огромными непредставимыми счётчиками должен давать ValueError")


def test_r28_measure_4() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- parse_pgn: склейка двух PGN без \n и BOM второго ---
        g1 = make_game("1", "A", "B", "1-0")
        g2 = make_game("2", "B", "A", "0-1")
        for name, text in (
            ("glued_nospace", g1.rstrip("\n") + g2),
            ("glued_space", g1.rstrip("\n") + " " + g2),
            ("glued_bom", g1.rstrip("\n") + "\ufeff" + g2),
        ):
            path = root / f"{name}.pgn"
            path.write_text(text, encoding="utf-8")
            games = measure.parse_pgn(path)
            assert len(games) == 2, (name, games)
            assert games[0]["result"] == "1-0" and games[1]["result"] == "0-1", (name, games)
            assert all(g["movetext_result_error"] is None for g in games), (name, games)
            assert all(g["plies"] >= 4 for g in games), (name, games)


def test_r28_measure_5() -> None:
    import subprocess

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # --- _write_python_executable: wrapper устойчив к пробелам в пути ---
        spaced = root / "dir with space"
        spaced.mkdir()
        wrapper = _write_python_executable(
            spaced / "hello",
            "import sys\nprint(' '.join(sys.argv[1:]))\n",
        )
        out = subprocess.run(
            [str(wrapper), "a", "b c"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert out.returncode == 0 and out.stdout.strip() == "a b c", (
            out.returncode,
            out.stdout,
            out.stderr,
        )


def main() -> int:
    test_summary_parser()
    test_run_measurement_broken_fastchess_log()
    test_run_measurement_final_block_broken_void()
    test_run_measurement_forged_summary_void()
    test_run_measurement_boundary_garbage_vs_legit()
    test_fastchess_argv()
    test_validation_errors()
    test_pgn_negative_fixtures()
    test_api_guards()
    test_srand_override_applied()
    test_profiles()
    test_los_scale()
    test_pgn_without_movetext()
    test_short_opening_pair()
    test_empty_pgn()
    test_parse_pgn_boundaries()
    test_move_counting_and_garbage_movetext()
    test_movetext_cleaning_comments_variations_percent()
    test_parse_pgn_bom_and_tag_lines()
    test_cli_mode_guards()
    test_sprt_extreme_elo_rejected_early()
    test_measure_book_plies_negative_guard()
    test_summary_parser_tail_tokens()
    test_run_measurement_zero_variance()
    test_movetext_result_mismatch()
    test_r21_measure_1()
    test_r21_measure_2()
    test_r21_measure_3()
    test_r21_measure_4()
    test_r21_measure_5()
    test_r22_measure_1()
    test_r22_measure_2()
    test_r22_measure_3()
    test_r23_measure_1()
    test_r23_measure_2()
    test_r23_measure_3()
    test_r23_measure_4()
    test_r23_measure_5()
    test_r24_measure_1()
    test_r24_measure_2()
    test_r25_measure_1()
    test_r25_measure_2()
    test_r25_measure_3()
    test_r25_measure_4()
    test_r26_measure_1()
    test_r26_measure_2()
    test_r27_measure_1()
    test_r28_measure_1()
    test_r28_measure_2()
    test_r28_measure_3()
    test_r28_measure_4()
    test_r28_measure_5()
    print("measure smoke ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
