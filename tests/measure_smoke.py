#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Дымовые тесты измерительного протокола (без fastchess, только stdlib)."""

from __future__ import annotations

import shlex
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import measure  # noqa: E402

STS_SMOKE_FIXTURE = Path(__file__).resolve().parent / "data" / "sts_smoke.epd"


def make_game(round_id: str, white: str, black: str, result: str, termination: str = "normal") -> str:
    return "\n".join(
        [
            '[Event "test"]',
            f'[Round "{round_id}"]',
            f'[White "{white}"]',
            f'[Black "{black}"]',
            f'[Result "{result}"]',
            f'[Termination "{termination}"]',
            "",
            f"1. e2e4 e7e5 g1f3 b8c6 {result}",
            "",
        ]
    )


def make_tags_only_game(round_id: str, white: str, black: str, result: str) -> str:
    """Партия только с тегами, без movetext."""
    return (
        "\n".join(
            [
                '[Event "test"]',
                f'[Round "{round_id}"]',
                f'[White "{white}"]',
                f'[Black "{black}"]',
                f'[Result "{result}"]',
                '[Termination "normal"]',
            ]
        )
        + "\n"
    )


def make_game_with_moves(
    round_id: str, white: str, black: str, result: str, moves: str
) -> str:
    return "\n".join(
        [
            '[Event "test"]',
            f'[Round "{round_id}"]',
            f'[White "{white}"]',
            f'[Black "{black}"]',
            f'[Result "{result}"]',
            '[Termination "normal"]',
            "",
            moves,
            "",
        ]
    )


def _write_python_executable(
    path: Path, body: str, executable: str | None = None
) -> Path:
    """Записать генерируемый Python-скрипт исполняемым без shebang-строки.

    Прямой ``#!{sys.executable}`` ломается, если путь интерпретатора
    содержит пробел (ядро режет shebang по пробелу) или TMPDIR/путь
    интерпретатора нестандартен. Вместо этого тело пишется в соседний
    ``<path>.py``, а в ``path`` кладётся /bin/sh обёртка с обоими путями
    через shlex.quote::

        #!/bin/sh
        exec '<sys.executable>' '<path>.py' "$@"

    Возвращает обёртку (``path``) для прямого запуска. Вызывающие через
    ``[sys.executable, str(script)]`` должны использовать соседний .py
    (``Path(f"{path}.py")``) — shell-обёртка не Python-код.
    """
    py_path = Path(f"{path}.py")
    py_path.write_text(body, encoding="utf-8")
    py_path.chmod(0o755)
    interpreter = sys.executable if executable is None else executable
    path.write_text(
        "#!/bin/sh\n"
        f"exec {shlex.quote(interpreter)} {shlex.quote(str(py_path))} \"$@\"\n",
        encoding="utf-8",
    )
    path.chmod(0o755)
    return path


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


def _fake_fastchess_script(root: Path, name: str, pgn_text: str, log_lines: list[str]) -> Path:
    fake = root / name
    script_lines = [
        "import sys\n"
        "pgn = ''\n"
        "for a in sys.argv[1:]:\n"
        "    if a.startswith('file=') and a.endswith('.pgn'):\n"
        "        pgn = a[5:]\n"
        f"open(pgn, 'w', encoding='utf-8').write({pgn_text!r})\n"
    ]
    script_lines += [f"print({line!r})\n" for line in log_lines]
    return _write_python_executable(fake, "".join(script_lines))


def _p65_pgn() -> str:
    """10 пар p=0.65: 3 WW + 7 WL (score 0.65, Elo +107.54)."""
    parts: list[str] = []
    for rnd in range(1, 11):
        if rnd <= 3:  # WW: A выигрывает обе партии пары
            parts.append(make_game(str(rnd), "A", "B", "1-0"))
            parts.append(make_game(str(rnd), "B", "A", "0-1"))
        else:  # WL: по одной победе у каждого
            parts.append(make_game(str(rnd), "A", "B", "1-0"))
            parts.append(make_game(str(rnd), "B", "A", "1-0"))
    return "".join(parts)


def _p65_log_lines(
    penta: dict,
    *,
    los_override: float | None = None,
    nelo_override: float | None = None,
    nelo_err_override: float | None = None,
    elo_line_override: str | None = None,
    llr_line_override: str | None = None,
    include_llr: bool = False,
) -> list[str]:
    import math as _math

    variance = penta["variance_per_pair"] * penta["pairs"]
    nelo_err = (
        measure.Z95 * penta["se_score"] / _math.sqrt(2.0 * variance) * 800.0 / measure.LN10
    )
    nelo_value = penta["nelo"] if nelo_override is None else nelo_override
    nelo_err_value = nelo_err if nelo_err_override is None else nelo_err_override
    los_value = penta["los"] * 100.0 if los_override is None else los_override
    elo_line = elo_line_override or (
        f"Elo: {penta['elo']:.2f} +/- {penta['error_half']:.2f}, "
        f"nElo: {nelo_value:.2f} +/- {nelo_err_value:.2f}"
    )
    # Производные поля обязаны сходиться с pair_counts p65
    # (WL=7, DD=0, WW=3, pairs=10): DrawRatio=(7+0)/10*100=70.00,
    # WL/DD=7/0=inf, PairsRatio отсутствует (допустимо).
    lines = [
        "Results of A vs B:",
        elo_line,
        f"LOS: {los_value:.2f} %, DrawRatio: 70.00 %",
        "Games: 20, Wins: 13, Losses: 7, Draws: 0, Points: 13.0 (65.00 %)",
        f"Ptnml(0-2): {penta['penta']}, WL/DD Ratio: inf",
    ]
    if include_llr:
        own = measure.sprt_llr(penta["penta"], 0.0, 10.0)
        lower, upper = measure.sprt_bounds(0.05, 0.05)
        # Процент LLR печатаем из округлённых как в логе значений:
        # checker считает |LLR|/bound*100 по токенам лога с допуском 0.2.
        _llr_rounded = round(float(own["llr"]), 2)
        _upper_rounded = round(float(upper), 2)
        _lower_rounded = round(float(lower), 2)
        _frac = (
            _llr_rounded / _upper_rounded * 100.0
            if _llr_rounded >= 0
            else -_llr_rounded / _lower_rounded * 100.0
        )
        lines.append(
            llr_line_override
            or f"LLR: {own['llr']:.2f} ({_frac:.1f}%) ({lower:.2f}, {upper:.2f}) [0.00, 10.00]"
        )
    return lines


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


def test_validate_bench_fake_pairs() -> None:
    import validate_bench

    for pairs in (20, 50, 100, 200):
        for pattern in ("p65", "p35", "p50"):
            lo, hi = validate_bench.fake_expected_ci(pattern, pairs)
            assert lo < hi, (pattern, pairs, lo, hi)
    lo100, hi100 = validate_bench.fake_expected_ci("p65", 100)
    assert abs(lo100 - 74.13) < 0.02 and abs(hi100 - 143.00) < 0.02

    # check_fake_fixed принимает динамический CI для N != 100 и отвергает
    # старые захардкоженные границы под 100 пар.
    pairs = 20
    unit = pairs // 10
    penta = measure.penta_stats(
        {"LL": 0, "LD": 0, "WL": 7 * unit, "DD": 0, "WD": 0, "WW": 3 * unit}
    )
    result = {
        "ok": True,
        "checks": [],
        "verdict": "A_HIGHER",
        "analysis": {
            "wins": 13 * unit,
            "losses": 7 * unit,
            "draws": 0,
            "penta": penta,
        },
        "manifest": "/tmp/pike-test/manifest.json",
    }
    dynamic = validate_bench.check_fake_fixed(
        result,
        None,
        expected_elo=107.54,
        expected_w=13 * unit,
        expected_l=7 * unit,
        expected_penta=[0, 0, 7 * unit, 0, 3 * unit],
        expected_verdict="A_HIGHER",
        ci_must_cover=107.54,
        ci_must_exclude_zero=True,
        expected_ci=validate_bench.fake_expected_ci("p65", pairs),
    )
    assert dynamic["passed"], dynamic
    stale = validate_bench.check_fake_fixed(
        result,
        None,
        expected_elo=107.54,
        expected_w=13 * unit,
        expected_l=7 * unit,
        expected_penta=[0, 0, 7 * unit, 0, 3 * unit],
        expected_verdict="A_HIGHER",
        ci_must_cover=107.54,
        ci_must_exclude_zero=True,
        expected_ci=(74.13, 143.00),
    )
    assert not stale["passed"], stale

    try:
        validate_bench.fake_expected_ci("nope", 20)
    except ValueError:
        pass
    else:
        raise AssertionError("неизвестный шаблон должен падать")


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


def test_ladder_read_anchors() -> None:
    import csv as csv_module

    import ladder

    header = ["name", "cmd", "args", "options", "declared_elo", "reference", "note"]

    def write_rows(root: Path, name: str, rows: list[list[str]]) -> Path:
        path = root / f"{name}.csv"
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv_module.writer(handle)
            writer.writerow(header)
            writer.writerows(rows)
        return path

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        # Не конечный declared_elo (nan/inf/-inf) отвергается, а не пишется в пул.
        for i, bad in enumerate(("nan", "inf", "-inf")):
            path = write_rows(root, f"bad{i}", [["R", "./e", "", "", bad, "1", ""]])
            try:
                ladder.read_anchors(path)
            except ValueError as exc:
                assert "declared_elo" in str(exc), exc
            else:
                raise AssertionError(f"declared_elo={bad!r} должен отвергаться")

        # TRUE/Yes/true/1/yes — reference; пустое/обычное значение — не reference.
        # Регистр допустимых значений не важен.
        rows = [
            ["RefTRUE", "./e", "", "", "1600", "TRUE", ""],
            ["RefYes", "./e", "", "", "1600", "Yes", ""],
            ["Reftrue", "./e", "", "", "1600", "true", ""],
            ["Ref1", "./e", "", "", "1600", "1", ""],
            ["Refyes", "./e", "", "", "1600", "yes", ""],
            ["RefYES", "./e", "", "", "1600", "YES", ""],
            ["RefTrue", "./e", "", "", "1600", "True", ""],
            ["Plain0", "./e", "", "", "1600", "0", ""],
            ["PlainNo", "./e", "", "", "", "no", ""],
            ["PlainEmpty", "./e", "", "", "", "", ""],
            ["Plainfalse", "./e", "", "", "1600", "false", ""],
            ["PlainFALSE", "./e", "", "", "1600", "FALSE", ""],
            ["PlainFalse", "./e", "", "", "1600", "False", ""],
            ["PlainNO", "./e", "", "", "", "NO", ""],
            ["PlainNoMixed", "./e", "", "", "", "No", ""],
        ]
        anchors = ladder.read_anchors(write_rows(root, "flags", rows))
        by_name = {r["name"]: r for r in anchors}
        for name in ("RefTRUE", "RefYes", "Reftrue", "Ref1", "Refyes", "RefYES", "RefTrue"):
            assert by_name[name]["reference_flag"] is True, (name, by_name[name])
        for name in (
            "Plain0",
            "PlainNo",
            "PlainEmpty",
            "Plainfalse",
            "PlainFALSE",
            "PlainFalse",
            "PlainNO",
            "PlainNoMixed",
        ):
            assert by_name[name]["reference_flag"] is False, (name, by_name[name])
        assert by_name["RefTRUE"]["declared_elo_value"] == 1600.0
        assert by_name["PlainEmpty"]["declared_elo_value"] is None

        # Близкие, но недопустимые значения reference отвергаются с номером
        # строки: раньше они молча трактовались как False через truthiness.
        for i, bad in enumerate(("01", "2", "tru", "yess", "on", "-1")):
            path = write_rows(root, f"badref{i}", [["BadRef", "./e", "", "", "1600", bad, ""]])
            try:
                ladder.read_anchors(path)
            except ValueError as exc:
                msg = str(exc)
                assert "reference" in msg, exc
                assert bad in msg, exc
                # Первая строка данных — строка 2 файла (заголовок — строка 1).
                assert ":2:" in msg, exc
            else:
                raise AssertionError(f"reference={bad!r} должно отвергаться")
        # Номер строки указывает именно на битую строку, а не всегда на 2.
        path = write_rows(
            root,
            "badref_second_row",
            [
                ["Good", "./e", "", "", "1600", "1", ""],
                ["BadRef", "./e", "", "", "1600", "on", ""],
            ],
        )
        try:
            ladder.read_anchors(path)
        except ValueError as exc:
            assert ":3:" in str(exc), exc
        else:
            raise AssertionError("reference='on' во второй строке должно отвергаться")

        # Длина строки строго равна числу колонок заголовка: недостающие
        # колонки (DictReader отдаёт None) и лишние (raw[None]) отвергаются
        # с номером строки, а не превращаются молча в пустые поля якоря.
        for name, rows, line_part in (
            ("short_row", [["Short", "./e", ""]], ":2:"),
            ("long_row", [["Long", "./e", "", "", "1600", "0", "", "extra"]], ":2:"),
            (
                "short_second_row",
                [["Good", "./e", "", "", "1600", "1", ""], ["Short", "./e"]],
                ":3:",
            ),
            (
                "long_second_row",
                [
                    ["Good", "./e", "", "", "1600", "1", ""],
                    ["Long", "./e", "", "", "1600", "0", "", "extra"],
                ],
                ":3:",
            ),
        ):
            try:
                ladder.read_anchors(write_rows(root, name, rows))
            except ValueError as exc:
                msg = str(exc)
                assert line_part in msg, exc
                assert "колонок" in msg, exc
                assert str(len(header)) in msg, exc
            else:
                raise AssertionError(f"строка с неверным числом колонок должна отвергаться: {name}")
        # Нормальный CSV (включая пустые значения в существующих колонках) — ок.
        ok_rows = ladder.read_anchors(
            write_rows(root, "ok_row", [["Good", "./e", "", "", "", "", ""]])
        )
        assert [r["name"] for r in ok_rows] == ["Good"], ok_rows

        # BOM (utf-8-sig): заголовок без \ufeff, declared/reference работают.
        bom_path = root / "bom.csv"
        bom_path.write_bytes(
            b"\xef\xbb\xbfname,cmd,args,options,declared_elo,reference,note\n"
            b"RefBOM,./e,,,1600,1,\n"
            b"AnchorBOM,./e,,,1500,0,\n"
        )
        bom_rows = ladder.read_anchors(bom_path)
        assert [r["name"] for r in bom_rows] == ["RefBOM", "AnchorBOM"], bom_rows
        assert all("\ufeff" not in key for r in bom_rows for key in r), bom_rows
        bom_by_name = {r["name"]: r for r in bom_rows}
        assert bom_by_name["RefBOM"]["declared_elo_value"] == 1600.0, bom_by_name
        assert bom_by_name["RefBOM"]["reference_flag"] is True, bom_by_name
        assert bom_by_name["AnchorBOM"]["declared_elo_value"] == 1500.0, bom_by_name
        assert bom_by_name["AnchorBOM"]["reference_flag"] is False, bom_by_name


def test_ladder_compute_drift() -> None:
    import ladder

    def ratings(name: str, rating: float, error: float | None) -> dict:
        return {name: {"rating": rating, "error": error, "points": 0.0, "played": 0, "percent": 0.0}}

    ref = {"name": "Ref", "declared_elo_value": 1600.0}

    # Все референсы в пределах CI -> ok.
    drift = ladder.compute_drift([ref], ratings("Ref", 1610.0, 20.0))
    assert drift["ok"] is True, drift
    assert drift["references"][0]["within_ci"] is True, drift

    # Вне CI -> not ok.
    drift = ladder.compute_drift([ref], ratings("Ref", 1700.0, 20.0))
    assert drift["ok"] is False and drift["references"][0]["within_ci"] is False, drift

    # Референс отсутствует в Ordo -> fail-closed, а не молчаливый успех.
    drift = ladder.compute_drift([ref], {})
    assert drift["ok"] is False, drift
    assert drift["references"][0]["within_ci"] is False, drift
    assert drift["references"][0]["measured_elo"] is None, drift

    # declared_elo не задан -> fail-closed.
    drift = ladder.compute_drift(
        [{"name": "Ref", "declared_elo_value": None}], ratings("Ref", 1600.0, 20.0)
    )
    assert drift["ok"] is False and drift["references"][0]["within_ci"] is False, drift

    # Ordo ERROR=---- (error None) -> fail-closed.
    drift = ladder.compute_drift([ref], ratings("Ref", 1600.0, None))
    assert drift["ok"] is False and drift["references"][0]["within_ci"] is False, drift

    # Пустой список референсов -> fail-closed.
    drift = ladder.compute_drift([], ratings("Ref", 1600.0, 20.0))
    assert drift["ok"] is False and drift["references"] == [], drift

    # Неконечная/отрицательная ERROR или рейтинг -> fail-closed: раньше
    # abs(delta) <= inf давал within_ci=True и ok=True (fail-open).
    for bad_error in (float("inf"), float("-inf"), float("nan"), -1.0):
        drift = ladder.compute_drift([ref], ratings("Ref", 1600.0, bad_error))
        assert drift["ok"] is False, (bad_error, drift)
        assert drift["references"][0]["within_ci"] is False, (bad_error, drift)
        assert drift["references"][0].get("reason"), (bad_error, drift)
    for bad_rating in (float("inf"), float("-inf"), float("nan")):
        drift = ladder.compute_drift([ref], ratings("Ref", bad_rating, 20.0))
        assert drift["ok"] is False, (bad_rating, drift)
        assert drift["references"][0]["within_ci"] is False, (bad_rating, drift)
    drift = ladder.compute_drift(
        [{"name": "Ref", "declared_elo_value": float("inf")}],
        ratings("Ref", 1600.0, 20.0),
    )
    assert drift["ok"] is False and drift["references"][0]["within_ci"] is False, drift


def test_tactics_parse_epd() -> None:
    import tactics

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
    import tactics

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

    import tactics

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

    import tactics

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
    import tactics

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

    import tactics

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

    import tactics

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

    import tactics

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

    import tactics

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


