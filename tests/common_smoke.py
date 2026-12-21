#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Кросс-инструментные smoke-тесты адаптеров и валидации (stdlib-only)."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import ladder
import measure
import tactics
import validate_bench
from smoke_common import (
    _fake_fastchess_script,
    _p65_log_lines,
    run_log_case,
)


def test_empty_engine_names_rejected() -> None:
    import argparse
    from unittest import mock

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


def test_validate_engine_name_and_compare_payload() -> None:
    import argparse

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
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


def test_optional_paths_non_strings_value_error() -> None:
    import argparse
    import contextlib
    import csv as csv_module
    import io
    import json
    from unittest import mock

    import tactics

    start_fen4 = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        dummy_fastchess = root / "r21-fake-fastchess"
        dummy_fastchess.write_text("fake\n", encoding="utf-8")
        dummy_fastchess.chmod(0o755)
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
        def write_anchors(name: str, rows: list) -> Path:
            path = root / f"{name}.csv"
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv_module.writer(handle)
                writer.writerow(ladder.CSV_FIELDS)
                writer.writerows(rows)
            return path
        anchors_one = write_anchors(
            "r21_run_anchor", [["Anchor1", "./e", "", "", "1500", "", ""]]
        )
        pool_names = ["A/B", "A_B", "A B", "A-vs-B"]
        anchors_calib = write_anchors(
            "r21_calib_anchors",
            [[name, "./e", "", "", "1500", "", ""] for name in pool_names],
        )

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


def test_ladder_and_tactics_strict_numeric_args() -> None:
    import argparse
    import csv as csv_module
    from unittest import mock

    import tactics

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        dummy_fastchess = _fake_fastchess_script(root, "r22-dummy-fastchess", "", [])
        def write_anchors(name: str, rows: list[list[str]]) -> Path:
            path = root / f"{name}.csv"
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv_module.writer(handle)
                writer.writerow(ladder.CSV_FIELDS)
                writer.writerows(rows)
            return path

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


def test_engine_spec_args_quotes_all_tools() -> None:
    import argparse
    import csv as csv_module
    from unittest import mock

    import tactics

    start_fen4 = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"
    calib_profile = measure.resolve_profile("calibration")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        dummy_fastchess = _fake_fastchess_script(root, "r24-dummy-fastchess", "", [])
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
        write_anchors(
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


def test_engine_opts_adapters_reject_strings() -> None:
    import argparse
    import csv as csv_module
    from unittest import mock

    import tactics

    start_fen4 = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        dummy_fastchess = _fake_fastchess_script(root, "r24-dummy-fastchess", "", [])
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


def test_engine_spec_control_chars_all_tools() -> None:
    import argparse
    import csv as csv_module
    from unittest import mock

    import tactics

    start_fen4 = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"
    calib_profile = measure.resolve_profile("calibration")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        dummy_fastchess = _fake_fastchess_script(root, "r25-dummy-fastchess", "", [])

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


def test_engine_args_adapters_strict() -> None:
    import argparse
    import csv as csv_module
    from types import SimpleNamespace
    from unittest import mock

    import tactics

    start_fen4 = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        dummy_fastchess = _fake_fastchess_script(root, "r25-dummy-fastchess", "", [])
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


def test_pathlike_cmd_serialization_all_tools() -> None:
    import argparse
    import contextlib
    import csv as csv_module
    import io
    import json
    from unittest import mock

    import tactics

    start_fen4 = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"
    penta65 = measure.penta_stats({"LL": 0, "LD": 0, "WL": 7, "DD": 0, "WD": 0, "WW": 3})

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
        pathlike_out = root / "out-pathlike-cmd"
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


def main() -> int:
    test_empty_engine_names_rejected()
    test_validate_engine_name_and_compare_payload()
    test_optional_paths_non_strings_value_error()
    test_ladder_and_tactics_strict_numeric_args()
    test_engine_spec_args_quotes_all_tools()
    test_engine_opts_adapters_reject_strings()
    test_engine_spec_control_chars_all_tools()
    test_engine_args_adapters_strict()
    test_pathlike_cmd_serialization_all_tools()
    print("common smoke ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
