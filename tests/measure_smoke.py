#!/usr/bin/env python3
"""Дымовые тесты измерительного протокола (без fastchess, только stdlib)."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import measure  # noqa: E402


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
            "1. e2e4 e7e5 g1f3 b8c6 1-0" if result == "1-0" else "1. e2e4 e7e5 g1f3 b8c6 0-1",
            "",
        ]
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
    assert s["ptnml"] == [1, 1, 2, 3, 13]
    assert abs(s["llr"] - 2.95) < 1e-9
    assert s["sprt_decision"] == "H1"

    # -inf/±nan от fastchess при 100%/0% не должны ломать парсер.
    extreme = """
Elo: -inf +/- nan, nElo: -inf +/- nan
Games: 20, Wins: 0, Losses: 20, Draws: 0, Points: 0.0 (0.00 %)
Ptnml(0-2): [10, 0, 0, 0, 0], WL/DD Ratio: nan
"""
    ex = measure.parse_fastchess_summary(extreme)
    assert "elo" in ex and ex["elo"] is None and ex["elo_error_half"] is None
    assert "nelo" in ex and ex["nelo"] is None
    assert ex["games"] == 20 and ex["ptnml"] == [10, 0, 0, 0, 0]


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


def main() -> int:
    measure.selfcheck()
    test_summary_parser()
    test_validation_errors()
    test_profiles()
    print("measure smoke ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