def test_ladder_no_reference_and_pairs_guard() -> None:
    import argparse
    import contextlib
    import csv as csv_module
    import io
    import json
    from unittest import mock

    import ladder

    def fake_run_match(work_dir, name, fastchess, profile_name, profile, a, b, pairs):
        match_dir = Path(work_dir) / name
        match_dir.mkdir(parents=True, exist_ok=True)
        (match_dir / "games.pgn").write_text('[Event "fake"]\n\n1. e2e4 e7e5 1-0\n', encoding="utf-8")
        return {
            "ok": True,
            "checks": [],
            "analysis": {
                "wins": 1,
                "draws": 0,
                "losses": 1,
                "score": 0.5,
                "pairs": pairs,
                "penta": {"elo": 0.0, "ci_low": -10.0, "ci_high": 10.0},
            },
        }

    def fake_run_ordo(ordo, pgn_path, *, anchors=None, single_anchor=None, out_dir=None, simulations=None):
        def entry(rating: float) -> dict:
            return {
                "rating": rating,
                "error": 20.0,
                "points": 1.0,
                "played": 2,
                "percent": 50.0,
            }

        return {
            "Target": entry(1550.0),
            "Anchor1": entry(1500.0),
            "Ref1": entry(1605.0),
        }

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # Предпроверка внешних бинарей в cmd_run/calibrate требует файлов:
        # моки run_match/run_ordo сами бинари не запускают, но пути должны
        # существовать до создания work_dir.
        (root / "fake-fastchess").write_text("fake-fastchess\n", encoding="utf-8")
        (root / "fake-fastchess").chmod(0o755)
        (root / "fake-ordo").write_text("fake-ordo\n", encoding="utf-8")
        (root / "fake-ordo").chmod(0o755)

        def write_anchors(name: str, rows: list[list[str]]) -> Path:
            path = root / f"{name}.csv"
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv_module.writer(handle)
                writer.writerow(ladder.CSV_FIELDS)
                writer.writerows(rows)
            return path

        anchors_no_ref = write_anchors(
            "no_ref", [["Anchor1", "./e", "", "", "1500", "", ""]]
        )
        anchors_with_ref = write_anchors(
            "with_ref",
            [
                ["Anchor1", "./e", "", "", "1500", "", ""],
                ["Ref1", "./e", "", "", "1600", "1", ""],
            ],
        )

        def make_args(
            anchors_path: Path,
            work_dir: Path,
            *,
            no_reference: bool,
            pairs: int = 1,
            simulations: int = 10,
        ):
            return argparse.Namespace(
                anchors=str(anchors_path),
                fastchess=str(root / "fake-fastchess"),
                ordo=str(root / "fake-ordo"),
                profile="ab-10+0.1",
                srand=None,
                pairs=pairs,
                simulations=simulations,
                work_dir=str(work_dir),
                write_csv=False,
                engine_cmd="./target",
                engine_name="Target",
                engine_args="",
                engine_opt=[],
                no_reference=no_reference,
            )

        # --no-reference: rc=3, drift отключён флагом, result/report записаны.
        work_no_ref = root / "run_no_ref"
        with (
            mock.patch.object(ladder, "run_match", side_effect=fake_run_match) as m_match,
            mock.patch.object(ladder, "run_ordo", side_effect=fake_run_ordo) as m_ordo,
            mock.patch.object(measure, "engine_identity", return_value={"name": "Target"}),
            mock.patch.object(measure, "fastchess_identity", return_value={"path": "fake"}),
            mock.patch.object(measure, "git_identity", return_value={"commit": "fake"}),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            rc = ladder.cmd_run(
                make_args(anchors_no_ref, work_no_ref, no_reference=True)
            )
            assert m_match.call_count == 1, m_match.call_count
            assert m_ordo.call_count == 1, m_ordo.call_count
        assert rc == 3, rc
        result = json.loads((work_no_ref / "result.json").read_text(encoding="utf-8"))
        assert result["drift"] is None, result
        assert result["drift_disabled_by_flag"] is True, result
        assert result["target_rating"]["rating"] == 1550.0, result
        report_text = (work_no_ref / "report.md").read_text(encoding="utf-8")
        assert "--no-reference" in report_text, report_text
        assert "exit 3" in report_text, report_text
        assert (work_no_ref / "manifest.json").is_file()

        # Без --no-reference и без референса: ValueError до матчей и до work_dir.
        work_missing_ref = root / "run_missing_ref"
        with (
            mock.patch.object(ladder, "run_match", side_effect=fake_run_match) as m_match2,
            mock.patch.object(ladder, "run_ordo", side_effect=fake_run_ordo),
            mock.patch.object(measure, "engine_identity", return_value={"name": "Target"}),
            mock.patch.object(measure, "fastchess_identity", return_value={"path": "fake"}),
            mock.patch.object(measure, "git_identity", return_value={"commit": "fake"}),
        ):
            try:
                ladder.cmd_run(
                    make_args(anchors_no_ref, work_missing_ref, no_reference=False)
                )
            except ValueError as exc:
                assert "reference=1" in str(exc) or "нет референса" in str(exc), exc
                assert "--no-reference" in str(exc), exc
            else:
                raise AssertionError("без референса и без --no-reference должен падать")
            assert m_match2.call_count == 0, m_match2.call_count
        assert not work_missing_ref.exists(), work_missing_ref

        # Контраст: с референсом в CI тот же мок даёт rc=0 и drift ok.
        work_with_ref = root / "run_with_ref"
        with (
            mock.patch.object(ladder, "run_match", side_effect=fake_run_match),
            mock.patch.object(ladder, "run_ordo", side_effect=fake_run_ordo),
            mock.patch.object(measure, "engine_identity", return_value={"name": "Target"}),
            mock.patch.object(measure, "fastchess_identity", return_value={"path": "fake"}),
            mock.patch.object(measure, "git_identity", return_value={"commit": "fake"}),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            rc_ref = ladder.cmd_run(
                make_args(anchors_with_ref, work_with_ref, no_reference=False)
            )
        assert rc_ref == 0, rc_ref
        result_ref = json.loads((work_with_ref / "result.json").read_text(encoding="utf-8"))
        assert result_ref["drift"] is not None and result_ref["drift"]["ok"] is True, result_ref
        assert result_ref["drift_disabled_by_flag"] is False, result_ref

        # --pairs >= 1: cmd_run и cmd_calibrate падают до создания work_dir.
        for bad_pairs in (0, -1):
            for label, func in (("run", ladder.cmd_run), ("calibrate", ladder.cmd_calibrate)):
                work_bad = root / f"pairs_{label}_{bad_pairs}"
                # pairs-проверка — первая в обеих функциях, поэтому моки не нужны;
                # work_dir намеренно несуществующий.
                try:
                    func(make_args(anchors_no_ref, work_bad, no_reference=False, pairs=bad_pairs))
                except ValueError as exc:
                    assert "--pairs" in str(exc), exc
                    assert ">= 1" in str(exc), exc
                else:
                    raise AssertionError(f"{label} с pairs={bad_pairs} должен падать")
                assert not work_bad.exists(), work_bad

        # --simulations >= 1: cmd_run и cmd_calibrate падают ValueError
        # до создания work_dir/manifest и до матчей. Для run берём anchors
        # с референсом (иначе сработал бы раньше guard референса), для
        # calibrate — два якоря пула (иначе guard их числа).
        anchors_calib = write_anchors(
            "calib_ok",
            [
                ["Anchor1", "./e", "", "", "1500", "", ""],
                ["Anchor2", "./e", "", "", "1500", "", ""],
            ],
        )
        for bad_sim in (0, -1):
            for label, func, anchors_path in (
                ("run", ladder.cmd_run, anchors_with_ref),
                ("calibrate", ladder.cmd_calibrate, anchors_calib),
            ):
                work_bad_sim = root / f"sim_{label}_{bad_sim}"
                with (
                    mock.patch.object(ladder, "run_match", side_effect=fake_run_match) as m_sim,
                    mock.patch.object(ladder, "run_ordo", side_effect=fake_run_ordo),
                    mock.patch.object(measure, "engine_identity", return_value={"name": "Target"}),
                    mock.patch.object(measure, "fastchess_identity", return_value={"path": "fake"}),
                    mock.patch.object(measure, "git_identity", return_value={"commit": "fake"}),
                ):
                    try:
                        func(
                            make_args(
                                anchors_path,
                                work_bad_sim,
                                no_reference=False,
                                simulations=bad_sim,
                            )
                        )
                    except ValueError as exc:
                        assert "--simulations" in str(exc), exc
                        assert ">= 1" in str(exc), exc
                    else:
                        raise AssertionError(
                            f"{label} с simulations={bad_sim} должен падать"
                        )
                    assert m_sim.call_count == 0, m_sim.call_count
                assert not work_bad_sim.exists(), work_bad_sim
                assert not (work_bad_sim / "manifest.json").exists(), work_bad_sim


def test_ladder_calibrate_anchors_hash_before_write() -> None:
    import argparse
    import contextlib
    import csv as csv_module
    import io
    import json
    from unittest import mock

    import ladder

    def fake_run_match(work_dir, name, fastchess, profile_name, profile, a, b, pairs):
        match_dir = Path(work_dir) / name
        match_dir.mkdir(parents=True, exist_ok=True)
        (match_dir / "games.pgn").write_text(
            '[Event "fake"]\n\n1. e2e4 e7e5 1-0\n', encoding="utf-8"
        )
        # Мутация anchors.csv уже во время матчей: хэш в отчёте обязан быть
        # снимком сразу после read_anchors, а не пересчётом после матчей.
        anchors_path.write_text(
            anchors_path.read_text(encoding="utf-8") + "# mutated during matches\n",
            encoding="utf-8",
        )
        return {"ok": True, "checks": []}

    def fake_run_ordo(ordo, pgn_path, *, anchors=None, single_anchor=None, out_dir=None, simulations=None):
        def entry(rating: float) -> dict:
            return {
                "rating": rating,
                "error": 20.0,
                "points": 1.0,
                "played": 2,
                "percent": 50.0,
            }

        # Базовый Anchor1 обязан совпадать с declared 1500 (проверка
        # single_anchor в cmd_calibrate); Anchor2 свободен.
        return {"Anchor1": entry(1500.0), "Anchor2": entry(1499.0)}

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "fake-fastchess").write_text("fake-fastchess\n", encoding="utf-8")
        (root / "fake-fastchess").chmod(0o755)
        (root / "fake-ordo").write_text("fake-ordo\n", encoding="utf-8")
        (root / "fake-ordo").chmod(0o755)
        anchors_path = root / "anchors.csv"
        with anchors_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv_module.writer(handle)
            writer.writerow(ladder.CSV_FIELDS)
            writer.writerows(
                [
                    ["Anchor1", "./e", "", "", "1500", "", ""],
                    ["Anchor2", "./e", "", "", "1500", "", ""],
                ]
            )
        original_sha = ladder.sha256_file(anchors_path)
        work_dir = root / "calibrate_work"
        args = argparse.Namespace(
            simulations=10,
            pairs=1,
            anchors=str(anchors_path),
            profile="ab-10+0.1",
            srand=None,
            fastchess=str(root / "fake-fastchess"),
            ordo=str(root / "fake-ordo"),
            work_dir=str(work_dir),
            write_csv=True,
        )
        with (
            mock.patch.object(ladder, "run_match", side_effect=fake_run_match),
            mock.patch.object(ladder, "run_ordo", side_effect=fake_run_ordo),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            rc = ladder.cmd_calibrate(args)
        assert rc == 0, rc
        report = json.loads(
            (work_dir / "ladder-calibration.json").read_text(encoding="utf-8")
        )
        # Хэш в отчёте — исходного anchors.csv, а не переписанного.
        assert report["anchors_sha256"] == original_sha, report
        new_sha = ladder.sha256_file(anchors_path)
        assert new_sha != original_sha, (original_sha, new_sha)
        assert report["written_to_csv"] is True, report
        rows = ladder.read_anchors(anchors_path)
        by_name = {r["name"]: r for r in rows}
        assert by_name["Anchor1"]["declared_elo_value"] == 1500.0, by_name
        assert by_name["Anchor2"]["declared_elo_value"] == 1499.0, by_name


def test_ladder_cmd_run_missing_error_fail_closed() -> None:
    import argparse
    import contextlib
    import csv as csv_module
    import io
    from unittest import mock

    import ladder

    def fake_run_match(work_dir, name, fastchess, profile_name, profile, a, b, pairs):
        match_dir = Path(work_dir) / name
        match_dir.mkdir(parents=True, exist_ok=True)
        (match_dir / "games.pgn").write_text('[Event "fake"]\n\n1. e2e4 e7e5 1-0\n', encoding="utf-8")
        return {
            "ok": True,
            "checks": [],
            "analysis": {
                "wins": 1,
                "draws": 0,
                "losses": 1,
                "score": 0.5,
                "pairs": pairs,
                "penta": {"elo": 0.0, "ci_low": -10.0, "ci_high": 10.0},
            },
        }

    def make_ordo(target_error, anchor_error=20.0):
        def fake_run_ordo(ordo, pgn_path, *, anchors=None, single_anchor=None, out_dir=None, simulations=None):
            def entry(rating, error):
                return {"rating": rating, "error": error, "points": 1.0, "played": 2, "percent": 50.0}

            return {
                "Target": entry(1550.0, target_error),
                "Anchor1": entry(1500.0, anchor_error),
                "Ref1": entry(1605.0, 20.0),
            }

        return fake_run_ordo

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "fake-fastchess").write_text("fake-fastchess\n", encoding="utf-8")
        (root / "fake-fastchess").chmod(0o755)
        (root / "fake-ordo").write_text("fake-ordo\n", encoding="utf-8")
        (root / "fake-ordo").chmod(0o755)
        anchors_path = root / "anchors.csv"
        with anchors_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv_module.writer(handle)
            writer.writerow(ladder.CSV_FIELDS)
            writer.writerows(
                [
                    ["Anchor1", "./e", "", "", "1500", "", ""],
                    ["Ref1", "./e", "", "", "1600", "1", ""],
                ]
            )

        def make_args(work_dir: Path):
            return argparse.Namespace(
                anchors=str(anchors_path),
                fastchess=str(root / "fake-fastchess"),
                ordo=str(root / "fake-ordo"),
                profile="ab-10+0.1",
                srand=None,
                pairs=1,
                simulations=10,
                work_dir=str(work_dir),
                write_csv=False,
                engine_cmd="./target",
                engine_name="Target",
                engine_args="",
                engine_opt=[],
                no_reference=False,
            )

        # error=None у Target (Ordo ERROR="-"/"----"): не rc=0 и не
        # молчаливый «± -» в успешном отчёте, а RuntimeError до result/report.
        for tag, target_error, anchor_error, bad_name in (
            ("target_none", None, 20.0, "Target"),
            ("anchor_none", 20.0, None, "Anchor1"),
            ("target_negative", -1.0, 20.0, "Target"),
            ("target_inf", float("inf"), 20.0, "Target"),
        ):
            work_dir = root / f"run_{tag}"
            with (
                mock.patch.object(ladder, "run_match", side_effect=fake_run_match),
                mock.patch.object(ladder, "run_ordo", side_effect=make_ordo(target_error, anchor_error)),
                mock.patch.object(measure, "engine_identity", return_value={"name": "Target"}),
                mock.patch.object(measure, "fastchess_identity", return_value={"path": "fake"}),
                mock.patch.object(measure, "git_identity", return_value={"commit": "fake"}),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                try:
                    rc = ladder.cmd_run(make_args(work_dir))
                except RuntimeError as exc:
                    assert bad_name in str(exc), exc
                    assert "ERROR" in str(exc) or "ошибк" in str(exc), exc
                else:
                    raise AssertionError(f"cmd_run должен падать при плохом error шкалы ({tag}), rc={rc}")
            assert not (work_dir / "result.json").exists(), (tag, list(work_dir.iterdir()) if work_dir.exists() else None)
            assert not (work_dir / "report.md").exists(), tag


def test_ladder_anchor_rating_mismatch_fail_closed() -> None:
    import argparse
    import contextlib
    import csv as csv_module
    import io
    from unittest import mock

    import ladder

    def fake_run_match(work_dir, name, fastchess, profile_name, profile, a, b, pairs):
        match_dir = Path(work_dir) / name
        match_dir.mkdir(parents=True, exist_ok=True)
        (match_dir / "games.pgn").write_text('[Event "fake"]\n\n1. e2e4 e7e5 1-0\n', encoding="utf-8")
        return {
            "ok": True,
            "checks": [],
            "analysis": {
                "wins": 1,
                "draws": 0,
                "losses": 1,
                "score": 0.5,
                "pairs": pairs,
                "penta": {"elo": 0.0, "ci_low": -10.0, "ci_high": 10.0},
            },
        }

    def entry(rating: float, error: float = 20.0) -> dict:
        return {"rating": rating, "error": error, "points": 1.0, "played": 2, "percent": 50.0}

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "fake-fastchess").write_text("fake-fastchess\n", encoding="utf-8")
        (root / "fake-fastchess").chmod(0o755)
        (root / "fake-ordo").write_text("fake-ordo\n", encoding="utf-8")
        (root / "fake-ordo").chmod(0o755)

        def write_anchors(name: str, rows: list[list[str]]) -> Path:
            path = root / f"{name}.csv"
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv_module.writer(handle)
                writer.writerow(ladder.CSV_FIELDS)
                writer.writerows(rows)
            return path

        anchors_with_ref = write_anchors(
            "mismatch_run",
            [
                ["Anchor1", "./e", "", "", "1500", "", ""],
                ["Ref1", "./e", "", "", "1600", "1", ""],
            ],
        )

        def make_run_args(work_dir: Path):
            return argparse.Namespace(
                anchors=str(anchors_with_ref),
                fastchess=str(root / "fake-fastchess"),
                ordo=str(root / "fake-ordo"),
                profile="ab-10+0.1",
                srand=None,
                pairs=1,
                simulations=10,
                work_dir=str(work_dir),
                write_csv=False,
                engine_cmd="./target",
                engine_name="Target",
                engine_args="",
                engine_opt=[],
                no_reference=False,
            )

        # cmd_run: якорь declared=1500, Ordo вернул 1700 при цели 1750 —
        # RuntimeError с именем якоря/declared/measured до result/report.
        def ordo_shifted_run(ordo, pgn_path, *, anchors=None, single_anchor=None, out_dir=None, simulations=None):
            return {
                "Target": entry(1750.0),
                "Anchor1": entry(1700.0),
                "Ref1": entry(1605.0),
            }

        work_run = root / "run_shifted_anchor"
        with (
            mock.patch.object(ladder, "run_match", side_effect=fake_run_match),
            mock.patch.object(ladder, "run_ordo", side_effect=ordo_shifted_run),
            mock.patch.object(measure, "engine_identity", return_value={"name": "Target"}),
            mock.patch.object(measure, "fastchess_identity", return_value={"path": "fake"}),
            mock.patch.object(measure, "git_identity", return_value={"commit": "fake"}),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            try:
                ladder.cmd_run(make_run_args(work_run))
            except RuntimeError as exc:
                msg = str(exc)
                assert "Anchor1" in msg, exc
                assert "1500" in msg, exc
                assert "1700" in msg, exc
            else:
                raise AssertionError("cmd_run со сдвинутым якорем должен падать")
        assert not (work_run / "result.json").exists(), list(work_run.iterdir())
        assert not (work_run / "report.md").exists(), list(work_run.iterdir())

        # cmd_run: допуск округления Ordo (1500.05 при declared 1500) — ок.
        def ordo_within_tol_run(ordo, pgn_path, *, anchors=None, single_anchor=None, out_dir=None, simulations=None):
            return {
                "Target": entry(1550.0),
                "Anchor1": entry(1500.05),
                "Ref1": entry(1605.0),
            }

        work_tol = root / "run_anchor_within_tol"
        with (
            mock.patch.object(ladder, "run_match", side_effect=fake_run_match),
            mock.patch.object(ladder, "run_ordo", side_effect=ordo_within_tol_run),
            mock.patch.object(measure, "engine_identity", return_value={"name": "Target"}),
            mock.patch.object(measure, "fastchess_identity", return_value={"path": "fake"}),
            mock.patch.object(measure, "git_identity", return_value={"commit": "fake"}),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            assert ladder.cmd_run(make_run_args(work_tol)) == 0

        # cmd_calibrate: база Anchor1 declared=1500, Ordo вернул 1700 —
        # ошибка до --write-csv (anchors.csv не тронут) и до отчёта.
        anchors_calib = write_anchors(
            "mismatch_calib",
            [
                ["Anchor1", "./e", "", "", "1500", "", ""],
                ["Anchor2", "./e", "", "", "1500", "", ""],
            ],
        )
        calib_sha_before = ladder.sha256_file(anchors_calib)

        def ordo_shifted_calib(ordo, pgn_path, *, anchors=None, single_anchor=None, out_dir=None, simulations=None):
            return {"Anchor1": entry(1700.0), "Anchor2": entry(1500.0)}

        work_calib = root / "calibrate_shifted_base"
        calib_args = argparse.Namespace(
            simulations=10,
            pairs=1,
            anchors=str(anchors_calib),
            profile="ab-10+0.1",
            srand=None,
            fastchess=str(root / "fake-fastchess"),
            ordo=str(root / "fake-ordo"),
            work_dir=str(work_calib),
            write_csv=True,
        )
        with (
            mock.patch.object(ladder, "run_match", side_effect=fake_run_match),
            mock.patch.object(ladder, "run_ordo", side_effect=ordo_shifted_calib),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            try:
                ladder.cmd_calibrate(calib_args)
            except RuntimeError as exc:
                msg = str(exc)
                assert "Anchor1" in msg, exc
                assert "1500" in msg, exc
                assert "1700" in msg, exc
            else:
                raise AssertionError("cmd_calibrate со сдвинутой базой должен падать")
        assert ladder.sha256_file(anchors_calib) == calib_sha_before
        assert not (work_calib / "ladder-calibration.json").exists(), list(work_calib.iterdir())
        assert not (work_calib / "report.md").exists(), list(work_calib.iterdir())


def test_ladder_work_dir_file_and_ordo_columns() -> None:
    import argparse
    import contextlib
    import csv as csv_module
    import io
    from unittest import mock

    import ladder

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "fake-fastchess").write_text("fake-fastchess\n", encoding="utf-8")
        (root / "fake-fastchess").chmod(0o755)
        (root / "fake-ordo").write_text("fake-ordo\n", encoding="utf-8")
        (root / "fake-ordo").chmod(0o755)

        def write_anchors(name: str, rows: list[list[str]]) -> Path:
            path = root / f"{name}.csv"
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv_module.writer(handle)
                writer.writerow(ladder.CSV_FIELDS)
                writer.writerows(rows)
            return path

        anchors_with_ref = write_anchors(
            "with_ref",
            [
                ["Anchor1", "./e", "", "", "1500", "", ""],
                ["Ref1", "./e", "", "", "1600", "1", ""],
            ],
        )
        anchors_calib = write_anchors(
            "calib_ok",
            [
                ["Anchor1", "./e", "", "", "1500", "", ""],
                ["Anchor2", "./e", "", "", "1500", "", ""],
            ],
        )

        def make_args(anchors_path: Path, work_dir: Path):
            return argparse.Namespace(
                anchors=str(anchors_path),
                fastchess=str(root / "fake-fastchess"),
                ordo=str(root / "fake-ordo"),
                profile="ab-10+0.1",
                srand=None,
                pairs=1,
                simulations=10,
                work_dir=str(work_dir),
                write_csv=False,
                engine_cmd="./target",
                engine_name="Target",
                engine_args="",
                engine_opt=[],
                no_reference=False,
            )

        # --work-dir указывает на обычный файл: FileExistsError (как в
        # measure), а не необработанный NotADirectoryError из iterdir().
        work_file = root / "work_is_file"
        work_file.write_text("x", encoding="utf-8")
        for label, func, anchors_path in (
            ("run", ladder.cmd_run, anchors_with_ref),
            ("calibrate", ladder.cmd_calibrate, anchors_calib),
        ):
            try:
                func(make_args(anchors_path, work_file))
            except FileExistsError as exc:
                assert "не является каталогом" in str(exc), exc
            else:
                raise AssertionError(f"{label} с work-dir файлом должен падать")
            assert work_file.is_file() and work_file.read_text(encoding="utf-8") == "x"

        # Через main: код 1, печать «ошибка: …» в stderr, без трейсбека.
        argv = [
            "ladder.py", "run",
            "--anchors", str(anchors_with_ref),
            "--fastchess", str(root / "fake-fastchess"),
            "--ordo", str(root / "fake-ordo"),
            "--pairs", "1",
            "--simulations", "10",
            "--engine-cmd", "./target",
            "--engine-name", "Target",
            "--work-dir", str(work_file),
        ]
        err = io.StringIO()
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stderr(err):
            rc = ladder.main()
        assert rc == 1, rc
        err_text = err.getvalue()
        assert "ошибка:" in err_text, err_text
        assert "не является каталогом" in err_text, err_text
        assert "Traceback" not in err_text, err_text

        # run_ordo: ordo.csv без обязательной колонки POINTS и с нечисловым
        # RATING — понятные ValueError/RuntimeError, а не KeyError/ValueError
        # из голого парсинга. Фейковый ordo пишет готовый CSV по флагу -c.
        def make_fake_ordo(name: str, csv_text: str) -> Path:
            script = root / name
            _write_python_executable(
                script,
                "import sys\n"
                "args = sys.argv[1:]\n"
                "out = args[args.index('-c') + 1]\n"
                f"open(out, 'w', encoding='utf-8').write({csv_text!r})\n",
            )
            return script

        ordo_out = root / "ordo_out"
        ordo_out.mkdir()
        pgn = root / "empty.pgn"
        pgn.write_text("", encoding="utf-8")

        def expect_ordo_error(fake: Path, *parts: str) -> None:
            try:
                ladder.run_ordo(
                    fake, pgn, anchors=None, single_anchor=None,
                    out_dir=ordo_out, simulations=10,
                )
            except (ValueError, RuntimeError) as exc:
                for part in parts:
                    assert part in str(exc), exc
            else:
                raise AssertionError("run_ordo должен падать на битом ordo.csv")

        expect_ordo_error(
            make_fake_ordo(
                "ordo_no_points",
                "PLAYER,RATING,ERROR,PLAYED,(%)\n"
                "Target,1500,10,2,50.0\n",
            ),
            "POINTS",
        )
        expect_ordo_error(
            make_fake_ordo(
                "ordo_bad_rating",
                "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
                "Target,banana,10,1.0,2,50.0\n",
            ),
            "RATING",
            "Target",
        )
        # Неконечные/отрицательные числа не проходят: ERROR=inf раньше давал
        # fail-open drift (abs(delta) <= inf).
        for fake_name, csv_text, field in (
            (
                "ordo_error_inf",
                "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
                "Target,1500,inf,1.0,2,50.0\n",
                "ERROR",
            ),
            (
                "ordo_error_nan",
                "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
                "Target,1500,nan,1.0,2,50.0\n",
                "ERROR",
            ),
            (
                "ordo_error_neg",
                "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
                "Target,1500,-5,1.0,2,50.0\n",
                "ERROR",
            ),
            (
                "ordo_rating_nan",
                "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
                "Target,nan,10,1.0,2,50.0\n",
                "RATING",
            ),
            (
                "ordo_rating_inf",
                "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
                "Target,inf,10,1.0,2,50.0\n",
                "RATING",
            ),
            (
                "ordo_points_inf",
                "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
                "Target,1500,10,inf,2,50.0\n",
                "POINTS",
            ),
            (
                "ordo_percent_nan",
                "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
                "Target,1500,10,1.0,2,nan\n",
                "(%)",
            ),
            (
                "ordo_played_bad",
                "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
                "Target,1500,10,1.0,2.5,50.0\n",
                "PLAYED",
            ),
        ):
            expect_ordo_error(make_fake_ordo(fake_name, csv_text), field, "Target", ":2:")
        # Дублирующийся PLAYER молча перезаписывался — теперь ValueError
        # с именем и обоими номерами строк.
        expect_ordo_error(
            make_fake_ordo(
                "ordo_duplicate_player",
                "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
                "Target,1500,10,1.0,2,50.0\n"
                "Target,1510,10,1.0,2,50.0\n",
            ),
            "дублирующийся",
            "Target",
            ":3:",
            "2",
        )
        # Диапазоны Ordo: PLAYED >= 0, POINTS >= 0, (%) в [0, 100] —
        # нарушение ValueError с полем, игроком и номером строки.
        for fake_name, csv_text, field in (
            (
                "ordo_played_neg",
                "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
                "Target,1500,10,1.0,-3,50.0\n",
                "PLAYED",
            ),
            (
                "ordo_points_neg",
                "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
                "Target,1500,10,-2.0,2,50.0\n",
                "POINTS",
            ),
            (
                "ordo_percent_over",
                "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
                "Target,1500,10,1.0,2,150.0\n",
                "(%)",
            ),
            (
                "ordo_percent_neg",
                "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
                "Target,1500,10,1.0,2,-1.0\n",
                "(%)",
            ),
        ):
            expect_ordo_error(make_fake_ordo(fake_name, csv_text), field, "Target", ":2:")
        good = make_fake_ordo(
            "ordo_good",
            "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
            "Target,1500,10,1.0,2,50.0\n",
        )
        ratings = ladder.run_ordo(
            good, pgn, anchors=None, single_anchor=None,
            out_dir=ordo_out, simulations=10,
        )
        assert ratings["Target"]["rating"] == 1500.0, ratings
        assert ratings["Target"]["points"] == 1.0, ratings
        assert ratings["Target"]["played"] == 2, ratings

        # Согласованность POINTS/PLAYED/(%): POINTS > PLAYED и процент,
        # не равный 100*POINTS/PLAYED, — ValueError с полями и игроком.
        expect_ordo_error(
            make_fake_ordo(
                "ordo_points_over_played",
                "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
                "Target,1500,10,999,2,50.0\n",
            ),
            "POINTS",
            "PLAYED",
            "Target",
            ":2:",
        )
        expect_ordo_error(
            make_fake_ordo(
                "ordo_percent_mismatch",
                "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
                "Target,1500,10,1.0,2,90.0\n",
            ),
            "(%)",
            "Target",
            ":2:",
        )
        expect_ordo_error(
            make_fake_ordo(
                "ordo_zero_played_percent",
                "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
                "Target,1500,10,0,0,50.0\n",
            ),
            "PLAYED=0",
            "Target",
            ":2:",
        )
        # Строгие числовые токены: голый float()/int() принимал
        # подчёркивания («1_500»/«1_0») и экспоненту («1.5e3»). Теперь —
        # ValueError с полем, игроком, номером строки и значением.
        for fake_name, csv_text, field, bad_token in (
            (
                "ordo_rating_underscore",
                "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
                "Target,1_500,10,1.0,2,50.0\n",
                "RATING",
                "1_500",
            ),
            (
                "ordo_played_underscore",
                "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
                "Target,1500,10,1.0,1_0,50.0\n",
                "PLAYED",
                "1_0",
            ),
            (
                "ordo_points_exponent",
                "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
                "Target,1500,10,1.5e3,2,50.0\n",
                "POINTS",
                "1.5e3",
            ),
            (
                "ordo_percent_underscore",
                "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
                "Target,1500,10,1.0,2,1_0\n",
                "(%)",
                "1_0",
            ),
            (
                "ordo_error_underscore",
                "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
                "Target,1500,1_0,1.0,2,50.0\n",
                "ERROR",
                "1_0",
            ),
        ):
            expect_ordo_error(
                make_fake_ordo(fake_name, csv_text), field, "Target", ":2:", bad_token
            )
        # Согласованные строки проходят: 13/26 = 50.0%, 0/0 = 0%;
        # сумма POINTS (13) == sum(PLAYED)/2 (26/2).
        consistent = make_fake_ordo(
            "ordo_consistent",
            "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
            "Target,1500,10,13,26,50.0\n"
            "Other,1400,10,0,0,0.0\n",
        )
        ratings_consistent = ladder.run_ordo(
            consistent, pgn, anchors=None, single_anchor=None,
            out_dir=ordo_out, simulations=10,
        )
        assert ratings_consistent["Target"]["points"] == 13, ratings_consistent
        assert ratings_consistent["Target"]["played"] == 26, ratings_consistent
        assert ratings_consistent["Target"]["percent"] == 50.0, ratings_consistent
        assert ratings_consistent["Other"]["played"] == 0, ratings_consistent

        # Строгий заголовок: дублирующаяся колонка RATING не должна молча
        # оставлять последнее значение (9999 вместо 1500); неизвестная
        # колонка тоже отвергается. Реальный Ordo-вывод с колонкой «#»
        # проходит и даёт рейтинг Target, а не дубля.
        expect_ordo_error(
            make_fake_ordo(
                "ordo_duplicate_rating_column",
                "PLAYER,RATING,ERROR,POINTS,PLAYED,(%),RATING\n"
                "Target,1500,10,1.0,2,50.0,9999\n",
            ),
            "дублирующиеся",
            "RATING",
            ":1:",
        )
        expect_ordo_error(
            make_fake_ordo(
                "ordo_unknown_column",
                "PLAYER,RATING,ERROR,POINTS,PLAYED,(%),EXTRA\n"
                "Target,1500,10,1.0,2,50.0,x\n",
            ),
            "недопустимые",
            "EXTRA",
            ":1:",
        )
        # Строгая длина строк: лишнее и недостающее поля — ValueError
        # с номером строки (DictReader раньше молча принимал обе).
        expect_ordo_error(
            make_fake_ordo(
                "ordo_extra_field",
                "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
                "Target,1500,10,1.0,2,50.0,extra\n",
            ),
            "лишнее поле",
            ":2:",
        )
        expect_ordo_error(
            make_fake_ordo(
                "ordo_missing_field",
                "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
                "Target,1500,10,1.0,2\n",
            ),
            "мало полей",
            ":2:",
        )
        # Реальный заголовок Ordo ("#","PLAYER",...) с кавычками проходит;
        # вариант без «#» выше (все фейки) — тоже.
        real_header = make_fake_ordo(
            "ordo_real_header",
            '"#","PLAYER","RATING","ERROR","POINTS","PLAYED","(%)"\n'
            '1,"Target",1500,10,1.0,2,50.0\n',
        )
        ratings_real = ladder.run_ordo(
            real_header, pgn, anchors=None, single_anchor=None,
            out_dir=ordo_out, simulations=10,
        )
        assert ratings_real["Target"]["rating"] == 1500.0, ratings_real

        # Пустой PLAYER при непустых остальных полях — ValueError с
        # номером строки, а не молчаливый пропуск; полностью пустая
        # строка (пустые строки и строка из пустых полей) проходит.
        expect_ordo_error(
            make_fake_ordo(
                "ordo_empty_player",
                "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
                ",9999,nan,999,2,50.0\n",
            ),
            "пустой PLAYER",
            ":2:",
        )
        with_blank_lines = make_fake_ordo(
            "ordo_blank_lines",
            "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
            "\n"
            ",,,,,\n"
            "Target,1500,10,1.0,2,50.0\n",
        )
        ratings_blank = ladder.run_ordo(
            with_blank_lines, pgn, anchors=None, single_anchor=None,
            out_dir=ordo_out, simulations=10,
        )
        assert ratings_blank["Target"]["rating"] == 1500.0, ratings_blank
        assert len(ratings_blank) == 1, ratings_blank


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


def test_validate_bench_repeat_seed_guard() -> None:
    from types import SimpleNamespace

    import validate_bench

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        work_dir = root / "validation-work"
        args = SimpleNamespace(
            fastchess=str(root / "fake-fastchess"),
            senpai=str(root / "fake-senpai"),
            work_dir=str(work_dir),
            repeat_seed=validate_bench.FIRST_REPEAT_SEED,
        )
        try:
            validate_bench.validate(args)
        except ValueError as exc:
            assert "repeat-seed" in str(exc), exc
            assert str(validate_bench.FIRST_REPEAT_SEED) in str(exc), exc
        else:
            raise AssertionError("repeat_seed == FIRST_REPEAT_SEED должен отвергаться")
        # Отказ до создания work dir и любых запусков.
        assert not work_dir.exists(), work_dir

        # repeat_seed вне uint64 — тоже ранний ValueError до work_dir.
        for bad_seed in (-1, 2**64, True):
            bad_work = root / "validation-work-bad"
            bad_args = SimpleNamespace(
                fastchess=str(root / "fake-fastchess"),
                senpai=str(root / "fake-senpai"),
                work_dir=str(bad_work),
                repeat_seed=bad_seed,
            )
            try:
                validate_bench.validate(bad_args)
            except ValueError as exc:
                assert "--repeat-seed" in str(exc), exc
                assert "uint64" in str(exc), exc
            else:
                raise AssertionError(f"repeat_seed={bad_seed!r} должен отвергаться")
            assert not bad_work.exists(), bad_work

        # --sprt-max-pairs/--noop-pairs/--repeat-pairs/--fake-pairs: 0/-1 —
        # ранний ValueError с именем флага до создания work_dir.
        flag_for = {
            "fake_pairs": "--fake-pairs",
            "sprt_max_pairs": "--sprt-max-pairs",
            "noop_pairs": "--noop-pairs",
            "repeat_pairs": "--repeat-pairs",
        }
        valid_pairs = {
            "fake_pairs": 100,
            "sprt_max_pairs": 200,
            "noop_pairs": 50,
            "repeat_pairs": 50,
        }
        for field_name, flag in flag_for.items():
            for bad_value in (0, -1):
                bad_work2 = root / f"validation-{field_name}-{bad_value}"
                kwargs = dict(valid_pairs)
                kwargs[field_name] = bad_value
                bad_args2 = SimpleNamespace(
                    fastchess=str(root / "fake-fastchess"),
                    senpai=str(root / "fake-senpai"),
                    work_dir=str(bad_work2),
                    repeat_seed=20261216,
                    **kwargs,
                )
                try:
                    validate_bench.validate(bad_args2)
                except ValueError as exc:
                    assert flag in str(exc), (field_name, exc)
                    assert ">= 1" in str(exc), (field_name, exc)
                else:
                    raise AssertionError(
                        f"{field_name}={bad_value!r} должен отвергаться"
                    )
                assert not bad_work2.exists(), bad_work2

        # fake_pairs кратен 10 (контракт fake_expected_ci): 5 и 15 —
        # ValueError с именем флага до создания work_dir.
        for bad_fake in (5, 15):
            bad_work3 = root / f"validation-fake-mult10-{bad_fake}"
            bad_args3 = SimpleNamespace(
                fastchess=str(root / "fake-fastchess"),
                senpai=str(root / "fake-senpai"),
                work_dir=str(bad_work3),
                repeat_seed=20261216,
                fake_pairs=bad_fake,
                sprt_max_pairs=200,
                noop_pairs=50,
                repeat_pairs=50,
            )
            try:
                validate_bench.validate(bad_args3)
            except ValueError as exc:
                assert "--fake-pairs" in str(exc), exc
                assert "кратным 10" in str(exc), exc
            else:
                raise AssertionError(f"fake_pairs={bad_fake!r} должен отвергаться")
            assert not bad_work3.exists(), bad_work3

        # Поля путей fastchess/senpai/work_dir со значением None (или
        # пустой строкой/bool) — ранний ValueError с именем флага, а не
        # TypeError из Path(None); work_dir не создаётся.
        for field_name, bad_value, flag in (
            ("work_dir", None, "--work-dir"),
            ("work_dir", "", "--work-dir"),
            ("work_dir", True, "--work-dir"),
            ("fastchess", None, "--fastchess"),
            ("fastchess", "", "--fastchess"),
            ("senpai", None, "--senpai"),
            ("senpai", "   ", "--senpai"),
        ):
            bad_work_path = root / f"validation-path-{field_name}-{abs(hash(repr(bad_value))) % 10**8}"
            path_kwargs = {
                "fastchess": str(root / "fake-fastchess"),
                "senpai": str(root / "fake-senpai"),
                "work_dir": str(bad_work_path),
            }
            if field_name == "work_dir":
                path_kwargs["work_dir"] = bad_value
            else:
                path_kwargs[field_name] = bad_value
            bad_path_args = SimpleNamespace(repeat_seed=20261216, **path_kwargs)
            try:
                validate_bench.validate(bad_path_args)
            except ValueError as exc:
                assert flag in str(exc), (field_name, bad_value, exc)
                assert "непустым путём" in str(exc), exc
                assert repr(bad_value) in str(exc), exc
            except TypeError as exc:
                raise AssertionError(
                    f"{field_name}={bad_value!r} должен давать ValueError, не TypeError: {exc}"
                ) from exc
            else:
                raise AssertionError(f"{field_name}={bad_value!r} должен отвергаться")
            assert not bad_work_path.exists(), (field_name, bad_value)

        # senpai при skip_senpai=False по-прежнему обязателен: ""/None —
        # ранний ValueError с --senpai до создания work_dir.
        for suffix, bad_senpai in (("empty", ""), ("none", None)):
            senpai_work = root / f"validation-senpai-noskip-{suffix}"
            senpai_args = SimpleNamespace(
                fastchess=str(root / "fake-fastchess"),
                senpai=bad_senpai,
                work_dir=str(senpai_work),
                repeat_seed=20261216,
                skip_senpai=False,
            )
            try:
                validate_bench.validate(senpai_args)
            except ValueError as exc:
                assert "--senpai" in str(exc), exc
            else:
                raise AssertionError(
                    f"senpai={bad_senpai!r} при skip_senpai=False должен падать"
                )
            assert not senpai_work.exists(), senpai_work

        # fastchess/work_dir валидируются всегда, даже при skip_senpai=True
        # (и даже при пустом senpai, который в этом режиме не нужен).
        for field_name, bad_value, flag in (
            ("fastchess", None, "--fastchess"),
            ("fastchess", "", "--fastchess"),
            ("work_dir", None, "--work-dir"),
            ("work_dir", "", "--work-dir"),
        ):
            always_work = root / f"validation-always-{field_name}-{abs(hash(repr(bad_value))) % 10**8}"
            always_kwargs = {
                "fastchess": str(root / "fake-fastchess"),
                "senpai": "",
                "work_dir": str(always_work),
                "repeat_seed": 20261216,
                "skip_senpai": True,
            }
            always_kwargs[field_name] = bad_value
            always_args = SimpleNamespace(**always_kwargs)
            try:
                validate_bench.validate(always_args)
            except ValueError as exc:
                assert flag in str(exc), (field_name, bad_value, exc)
            else:
                raise AssertionError(
                    f"{field_name}={bad_value!r} при skip_senpai=True должен падать"
                )
            assert not always_work.exists(), (field_name, bad_value)

        # --work-dir обычный файл: FileExistsError с понятным сообщением
        # (раньше — необработанный NotADirectoryError из iterdir()), а сам
        # файл не удаляется и не модифицируется. main ловит OSError и
        # превращает в «ошибка: …» с кодом 1 без трейсбека.
        work_file = root / "validation-work-is-file"
        work_file.write_text("keep-me", encoding="utf-8")
        file_args = SimpleNamespace(
            fastchess=str(root / "fake-fastchess"),
            senpai=str(root / "fake-senpai"),
            work_dir=str(work_file),
            repeat_seed=20261216,
            fake_pairs=100,
            sprt_max_pairs=200,
            noop_pairs=50,
            repeat_pairs=50,
        )
        try:
            validate_bench.validate(file_args)
        except FileExistsError as exc:
            assert "не является каталогом" in str(exc), exc
            assert str(work_file) in str(exc), exc
        else:
            raise AssertionError("work_dir-файл должен отвергаться FileExistsError")
        assert work_file.is_file()
        assert work_file.read_text(encoding="utf-8") == "keep-me"

        # R16: отсутствующие поля Namespace получают дефолты argparse в
        # начале validate() и записываются обратно в args. Раньше
        # SimpleNamespace без fake_pairs/sprt_max_pairs/noop_pairs/
        # repeat_pairs проходил раннюю проверку (getattr с дефолтом),
        # создавал work_dir, запускал selfcheck и падал AttributeError
        # на прямых обращениях args.fake_pairs дальше по тексту (и
        # AttributeError на args.repeat_seed при его отсутствии).
        # Тяжёлые части замоканы: run_case (движки), measure.selfcheck и
        # subprocess-запуск этого же smoke (иначе рекурсия); остальной
        # путь validate() — настоящий, с --skip-senpai.
        import contextlib
        import io
        from unittest import mock

        class _FakeSmokeProc:
            returncode = 0
            stdout = ""
            stderr = ""

        defaults_work = root / "validation-defaults-work"
        defaults_args = SimpleNamespace(
            fastchess=str(root / "fake-fastchess"),
            senpai=str(root / "fake-senpai"),
            work_dir=str(defaults_work),
            skip_senpai=True,
            # repeat_seed, fake_pairs, sprt_max_pairs, noop_pairs,
            # repeat_pairs намеренно отсутствуют.
        )
        with (
            mock.patch.object(
                validate_bench, "run_case", lambda *a, **k: (None, "mocked run_case")
            ),
            mock.patch.object(validate_bench.measure, "selfcheck", lambda: None),
            mock.patch("subprocess.run", return_value=_FakeSmokeProc()),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            rc = validate_bench.validate(defaults_args)
        # skip_senpai-сценарии помечены skipped -> неполный прогон (2),
        # но главное — нет AttributeError и дефолты применены к args.
        assert rc == 2, rc
        assert defaults_args.repeat_seed == 20261216, defaults_args
        assert defaults_args.fake_pairs == 100, defaults_args
        assert defaults_args.sprt_max_pairs == 200, defaults_args
        assert defaults_args.noop_pairs == 50, defaults_args
        assert defaults_args.repeat_pairs == 50, defaults_args
        assert (defaults_work / "validation.md").is_file()

        # senpai="" / None / отсутствует при skip_senpai=True проходит
        # раннюю валидацию: путь не используется (ветка skip ниже),
        # тяжёлые части замоканы как в defaults-тесте выше.
        for suffix, with_senpai, bad_senpai in (
            ("empty", True, ""),
            ("none", True, None),
            ("absent", False, None),
        ):
            senpai_skip_work = root / f"validation-senpai-skip-{suffix}"
            senpai_kwargs = {
                "fastchess": str(root / "fake-fastchess"),
                "work_dir": str(senpai_skip_work),
                "skip_senpai": True,
            }
            if with_senpai:
                senpai_kwargs["senpai"] = bad_senpai
            senpai_skip_args = SimpleNamespace(**senpai_kwargs)
            with (
                mock.patch.object(
                    validate_bench, "run_case", lambda *a, **k: (None, "mocked run_case")
                ),
                mock.patch.object(validate_bench.measure, "selfcheck", lambda: None),
                mock.patch("subprocess.run", return_value=_FakeSmokeProc()),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                rc_skip = validate_bench.validate(senpai_skip_args)
            assert rc_skip == 2, (suffix, rc_skip)
            assert (senpai_skip_work / "validation.md").is_file(), suffix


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


def test_tactics_worker_info_string_error() -> None:
    import shlex

    import tactics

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


def test_empty_engine_names_rejected() -> None:
    import argparse
    from unittest import mock

    import ladder
    import tactics

    # Валидатор напрямую: хорошее имя проходит как есть; пустое,
    # пробельное, с пробелами по краям, с переводом строки и не-строка —
    # ValueError.
    assert measure.validate_engine_name("PikeP3") == "PikeP3"
    assert measure.validate_engine_name("My Engine 2") == "My Engine 2"
    for bad in ("", " ", "  ", " Pike", "Pike ", "Pi\nke", "Pike\t", 'A"B', "A\\B", None, 123, True):
        try:
            measure.validate_engine_name(bad)  # type: ignore[arg-type]
        except ValueError as exc:
            assert "имя движка" in str(exc), exc
        else:
            raise AssertionError(f"имя движка {bad!r} должно отвергаться")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        fake_fastchess = root / "fake-fastchess"
        fake_fastchess.write_text("fake\n", encoding="utf-8")
        fake_fastchess.chmod(0o755)
        calib = measure.resolve_profile("calibration")

        # measure.run_measurement: пустое/пробельное a.name и b.name —
        # ValueError до создания out_dir (и до запуска fastchess).
        for tag, a_name, b_name in (
            ("a_empty", "", "B"),
            ("a_space", " ", "B"),
            ("b_empty", "A", ""),
            ("b_space", "A", " "),
            ("a_edge_space", " A", "B"),
            ("a_quote", 'A"B', "B"),
            ("b_backslash", "A", "A\\B"),
        ):
            out_dir = root / f"out_{tag}"
            try:
                measure.run_measurement(
                    a=measure.EngineSpec(name=a_name, cmd="./a"),
                    b=measure.EngineSpec(name=b_name, cmd="./b"),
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
            except ValueError as exc:
                assert "имя движка" in str(exc), exc
            else:
                raise AssertionError(f"run_measurement с именами {a_name!r}/{b_name!r} должен падать")
            assert not out_dir.exists(), (tag, out_dir)

        # tactics.cmd_run: пустое/пробельное --engine-name — ValueError
        # до out_dir/манифеста (имя первое в cmd_run).
        for tag, bad_name in (("empty", ""), ("space", " "), ("quote", 'A"B'), ("backslash", "A\\B")):
            out_dir = root / f"tactics_out_{tag}"
            args = argparse.Namespace(
                engine_name=bad_name,
                engine_cmd="./engine",
                engine_args="",
                engine_opt=[],
                timeout=10.0,
                movetime_ms=100,
                suite=str(root / "missing.epd"),
                sha256=tactics.EXPECTED_SHA,
                jobs=1,
                out_dir=str(out_dir),
                allow_small=True,
            )
            try:
                tactics.cmd_run(args)
            except ValueError as exc:
                assert "--engine-name" in str(exc), exc
            else:
                raise AssertionError(f"tactics cmd_run с engine_name={bad_name!r} должен падать")
            assert not out_dir.exists(), (tag, out_dir)

        # ladder.cmd_run: пустое/пробельное --engine-name — ValueError
        # до work_dir/матчей.
        for tag, bad_name in (("empty", ""), ("space", " "), ("quote", 'A"B'), ("backslash", "A\\B")):
            work_dir = root / f"ladder_out_{tag}"
            args = argparse.Namespace(
                simulations=10,
                pairs=1,
                engine_name=bad_name,
                engine_cmd="./target",
                engine_args="",
                engine_opt=[],
                anchors=str(root / "anchors.csv"),
                fastchess=str(fake_fastchess),
                ordo=str(root / "fake-ordo"),
                profile="ab-10+0.1",
                srand=None,
                work_dir=str(work_dir),
                write_csv=False,
                no_reference=False,
            )
            with mock.patch.object(ladder, "run_match") as m_match:
                try:
                    ladder.cmd_run(args)
                except ValueError as exc:
                    assert "--engine-name" in str(exc), exc
                else:
                    raise AssertionError(
                        f"ladder cmd_run с engine_name={bad_name!r} должен падать"
                    )
                assert m_match.call_count == 0, m_match.call_count
            assert not work_dir.exists(), (tag, work_dir)


def test_tactics_compare_move_legality() -> None:
    import argparse
    import contextlib
    import io
    import json

    import tactics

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


def test_ladder_missing_tools_precheck() -> None:
    import argparse
    import csv as csv_module
    from unittest import mock

    import ladder

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        dummy_fastchess = root / "fake-fastchess"
        dummy_fastchess.write_text("fake-fastchess\n", encoding="utf-8")
        dummy_fastchess.chmod(0o755)
        dummy_ordo = root / "fake-ordo"
        dummy_ordo.write_text("fake-ordo\n", encoding="utf-8")
        dummy_ordo.chmod(0o755)
        missing_fastchess = root / "no-fastchess"
        missing_ordo = root / "no-ordo"

        def write_anchors(name: str, rows: list[list[str]]) -> Path:
            path = root / f"{name}.csv"
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv_module.writer(handle)
                writer.writerow(ladder.CSV_FIELDS)
                writer.writerows(rows)
            return path

        anchors_run = write_anchors(
            "tools_run",
            [
                ["Anchor1", "./e", "", "", "1500", "", ""],
                ["Ref1", "./e", "", "", "1600", "1", ""],
            ],
        )
        anchors_calib = write_anchors(
            "tools_calib",
            [
                ["Anchor1", "./e", "", "", "1500", "", ""],
                ["Anchor2", "./e", "", "", "1500", "", ""],
            ],
        )

        def make_args(fastchess: Path, ordo: Path, work_dir: Path, anchors_path: Path):
            return argparse.Namespace(
                anchors=str(anchors_path),
                fastchess=str(fastchess),
                ordo=str(ordo),
                profile="ab-10+0.1",
                srand=None,
                pairs=1,
                simulations=10,
                work_dir=str(work_dir),
                write_csv=False,
                engine_cmd="./target",
                engine_name="Target",
                engine_args="",
                engine_opt=[],
                no_reference=False,
            )

        # Несуществующие fastchess/ordo: FileNotFoundError до work_dir,
        # run_match/run_ordo не вызываются (ни run, ни calibrate).
        for label, func, anchors_path in (
            ("run", ladder.cmd_run, anchors_run),
            ("calibrate", ladder.cmd_calibrate, anchors_calib),
        ):
            for case, fastchess, ordo, part in (
                ("no_fastchess", missing_fastchess, dummy_ordo, "fastchess не найден"),
                ("no_ordo", dummy_fastchess, missing_ordo, "Ordo не найден"),
            ):
                work_dir = root / f"tools_{label}_{case}"
                args = make_args(fastchess, ordo, work_dir, anchors_path)
                with (
                    mock.patch.object(ladder, "run_match") as m_match,
                    mock.patch.object(ladder, "run_ordo") as m_ordo,
                ):
                    try:
                        func(args)
                    except FileNotFoundError as exc:
                        assert part in str(exc), exc
                    else:
                        raise AssertionError(
                            f"{label}/{case} должен падать до work_dir"
                        )
                    assert m_match.call_count == 0, (label, case, m_match.call_count)
                    assert m_ordo.call_count == 0, (label, case, m_ordo.call_count)
                assert not work_dir.exists(), (label, case, work_dir)


def test_r20_regressions() -> None:
    import argparse
    import contextlib
    import csv as csv_module
    import io
    import json
    import shlex
    from unittest import mock

    import ladder
    import tactics

    start_fen = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"

    # --- measure: дисбаланс скобок и для пустого после очистки movetext ---
    for bad in ("(", "(e2e4", ")"):
        _found, err = measure._movetext_result_validation(bad)
        assert err is not None and ("дисбаланс" in err or "скоб" in err), (bad, err)
    for ok_text, expected in (("1-0", "1-0"), ("*", "*"), ("", None)):
        found, err = measure._movetext_result_validation(ok_text)
        assert err is None and found == expected, (ok_text, found, err)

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

        # --- ladder: якорь с управляющими символами/табом -> ValueError ---
        def write_anchors(name: str, rows: list[list[str]]) -> Path:
            path = root / f"{name}.csv"
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv_module.writer(handle)
                writer.writerow(ladder.CSV_FIELDS)
                writer.writerows(rows)
            return path

        for i, bad_anchor in enumerate(("Pi\tke", "A\x01B")):
            bad_path = write_anchors(
                f"r20_bad_anchor_{i}", [[bad_anchor, "./e", "", "", "1500", "", ""]]
            )
            try:
                ladder.read_anchors(bad_path)
            except ValueError as exc:
                msg = str(exc)
                assert "anchors.csv:2:" in msg and "имя якоря" in msg, exc
            else:
                raise AssertionError(f"имя якоря {bad_anchor!r} должно отвергаться")
        # Слеш в имени якоря валиден как имя (безопасный путь даст helper ниже).
        slash_rows = ladder.read_anchors(
            write_anchors("r20_slash_anchor", [["../anchor", "./e", "", "", "1500", "", ""]])
        )
        assert slash_rows[0]["name"] == "../anchor", slash_rows

        # --- ladder helper безопасного имени каталога матча ---
        # Обычное простое имя сохраняется как есть; traversal-имя теперь
        # получает slug+hash (R21), а не прежний точный ".._evil-vs-Anchor1":
        # проверяем свойства (безопасный компонент, длина, детерминизм).
        plain_safe = ladder._safe_match_dir_name("Target-vs-Anchor1")
        assert plain_safe == ladder._safe_match_dir_name("Target-vs-Anchor1"), plain_safe
        assert plain_safe.startswith("Target-vs-Anchor1-"), plain_safe
        assert "/" not in plain_safe and "\\" not in plain_safe, plain_safe
        evil_safe = ladder._safe_match_dir_name("../evil-vs-Anchor1")
        assert evil_safe != ".._evil-vs-Anchor1", evil_safe
        assert "/" not in evil_safe and "\\" not in evil_safe, evil_safe
        assert evil_safe not in {".", ".."}, evil_safe
        assert len(evil_safe.encode("utf-8")) <= 180, evil_safe
        assert evil_safe == ladder._safe_match_dir_name("../evil-vs-Anchor1"), evil_safe
        # A/B и A_B обязаны различаться: старая замена была неинъективна.
        assert ladder._safe_match_dir_name("A/B") != ladder._safe_match_dir_name("A_B")
        for raw in ("../anchor", "../../evil", "..", ".", "", "/", "a/b\\c", "A B", "X" * 300):
            safe = ladder._safe_match_dir_name(raw)
            assert safe and "/" not in safe and "\\" not in safe, (raw, safe)
            assert safe not in {".", ".."}, (raw, safe)
            assert len(safe.encode("utf-8")) <= 180, (raw, safe)
            assert safe == ladder._safe_match_dir_name(raw), (raw, safe)

        # --- ladder: неисполняемый внешний тул -> PermissionError до work_dir ---
        fastchess = root / "r20-fastchess"
        fastchess.write_text("fake\n", encoding="utf-8")
        fastchess.chmod(0o644)
        ordo = root / "r20-ordo"
        ordo.write_text("fake\n", encoding="utf-8")
        ordo.chmod(0o755)
        anchors_run = write_anchors(
            "r20_tools_run",
            [
                ["Anchor1", "./e", "", "", "1500", "", ""],
                ["Ref1", "./e", "", "", "1600", "1", ""],
            ],
        )
        anchors_calib = write_anchors(
            "r20_tools_calib",
            [
                ["Anchor1", "./e", "", "", "1500", "", ""],
                ["Anchor2", "./e", "", "", "1500", "", ""],
            ],
        )

        def ladder_args(work_dir: Path, anchors_path: Path, engine_name: str = "Target"):
            return argparse.Namespace(
                anchors=str(anchors_path),
                fastchess=str(fastchess),
                ordo=str(ordo),
                profile="ab-10+0.1",
                srand=None,
                pairs=1,
                simulations=10,
                work_dir=str(work_dir),
                write_csv=False,
                engine_cmd="./target",
                engine_name=engine_name,
                engine_args="",
                engine_opt=[],
                no_reference=False,
            )

        for label, func, anchors_path in (
            ("run", ladder.cmd_run, anchors_run),
            ("calibrate", ladder.cmd_calibrate, anchors_calib),
        ):
            work_dir = root / f"r20_nonexec_{label}"
            with (
                mock.patch.object(ladder, "run_match") as m_match,
                mock.patch.object(ladder, "run_ordo") as m_ordo,
            ):
                try:
                    func(ladder_args(work_dir, anchors_path))
                except PermissionError as exc:
                    assert "fastchess не исполняемый" in str(exc), exc
                else:
                    raise AssertionError(f"{label} с неисполняемым fastchess должен падать")
                assert m_match.call_count == 0 and m_ordo.call_count == 0, (
                    label,
                    m_match.call_count,
                    m_ordo.call_count,
                )
            assert not work_dir.exists(), (label, work_dir)

        # Неисполняемый Ordo — тоже PermissionError (не FileNotFoundError).
        fastchess.chmod(0o755)
        ordo.chmod(0o644)
        work_dir = root / "r20_nonexec_ordo"
        try:
            ladder.cmd_run(ladder_args(work_dir, anchors_run))
        except PermissionError as exc:
            assert "Ordo не исполняемый" in str(exc), exc
        else:
            raise AssertionError("cmd_run с неисполняемым Ordo должен падать")
        assert not work_dir.exists(), work_dir
        ordo.chmod(0o755)

        # --- ladder cmd_run: path traversal в engine_name остаётся внутри ---
        seen_match_names: list[str] = []

        def fake_run_match(work_dir_, name, fastchess_, profile_name, profile, a, b, pairs):
            seen_match_names.append(name)
            match_dir = Path(work_dir_) / name
            match_dir.mkdir(parents=True, exist_ok=True)
            (match_dir / "games.pgn").write_text(
                '[Event "fake"]\n\n1. e2e4 e7e5 1-0\n', encoding="utf-8"
            )
            return {
                "ok": True,
                "checks": [],
                "analysis": {
                    "wins": 1,
                    "draws": 0,
                    "losses": 1,
                    "score": 0.5,
                    "pairs": pairs,
                    "penta": {"elo": 0.0, "ci_low": -10.0, "ci_high": 10.0},
                },
            }

        def entry(rating: float) -> dict:
            return {
                "rating": rating,
                "error": 20.0,
                "points": 1.0,
                "played": 2,
                "percent": 50.0,
            }

        anchors_no_ref = write_anchors(
            "r20_traversal", [["Anchor1", "./e", "", "", "1500", "", ""]]
        )
        for tag, evil_name in (("evil1", "../evil"), ("evil2", "../../evil")):
            seen_match_names.clear()
            work_dir = root / f"r20_work_{tag}"
            args = ladder_args(work_dir, anchors_no_ref, engine_name=evil_name)
            args.no_reference = True

            def fake_run_ordo(ordo_, pgn_path, *, anchors=None, single_anchor=None,
                              out_dir=None, simulations=None, _evil=evil_name):
                return {_evil: entry(1550.0), "Anchor1": entry(1500.0)}

            with (
                mock.patch.object(ladder, "run_match", side_effect=fake_run_match),
                mock.patch.object(ladder, "run_ordo", side_effect=fake_run_ordo),
                mock.patch.object(measure, "engine_identity", return_value={"name": "x"}),
                mock.patch.object(measure, "fastchess_identity", return_value={"path": "fake"}),
                mock.patch.object(measure, "git_identity", return_value={"commit": "fake"}),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                rc = ladder.cmd_run(args)
            assert rc == 3, (tag, rc)  # no_reference -> rc 3, но каталоги внутри
            assert len(seen_match_names) == 1, seen_match_names
            safe_name = seen_match_names[0]
            assert "/" not in safe_name and "\\" not in safe_name, safe_name
            # Фактическое имя каталога — публичный helper _match_dir_name.
            assert safe_name == ladder._match_dir_name(evil_name, "Anchor1"), safe_name
            match_dir = work_dir / "matches" / safe_name
            assert match_dir.is_dir(), match_dir
            assert not (root / "evil").exists(), root / "evil"
            assert not (work_dir / "evil").exists(), work_dir / "evil"
            result = json.loads((work_dir / "result.json").read_text(encoding="utf-8"))
            # Человекочитаемое имя матча сохранено в метаданных.
            assert result["matches"][0]["match"] == f"{evil_name}-vs-Anchor1", result

        # Тот же traversal через имя якоря (`../anchor` проходит валидатор).
        seen_match_names.clear()
        anchors_evil = write_anchors(
            "r20_anchor_traversal", [["../anchor", "./e", "", "", "1500", "", ""]]
        )
        work_dir = root / "r20_work_anchor_evil"
        args = ladder_args(work_dir, anchors_evil, engine_name="Target")
        args.no_reference = True

        def fake_run_ordo_anchor(ordo_, pgn_path, *, anchors=None, single_anchor=None,
                                 out_dir=None, simulations=None):
            return {"Target": entry(1550.0), "../anchor": entry(1500.0)}

        with (
            mock.patch.object(ladder, "run_match", side_effect=fake_run_match),
            mock.patch.object(ladder, "run_ordo", side_effect=fake_run_ordo_anchor),
            mock.patch.object(measure, "engine_identity", return_value={"name": "x"}),
            mock.patch.object(measure, "fastchess_identity", return_value={"path": "fake"}),
            mock.patch.object(measure, "git_identity", return_value={"commit": "fake"}),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            rc = ladder.cmd_run(args)
        assert rc == 3, rc  # no_reference -> rc 3, но каталог внутри matches
        assert len(seen_match_names) == 1, seen_match_names
        safe_anchor_name = seen_match_names[0]
        assert "/" not in safe_anchor_name and "\\" not in safe_anchor_name, safe_anchor_name
        assert safe_anchor_name == ladder._match_dir_name("Target", "../anchor"), safe_anchor_name
        assert (work_dir / "matches" / safe_anchor_name).is_dir()
        assert not (root / "anchor").exists(), root / "anchor"
        assert not (work_dir / "anchor").exists(), work_dir / "anchor"
        result = json.loads((work_dir / "result.json").read_text(encoding="utf-8"))
        assert result["matches"][0]["match"] == "Target-vs-../anchor", result


def test_r21_regressions() -> None:
    import argparse
    import contextlib
    import csv as csv_module
    import io
    import json
    import os
    import subprocess
    import time
    from unittest import mock

    import ladder
    import tactics

    start_fen4 = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"

    def failed_names(result: dict) -> set:
        return {c["name"] for c in result["checks"] if not c["ok"]}

    def run_measurement_case(
        root: Path, tag: str, pgn_text: str, log_lines: list, pairs: int = 1
    ) -> dict:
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

        # --- measure.validate_engine_name: кавычка/обратная косая черта ---
        assert measure.validate_engine_name("My Engine 2") == "My Engine 2"
        for bad_name in ('A"B', "A\\B", 'A"B\\C', '"', "\\", 'A\\"B'):
            try:
                measure.validate_engine_name(bad_name)
            except ValueError as exc:
                assert "кавычку" in str(exc), exc
            else:
                raise AssertionError(f"engine_name={bad_name!r} должен отвергаться")
        calib_profile = measure.resolve_profile("calibration")
        dummy_fastchess = root / "r21-fake-fastchess"
        dummy_fastchess.write_text("fake\n", encoding="utf-8")
        dummy_fastchess.chmod(0o755)
        for tag, a_name, b_name in (("quote-a", 'A"B', "B"), ("slash-b", "A", "A\\B")):
            out_dir = root / f"r21_engine_out_{tag}"
            try:
                measure.run_measurement(
                    a=measure.EngineSpec(name=a_name, cmd="./a"),
                    b=measure.EngineSpec(name=b_name, cmd="./b"),
                    profile_name="calibration",
                    profile=calib_profile,
                    mode="fixed",
                    pairs=1,
                    max_pairs=None,
                    sprt=None,
                    fastchess=dummy_fastchess,
                    out_dir=out_dir,
                    srand_override=None,
                    quiet=True,
                )
            except ValueError as exc:
                assert "имя движка" in str(exc), exc
            else:
                raise AssertionError(f"run_measurement с именами {a_name!r}/{b_name!r} должен падать")
            assert not out_dir.exists(), (tag, out_dir)

        def tactics_run_args(**overrides):
            values = dict(
                engine_name="Pike",
                engine_cmd="./engine",
                engine_args="",
                engine_opt=[],
                timeout=10.0,
                movetime_ms=100,
                suite=str(root / "missing.epd"),
                sha256=tactics.EXPECTED_SHA,
                jobs=1,
                out_dir=str(root / "r21_tactics_out"),
                allow_small=True,
            )
            values.update(overrides)
            return argparse.Namespace(**values)

        for bad_name in ('A"B', "A\\B"):
            out_dir = root / "r21_tactics_bad_name_out"
            try:
                tactics.cmd_run(tactics_run_args(engine_name=bad_name, out_dir=str(out_dir)))
            except ValueError as exc:
                assert "--engine-name" in str(exc), exc
            else:
                raise AssertionError(f"tactics cmd_run с engine_name={bad_name!r} должен падать")
            assert not out_dir.exists(), out_dir

        # tactics compare payload с кавычкой/бэкслешем в engine_name.
        def compare_payload(engine_name):
            return {
                "suite_sha256": "a" * 64,
                "engine_name": engine_name,
                "movetime_ms": 100,
                "results": [],
                "positions": 0,
                "errors": 0,
            }

        for bad_name in ('A"B', "A\\B"):
            try:
                tactics._validate_compare_payload("a", "a.json", compare_payload(bad_name))
            except ValueError as exc:
                assert "engine_name" in str(exc), exc
            else:
                raise AssertionError(f"compare payload с engine_name={bad_name!r} должен падать")

        # --- ladder: инъективность _match_dir_name и длина компонента ---
        plain_pair = ladder._match_dir_name("Target", "Anchor1")
        # R22: всегда hash-суффикс; префикс человекочитаемый, имя детерминировано.
        assert plain_pair == ladder._match_dir_name("Target", "Anchor1"), plain_pair
        assert plain_pair.startswith("Target-vs-Anchor1-"), plain_pair
        pair_suffix = plain_pair[len("Target-vs-Anchor1-"):]
        assert len(pair_suffix) == 16 and all(
            ch in "0123456789abcdef" for ch in pair_suffix
        ), plain_pair
        assert ladder._safe_match_dir_name(
            "Target-vs-Anchor1-vs-Anchor2"
        ).startswith("Target-vs-Anchor1-vs-Anchor2-"), plain_pair
        assert ladder._match_dir_name("A-vs-B", "C") != ladder._match_dir_name("A", "B-vs-C")
        assert ladder._safe_match_dir_name("A/B") != ladder._safe_match_dir_name("A_B")
        assert ladder._safe_match_dir_name("A/B") != ladder._safe_match_dir_name("A B")
        assert ladder._match_dir_name("A/B", "C") != ladder._match_dir_name("A_B", "C")
        long_name = "X" * 300
        for safe in (
            ladder._safe_match_dir_name(long_name),
            ladder._match_dir_name(long_name, "Y"),
            ladder._match_dir_name("Y", long_name),
        ):
            assert "/" not in safe and "\\" not in safe and " " not in safe, safe
            assert safe not in {".", ".."}, safe
            assert len(safe.encode("utf-8")) <= 255, safe
            assert len(safe.encode("utf-8")) <= 180, safe
        assert ladder._safe_match_dir_name(long_name) == ladder._safe_match_dir_name(long_name)

        def write_anchors(name: str, rows: list) -> Path:
            path = root / f"{name}.csv"
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv_module.writer(handle)
                writer.writerow(ladder.CSV_FIELDS)
                writer.writerows(rows)
            return path

        def entry(rating: float) -> dict:
            return {
                "rating": rating,
                "error": 20.0,
                "points": 1.0,
                "played": 2,
                "percent": 50.0,
            }

        def fake_run_match(work_dir_, name, fastchess_, profile_name, profile, a, b, pairs):
            match_dir = Path(work_dir_) / name
            match_dir.mkdir(parents=True)
            (match_dir / "games.pgn").write_text(
                '[Event "fake"]\n\n1. e2e4 e7e5 1-0\n', encoding="utf-8"
            )
            return {
                "ok": True,
                "checks": [],
                "analysis": {
                    "wins": 1,
                    "draws": 0,
                    "losses": 1,
                    "score": 0.5,
                    "pairs": pairs,
                    "penta": {"elo": 0.0, "ci_low": -10.0, "ci_high": 10.0},
                },
            }

        # cmd_run: пробел / -vs- / слеш в engine_name — каталог внутри matches.
        anchors_one = write_anchors(
            "r21_run_anchor", [["Anchor1", "./e", "", "", "1500", "", ""]]
        )
        for tag, engine_name in (
            ("space", "A B"),
            ("vs", "X-vs-Y"),
            ("slash", "A/B"),
        ):
            seen: list = []

            def recording_match(*args, tag=tag, seen=seen, **kwargs):
                seen.append(args[1])
                return fake_run_match(*args, **kwargs)

            def fake_run_ordo(ordo_, pgn_path, *, anchors=None, single_anchor=None,
                              out_dir=None, simulations=None, _name=engine_name):
                return {_name: entry(1550.0), "Anchor1": entry(1500.0)}

            work_dir = root / f"r21_ladder_run_{tag}"
            args = argparse.Namespace(
                anchors=str(anchors_one),
                fastchess=str(dummy_fastchess),
                ordo=str(dummy_fastchess),
                profile="ab-10+0.1",
                srand=None,
                pairs=1,
                simulations=10,
                work_dir=str(work_dir),
                write_csv=False,
                engine_cmd="./target",
                engine_name=engine_name,
                engine_args="",
                engine_opt=[],
                no_reference=True,
            )
            with (
                mock.patch.object(ladder, "run_match", side_effect=recording_match),
                mock.patch.object(ladder, "run_ordo", side_effect=fake_run_ordo),
                mock.patch.object(measure, "engine_identity", return_value={"name": "x"}),
                mock.patch.object(measure, "fastchess_identity", return_value={"path": "fake"}),
                mock.patch.object(measure, "git_identity", return_value={"commit": "fake"}),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                rc = ladder.cmd_run(args)
            assert rc == 3, (tag, rc)
            assert seen == [ladder._match_dir_name(engine_name, "Anchor1")], (tag, seen)
            assert (work_dir / "matches" / seen[0]).is_dir(), (tag, seen)
            result = json.loads((work_dir / "result.json").read_text(encoding="utf-8"))
            assert result["matches"][0]["match"] == f"{engine_name}-vs-Anchor1", result

        # cmd_calibrate: якоря A/B, A_B, "A B", A-vs-B — все пары различны.
        pool_names = ["A/B", "A_B", "A B", "A-vs-B"]
        anchors_calib = write_anchors(
            "r21_calib_anchors",
            [[name, "./e", "", "", "1500", "", ""] for name in pool_names],
        )
        seen_calib: list = []

        def recording_calib_match(work_dir_, name, *rest):
            seen_calib.append((Path(work_dir_), name))
            return fake_run_match(work_dir_, name, *rest)

        def fake_calib_ordo(ordo_, pgn_path, *, anchors=None, single_anchor=None,
                            out_dir=None, simulations=None):
            return {name: entry(1500.0) for name in pool_names}

        calib_work = root / "r21_ladder_calibrate"
        calib_args = argparse.Namespace(
            anchors=str(anchors_calib),
            fastchess=str(dummy_fastchess),
            ordo=str(dummy_fastchess),
            profile="ab-10+0.1",
            srand=None,
            pairs=1,
            simulations=10,
            work_dir=str(calib_work),
            write_csv=False,
        )
        with (
            mock.patch.object(ladder, "run_match", side_effect=recording_calib_match),
            mock.patch.object(ladder, "run_ordo", side_effect=fake_calib_ordo),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            rc = ladder.cmd_calibrate(calib_args)
        assert rc == 0, rc
        assert len(seen_calib) == 6, seen_calib
        assert len({name for _, name in seen_calib}) == 6, seen_calib
        for parent, name in seen_calib:
            assert parent == (calib_work / "matches").resolve(), (parent, name)
            assert "/" not in name and "\\" not in name and " " not in name, name
            assert len(name.encode("utf-8")) <= 180, name
            assert (parent / name).is_dir(), name

        # ladder.cmd_run отвергает кавычку/бэкслеш в engine_name до work_dir.
        for bad_name in ('A"B', "A\\B"):
            work_dir = root / "r21_ladder_bad_name"
            args = argparse.Namespace(
                simulations=10,
                pairs=1,
                engine_name=bad_name,
                engine_cmd="./target",
                engine_args="",
                engine_opt=[],
                anchors=str(anchors_one),
                fastchess=str(dummy_fastchess),
                ordo=str(dummy_fastchess),
                profile="ab-10+0.1",
                srand=None,
                work_dir=str(work_dir),
                write_csv=False,
                no_reference=True,
            )
            try:
                ladder.cmd_run(args)
            except ValueError as exc:
                assert "--engine-name" in str(exc), exc
            else:
                raise AssertionError(f"ladder cmd_run с engine_name={bad_name!r} должен падать")
            assert not work_dir.exists(), work_dir

        # --- ladder ordo.csv с UTF-8 BOM парсится; строгие проверки целы ---
        def make_fake_ordo(name: str, csv_text: str) -> Path:
            script = root / name
            _write_python_executable(
                script,
                "import sys\n"
                "args = sys.argv[1:]\n"
                "out = args[args.index('-c') + 1]\n"
                f"open(out, 'w', encoding='utf-8').write({csv_text!r})\n",
            )
            return script

        ordo_out = root / "r21_ordo_out"
        ordo_out.mkdir()
        empty_pgn = root / "r21_empty.pgn"
        empty_pgn.write_text("", encoding="utf-8")
        bom_ordo = make_fake_ordo(
            "r21_ordo_bom",
            "\ufeffPLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
            "Target,1500,10,1.0,2,50.0\n",
        )
        bom_ratings = ladder.run_ordo(
            bom_ordo, empty_pgn, anchors=None, single_anchor=None,
            out_dir=ordo_out, simulations=10,
        )
        assert bom_ratings["Target"]["rating"] == 1500.0, bom_ratings
        bom_bad = make_fake_ordo(
            "r21_ordo_bom_bad",
            "\ufeffPLAYER,RATING,ERROR,PLAYED,(%)\n"
            "Target,1500,10,2,50.0\n",
        )
        try:
            ladder.run_ordo(
                bom_bad, empty_pgn, anchors=None, single_anchor=None,
                out_dir=ordo_out, simulations=10,
            )
        except ValueError as exc:
            assert "POINTS" in str(exc), exc
        else:
            raise AssertionError("BOM ordo.csv без POINTS должен отвергаться")

        # --- Path(None)/нестроковые пути: ValueError, не TypeError ---
        def expect_value_error(label: str, func, args, part: str) -> None:
            try:
                func(args)
            except ValueError as exc:
                assert part in str(exc), (label, exc)
            except TypeError as exc:
                raise AssertionError(f"{label}: TypeError вместо ValueError: {exc}") from exc
            else:
                raise AssertionError(f"{label} должен давать ValueError")

        ladder_base = dict(
            anchors=str(anchors_one),
            fastchess=str(dummy_fastchess),
            ordo=str(dummy_fastchess),
            profile="ab-10+0.1",
            srand=None,
            pairs=1,
            simulations=10,
            work_dir=str(root / "r21_path_work"),
            write_csv=False,
            engine_cmd="./target",
            engine_name="Target",
            engine_args="",
            engine_opt=[],
            no_reference=True,
        )
        for field, value, part in (
            ("anchors", None, "--anchors"),
            ("anchors", 123, "--anchors"),
            ("fastchess", None, "--fastchess"),
            ("ordo", None, "--ordo"),
            ("ordo", 123, "--ordo"),
            ("work_dir", 123, "--work-dir"),
        ):
            values = dict(ladder_base, **{field: value})
            expect_value_error(
                f"ladder.cmd_run {field}={value!r}", ladder.cmd_run,
                argparse.Namespace(**values), part,
            )
        calib_base = dict(
            anchors=str(anchors_calib),
            fastchess=str(dummy_fastchess),
            ordo=str(dummy_fastchess),
            profile="ab-10+0.1",
            srand=None,
            pairs=1,
            simulations=10,
            work_dir=str(root / "r21_path_calib_work"),
            write_csv=False,
        )
        for field, value, part in (
            ("anchors", None, "--anchors"),
            ("fastchess", None, "--fastchess"),
            ("ordo", 123, "--ordo"),
            ("work_dir", 123, "--work-dir"),
        ):
            values = dict(calib_base, **{field: value})
            expect_value_error(
                f"ladder.cmd_calibrate {field}={value!r}", ladder.cmd_calibrate,
                argparse.Namespace(**values), part,
            )

        # tactics: suite=None и out_dir=не-строка.
        expect_value_error(
            "tactics.cmd_run suite=None", tactics.cmd_run,
            tactics_run_args(suite=None), "--suite",
        )
        tiny_suite = root / "r21_tiny.epd"
        tiny_suite.write_text(f'{start_fen4} ; c9 "e2e4";\n', encoding="utf-8")
        expect_value_error(
            "tactics.cmd_run out_dir=123", tactics.cmd_run,
            tactics_run_args(
                suite=str(tiny_suite),
                sha256=measure.sha256_file(tiny_suite),
                out_dir=123,
            ),
            "--out-dir",
        )
        assert not (root / "r21_tactics_out").exists()

        # tactics compare: a=None / b=не-строка / json=не-строка.
        def compare_file(name: str, engine_name: str) -> Path:
            payload = {
                "schema": "pike.tactics.result/1",
                "suite_sha256": "a" * 64,
                "movetime_ms": 100,
                "engine_name": engine_name,
                "errors": 0,
                "positions": 1,
                "solved": 1,
                "score": 1.0,
                "results": [
                    {
                        "index": "1",
                        "id": "p1",
                        "fen": start_fen4 + " 0 1",
                        "bestmove": "e2e4",
                        "move": "e2e4",
                        "solved": True,
                        "elapsed_ms": 1.0,
                        "error": None,
                    }
                ],
            }
            path = root / name
            path.write_text(json.dumps(payload), encoding="utf-8")
            return path

        file_a = compare_file("r21_compare_a.json", "A")
        file_b = compare_file("r21_compare_b.json", "B")
        expect_value_error(
            "tactics.cmd_compare a=None", tactics.cmd_compare,
            argparse.Namespace(a=None, b=str(file_b), json=None), "--a",
        )
        expect_value_error(
            "tactics.cmd_compare b=123", tactics.cmd_compare,
            argparse.Namespace(a=str(file_a), b=123, json=None), "--b",
        )
        with contextlib.redirect_stdout(io.StringIO()):
            expect_value_error(
                "tactics.cmd_compare json=123", tactics.cmd_compare,
                argparse.Namespace(a=str(file_a), b=str(file_b), json=123), "--json",
            )
        # compare с engine_name A"B в файле — ValueError через cmd_compare.
        bad_file = compare_file("r21_compare_bad.json", 'A"B')
        expect_value_error(
            "tactics.cmd_compare engine_name quote", tactics.cmd_compare,
            argparse.Namespace(a=str(bad_file), b=str(file_b), json=None), "engine_name",
        )
        # tactics.main(): ошибка без трейсбека, rc=1.
        argv = [
            "tactics.py", "run",
            "--engine-cmd", "./engine",
            "--engine-name", "Pike",
            "--movetime-ms", "100",
            "--suite", str(root / "missing-suite.epd"),
            "--sha256", "a" * 64,
            "--allow-small",
            "--out-dir", str(root / "r21_main_out"),
        ]
        err = io.StringIO()
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stderr(err):
            rc = tactics.main()
        assert rc == 1, rc
        assert "ошибка:" in err.getvalue(), err.getvalue()
        assert "Traceback" not in err.getvalue(), err.getvalue()
        assert not (root / "r21_main_out").exists()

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


def test_r22_regressions() -> None:
    import argparse
    import contextlib
    import csv as csv_module
    import io
    import os
    import subprocess
    from unittest import mock

    import ladder
    import tactics

    calib_profile = measure.resolve_profile("calibration")
    sprt_params = {"elo0": 0.0, "elo1": 10.0, "alpha": 0.05, "beta": 0.05}

    def engine_pair():
        return (
            measure.EngineSpec(name="A", cmd="./a"),
            measure.EngineSpec(name="B", cmd="./b"),
        )

    def failed_names(result: dict) -> set:
        return {c["name"] for c in result["checks"] if not c["ok"]}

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

        # --- ladder: инъективность _match_dir_name/_safe_match_dir_name ---
        def assert_safe_component(value: str) -> None:
            assert value.isascii(), value
            assert "/" not in value and "\\" not in value, value
            assert value not in {".", ".."}, value
            assert len(value.encode("utf-8")) <= 180, value

        pair_ab_c = ladder._match_dir_name("A/B", "C")
        forged_hash = pair_ab_c.rsplit("-", 1)[-1]
        safe_hash = ladder._safe_match_dir_name("A/B").rsplit("-", 1)[-1]
        distinct_pairs = [
            (("A-vs", "B"), ("A", "vs-B")),
            (("A/B", "C"), ("A_B", "C")),
            (("A_B", f"C-{forged_hash}"), ("A/B", "C")),
            (("A_B", f"C-{safe_hash}"), ("A/B", "C")),
            (("é", "B"), ("è", "B")),
            (("X" * 300, "Y"), ("X" * 299 + "Y", "Y")),
            (("Движок", "Якорь"), ("Движок2", "Якорь")),
        ]
        pair_values = []
        for left, right in distinct_pairs:
            left_value = ladder._match_dir_name(*left)
            right_value = ladder._match_dir_name(*right)
            assert left_value != right_value, (left, right, left_value)
            assert left_value == ladder._match_dir_name(*left), left
            pair_values += [left_value, right_value]
        single_values = [
            ladder._safe_match_dir_name("A/B"),
            ladder._safe_match_dir_name("A_B"),
            ladder._safe_match_dir_name("A B"),
            ladder._safe_match_dir_name("X" * 300),
            ladder._safe_match_dir_name("X" * 299 + "Y"),
            ladder._safe_match_dir_name("скорость"),
            ladder._safe_match_dir_name(""),
            ladder._safe_match_dir_name(".."),
        ]
        assert len(set(single_values)) == len(single_values), single_values
        assert ladder._safe_match_dir_name("A-vs-B") != ladder._match_dir_name("A", "B")
        for value in pair_values + single_values:
            assert_safe_component(value)
        plain_pair = ladder._match_dir_name("Target", "Anchor1")
        assert plain_pair.startswith("Target-vs-Anchor1-"), plain_pair
        assert ladder._safe_match_dir_name("Target-vs-Anchor1-vs-Anchor2").startswith(
            "Target-vs-Anchor1-vs-Anchor2-"
        ), plain_pair

        def write_anchors(name: str, rows: list[list[str]]) -> Path:
            path = root / f"{name}.csv"
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv_module.writer(handle)
                writer.writerow(ladder.CSV_FIELDS)
                writer.writerows(rows)
            return path

        def rating_entry(rating: float) -> dict:
            return {"rating": rating, "error": 20.0, "points": 1.0, "played": 2, "percent": 50.0}

        # Моковый calibrate с парами-коллизиями старой схемы: все каталоги
        # разные и внутри matches (mkdir без exist_ok ловит дубликаты).
        pool_names = ["A-vs", "B", "A", "vs-B", "A/B", "A_B"]
        anchors_calib = write_anchors(
            "r22_calib_anchors",
            [[name, "./e", "", "", "1500", "", ""] for name in pool_names],
        )
        seen_calib: list[tuple[Path, str]] = []

        def recording_match(work_dir_, name, *rest):
            seen_calib.append((Path(work_dir_), name))
            match_dir = Path(work_dir_) / name
            match_dir.mkdir(parents=True)
            (match_dir / "games.pgn").write_text(
                '[Event "fake"]\n\n1. e2e4 e7e5 1-0\n', encoding="utf-8"
            )
            return {
                "ok": True, "checks": [],
                "analysis": {
                    "wins": 1, "draws": 0, "losses": 1, "score": 0.5, "pairs": 1,
                    "penta": {"elo": 0.0, "ci_low": -10.0, "ci_high": 10.0},
                },
            }

        def fake_calib_ordo(ordo_, pgn_path, *, anchors=None, single_anchor=None,
                            out_dir=None, simulations=None):
            return {name: rating_entry(1500.0) for name in pool_names}

        calib_work = root / "r22_ladder_calibrate"
        calib_args = argparse.Namespace(
            anchors=str(anchors_calib), fastchess=str(dummy_fastchess),
            ordo=str(dummy_fastchess), profile="ab-10+0.1", srand=None,
            pairs=1, simulations=10, work_dir=str(calib_work), write_csv=False,
        )
        with (
            mock.patch.object(ladder, "run_match", side_effect=recording_match),
            mock.patch.object(ladder, "run_ordo", side_effect=fake_calib_ordo),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            rc = ladder.cmd_calibrate(calib_args)
        assert rc == 0, rc
        assert len(seen_calib) == 15, seen_calib
        assert len({name for _, name in seen_calib}) == 15, seen_calib
        for parent, name in seen_calib:
            assert parent == (calib_work / "matches").resolve(), (parent, name)
            assert_safe_component(name)
            assert (parent / name).is_dir(), name

        # --- ladder Ordo: не-ASCII цифры отвергаются с line/player/field ---
        def make_fake_ordo(name: str, csv_text: str) -> Path:
            script = root / name
            _write_python_executable(
                script,
                "import sys\n"
                "args = sys.argv[1:]\n"
                "out = args[args.index('-c') + 1]\n"
                f"open(out, 'w', encoding='utf-8').write({csv_text!r})\n",
            )
            return script

        ordo_out = root / "r22_ordo_out"
        ordo_out.mkdir()
        empty_pgn = root / "r22_empty.pgn"
        empty_pgn.write_text("", encoding="utf-8")
        header = "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"

        def ordo_row(**fields: str) -> str:
            row = dict(RATING="1500", ERROR="10", POINTS="1.0", PLAYED="2", PCT="50.0")
            row.update(fields)
            return (
                f"Target,{row['RATING']},{row['ERROR']},{row['POINTS']},"
                f"{row['PLAYED']},{row['PCT']}\n"
            )

        def ordo_expect_error(tag: str, row_text: str, field_part: str) -> None:
            fake_ordo = make_fake_ordo(f"r22_ordo_{tag}", header + row_text)
            try:
                ladder.run_ordo(
                    fake_ordo, empty_pgn, anchors=None, single_anchor=None,
                    out_dir=ordo_out, simulations=10,
                )
            except ValueError as exc:
                msg = str(exc)
                assert "ordo.csv:2:" in msg and "Target" in msg and field_part in msg, (
                    tag, msg,
                )
            else:
                raise AssertionError(f"Ordo {tag} должен отвергаться")

        ordo_expect_error("rating_arabic", ordo_row(RATING="١٥٠٠.٥"), "RATING")
        ordo_expect_error("played_devanagari", ordo_row(PLAYED="१५००"), "PLAYED")
        ordo_expect_error("percent_arabic", ordo_row(PCT="٥٠.٠"), "(%)")
        ordo_expect_error("points_arabic", ordo_row(POINTS="١.٠"), "POINTS")
        ordo_expect_error("rating_underscore", ordo_row(RATING="1_500"), "RATING")
        ordo_expect_error("played_underscore", ordo_row(PLAYED="1_0"), "PLAYED")
        ordo_expect_error("rating_exp", ordo_row(RATING="1.5e3"), "RATING")
        valid_ordo = make_fake_ordo("r22_ordo_valid", header + ordo_row())
        valid_ratings = ladder.run_ordo(
            valid_ordo, empty_pgn, anchors=None, single_anchor=None,
            out_dir=ordo_out, simulations=10,
        )
        assert valid_ratings["Target"]["rating"] == 1500.0, valid_ratings
        assert valid_ratings["Target"]["played"] == 2, valid_ratings

        # --- ladder/tactics: строгие числовые параметры -> ValueError ---
        anchors_run = write_anchors(
            "r22_num_run",
            [["Anchor1", "./e", "", "", "1500", "", ""], ["Ref1", "./e", "", "", "1600", "1", ""]],
        )
        anchors_two = write_anchors(
            "r22_num_calib",
            [["Anchor1", "./e", "", "", "1500", "", ""], ["Anchor2", "./e", "", "", "1500", "", ""]],
        )

        def ladder_num_args(work_dir: Path, anchors_path: Path, **overrides):
            values = dict(
                anchors=str(anchors_path), fastchess=str(dummy_fastchess),
                ordo=str(dummy_fastchess), profile="ab-10+0.1", srand=None,
                pairs=1, simulations=10, work_dir=str(work_dir), write_csv=False,
                engine_cmd="./target", engine_name="Target", engine_args="",
                engine_opt=[], no_reference=False,
            )
            values.update(overrides)
            return argparse.Namespace(**values)

        bad_numbers = ("10", True, 10.0, 0, -1)
        for i, bad_value in enumerate(bad_numbers):
            for field, option in (("simulations", "--simulations"), ("pairs", "--pairs")):
                for label, func, anchors_path in (
                    ("run", ladder.cmd_run, anchors_run),
                    ("calibrate", ladder.cmd_calibrate, anchors_two),
                ):
                    work_bad = root / f"r22_num_{label}_{field}_{i}"
                    with (
                        mock.patch.object(ladder, "run_match") as m_match,
                        mock.patch.object(ladder, "run_ordo") as m_ordo,
                    ):
                        try:
                            func(ladder_num_args(work_bad, anchors_path, **{field: bad_value}))
                        except TypeError as exc:
                            raise AssertionError(
                                f"{label} {field}={bad_value!r}: TypeError вместо ValueError"
                            ) from exc
                        except ValueError as exc:
                            assert option in str(exc), (label, field, bad_value, exc)
                        else:
                            raise AssertionError(
                                f"{label} с {field}={bad_value!r} должен падать"
                            )
                        assert m_match.call_count == 0 and m_ordo.call_count == 0, label
                    assert not work_bad.exists(), (label, field, bad_value, work_bad)

        def tactics_num_args(out_path: Path, **overrides):
            values = dict(
                engine_name="Pike", engine_cmd="./engine", engine_args="",
                engine_opt=[], timeout=10.0, movetime_ms=100,
                suite=str(root / "r22-missing.epd"), sha256=tactics.EXPECTED_SHA,
                jobs=1, out_dir=str(out_path), allow_small=True,
            )
            values.update(overrides)
            return argparse.Namespace(**values)

        for i, bad_value in enumerate(bad_numbers):
            # movetime_ms из bad_numbers: "10" — строковая форма того же запрета.
            bad_movetime = "100" if bad_value == "10" else bad_value
            bad_out = root / f"r22_tactics_num_{i}"
            try:
                tactics.cmd_run(tactics_num_args(bad_out, movetime_ms=bad_movetime))
            except TypeError as exc:
                raise AssertionError(
                    f"tactics movetime_ms={bad_movetime!r}: TypeError вместо ValueError"
                ) from exc
            except ValueError as exc:
                assert "--movetime-ms" in str(exc), (bad_movetime, exc)
            else:
                raise AssertionError(f"tactics с movetime_ms={bad_movetime!r} должен падать")
            assert not bad_out.exists(), bad_out
        # Валидный movetime проходит guard и падает только на отсутствующей сюите.
        valid_out = root / "r22_tactics_num_valid"
        try:
            tactics.cmd_run(tactics_num_args(valid_out, movetime_ms=100))
        except FileNotFoundError as exc:
            assert "сюита не найдена" in str(exc), exc
        except ValueError as exc:
            raise AssertionError(f"валидный movetime_ms отвергнут: {exc}") from exc
        else:
            raise AssertionError("валидный movetime должен дойти до сюиты")
        assert not valid_out.exists(), valid_out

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


def test_r23_regressions() -> None:
    import argparse
    import csv as csv_module
    import os
    import random
    import re
    import subprocess
    import time
    from unittest import mock

    import ladder
    import tactics

    start_fen4 = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"

    def failed_names(result: dict) -> set:
        return {c["name"] for c in result["checks"] if not c["ok"]}

    calib_profile = measure.resolve_profile("calibration")
    penta65 = measure.penta_stats({"LL": 0, "LD": 0, "WL": 7, "DD": 0, "WD": 0, "WW": 3})
    pgn65 = _p65_pgn()

    def run_log_case(root: Path, tag: str, log_lines: list, *, mode: str = "fixed", pgn_text: str | None = None, pairs: int = 10) -> dict:
        fake = _fake_fastchess_script(root, f"r23-fake-{tag}", pgn_text if pgn_text is not None else pgn65, log_lines)
        return measure.run_measurement(
            a=measure.EngineSpec(name="A", cmd="./a"),
            b=measure.EngineSpec(name="B", cmd="./b"),
            profile_name="calibration",
            profile=calib_profile,
            mode=mode,
            pairs=pairs if mode == "fixed" else None,
            max_pairs=10 if mode == "sprt" else None,
            sprt={"elo0": 0.0, "elo1": 10.0, "alpha": 0.05, "beta": 0.05} if mode == "sprt" else None,
            fastchess=fake,
            out_dir=root / f"r23_out_{tag}",
            srand_override=None,
            quiet=True,
        )

    def mutate(lines: list, old: str, new: str) -> list:
        out = [line.replace(old, new) for line in lines]
        assert out != lines, (old, lines)
        return out

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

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

        # --- measure derived-поля: forged -> VOID (не исключение) ---
        base_lines = _p65_log_lines(penta65)

        def expect_void(tag: str, lines: list, failed_part: str, *, mode: str = "fixed", pgn_text: str | None = None, pairs: int = 10) -> dict:
            result = run_log_case(root, tag, lines, mode=mode, pgn_text=pgn_text, pairs=pairs)
            assert result["verdict"] == "VOID" and not result["ok"], (tag, result["checks"])
            assert failed_part in failed_names(result), (tag, result["checks"])
            return result

        # Легитимный синтетический лог с PairsRatio=inf (3/0) проходит.
        legit_inf = run_log_case(
            root, "pairs-inf-ok", mutate(base_lines, "DrawRatio: 70.00 %", "DrawRatio: 70.00 %, PairsRatio: inf")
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

        # --- ladder: cmd_run/calibrate spec до work_dir; Ordo сумма ---
        def write_anchors_r23(name: str, rows: list[list[str]]) -> Path:
            path = root / f"{name}.csv"
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv_module.writer(handle)
                writer.writerow(ladder.CSV_FIELDS)
                writer.writerows(rows)
            return path

        anchors_with_ref = write_anchors_r23(
            "r23_with_ref",
            [["Anchor1", "./e", "", "", "1500", "", ""], ["Ref1", "./e", "", "", "1600", "1", ""]],
        )
        anchors_calib2 = write_anchors_r23(
            "r23_calib",
            [["Anchor1", "./e", "", "", "1500", "", ""], ["Anchor2", "./e", "", "", "1500", "", ""]],
        )

        def ladder_run_args(work_dir: Path, **overrides):
            values = dict(
                anchors=str(anchors_with_ref), fastchess=str(dummy_fastchess),
                ordo=str(dummy_fastchess), profile="ab-10+0.1", srand=None,
                pairs=1, simulations=10, work_dir=str(work_dir), write_csv=False,
                engine_cmd="./target", engine_name="Target", engine_args="",
                engine_opt=[], no_reference=False,
            )
            values.update(overrides)
            return argparse.Namespace(**values)

        for i, overrides in enumerate((
            dict(engine_cmd=None),
            dict(engine_cmd=""),
            dict(engine_cmd=123),
            dict(engine_opt=[123]),
            dict(engine_opt=[None]),
            dict(engine_args=123),
        )):
            work_bad = root / f"r23_ladder_spec_{i}"
            with (
                mock.patch.object(ladder, "run_match") as m_match,
                mock.patch.object(ladder, "run_ordo") as m_ordo,
            ):
                try:
                    ladder.cmd_run(ladder_run_args(work_bad, **overrides))
                except TypeError as exc:
                    raise AssertionError(f"ladder cmd_run {overrides}: TypeError вместо ValueError: {exc}") from exc
                except ValueError:
                    pass
                else:
                    raise AssertionError(f"ladder cmd_run с {overrides} должен падать")
                assert m_match.call_count == 0 and m_ordo.call_count == 0, overrides
            assert not work_bad.exists(), (overrides, work_bad)

        # cmd_calibrate: битый spec якоря (через spec_from_row) до work_dir.
        def bad_spec_from_row(row):
            return measure.EngineSpec(name=row["name"], cmd=None, opts=[123])

        calib_work_bad = root / "r23_ladder_calib_bad_spec"
        calib_args = argparse.Namespace(
            anchors=str(anchors_calib2), fastchess=str(dummy_fastchess),
            ordo=str(dummy_fastchess), profile="ab-10+0.1", srand=None,
            pairs=1, simulations=10, work_dir=str(calib_work_bad), write_csv=False,
        )
        with (
            mock.patch.object(ladder, "spec_from_row", side_effect=bad_spec_from_row),
            mock.patch.object(ladder, "run_match") as m_match,
        ):
            try:
                ladder.cmd_calibrate(calib_args)
            except ValueError:
                pass
            else:
                raise AssertionError("ladder cmd_calibrate с битым spec должен падать")
            assert m_match.call_count == 0
        assert not calib_work_bad.exists(), calib_work_bad

        def make_fake_ordo_r23(name: str, csv_text: str) -> Path:
            script = root / name
            _write_python_executable(
                script,
                "import sys\n"
                "args = sys.argv[1:]\n"
                "out = args[args.index('-c') + 1]\n"
                f"open(out, 'w', encoding='utf-8').write({csv_text!r})\n",
            )
            return script

        ordo_out_r23 = root / "r23_ordo_out"
        ordo_out_r23.mkdir()
        empty_pgn_r23 = root / "r23_empty.pgn"
        empty_pgn_r23.write_text("", encoding="utf-8")
        # Несуммируемый ordo.csv: per-row всё согласовано (2/2=100%, 1/2=50%),
        # сумма POINTS 3.0 != sum(PLAYED)/2 = 2.0.
        inconsistent_ordo = make_fake_ordo_r23(
            "r23_ordo_inconsistent",
            "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
            "A,1500,10,2.0,2,100.0\n"
            "B,1400,10,1.0,2,50.0\n",
        )
        try:
            ladder.run_ordo(
                inconsistent_ordo, empty_pgn_r23, anchors=None, single_anchor=None,
                out_dir=ordo_out_r23, simulations=10,
            )
        except ValueError as exc:
            msg = str(exc)
            assert "сумма POINTS" in msg and "3.0" in msg and "2.0" in msg, msg
        else:
            raise AssertionError("несуммируемый ordo.csv должен отвергаться")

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


def test_r24_regressions() -> None:
    import argparse
    import csv as csv_module
    import os
    import subprocess
    import time
    from unittest import mock

    import ladder
    import tactics
    import validate_bench

    start_fen4 = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"
    start_fen6 = start_fen4 + " 0 1"
    calib_profile = measure.resolve_profile("calibration")
    penta65 = measure.penta_stats({"LL": 0, "LD": 0, "WL": 7, "DD": 0, "WD": 0, "WW": 3})
    pgn65 = _p65_pgn()

    def failed_names(result: dict) -> set:
        return {c["name"] for c in result["checks"] if not c["ok"]}

    def run_log_case(root: Path, tag: str, log_lines: list, *, mode: str = "sprt") -> dict:
        fake = _fake_fastchess_script(root, f"r24-fake-{tag}", pgn65, log_lines)
        return measure.run_measurement(
            a=measure.EngineSpec(name="A", cmd="./a"),
            b=measure.EngineSpec(name="B", cmd="./b"),
            profile_name="calibration",
            profile=calib_profile,
            mode=mode,
            pairs=10 if mode == "fixed" else None,
            max_pairs=10 if mode == "sprt" else None,
            sprt={"elo0": 0.0, "elo1": 10.0, "alpha": 0.05, "beta": 0.05}
            if mode == "sprt"
            else None,
            fastchess=fake,
            out_dir=root / f"r24_out_{tag}",
            srand_override=None,
            quiet=True,
        )

    def fraction_ok(summary: dict) -> bool:
        # Прямая проверка той же интервальной логики, что в run_measurement:
        # процент обязан лежать в интервале округления напечатанных токенов
        # плюс полшага печати самого процента.
        raw = summary.get("raw_tokens") or {}
        allowed = measure._llr_fraction_allowed_range(
            summary.get("llr"),
            raw.get("llr"),
            summary.get("llr_lower"),
            raw.get("llr_lower"),
            summary.get("llr_upper"),
            raw.get("llr_upper"),
        )
        assert allowed is not None, summary
        lo, hi, _ulp_default = allowed
        ulp_frac = measure._decimal_ulp(raw.get("llr_fraction")) or 0.1
        frac = float(summary["llr_fraction"])
        return lo - ulp_frac / 2.0 - 1e-9 <= frac <= hi + ulp_frac / 2.0 + 1e-9

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        dummy_fastchess = _fake_fastchess_script(root, "r24-dummy-fastchess", "", [])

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

        # --- 3. measure validate_engine_spec args: кавычки ---
        for bad_args in ('--x "unclosed', "'", '"'):
            try:
                measure.validate_engine_spec(
                    measure.EngineSpec(name="A", cmd="./a", args=bad_args)
                )
            except ValueError as exc:
                msg = str(exc)
                assert "args" in msg, msg
                assert "quotation" in msg or "кавыч" in msg.lower(), msg
            else:
                raise AssertionError(f"args={bad_args!r} должны отвергаться")
        for ok_args in ("--flag 1", '--x "a b"', "--x 'a b'", ""):
            spec = measure.EngineSpec(name="A", cmd="./a", args=ok_args)
            assert measure.validate_engine_spec(spec) is spec, ok_args
        expect_measure_value_error(
            "args_unclosed",
            mode="fixed",
            pairs=1,
            max_pairs=None,
            sprt=None,
            a=measure.EngineSpec(name="A", cmd="./a", args='--x "unclosed'),
        )

        # Общие фикстуры ladder/tactics для пп. 3-4.
        def write_anchors(name: str, rows: list[list[str]]) -> Path:
            path = root / f"{name}.csv"
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv_module.writer(handle)
                writer.writerow(ladder.CSV_FIELDS)
                writer.writerows(rows)
            return path

        anchors_with_ref = write_anchors(
            "r24_with_ref",
            [["Anchor1", "./e", "", "", "1500", "", ""], ["Ref1", "./e", "", "", "1600", "1", ""]],
        )
        anchors_calib2 = write_anchors(
            "r24_calib",
            [["Anchor1", "./e", "", "", "1500", "", ""], ["Anchor2", "./e", "", "", "1500", "", ""]],
        )

        def ladder_run_args(work_dir: Path, **overrides):
            values = dict(
                anchors=str(anchors_with_ref), fastchess=str(dummy_fastchess),
                ordo=str(dummy_fastchess), profile="ab-10+0.1", srand=None,
                pairs=1, simulations=10, work_dir=str(work_dir), write_csv=False,
                engine_cmd="./target", engine_name="Target", engine_args="",
                engine_opt=[], no_reference=False,
            )
            values.update(overrides)
            return argparse.Namespace(**values)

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

        def expect_ladder_value_error(tag: str, **overrides) -> str:
            work_bad = root / f"r24_ladder_{tag}"
            with (
                mock.patch.object(ladder, "run_match") as m_match,
                mock.patch.object(ladder, "run_ordo") as m_ordo,
            ):
                try:
                    ladder.cmd_run(ladder_run_args(work_bad, **overrides))
                except TypeError as exc:
                    raise AssertionError(f"ladder cmd_run {overrides}: TypeError вместо ValueError: {exc}") from exc
                except ValueError as exc:
                    assert m_match.call_count == 0 and m_ordo.call_count == 0, overrides
                    assert not work_bad.exists(), (overrides, work_bad)
                    return str(exc)
            raise AssertionError(f"ladder cmd_run с {overrides} должен падать")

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

        for i, bad_args in enumerate(('--x "unclosed', "'", '"')):
            msg = expect_ladder_value_error(f"args_{i}", engine_args=bad_args)
            assert "args" in msg, msg
            msg = expect_tactics_value_error(f"args_{i}", engine_args=bad_args)
            assert "args" in msg, msg

        # --- 4. opts adapters: строка не превращается в символы ---
        for bad_opts in ("option.Hash=16", b"option.Hash=16", 123, True):
            try:
                measure._normalize_engine_opts_cli(bad_opts, opt_name="--a-opt")
            except ValueError as exc:
                assert "--a-opt" in str(exc) and "opts" in str(exc), exc
            else:
                raise AssertionError(f"measure opts {bad_opts!r} должны отвергаться")
        assert measure._normalize_engine_opts_cli(None, opt_name="--a-opt") == []
        assert measure._normalize_engine_opts_cli(
            ["option.Hash=16"], opt_name="--a-opt"
        ) == ["option.Hash=16"]
        assert measure._normalize_engine_opts_cli(
            ("option.Hash=16",), opt_name="--a-opt"
        ) == ["option.Hash=16"]
        try:
            measure.parse_engine_cli(
                "a",
                argparse.Namespace(
                    a_name="A", a_cmd="./a", a_args="", a_opt="option.Hash=16"
                ),
            )
        except ValueError as exc:
            assert "--a-opt" in str(exc), exc
        else:
            raise AssertionError("parse_engine_cli со строковой a_opt должен падать")
        parsed_cli = measure.parse_engine_cli(
            "a",
            argparse.Namespace(a_name="A", a_cmd="./a", a_args="", a_opt=None),
        )
        assert parsed_cli.opts == [], parsed_cli

        for module_name, adapter in (
            ("ladder", ladder._engine_opt_list),
            ("tactics", tactics._engine_opt_list),
        ):
            for bad_opts in ("option.Hash=16", b"option.Hash=16", 123, True):
                try:
                    adapter(bad_opts)
                except ValueError as exc:
                    assert "--engine-opt" in str(exc), (module_name, exc)
                else:
                    raise AssertionError(f"{module_name} opts {bad_opts!r} должны отвергаться")
            assert adapter(None) == [], module_name
            assert adapter(["option.Hash=16"]) == ["option.Hash=16"], module_name
            assert adapter(("option.Hash=16",)) == ["option.Hash=16"], module_name

        for i, bad_opt in enumerate(("option.Hash=16", 123, True)):
            msg = expect_ladder_value_error(f"opt_{i}", engine_opt=bad_opt)
            assert "--engine-opt" in msg, msg
            msg = expect_tactics_value_error(f"opt_{i}", engine_opt=bad_opt)
            assert "--engine-opt" in msg, msg

        # ladder cmd_calibrate: spec со строковым opts отвергается до work_dir.
        def string_opts_spec(row):
            return measure.EngineSpec(name=row["name"], cmd="./e", opts="option.Hash=16")

        calib_work_bad = root / "r24_ladder_calib_stringopts"
        calib_args_obj = argparse.Namespace(
            anchors=str(anchors_calib2), fastchess=str(dummy_fastchess),
            ordo=str(dummy_fastchess), profile="ab-10+0.1", srand=None,
            pairs=1, simulations=10, work_dir=str(calib_work_bad), write_csv=False,
        )
        with (
            mock.patch.object(ladder, "spec_from_row", side_effect=string_opts_spec),
            mock.patch.object(ladder, "run_match") as m_match,
        ):
            try:
                ladder.cmd_calibrate(calib_args_obj)
            except ValueError as exc:
                assert "opts" in str(exc), exc
            else:
                raise AssertionError("ladder cmd_calibrate со строковым opts должен падать")
            assert m_match.call_count == 0
        assert not calib_work_bad.exists(), calib_work_bad

        # validate_bench.engine: та же adaper-логика до любых каталогов.
        for bad_opts in ("option.Hash=16", b"option.Hash=16", 123, True):
            try:
                validate_bench.engine("X", "./e", opts=bad_opts)
            except ValueError as exc:
                assert "--engine-opt" in str(exc), exc
            else:
                raise AssertionError(f"validate_bench opts {bad_opts!r} должны отвергаться")
        assert validate_bench.engine("X", "./e", opts=None).opts == []
        assert validate_bench.engine("X", "./e", opts=["option.Hash=16"]).opts == [
            "option.Hash=16"
        ]
        assert validate_bench.engine("X", "./e", opts=("option.Hash=16",)).opts == [
            "option.Hash=16"
        ]

        # --- 5. ladder declared_elo strict ---
        for token in ("1_600", "1e3", "١٦٠٠", "1600.", "+1600", ".5", ",5", "01600"):
            path = write_anchors(
                f"r24_decl_bad_{abs(hash(token)) % 99999}",
                [["AnchorX", "./e", "", "", token, "", ""]],
            )
            try:
                ladder.read_anchors(path)
            except ValueError as exc:
                msg = str(exc)
                assert "anchors.csv:2" in msg, msg
                assert "AnchorX" in msg, msg
                assert "declared_elo" in msg, msg
            else:
                raise AssertionError(f"declared_elo={token!r} должен отвергаться")
        for token, expected in (
            ("1500", 1500.0),
            ("1499.0", 1499.0),
            ("-10", -10.0),
            ("0", 0.0),
            ("0.5", 0.5),
        ):
            path = write_anchors(
                f"r24_decl_ok_{token.replace('-', 'm').replace('.', 'p')}",
                [["AnchorX", "./e", "", "", token, "", ""]],
            )
            rows = ladder.read_anchors(path)
            assert rows[0]["declared_elo_value"] == expected, (token, rows)

        # --- 6. ladder Ordo tolerance при большом пуле ---
        def make_fake_ordo(name: str, csv_text: str) -> Path:
            script = root / name
            _write_python_executable(
                script,
                "import sys\n"
                "args = sys.argv[1:]\n"
                "out = args[args.index('-c') + 1]\n"
                f"open(out, 'w', encoding='utf-8').write({csv_text!r})\n",
            )
            return script

        def ordo_csv_100(first_points: float) -> str:
            first_percent = 100.0 * first_points / 2.0
            lines = ["PLAYER,RATING,ERROR,POINTS,PLAYED,(%)"]
            lines.append(f"P0,1500,10,{first_points:.2f},2,{first_percent:.1f}")
            for i in range(1, 100):
                lines.append(f"P{i},{1500 - i},10,1.0,2,50.0")
            return "\n".join(lines) + "\n"

        empty_pgn = root / "r24_empty.pgn"
        empty_pgn.write_text("", encoding="utf-8")
        exact_out = root / "r24_ordo_exact_out"
        exact_out.mkdir()
        exact_ratings = ladder.run_ordo(
            make_fake_ordo("r24_ordo_exact", ordo_csv_100(1.0)),
            empty_pgn,
            anchors=None,
            single_anchor=None,
            out_dir=exact_out,
            simulations=10,
        )
        assert len(exact_ratings) == 100, len(exact_ratings)
        for tag, first_points in (("plus09", 1.9), ("plus005", 1.05)):
            bad_out = root / f"r24_ordo_{tag}_out"
            bad_out.mkdir()
            try:
                ladder.run_ordo(
                    make_fake_ordo(f"r24_ordo_{tag}", ordo_csv_100(first_points)),
                    empty_pgn,
                    anchors=None,
                    single_anchor=None,
                    out_dir=bad_out,
                    simulations=10,
                )
            except ValueError as exc:
                msg = str(exc)
                assert "сумма POINTS" in msg, msg
                assert f"{100.0 + (first_points - 1.0):.2f}"[:4] in msg or "100." in msg, msg
            else:
                raise AssertionError(f"Ordo сумма +{first_points - 1.0} должна отвергаться")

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
            badutf_ref, badutf_py.read_text(encoding="utf-8")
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


def test_r25_regressions() -> None:
    import argparse
    import contextlib
    import csv as csv_module
    import io
    import json
    import os
    import shlex
    import subprocess
    import time
    from types import SimpleNamespace
    from unittest import mock

    import ladder
    import tactics
    import validate_bench

    start_fen4 = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"
    start_fen6 = start_fen4 + " 0 1"
    calib_profile = measure.resolve_profile("calibration")
    penta65 = measure.penta_stats({"LL": 0, "LD": 0, "WL": 7, "DD": 0, "WD": 0, "WW": 3})
    pgn65 = _p65_pgn()
    is_root = hasattr(os, "geteuid") and os.geteuid() == 0

    def failed_names(result: dict) -> set:
        return {c["name"] for c in result["checks"] if not c["ok"]}

    def fraction_ok(summary: dict) -> bool:
        raw = summary.get("raw_tokens") or {}
        allowed = measure._llr_fraction_allowed_range(
            summary.get("llr"),
            raw.get("llr"),
            summary.get("llr_lower"),
            raw.get("llr_lower"),
            summary.get("llr_upper"),
            raw.get("llr_upper"),
        )
        assert allowed is not None, summary
        lo, hi, _ = allowed
        ulp_frac = measure._decimal_ulp(raw.get("llr_fraction")) or 0.1
        frac = float(summary["llr_fraction"])
        return lo - ulp_frac / 2.0 - 1e-9 <= frac <= hi + ulp_frac / 2.0 + 1e-9

    def run_log_case(root: Path, tag: str, log_lines: list, *, mode: str = "sprt") -> dict:
        fake = _fake_fastchess_script(root, f"r25-fake-{tag}", pgn65, log_lines)
        return measure.run_measurement(
            a=measure.EngineSpec(name="A", cmd="./a"),
            b=measure.EngineSpec(name="B", cmd="./b"),
            profile_name="calibration",
            profile=calib_profile,
            mode=mode,
            pairs=10 if mode == "fixed" else None,
            max_pairs=10 if mode == "sprt" else None,
            sprt={"elo0": 0.0, "elo1": 10.0, "alpha": 0.05, "beta": 0.05}
            if mode == "sprt"
            else None,
            fastchess=fake,
            out_dir=root / f"r25_out_{tag}",
            srand_override=None,
            quiet=True,
        )

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        dummy_fastchess = _fake_fastchess_script(root, "r25-dummy-fastchess", "", [])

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

        # --- 2. measure validate_engine_spec: управляющие символы/NUL/DEL ---
        good_spec = measure.EngineSpec(name="A", cmd="./a", args="--flag 1", opts=["option.Hash=16"])
        assert measure.validate_engine_spec(good_spec) is good_spec
        bad_specs = [
            measure.EngineSpec(name="A", cmd="./a\x00b"),
            measure.EngineSpec(name="A", cmd="./a", args="--x\x00y"),
            measure.EngineSpec(name="A", cmd="./a", args="--x\ny"),
            measure.EngineSpec(name="A", cmd="./a", args="--x\ry"),
            measure.EngineSpec(name="A", cmd="./a", args="--x\ty"),
            measure.EngineSpec(name="A", cmd="./a", opts=["option.Hash=16\x00"]),
            measure.EngineSpec(name="A", cmd="./a", opts=["option.Hash=16\x7f"]),
        ]
        for bi, bad_spec in enumerate(bad_specs):
            try:
                measure.validate_engine_spec(bad_spec)
            except ValueError:
                pass
            else:
                raise AssertionError(f"bad_spec[{bi}] должен отвергаться: {bad_spec!r}")
            bad_out = root / f"r25_ctrl_measure_{bi}"
            try:
                measure.run_measurement(
                    a=bad_spec,
                    b=measure.EngineSpec(name="B", cmd="./b"),
                    profile_name="calibration",
                    profile=calib_profile,
                    mode="fixed",
                    pairs=1,
                    max_pairs=None,
                    sprt=None,
                    fastchess=dummy_fastchess,
                    out_dir=bad_out,
                    srand_override=None,
                    quiet=True,
                )
            except ValueError:
                pass
            else:
                raise AssertionError(f"run_measurement bad_spec[{bi}] должен падать")
            assert not bad_out.exists(), (bi, bad_out)

        # Общие фикстуры ladder/tactics (anchors, крошечная сюита).
        def write_anchors(name: str, rows: list[list[str]]) -> Path:
            path = root / f"{name}.csv"
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv_module.writer(handle)
                writer.writerow(ladder.CSV_FIELDS)
                writer.writerows(rows)
            return path

        anchors_with_ref = write_anchors(
            "r25_with_ref",
            [["Anchor1", "./e", "", "", "1500", "", ""], ["Ref1", "./e", "", "", "1600", "1", ""]],
        )
        tiny_suite = root / "r25_tiny.epd"
        tiny_suite.write_text(f'{start_fen4} ; c9 "e2e4";\n', encoding="utf-8")
        tiny_sha = measure.sha256_file(tiny_suite)

        def ladder_run_args(work_dir: Path, **overrides):
            values = dict(
                anchors=str(anchors_with_ref), fastchess=str(dummy_fastchess),
                ordo=str(dummy_fastchess), profile="ab-10+0.1", srand=None,
                pairs=1, simulations=10, work_dir=str(work_dir), write_csv=False,
                engine_cmd="./target", engine_name="Target", engine_args="",
                engine_opt=[], no_reference=False,
            )
            values.update(overrides)
            return argparse.Namespace(**values)

        def tactics_run_args(out_path: Path, **overrides):
            values = dict(
                engine_name="Pike", engine_cmd="./engine", engine_args="",
                engine_opt=[], timeout=10.0, movetime_ms=100,
                suite=str(tiny_suite), sha256=tiny_sha,
                jobs=1, out_dir=str(out_path), allow_small=True,
            )
            values.update(overrides)
            return argparse.Namespace(**values)

        def expect_ladder_value_error(tag: str, **overrides) -> str:
            work_bad = root / f"r25_ladder_{tag}"
            with (
                mock.patch.object(ladder, "run_match") as m_match,
                mock.patch.object(ladder, "run_ordo") as m_ordo,
            ):
                try:
                    ladder.cmd_run(ladder_run_args(work_bad, **overrides))
                except TypeError as exc:
                    raise AssertionError(f"ladder cmd_run {overrides}: TypeError вместо ValueError: {exc}") from exc
                except ValueError as exc:
                    assert m_match.call_count == 0 and m_ordo.call_count == 0, overrides
                    assert not work_bad.exists(), (overrides, work_bad)
                    return str(exc)
            raise AssertionError(f"ladder cmd_run с {overrides} должен падать")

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

        for ci, overrides in enumerate((
            dict(engine_cmd="./a\x00b"),
            dict(engine_args="--x\ty"),
            dict(engine_args="--x\ny"),
            dict(engine_opt=["option.Hash=16\x00"]),
            dict(engine_opt=["option.Hash=16\x7f"]),
        )):
            expect_ladder_value_error(f"ctrl_{ci}", **overrides)
            expect_tactics_value_error(f"ctrl_{ci}", **overrides)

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

        # --- 9. engine_args адаптеры ladder/tactics ---
        missing_ns = SimpleNamespace()
        for module in (ladder, tactics):
            assert module._engine_args_str(getattr(missing_ns, "engine_args", "")) == "", module
            assert module._engine_args_str("") == "", module
            assert module._engine_args_str("--flag 1") == "--flag 1", module
            for bad_args in (None, [], 0, False, 123):
                try:
                    module._engine_args_str(bad_args)
                except ValueError as exc:
                    assert "--engine-args" in str(exc), exc
                else:
                    raise AssertionError(f"{module.__name__} engine_args={bad_args!r} должен отвергаться")
        for ai, bad_args in enumerate((None, [], 0, False, 123)):
            expect_ladder_value_error(f"engineargs_{ai}", engine_args=bad_args)
            expect_tactics_value_error(f"engineargs_{ai}", engine_args=bad_args)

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

        # --- 11. ladder: огромные числа fail-closed без OverflowError ---
        def drift_ratings(rating, error) -> dict:
            return {"Ref": {"rating": rating, "error": error, "points": 0.0, "played": 0, "percent": 0.0}}

        ref_row = {"name": "Ref", "declared_elo_value": 1600.0}
        assert ladder.compute_drift([ref_row], drift_ratings(1610.0, 20.0))["ok"] is True
        for tag, refs, ratings in (
            ("measured_huge", [ref_row], drift_ratings(huge_int, 20.0)),
            ("declared_huge", [{"name": "Ref", "declared_elo_value": huge_int}], drift_ratings(1600.0, 20.0)),
            ("error_huge", [ref_row], drift_ratings(1600.0, huge_int)),
        ):
            try:
                drift = ladder.compute_drift(refs, ratings)
            except OverflowError as exc:
                raise AssertionError(f"compute_drift {tag}: OverflowError вместо fail-closed: {exc}") from exc
            assert drift["ok"] is False, (tag, drift)
            assert drift["references"][0]["within_ci"] is False, (tag, drift)
            assert drift["references"][0].get("reason"), (tag, drift)

        def expect_anchor_ratings_error(tag: str, ratings: dict, fixed: list) -> None:
            try:
                ladder._validate_fixed_anchor_ratings(ratings, fixed)
            except OverflowError as exc:
                raise AssertionError(f"_validate_fixed_anchor_ratings {tag}: OverflowError: {exc}") from exc
            except RuntimeError as exc:
                assert "Anchor1" in str(exc), (tag, exc)
            else:
                raise AssertionError(f"_validate_fixed_anchor_ratings {tag} должен падать")

        ladder._validate_fixed_anchor_ratings({"Anchor1": {"rating": 1500.0, "error": 10.0}}, [("Anchor1", 1500.0)])
        expect_anchor_ratings_error("rating_huge", {"Anchor1": {"rating": huge_int, "error": 10.0}}, [("Anchor1", 1500.0)])
        expect_anchor_ratings_error("declared_huge", {"Anchor1": {"rating": 1500.0, "error": 10.0}}, [("Anchor1", huge_int)])
        expect_anchor_ratings_error("error_huge", {"Anchor1": {"rating": 1500.0, "error": huge_int}}, [("Anchor1", 1500.0)])

        valid_row = {"name": "Anchor1", "cmd": "./e", "args": "", "opt_list": ["option.Hash=16"]}
        row_spec = ladder.spec_from_row(valid_row)
        assert row_spec.opts == ["option.Hash=16"], row_spec
        bad_rows = [
            {"name": "Anchor1", "cmd": "./e", "args": ""},  # нет opt_list
            {"name": "Anchor1", "cmd": "./e", "args": "", "opt_list": "option.Hash=16"},
            {"name": "Anchor1", "cmd": "./e", "args": "", "opt_list": None},
            {"name": "Anchor1", "cmd": "./e", "args": "", "opt_list": [123]},
            {"name": "Anchor1", "cmd": "./e", "args": "", "opt_list": [None]},
            {"name": "Anchor1", "cmd": "./e", "args": None, "opt_list": []},
            "not-a-row",
        ]
        for bi, bad_row in enumerate(bad_rows):
            try:
                ladder.spec_from_row(bad_row)
            except (KeyError, TypeError) as exc:
                raise AssertionError(f"spec_from_row[{bi}]: {type(exc).__name__} вместо ValueError: {exc}") from exc
            except ValueError as exc:
                if bi < 5:
                    assert "opt_list" in str(exc), (bi, exc)
            else:
                raise AssertionError(f"spec_from_row[{bi}] должен отвергаться: {bad_row!r}")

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

        # --- 13. validate_bench: строгий bool skip_senpai и timeout=180 ---
        for bi, bad_skip in enumerate(("false", 1, 0, None)):
            bad_work = root / f"r25_validate_badskip_{bi}"
            bad_args = SimpleNamespace(
                fastchess=str(root / "fake-fastchess"),
                senpai=str(root / "fake-senpai"),
                work_dir=str(bad_work),
                repeat_seed=20261216,
                skip_senpai=bad_skip,
            )
            try:
                validate_bench.validate(bad_args)
            except ValueError as exc:
                assert "--skip-senpai" in str(exc) and "bool" in str(exc), exc
            else:
                raise AssertionError(f"skip_senpai={bad_skip!r} должен отвергаться")
            assert not bad_work.exists(), (bad_skip, bad_work)

        smoke_calls: list[tuple] = []

        def fake_smoke_run(argv, **kwargs):
            smoke_calls.append((list(argv), dict(kwargs)))
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        def validate_with_mocks(tag: str, **kwargs) -> int:
            work = root / f"r25_validate_{tag}"
            ns_values = dict(
                fastchess=str(root / "fake-fastchess"),
                senpai=str(root / "fake-senpai"),
                work_dir=str(work),
                repeat_seed=20261216,
            )
            ns_values.update(kwargs)
            ns = SimpleNamespace(**ns_values)
            with (
                mock.patch.object(validate_bench, "run_case", lambda *a, **k: (None, "mocked run_case")),
                mock.patch.object(validate_bench.measure, "selfcheck", lambda: None),
                mock.patch("subprocess.run", side_effect=fake_smoke_run),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                rc = validate_bench.validate(ns)
            assert (work / "validation.md").is_file(), tag
            return rc

        # True: senpai не нужен; вызов smoke идёт с timeout >= 180.
        smoke_calls.clear()
        assert validate_with_mocks("skip_true", senpai="", skip_senpai=True) == 2
        smoke_argv = [call for call in smoke_calls if any("measure_smoke.py" in str(p) for p in call[0])]
        assert len(smoke_argv) == 1, smoke_calls
        assert smoke_argv[0][1].get("timeout", 0) >= 180, smoke_argv
        # False и отсутствие атрибута (дефолт False) работают как раньше:
        # senpai-путь обязателен и проверяется (файла нет -> rc=2, не ValueError).
        assert validate_with_mocks("skip_false", skip_senpai=False) == 2
        absent_work_ns_rc = validate_with_mocks("skip_absent")
        assert absent_work_ns_rc == 2


def test_r26_regressions() -> None:
    import argparse
    import contextlib
    import csv as csv_module
    import io
    import json
    import os
    import shlex
    import subprocess
    import time
    from unittest import mock

    import ladder
    import tactics

    start_fen4 = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"
    start_fen6 = start_fen4 + " 0 1"
    calib_profile = measure.resolve_profile("calibration")
    penta65 = measure.penta_stats({"LL": 0, "LD": 0, "WL": 7, "DD": 0, "WD": 0, "WW": 3})
    pgn65 = _p65_pgn()
    worker_pos = {"index": "1", "id": "r26", "fen": start_fen6, "bestmove": "e2e4"}

    def failed_names(result: dict) -> set:
        return {c["name"] for c in result["checks"] if not c["ok"]}

    def fraction_ok(summary: dict) -> bool:
        # Как в run_measurement: знак процента по сырому токену обязан
        # совпасть со знаком LLR (включая знаковый ноль), величина —
        # внутри интервального допуска _llr_fraction_allowed_range.
        raw = summary.get("raw_tokens") or {}
        llr_negative = measure._token_sign_negative(raw.get("llr"), summary.get("llr"))
        frac_negative = measure._token_sign_negative(
            raw.get("llr_fraction"), summary.get("llr_fraction")
        )
        if llr_negative is None or frac_negative is None or llr_negative != frac_negative:
            return False
        allowed = measure._llr_fraction_allowed_range(
            summary.get("llr"),
            raw.get("llr"),
            summary.get("llr_lower"),
            raw.get("llr_lower"),
            summary.get("llr_upper"),
            raw.get("llr_upper"),
        )
        assert allowed is not None, summary
        lo, hi, _ = allowed
        ulp_frac = measure._decimal_ulp(raw.get("llr_fraction")) or 0.1
        frac = float(summary["llr_fraction"])
        return lo - ulp_frac / 2.0 - 1e-9 <= frac <= hi + ulp_frac / 2.0 + 1e-9

    def run_log_case(root: Path, tag: str, log_lines: list, *, mode: str = "sprt", a_cmd=None, b_cmd=None) -> dict:
        fake = _fake_fastchess_script(root, f"r26-fake-{tag}", pgn65, log_lines)
        return measure.run_measurement(
            a=measure.EngineSpec(name="A", cmd="./a" if a_cmd is None else a_cmd),
            b=measure.EngineSpec(name="B", cmd="./b" if b_cmd is None else b_cmd),
            profile_name="calibration",
            profile=calib_profile,
            mode=mode,
            pairs=10 if mode == "fixed" else None,
            max_pairs=10 if mode == "sprt" else None,
            sprt={"elo0": 0.0, "elo1": 10.0, "alpha": 0.05, "beta": 0.05}
            if mode == "sprt"
            else None,
            fastchess=fake,
            out_dir=root / f"r26_out_{tag}",
            srand_override=None,
            quiet=True,
        )

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        dummy_fastchess = _fake_fastchess_script(root, "r26-dummy-fastchess", "", [])

        # --- 1. measure PathLike cmd: identity/sanitize/write_json/run ---
        identity = measure.engine_identity(measure.EngineSpec(name="A", cmd=Path("./engine")))
        assert isinstance(identity["cmd"], str), identity
        assert identity["cmd"] == str(Path("./engine")), identity
        sanitize_path = root / "r26_sanitize.json"
        measure.write_json(
            sanitize_path,
            {
                "identity": identity,
                "cmd": Path("./engineA"),
                Path("ключ"): (Path("nested/x"), 1, float("inf"), float("-inf")),
                "nested": {"tuple": (1, 2), "paths": [Path("p1"), Path("./p2")]},
            },
        )
        sanitized = json.loads(sanitize_path.read_text(encoding="utf-8"))
        assert sanitized["identity"]["cmd"] == str(Path("./engine")), sanitized
        assert sanitized["cmd"] == str(Path("./engineA")) and isinstance(sanitized["cmd"], str), sanitized
        assert sanitized["ключ"] == [str(Path("nested/x")), 1, None, None], sanitized
        assert sanitized["nested"] == {"tuple": [1, 2], "paths": ["p1", "p2"]}, sanitized
        direct = measure._sanitize_json({"p": Path("x"), "t": (Path("y"),)})
        assert direct == {"p": "x", "t": ["y"]}, direct

        pathlike_result = run_log_case(
            root,
            "pathlike-cmd",
            _p65_log_lines(penta65),
            mode="fixed",
            a_cmd=Path("./engineA"),
            b_cmd=Path("./engineB"),
        )
        pathlike_out = root / "r26_out_pathlike-cmd"
        assert pathlike_result["ok"] and pathlike_result["verdict"] == "A_HIGHER", pathlike_result["checks"]
        assert (pathlike_out / "manifest.json").is_file(), list(pathlike_out.iterdir())
        assert (pathlike_out / "result.json").is_file(), list(pathlike_out.iterdir())
        assert (pathlike_out / "report.md").is_file(), list(pathlike_out.iterdir())
        pathlike_manifest = json.loads((pathlike_out / "manifest.json").read_text(encoding="utf-8"))
        assert pathlike_manifest["engines"]["a"]["cmd"] == str(Path("./engineA")), pathlike_manifest["engines"]
        assert isinstance(pathlike_manifest["engines"]["a"]["cmd"], str), pathlike_manifest["engines"]
        assert pathlike_manifest["engines"]["b"]["cmd"] == str(Path("./engineB")), pathlike_manifest["engines"]
        assert f"cmd={Path('./engineA')}" in pathlike_manifest["fastchess"]["argv"], pathlike_manifest["fastchess"]["argv"]
        assert all(isinstance(x, str) for x in pathlike_manifest["fastchess"]["argv"]), pathlike_manifest["fastchess"]["argv"]

        # ladder/tactics cmd_run с программным PathLike cmd: манифест
        # пишется без TypeError сериализации (ladder — mock матча после
        # манифеста, tactics — реальный воркер с отсутствующим движком).
        anchors_path = root / "r26_anchors.csv"
        with anchors_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv_module.writer(handle)
            writer.writerow(ladder.CSV_FIELDS)
            writer.writerow(["Anchor1", "./e", "", "", "1500", "", ""])
            writer.writerow(["Ref1", "./e", "", "", "1600", "1", ""])
        ladder_work = root / "r26_ladder_pathlike"
        ladder_ns = argparse.Namespace(
            anchors=str(anchors_path), fastchess=str(dummy_fastchess),
            ordo=str(dummy_fastchess), profile="ab-10+0.1", srand=None,
            pairs=1, simulations=10, work_dir=str(ladder_work), write_csv=False,
            engine_cmd=Path("./nonexistent-engine-r26"), engine_name="Target",
            engine_args="", engine_opt=[], no_reference=False,
        )
        mock_match = {"ok": False, "checks": [{"name": "mock", "ok": False, "detail": "r26 stop after manifest"}]}
        with (
            mock.patch.object(ladder, "run_match", return_value=mock_match),
            mock.patch.object(ladder, "run_ordo") as m_ordo,
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            try:
                ladder_rc = ladder.cmd_run(ladder_ns)
            except TypeError as exc:
                raise AssertionError(f"ladder cmd_run PathLike cmd: TypeError сериализации: {exc}") from exc
        assert ladder_rc == 2 and m_ordo.call_count == 0, ladder_rc
        ladder_manifest = json.loads((ladder_work / "manifest.json").read_text(encoding="utf-8"))
        assert ladder_manifest["target"]["cmd"] == str(Path("./nonexistent-engine-r26")), ladder_manifest["target"]
        assert isinstance(ladder_manifest["target"]["cmd"], str), ladder_manifest["target"]

        tiny_suite = root / "r26_tiny.epd"
        tiny_suite.write_text(f'{start_fen4} ; c9 "e2e4";\n', encoding="utf-8")
        tiny_sha = measure.sha256_file(tiny_suite)
        tactics_out = root / "r26_tactics_pathlike"
        tactics_ns = argparse.Namespace(
            engine_name="Pike", engine_cmd=Path("./nonexistent-engine-r26"),
            engine_args="", engine_opt=[], timeout=10.0, movetime_ms=100,
            suite=str(tiny_suite), sha256=tiny_sha, jobs=1,
            out_dir=str(tactics_out), allow_small=True,
        )
        with contextlib.redirect_stdout(io.StringIO()):
            try:
                tactics_rc = tactics.cmd_run(tactics_ns)
            except TypeError as exc:
                raise AssertionError(f"tactics cmd_run PathLike cmd: TypeError сериализации: {exc}") from exc
        assert tactics_rc == 2, tactics_rc
        tactics_manifest = json.loads((tactics_out / "manifest.json").read_text(encoding="utf-8"))
        assert tactics_manifest["engine"]["cmd"] == str(Path("./nonexistent-engine-r26")), tactics_manifest["engine"]
        assert (tactics_out / "results.json").is_file(), list(tactics_out.iterdir())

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


def test_r27_regressions() -> None:
    import argparse
    import contextlib
    import io
    import json
    import math
    import os
    import shlex
    import subprocess
    import time
    from types import SimpleNamespace
    from unittest import mock

    import ladder
    import tactics
    import validate_bench

    class BytesPath:
        """os.PathLike с bytes-__fspath__ (b"./engine")."""

        def __init__(self, value=b"./engine"):
            self.value = value

        def __fspath__(self):
            return self.value

    def expect_value_error(label: str, func, *parts: str) -> str:
        try:
            func()
        except OverflowError as exc:
            raise AssertionError(f"{label}: OverflowError вместо ValueError: {exc}") from exc
        except TypeError as exc:
            raise AssertionError(f"{label}: TypeError вместо ValueError: {exc}") from exc
        except ValueError as exc:
            msg = str(exc)
            for part in parts:
                assert part in msg, (label, part, exc)
            return msg
        raise AssertionError(f"{label}: должен падать ValueError")

    start_fen4 = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"
    start_fen6 = start_fen4 + " 0 1"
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

        # --- 2. validate_bench fake_pairs и пути ---
        for bad_pairs in (10**400, 10**20, 10**10, -10, 5, 11, True, "10"):
            expect_value_error(
                f"_validate_fake_pairs({bad_pairs!r})",
                lambda v=bad_pairs: validate_bench._validate_fake_pairs(v),
                "--fake-pairs",
            )
            expect_value_error(
                f"fake_expected_ci({bad_pairs!r})",
                lambda v=bad_pairs: validate_bench.fake_expected_ci("p65", v),
                "--fake-pairs",
            )
        for good_pairs in (10, 100, 1000, 100000, 10**9):
            assert validate_bench._validate_fake_pairs(good_pairs) == good_pairs
        lo1000, hi1000 = validate_bench.fake_expected_ci("p65", 1000)
        assert lo1000 < hi1000, (lo1000, hi1000)
        # validate(): битый fake_pairs — до создания work_dir.
        for i, bad_pairs in enumerate((10**400, 10**20, 10**10, -10, 5, 11, True, "10")):
            bad_work = root / f"r27_vb_badfake_{i}"
            ns = SimpleNamespace(
                fastchess=str(root / "fake-fastchess"),
                senpai=str(root / "fake-senpai"),
                work_dir=str(bad_work),
                repeat_seed=20261216,
                fake_pairs=bad_pairs,
            )
            expect_value_error(
                f"validate fake_pairs={bad_pairs!r}",
                lambda ns=ns: validate_bench.validate(ns),
                "--fake-pairs",
            )
            assert not bad_work.exists(), (bad_pairs, bad_work)
        # Пути: bytes-PathLike/Path/str/bytes нормализуются адаптером.
        path_cases = [
            (BytesPath(os.fsencode(str(root / "p1"))), root / "p1"),
            (Path(root / "p2"), root / "p2"),
            (str(root / "p3"), root / "p3"),
            (os.fsencode(str(root / "p4")) , root / "p4"),
        ]
        for flag in ("--fastchess", "--senpai", "--work-dir"):
            for value, expected in path_cases:
                assert validate_bench._path_arg(value, flag) == expected, (flag, value)
            for bad_value in (None, True, 123, "", BytesPath(123)):
                expect_value_error(
                    f"_path_arg {flag}={bad_value!r}",
                    lambda v=bad_value, f=flag: validate_bench._path_arg(v, f),
                    flag,
                    "непустым путём",
                )
        # validate() с bytes-PathLike путями (тяжёлые части замоканы, как
        # в R25): проходит раннюю валидацию, work_dir создан (mock-прогон).
        class _FakeSmokeProc:
            returncode = 0
            stdout = ""
            stderr = ""

        def validate_with_mocks(tag: str, **kwargs) -> tuple[int, Path, object]:
            work = root / f"r27_vb_{tag}"
            ns_values = dict(
                fastchess=str(root / "fake-fastchess"),
                senpai=str(root / "fake-senpai"),
                work_dir=str(work),
                repeat_seed=20261216,
            )
            ns_values.update(kwargs)
            ns = SimpleNamespace(**ns_values)
            with (
                mock.patch.object(
                    validate_bench, "run_case", lambda *a, **k: (None, "mocked run_case")
                ),
                mock.patch.object(validate_bench.measure, "selfcheck", lambda: None),
                mock.patch("subprocess.run", return_value=_FakeSmokeProc()),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                rc = validate_bench.validate(ns)
            return rc, work, ns

        vb_bytes_work = root / "r27_vb_bytespaths_work"
        rc_bytes, _work_bytes, _ns_bytes = (None, None, None)
        ns_bytes = SimpleNamespace(
            fastchess=BytesPath(os.fsencode(str(root / "fake-fastchess"))),
            senpai=BytesPath(os.fsencode(str(root / "fake-senpai"))),
            work_dir=BytesPath(os.fsencode(str(vb_bytes_work))),
            repeat_seed=20261216,
            skip_senpai=False,
        )
        with (
            mock.patch.object(
                validate_bench, "run_case", lambda *a, **k: (None, "mocked run_case")
            ),
            mock.patch.object(validate_bench.measure, "selfcheck", lambda: None),
            mock.patch("subprocess.run", return_value=_FakeSmokeProc()),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            rc_bytes = validate_bench.validate(ns_bytes)
        assert rc_bytes == 2, rc_bytes
        assert (vb_bytes_work / "validation.md").is_file(), vb_bytes_work
        # Допустимый fake_pairs=1000 через validate() с моками.
        rc1000, work1000, _ns1000 = validate_with_mocks("fake1000", fake_pairs=1000)
        assert rc1000 == 2 and (work1000 / "validation.md").is_file(), rc1000
        # Невалидные пути путей в validate(): ValueError с флагом,
        # work_dir не создаётся (senpai — при skip_senpai=False).
        for field_name, bad_value, flag in (
            ("senpai", 123, "--senpai"),
            ("senpai", None, "--senpai"),
            ("fastchess", BytesPath(123), "--fastchess"),
            ("fastchess", True, "--fastchess"),
            ("work_dir", "", "--work-dir"),
            ("work_dir", 123, "--work-dir"),
        ):
            bad_work_path = root / f"r27_vb_badpath_{field_name}_{abs(hash((flag, repr(bad_value)))) % 10**8}"
            ns_values = dict(
                fastchess=str(root / "fake-fastchess"),
                senpai=str(root / "fake-senpai"),
                work_dir=str(bad_work_path),
                repeat_seed=20261216,
                skip_senpai=False,
            )
            ns_values[field_name] = bad_value
            expect_value_error(
                f"validate {field_name}={bad_value!r}",
                lambda values=ns_values: validate_bench.validate(
                    SimpleNamespace(**values)
                ),
                flag,
            )
            assert not bad_work_path.exists(), (field_name, bad_value)

        # --- 3. ladder run_ordo гигантские числа + BOM в anchors ---
        def make_fake_ordo(name: str, csv_text: str) -> Path:
            script = root / name
            _write_python_executable(
                script,
                "import sys\n"
                "args = sys.argv[1:]\n"
                "out = args[args.index('-c') + 1]\n"
                f"open(out, 'w', encoding='utf-8').write({csv_text!r})\n",
            )
            return script

        ordo_out = root / "r27_ordo_out"
        ordo_out.mkdir()
        empty_pgn = root / "r27_empty.pgn"
        empty_pgn.write_text("", encoding="utf-8")

        def expect_ordo_error(fake: Path, *parts: str) -> None:
            try:
                ladder.run_ordo(
                    fake, empty_pgn, anchors=None, single_anchor=None,
                    out_dir=ordo_out, simulations=10,
                )
            except OverflowError as exc:
                raise AssertionError(f"run_ordo: OverflowError вместо ValueError: {exc}") from exc
            except ValueError as exc:
                for part in parts:
                    assert part in str(exc), (part, exc)
            else:
                raise AssertionError("run_ordo должен падать на гигантском ordo.csv")

        huge_digits = str(10**400)
        ordo_header = "PLAYER,RATING,ERROR,POINTS,PLAYED,(%)\n"
        for fake_name, row, field in (
            ("r27_ordo_played_huge", f"Target,1500,10,1.0,{huge_digits},50.0", "PLAYED"),
            ("r27_ordo_played_1e20", f"Target,1500,10,1.0,{10**20},50.0", "PLAYED"),
            ("r27_ordo_played_intmaxplus", "Target,1500,10,1.0,2147483648,50.0", "PLAYED"),
            ("r27_ordo_rating_huge", f"Target,{huge_digits},10,1.0,2,50.0", "RATING"),
            ("r27_ordo_points_huge", f"Target,1500,10,{huge_digits},2,50.0", "POINTS"),
            ("r27_ordo_error_huge", f"Target,1500,{huge_digits},1.0,2,50.0", "ERROR"),
            ("r27_ordo_percent_huge", f"Target,1500,10,1.0,2,{huge_digits}", "(%)"),
        ):
            expect_ordo_error(
                make_fake_ordo(fake_name, ordo_header + row + "\n"),
                "ordo.csv:2:",
                "Target",
                field,
            )
        ordo_ok = make_fake_ordo(
            "r27_ordo_ok",
            ordo_header
            + "Target,1500,10,1.0,2,50.0\n"
            + "Other,1400,10,1.0,2,50.0\n",
        )
        ordo_ratings = ladder.run_ordo(
            ordo_ok, empty_pgn, anchors=None, single_anchor=None,
            out_dir=ordo_out, simulations=10,
        )
        assert ordo_ratings["Target"]["played"] == 2, ordo_ratings
        ordo_max = make_fake_ordo(
            "r27_ordo_played_max",
            ordo_header
            + "Target,1500,10,1073741823.5,2147483647,50.0\n"
            + "Other,1400,10,1073741823.5,2147483647,50.0\n",
        )
        ordo_max_ratings = ladder.run_ordo(
            ordo_max, empty_pgn, anchors=None, single_anchor=None,
            out_dir=ordo_out, simulations=10,
        )
        assert ordo_max_ratings["Target"]["played"] == 2147483647, ordo_max_ratings

        anchors_header = "name,cmd,args,options,declared_elo,reference,note\n"
        glued_anchors = root / "r27_anchors_glued.csv"
        glued_anchors.write_text(
            anchors_header
            + "A,./e,,,1500,1,\n"
            + "\ufeffB,./e,,,1600,0,\n"
            + "\ufeff\ufeffC,./e,,,1700,0,\n",
            encoding="utf-8",
        )
        glued_rows = ladder.read_anchors(glued_anchors)
        assert [r["name"] for r in glued_rows] == ["A", "B", "C"], glued_rows
        assert all("\ufeff" not in r["name"] for r in glued_rows), glued_rows
        assert glued_rows[1]["declared_elo_value"] == 1600.0, glued_rows
        assert glued_rows[1]["reference_flag"] is False, glued_rows
        first_bom = root / "r27_anchors_first_bom.csv"
        first_bom.write_bytes(
            b"\xef\xbb\xbf" + (anchors_header + "D,./e,,,1500,1,\n").encode("utf-8")
        )
        assert [r["name"] for r in ladder.read_anchors(first_bom)] == ["D"]
        inner_bom = root / "r27_anchors_inner_bom.csv"
        inner_bom.write_text(
            anchors_header + "A\ufeffB,./e,,,1500,1,\n", encoding="utf-8"
        )
        inner_rows = ladder.read_anchors(inner_bom)
        # BOM внутри значения не срезается.
        assert inner_rows[0]["name"] == "A\ufeffB", inner_rows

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


def test_r28_regressions() -> None:
    import argparse
    import math
    import os
    import subprocess

    import ladder
    import tactics

    start_fen4 = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"
    start_fen6 = start_fen4 + " 0 1"

    class BytesPath:
        def __init__(self, raw: bytes) -> None:
            self.raw = raw

        def __fspath__(self) -> bytes:
            return self.raw

    class BadPath:
        def __fspath__(self) -> int:
            return 123

    # --- bytes-PathLike в адаптерах ladder/tactics ---
    assert ladder._require_path_arg(BytesPath(b"./engine"), "--engine") == Path("./engine")
    assert tactics._require_path_arg(BytesPath(b"./suite.epd"), "--suite") == Path("./suite.epd")
    assert tactics._optional_path_arg(None, "--out-dir") is None
    assert tactics._optional_path_arg("", "--out-dir") is None
    for bad in (0, False, 123, BadPath()):
        for func in (
            lambda v=bad: ladder._require_path_arg(v, "--x"),
            lambda v=bad: tactics._require_path_arg(v, "--x"),
            lambda v=bad: tactics._optional_path_arg(v, "--out-dir"),
        ):
            try:
                func()
            except ValueError:
                pass
            else:
                raise AssertionError(f"битый путь {bad!r} должен давать ValueError")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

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
    measure.selfcheck()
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
    test_validate_bench_fake_pairs()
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
    test_ladder_read_anchors()
    test_ladder_compute_drift()
    test_tactics_parse_epd()
    test_tactics_engine_opts()
    test_tactics_empty_sha256_rejected()
    test_tactics_jobs_guard()
    test_tactics_worker_bad_timeout()
    test_tactics_run_worker_start_and_bad_bestmove()
    test_tactics_run_worker_restart()
    test_tactics_move_re_and_ponder_suffix()
    test_tactics_cmd_compare_rejects_errors()
    test_ladder_no_reference_and_pairs_guard()
    test_ladder_calibrate_anchors_hash_before_write()
    test_ladder_cmd_run_missing_error_fail_closed()
    test_ladder_anchor_rating_mismatch_fail_closed()
    test_ladder_work_dir_file_and_ordo_columns()
    test_measure_book_plies_negative_guard()
    test_referee_timeout_nonfinite_cli()
    test_validate_bench_repeat_seed_guard()
    test_summary_parser_tail_tokens()
    test_run_measurement_zero_variance()
    test_movetext_result_mismatch()
    test_tactics_worker_info_string_error()
    test_referee_info_string_error()
    test_empty_engine_names_rejected()
    test_tactics_compare_move_legality()
    test_ladder_missing_tools_precheck()
    test_r20_regressions()
    test_r21_regressions()
    test_r22_regressions()
    test_r23_regressions()
    test_r24_regressions()
    test_r25_regressions()
    test_r26_regressions()
    test_r27_regressions()
    test_r28_regressions()
    print("measure smoke ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
