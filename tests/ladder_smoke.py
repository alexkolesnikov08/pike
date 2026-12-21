#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Дымовые тесты ladder.py (stdlib-only)."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import ladder
import measure
from smoke_common import _fake_fastchess_script, _write_python_executable


def test_ladder_read_anchors() -> None:
    import csv as csv_module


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


def test_ladder_no_reference_and_pairs_guard() -> None:
    import argparse
    import contextlib
    import csv as csv_module
    import io
    import json
    from unittest import mock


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


def test_ladder_missing_tools_precheck() -> None:
    import argparse
    import csv as csv_module
    from unittest import mock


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


def test_ladder_anchor_control_chars() -> None:
    import csv as csv_module

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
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


def test_ladder_safe_match_dir_names() -> None:

    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp)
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


def test_ladder_nonexec_tools_fail_before_workdir() -> None:
    import argparse
    import csv as csv_module
    from unittest import mock

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        def write_anchors(name: str, rows: list[list[str]]) -> Path:
            path = root / f"{name}.csv"
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv_module.writer(handle)
                writer.writerow(ladder.CSV_FIELDS)
                writer.writerows(rows)
            return path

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


def test_ladder_match_dir_engine_name_traversal() -> None:
    import argparse
    import contextlib
    import csv as csv_module
    import io
    import json
    from unittest import mock

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        def write_anchors(name: str, rows: list[list[str]]) -> Path:
            path = root / f"{name}.csv"
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv_module.writer(handle)
                writer.writerow(ladder.CSV_FIELDS)
                writer.writerows(rows)
            return path
        fastchess = root / "r20-fastchess"
        ordo = root / "r20-ordo"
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

        fastchess = root / "r20-fastchess"
        fastchess.write_text("fake\n", encoding="utf-8")
        fastchess.chmod(0o755)
        ordo = root / "r20-ordo"
        ordo.write_text("fake\n", encoding="utf-8")
        ordo.chmod(0o755)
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


def test_ladder_match_dir_injective_and_length() -> None:
    import argparse
    import contextlib
    import csv as csv_module
    import io
    import json
    from unittest import mock

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        dummy_fastchess = root / "r21-fake-fastchess"
        dummy_fastchess.write_text("fake\n", encoding="utf-8")
        dummy_fastchess.chmod(0o755)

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


def test_ladder_ordo_csv_bom() -> None:

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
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


def test_ladder_match_dir_hash_injective() -> None:
    import argparse
    import contextlib
    import csv as csv_module
    import io
    from unittest import mock

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        dummy_fastchess = _fake_fastchess_script(root, "r22-dummy-fastchess", "", [])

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


def test_ladder_ordo_non_ascii_numbers() -> None:

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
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


def test_ladder_cmd_validation_before_workdir_and_ordo_sum() -> None:
    import argparse
    import csv as csv_module
    from unittest import mock

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        dummy_fastchess = _fake_fastchess_script(root, "r23-dummy-fastchess", "", [])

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


def test_ladder_declared_elo_strict() -> None:
    import csv as csv_module

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        def write_anchors(name: str, rows: list[list[str]]) -> Path:
            path = root / f"{name}.csv"
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv_module.writer(handle)
                writer.writerow(ladder.CSV_FIELDS)
                writer.writerows(rows)
            return path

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


def test_ladder_ordo_tolerance_large_pool() -> None:

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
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


def test_ladder_huge_numbers_fail_closed() -> None:

    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp)
        huge_int = 10**400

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


def test_ladder_run_ordo_huge_numbers_and_bom() -> None:

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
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


def main() -> int:
    test_ladder_read_anchors()
    test_ladder_compute_drift()
    test_ladder_no_reference_and_pairs_guard()
    test_ladder_calibrate_anchors_hash_before_write()
    test_ladder_cmd_run_missing_error_fail_closed()
    test_ladder_anchor_rating_mismatch_fail_closed()
    test_ladder_work_dir_file_and_ordo_columns()
    test_ladder_missing_tools_precheck()
    test_ladder_anchor_control_chars()
    test_ladder_safe_match_dir_names()
    test_ladder_nonexec_tools_fail_before_workdir()
    test_ladder_match_dir_engine_name_traversal()
    test_ladder_match_dir_injective_and_length()
    test_ladder_ordo_csv_bom()
    test_ladder_match_dir_hash_injective()
    test_ladder_ordo_non_ascii_numbers()
    test_ladder_cmd_validation_before_workdir_and_ordo_sum()
    test_ladder_declared_elo_strict()
    test_ladder_ordo_tolerance_large_pool()
    test_ladder_huge_numbers_fail_closed()
    test_ladder_run_ordo_huge_numbers_and_bom()
    print("ladder smoke ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
