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
        rejected(
            "book_unavailable",
            valid_pair,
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


def main() -> int:
    measure.selfcheck()
    test_summary_parser()
    test_fastchess_argv()
    test_validation_errors()
    test_pgn_negative_fixtures()
    test_api_guards()
    test_validate_bench_fake_pairs()
    test_profiles()
    print("measure smoke ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
