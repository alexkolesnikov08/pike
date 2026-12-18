#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Живая проверка измерительного стенда Pike.

Запускает:
1. selfcheck математики и PGN-парсера;
2. скриптованные движки с известным Elo (+107.54 / -107.54 / 0);
3. SPRT-границы H1 и H0 на скриптованных движках;
4. no-op: одинаковый движок против самого себя (Senpai depth=1);
5. повтор с другим seed (Senpai depth=2 против depth=1) в пределах ±2σ.

Требует локальный bench/ (fastchess, 8moves_v3.pgn, Senpai); в CI не входит.
Результат: validation.json и validation.md в --work-dir.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import measure  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
FAKE = Path(__file__).resolve().parent / "fake_scripted_uci.py"
DEFAULT_WORK = REPO_ROOT / "bench/runs" / (
    "validation-" + dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
)
FIRST_REPEAT_SEED = 20261215
# Потолок --fake-pairs: на порядки выше любого реального прогона (10–10^5 пар),
# но достаточно мал, чтобы счётчики в fake_expected_ci/penta_stats гарантированно
# помещались во float без OverflowError (int->float переполняется лишь около
# 10^308; 10^9 — с огромным запасом ниже, а 10**400/10**20 отвергаются рано).
FAKE_PAIRS_MAX = 1_000_000_000
MAX_FAKE_PAIRS = FAKE_PAIRS_MAX


def _validate_fake_pairs(value: Any, *, flag: str = "--fake-pairs") -> int:
    """Строгая проверка fake_pairs: int (не bool), >= 10, кратно 10, <= FAKE_PAIRS_MAX.

    Гигантские int (10**400) раньше проходили проверку «>= 10 и кратно 10» и
    падали OverflowError уже в penta_stats после создания work_dir. Теперь —
    ValueError с именем флага до создания work_dir/запусков; main ловит его
    и возвращает 1 без traceback.
    """
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value < 10
        or value % 10 != 0
        or value > FAKE_PAIRS_MAX
    ):
        raise ValueError(
            f"{flag} (fake_pairs) должен быть целым >= 10, кратным 10 "
            f"и <= {FAKE_PAIRS_MAX}, получено {value!r}"
        )
    return value


def _path_arg(value: Any, flag: str) -> Path:
    """Строгий адаптер пути CLI-поля: str/bytes/os.PathLike -> Path.

    os.PathLike с bytes-``__fspath__`` нормализуем через
    ``os.fsdecode(os.fspath(value))`` (как measure._path_text /
    fastchess_identity); Path(custom_bytes_pathlike) иначе падал бы
    TypeError. None/bool/int/объект без ``__fspath__``/пустые — ValueError
    с именем флага и repr значения, до создания work_dir.
    """
    if isinstance(value, bool) or not isinstance(value, (str, bytes, os.PathLike)):
        raise ValueError(f"{flag} должен быть непустым путём, получено {value!r}")
    try:
        text = os.fsdecode(os.fspath(value))
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"{flag} должен быть непустым путём, получено {value!r}"
        ) from exc
    if not isinstance(text, str) or not text.strip():
        raise ValueError(f"{flag} должен быть непустым путём, получено {value!r}")
    return Path(text)


def engine(
    name: str,
    cmd: str,
    args: str = "",
    opts: list[str] | tuple[str, ...] | None = None,
) -> measure.EngineSpec:
    # None → [], list/tuple → list, иначе ValueError до любых каталогов:
    # ``list(opts or [])`` превращал строку опций в список символов.
    if opts is None:
        opt_list: list[str] = []
    elif isinstance(opts, (list, tuple)):
        opt_list = list(opts)
    else:
        raise ValueError(
            f"--engine-opt должен быть списком строк, получено {opts!r}"
        )
    return measure.EngineSpec(name=name, cmd=cmd, args=args, opts=opt_list)


def fake_engine(role: str, pattern: str, python: str) -> measure.EngineSpec:
    return engine(
        f"Fake{role}",
        python,
        f"{FAKE} --role {role} --pattern {pattern}",
    )


