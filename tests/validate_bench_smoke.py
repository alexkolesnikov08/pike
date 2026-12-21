#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Дымовые тесты validate_bench.py (stdlib-only)."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import measure
import validate_bench
from smoke_common import BytesPath, expect_value_error


def test_validate_bench_fake_pairs() -> None:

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


def test_validate_bench_repeat_seed_guard() -> None:
    from types import SimpleNamespace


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


def test_validate_bench_skip_senpai_bool_and_timeout() -> None:
    import contextlib
    import io
    from types import SimpleNamespace
    from unittest import mock

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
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


def test_validate_bench_fake_pairs_and_paths() -> None:
    import contextlib
    import io
    import os
    from types import SimpleNamespace
    from unittest import mock

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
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


def main() -> int:
    test_validate_bench_fake_pairs()
    test_validate_bench_repeat_seed_guard()
    test_validate_bench_skip_senpai_bool_and_timeout()
    test_validate_bench_fake_pairs_and_paths()
    print("validate bench smoke ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