def fake_expected_ci(pattern: str, pairs: int) -> tuple[float, float]:
    """Ожидаемые 95% CI пентаномиального счёта для скриптованного шаблона."""
    pairs = _validate_fake_pairs(pairs)
    unit = pairs // 10
    counts = {
        "p65": {"LL": 0, "LD": 0, "WL": 7 * unit, "DD": 0, "WD": 0, "WW": 3 * unit},
        "p35": {"LL": 3 * unit, "LD": 0, "WL": 7 * unit, "DD": 0, "WD": 0, "WW": 0},
        "p50": {"LL": 5 * unit, "LD": 0, "WL": 0, "DD": 0, "WD": 0, "WW": 5 * unit},
    }.get(pattern)
    if counts is None:
        raise ValueError(f"неизвестный скриптованный шаблон {pattern!r}")
    stats = measure.penta_stats(counts)
    lo, hi = stats.get("ci_low"), stats.get("ci_high")
    if lo is None or hi is None:
        raise ValueError(f"шаблон {pattern!r} на {pairs} парах даёт бесконечный CI")
    return float(lo), float(hi)


def run_case(
    work_dir: Path,
    name: str,
    *,
    fastchess: Path,
    profile_name: str,
    profile: dict[str, Any],
    a: measure.EngineSpec,
    b: measure.EngineSpec,
    mode: str = "fixed",
    pairs: int | None = None,
    max_pairs: int | None = None,
    sprt: dict[str, float] | None = None,
    srand_override: int | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    try:
        result = measure.run_measurement(
            a=a,
            b=b,
            profile_name=profile_name,
            profile=profile,
            mode=mode,
            pairs=pairs,
            max_pairs=max_pairs,
            sprt=sprt,
            fastchess=fastchess,
            out_dir=work_dir / name,
            srand_override=srand_override,
            quiet=True,
        )
        return result, None
    except Exception as exc:  # noqa: BLE001 — валидатор обязан собрать все ошибки
        return None, f"{type(exc).__name__}: {exc}"


def check_fake_fixed(
    result: dict[str, Any] | None,
    error: str | None,
    *,
    expected_elo: float,
    expected_w: int,
    expected_l: int,
    expected_penta: list[int],
    expected_verdict: str,
    ci_must_cover: float | None = None,
    ci_must_exclude_zero: bool = False,
    expected_ci: tuple[float, float] | None = None,
) -> dict[str, Any]:
    if result is None:
        return {"passed": False, "detail": f"запуск упал: {error}"}
    checks: list[str] = []
    ok = bool(result["ok"])
    checks.append(f"ok={result['ok']}")
    if not ok:
        failed = [c for c in result["checks"] if not c["ok"]]
        return {"passed": False, "detail": f"проверки не прошли: {failed}"}
    analysis = result["analysis"]
    penta = analysis["penta"]
    checks.append(f"verdict={result['verdict']}")
    if result["verdict"] != expected_verdict:
        ok = False
    if analysis["wins"] != expected_w or analysis["losses"] != expected_l or analysis["draws"] != 0:
        ok = False
        checks.append(f"W/D/L={analysis['wins']}/{analysis['draws']}/{analysis['losses']}")
    if penta["penta"] != expected_penta:
        ok = False
        checks.append(f"penta={penta['penta']} != {expected_penta}")
    elo = penta.get("elo")
    if elo is None or abs(elo - expected_elo) > 0.02:
        ok = False
        checks.append(f"elo={elo} != {expected_elo}")
    if ci_must_cover is not None:
        lo, hi = penta.get("ci_low"), penta.get("ci_high")
        if lo is None or hi is None or not (lo <= ci_must_cover <= hi):
            ok = False
            checks.append(f"CI [{lo}, {hi}] не накрывает {ci_must_cover}")
    if ci_must_exclude_zero:
        lo, hi = penta.get("ci_low"), penta.get("ci_high")
        if lo is None or hi is None or not (lo > 0.0 or hi < 0.0):
            ok = False
            checks.append(f"CI [{lo}, {hi}] включает 0")
    if expected_ci is not None:
        lo, hi = penta.get("ci_low"), penta.get("ci_high")
        if lo is None or hi is None or abs(lo - expected_ci[0]) > 0.05 or abs(hi - expected_ci[1]) > 0.05:
            ok = False
            checks.append(f"CI [{lo}, {hi}] != [{expected_ci[0]:.2f}, {expected_ci[1]:.2f}]")
    return {
        "passed": ok,
        "detail": "; ".join(checks),
        "observed": {
            "elo": elo,
            "ci": [penta.get("ci_low"), penta.get("ci_high")],
            "wdl": [analysis["wins"], analysis["draws"], analysis["losses"]],
            "penta": penta.get("penta"),
            "verdict": result["verdict"],
        },
        "expected": {
            "elo": expected_elo,
            "ci": list(expected_ci) if expected_ci is not None else None,
            "wdl": [expected_w, 0, expected_l],
            "penta": expected_penta,
            "verdict": expected_verdict,
        },
        "run_dir": str(Path(result["manifest"]).parent),
    }


def validate(args: argparse.Namespace) -> int:
    # Дефолты отсутствующих полей — до любых обращений к args.
    # Ручной Namespace/SimpleNamespace (тесты, программные вызовы) может
    # не нести необязательных полей argparse; ранняя проверка ниже
    # использовала getattr с дефолтом, но не записывала его обратно, и
    # поздние прямые обращения (args.fake_pairs и т.п.) падали с
    # AttributeError уже после создания work_dir и selfcheck. Присутствующие
    # значения (включая None) не трогаем — их валидируют проверки ниже.
    _arg_defaults: dict[str, Any] = {
        "fastchess": str(measure.DEFAULT_FASTCHESS),
        "senpai": str(REPO_ROOT / "bench/engines/senpai-src/src/senpai"),
        "work_dir": str(DEFAULT_WORK),
        "fake_pairs": 100,
        "sprt_max_pairs": 200,
        "noop_pairs": 50,
        "repeat_pairs": 50,
        "repeat_seed": 20261216,
        "skip_senpai": False,
    }
    for _field_name, _default_value in _arg_defaults.items():
        if not hasattr(args, _field_name):
            setattr(args, _field_name, _default_value)

    # skip_senpai фиксируем до валидации путей (дефолт False выше):
    # при --skip-senpai senpai не используется вовсе, и пустой/None путь
    # к нему — не ошибка (раньше безусловная проверка ломала
    # `--senpai "" --skip-senpai`). fastchess/work_dir нужны всегда.
    # Строгий bool: ``bool("false")`` коэрсил строку в True, а int 0/1 —
    # не bool (bool — подкласс int, наоборот неверно). Отсутствующий
    # атрибут уже получил дефолт False выше; CLI store_true даёт bool.
    skip_senpai_value = getattr(args, "skip_senpai", False)
    if not isinstance(skip_senpai_value, bool):
        raise ValueError(
            f"--skip-senpai должен быть bool, получено {skip_senpai_value!r}"
        )
    skip_senpai = skip_senpai_value

    # Присутствующие None/пустые/не-строки у путей — ранний ValueError с
    # именем флага, а не TypeError из Path(None) (main ловит только
    # OSError/ValueError/RuntimeError) и не создание work_dir. Дефолты
    # выше применяются только при отсутствии атрибута.
    _path_fields = [
        ("fastchess", "--fastchess"),
        ("work_dir", "--work-dir"),
    ]
    if not skip_senpai:
        _path_fields.append(("senpai", "--senpai"))
    # Единый строгий адаптер: str/bytes/любой os.PathLike (включая
    # bytes-fspath) -> Path; прочие PathLike раньше отвергались, хотя
    # measure.fastchess_identity принимает любой PathLike.
    _normalized_paths: dict[str, Path] = {}
    for _field_name, _flag_name in _path_fields:
        _normalized_paths[_field_name] = _path_arg(
            getattr(args, _field_name, None), _flag_name
        )

    fastchess = _normalized_paths["fastchess"].resolve()
    # При skip_senpai senpai в Path не превращаем: значение может быть
    # пустым/None и до использования в ветке ниже не доходит.
    senpai: Path | None = (
        None if skip_senpai else _normalized_paths["senpai"].resolve()
    )
    work_dir = _normalized_paths["work_dir"].resolve()
    python = sys.executable
    scenarios: list[dict[str, Any]] = []

    # Диапазон seed — до создания work_dir и любых запусков (тот же
    # uint64-контракт, что у --srand в measure).
    measure.validate_srand(args.repeat_seed, name="--repeat-seed")

    if args.repeat_seed == FIRST_REPEAT_SEED:
        raise ValueError(
            f"--repeat-seed ({args.repeat_seed}) совпадает с первым seed повтора "
            f"({FIRST_REPEAT_SEED}): «повтор» был бы тем же прогоном; укажите другой seed"
        )

    # Число пар каждого сценария — тоже до создания work_dir/запусков:
    # 0/-1 раньше доходили до measure и падали уже внутри прогонов.
    # Отсутствующие поля уже получили дефолты argparse в начале validate().
    _pair_defaults = {
        "fake_pairs": 100,
        "sprt_max_pairs": 200,
        "noop_pairs": 50,
        "repeat_pairs": 50,
    }
    for field_name, default_value in _pair_defaults.items():
        value = getattr(args, field_name, default_value)
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            flag = "--" + field_name.replace("_", "-")
            raise ValueError(f"{flag} должен быть целым >= 1, получено {value!r}")

    # fake_pairs дополнительно обязан быть кратен 10: контракт
    # fake_expected_ci (pairs < 10 или не кратен 10 — ValueError уже
    # внутри сценариев, когда work_dir создан и прогоны частично сделаны).
    _fake_pairs_value = _validate_fake_pairs(
        getattr(args, "fake_pairs", _pair_defaults["fake_pairs"])
    )
    args.fake_pairs = _fake_pairs_value

    if work_dir.exists() and not work_dir.is_dir():
        raise FileExistsError(
            f"путь результата существует и не является каталогом: {work_dir}"
        )
    if work_dir.exists() and any(work_dir.iterdir()):
        print(f"ошибка: каталог валидации уже не пуст: {work_dir}", file=sys.stderr)
        return 1
    work_dir.mkdir(parents=True, exist_ok=True)

    try:
        measure.selfcheck()
        smoke = __import__("subprocess").run(
            [python, str(REPO_ROOT / "tests/measure_smoke.py")],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            # Лимит CTest — 180 с; smoke под нагрузкой занимает 35–52 с
            # и больше, поэтому 60 с давал ложный TimeoutExpired.
            timeout=180,
        )
        if smoke.returncode != 0:
            raise AssertionError(f"measure_smoke упал: {smoke.stdout}\n{smoke.stderr}")
        scenarios.append(
            {
                "name": "selfcheck",
                "passed": True,
                "detail": "selfcheck + measure_smoke: математика, SPRT, PGN-парсер",
            }
        )
    except Exception as exc:  # noqa: BLE001 — отчёт обязан собрать всё
        scenarios.append(
            {"name": "selfcheck", "passed": False, "detail": f"{type(exc).__name__}: {exc}"}
        )
        write_report(work_dir, scenarios, passed=False, complete=False)
        return 2

    calibration = measure.resolve_profile("calibration")

    # 1. Известные Elo на скриптованных движках.
    res, err = run_case(
        work_dir, "fake_p65", fastchess=fastchess, profile_name="calibration",
        profile=calibration,
        a=fake_engine("A", "p65", python), b=fake_engine("B", "p65", python),
        pairs=args.fake_pairs,
    )
    scenarios.append(
        {
            "name": "fake_p65",
            **check_fake_fixed(
                res, err,
                expected_elo=107.54,
                expected_w=13 * (args.fake_pairs // 10),
                expected_l=7 * (args.fake_pairs // 10),
                expected_penta=[0, 0, 7 * (args.fake_pairs // 10), 0, 3 * (args.fake_pairs // 10)],
                expected_verdict="A_HIGHER",
                ci_must_cover=107.54,
                ci_must_exclude_zero=True,
                expected_ci=fake_expected_ci("p65", args.fake_pairs),
            ),
        }
    )
    res, err = run_case(
        work_dir, "fake_p35", fastchess=fastchess, profile_name="calibration",
        profile=calibration,
        a=fake_engine("A", "p35", python), b=fake_engine("B", "p35", python),
        pairs=args.fake_pairs,
    )
    scenarios.append(
        {
            "name": "fake_p35",
            **check_fake_fixed(
                res, err,
                expected_elo=-107.54,
                expected_w=7 * (args.fake_pairs // 10),
                expected_l=13 * (args.fake_pairs // 10),
                expected_penta=[3 * (args.fake_pairs // 10), 0, 7 * (args.fake_pairs // 10), 0, 0],
                expected_verdict="A_LOWER",
                ci_must_cover=-107.54,
                ci_must_exclude_zero=True,
                expected_ci=fake_expected_ci("p35", args.fake_pairs),
            ),
        }
    )
    res, err = run_case(
        work_dir, "fake_p50", fastchess=fastchess, profile_name="calibration",
        profile=calibration,
        a=fake_engine("A", "p50", python), b=fake_engine("B", "p50", python),
        pairs=args.fake_pairs,
    )
    scenarios.append(
        {
            "name": "fake_p50",
            **check_fake_fixed(
                res, err,
                expected_elo=0.0,
                expected_w=10 * (args.fake_pairs // 10),
                expected_l=10 * (args.fake_pairs // 10),
                expected_penta=[5 * (args.fake_pairs // 10), 0, 0, 0, 5 * (args.fake_pairs // 10)],
                expected_verdict="INCONCLUSIVE",
                ci_must_cover=0.0,
                expected_ci=fake_expected_ci("p50", args.fake_pairs),
            ),
        }
    )

    # 2. SPRT: досрочная остановка на границах H1 и H0.
    sprt_params = {"elo0": 0.0, "elo1": 10.0, "alpha": 0.05, "beta": 0.05}
    for pattern, expected_verdict in (("p65", "H1_ACCEPTED"), ("p35", "H0_ACCEPTED")):
        res, err = run_case(
            work_dir, f"sprt_{pattern}", fastchess=fastchess, profile_name="calibration",
            profile=calibration,
            a=fake_engine("A", pattern, python), b=fake_engine("B", pattern, python),
            mode="sprt", max_pairs=args.sprt_max_pairs, sprt=sprt_params,
        )
        ok = res is not None and bool(res["ok"]) and res["verdict"] == expected_verdict
        detail = err or f"verdict={res['verdict'] if res else None}"
        if res is not None and res["analysis"] is not None:
            a = res["analysis"]
            detail += (
                f"; pairs={a['pairs']}, llr={a.get('sprt_llr')}, "
                f"bounds={a.get('sprt_bounds')}, fc={res['fastchess_summary'].get('sprt_decision')}"
            )
            if expected_verdict == "H1_ACCEPTED" and not (a["pairs"] < args.sprt_max_pairs):
                ok = False
            if expected_verdict == "H0_ACCEPTED" and not (a["pairs"] < args.sprt_max_pairs):
                ok = False
        scenarios.append(
            {
                "name": f"sprt_{pattern}",
                "passed": ok,
                "detail": detail,
                "run_dir": str(work_dir / f"sprt_{pattern}"),
            }
        )

    # 3. No-op и повтор seed на реальном UCI-движке Senpai.
    if args.skip_senpai:
        for name in ("noop_senpai", "seed_repeat"):
            scenarios.append(
                {
                    "name": name,
                    "passed": True,
                    "skipped": True,
                    "detail": "пропущено (--skip-senpai); полной калибровкой не считается",
                }
            )
    else:
        if not senpai.is_file():
            scenarios.append({"name": "noop_senpai", "passed": False, "detail": f"Senpai не найден: {senpai}"})
            scenarios.append({"name": "seed_repeat", "passed": False, "detail": f"Senpai не найден: {senpai}"})
        else:
            ab_profile = measure.resolve_profile("ab-10+0.1")
            noop_opts = ["depth=1", "option.Hash=16", "option.Threads=1"]
            res, err = run_case(
                work_dir, "noop_senpai", fastchess=fastchess, profile_name="ab-10+0.1",
                profile=ab_profile,
                a=engine("NoopA", str(senpai), opts=noop_opts),
                b=engine("NoopB", str(senpai), opts=noop_opts),
                pairs=args.noop_pairs,
            )
            if res is None:
                scenarios.append({"name": "noop_senpai", "passed": False, "detail": f"запуск упал: {err}"})
            else:
                an = res["analysis"]
                penta = an["penta"] if an else {}
                lo, hi = penta.get("ci_low"), penta.get("ci_high")
                elo = penta.get("elo")
                ok = bool(res["ok"]) and elo is not None and abs(elo) < 1e-9
                if lo is None or hi is None or not (lo <= 0.0 <= hi):
                    ok = False
                scenarios.append(
                    {
                        "name": "noop_senpai",
                        "passed": ok,
                        "detail": f"elo={elo}, CI=[{lo}, {hi}], pairs={an['pairs'] if an else None}",
                        "run_dir": str(work_dir / "noop_senpai"),
                    }
                )

            # Повтор того же A/B с другим seed: |Δ1−Δ2| <= 2σ.
            pair_opts = ["option.Hash=16", "option.Threads=1"]
            deltas: list[dict[str, Any] | None] = []
            errors: list[str] = []
            for idx, srand in enumerate((FIRST_REPEAT_SEED, args.repeat_seed)):
                res, err = run_case(
                    work_dir, f"repeat_{idx + 1}", fastchess=fastchess,
                    profile_name="ab-10+0.1", profile=measure.resolve_profile("ab-10+0.1", srand=srand),
                    a=engine("SenpaiD2", str(senpai), opts=["depth=2", *pair_opts]),
                    b=engine("SenpaiD1", str(senpai), opts=["depth=1", *pair_opts]),
                    pairs=args.repeat_pairs,
                    srand_override=srand,
                )
                if res is None or not res["ok"] or res["analysis"] is None:
                    errors.append(f"seed {srand}: {err or 'проверки не прошли'}")
                    deltas.append(None)
                    continue
                penta = res["analysis"]["penta"]
                se = penta["se_elo_approx"]
                deltas.append(
                    {
                        "srand": srand,
                        "elo": penta["elo"],
                        "ci": [penta["ci_low"], penta["ci_high"]],
                        "se": se,
                        "run_dir": str(work_dir / f"repeat_{idx + 1}"),
                    }
                )
            if errors or any(d is None for d in deltas):
                scenarios.append(
                    {"name": "seed_repeat", "passed": False, "detail": "; ".join(errors) or "нет данных"}
                )
            else:
                d1, d2 = deltas[0], deltas[1]
                assert d1 is not None and d2 is not None
                elo1, elo2 = d1["elo"], d2["elo"]
                se1, se2 = d1["se"], d2["se"]
                if elo1 is None or elo2 is None or se1 is None or se2 is None:
                    scenarios.append(
                        {"name": "seed_repeat", "passed": False, "detail": f"не удалось посчитать SE: {deltas}"}
                    )
                else:
                    limit = 2.0 * math.sqrt(se1**2 + se2**2)
                    diff = abs(elo1 - elo2)
                    ok = diff <= limit
                    scenarios.append(
                        {
                            "name": "seed_repeat",
                            "passed": ok,
                            "detail": (
                                f"elo1={elo1:+.2f}, elo2={elo2:+.2f}, |diff|={diff:.2f}, "
                                f"2σ={limit:.2f}, srand={d1['srand']}/{d2['srand']}"
                            ),
                            "runs": deltas,
                        }
                    )

    complete = all(not s.get("skipped") for s in scenarios)
    passed = all(s["passed"] for s in scenarios) and complete
    write_report(work_dir, scenarios, passed=passed, complete=complete)
    for item in scenarios:
        if item.get("skipped"):
            mark = "SKIP"
        else:
            mark = "OK  " if item["passed"] else "FAIL"
        print(f"[{mark}] {item['name']}: {item['detail']}")
    result_line = "OK" if passed else ("INCOMPLETE" if not complete else "FAIL")
    print(f"Итог: {result_line}; отчёт: {work_dir / 'validation.md'}")
    return 0 if passed else 2


def write_report(
    work_dir: Path,
    scenarios: list[dict[str, Any]],
    passed: bool = True,
    complete: bool = True,
) -> None:
    payload = {
        "schema": "pike.validate/1",
        "created_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "passed": passed,
        "complete": complete,
        "scenarios": scenarios,
    }
    (work_dir / "validation.json").write_text(
        json.dumps(measure._sanitize_json(payload), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    lines = [
        "# Проверка измерительного стенда Pike",
        "",
        f"- Время: {payload['created_utc']}",
        f"- Итог: {'OK' if passed else ('INCOMPLETE' if not complete else 'FAIL')}",
        "",
        "| Сценарий | Статус | Детали |",
        "|---|---|---|",
    ]
    for item in scenarios:
        if item.get("skipped"):
            status = "SKIP"
        else:
            status = "OK" if item["passed"] else "FAIL"
        lines.append(f"| {item['name']} | {status} | {item.get('detail', '')} |")
    lines.append("")
    (work_dir / "validation.md").write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Живая проверка стенда Pike")
    parser.add_argument("--fastchess", default=str(measure.DEFAULT_FASTCHESS))
    parser.add_argument(
        "--senpai",
        default=str(REPO_ROOT / "bench/engines/senpai-src/src/senpai"),
    )
    parser.add_argument("--work-dir", default=str(DEFAULT_WORK))
    parser.add_argument("--fake-pairs", type=int, default=100)
    parser.add_argument("--sprt-max-pairs", type=int, default=200)
    parser.add_argument("--noop-pairs", type=int, default=50)
    parser.add_argument("--repeat-pairs", type=int, default=50)
    parser.add_argument("--repeat-seed", type=int, default=20261216)
    parser.add_argument("--skip-senpai", action="store_true")
    args = parser.parse_args()
    if args.fake_pairs < 10 or args.fake_pairs % 10 != 0:
        parser.error("--fake-pairs должен быть положительным кратен 10")
    try:
        return validate(args)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"ошибка: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
