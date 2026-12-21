#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Общие фикстуры и помощники smoke-тестов измерительного стенда (stdlib-only)."""

from __future__ import annotations

import shlex
import sys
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




def failed_names(result: dict) -> set:
    return {c["name"] for c in result["checks"] if not c["ok"]}


def engine_pair():
    return (
        measure.EngineSpec(name="A", cmd="./a"),
        measure.EngineSpec(name="B", cmd="./b"),
    )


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


def fraction_ok(summary: dict) -> bool:
    # Прямая проверка той же интервальной логики, что в run_measurement:
    # процент обязан лежать в интервале округления напечатанных токенов
    # плюс полшага печати самого процента; знак — по сырому токену.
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


def run_log_case(
    root: Path,
    tag: str,
    log_lines: list,
    *,
    mode: str = "sprt",
    pgn_text: str | None = None,
    pairs: int = 10,
    a_cmd=None,
    b_cmd=None,
) -> dict:
    fake = _fake_fastchess_script(root, f"fake-{tag}", pgn_text if pgn_text is not None else _p65_pgn(), log_lines)
    return measure.run_measurement(
        a=measure.EngineSpec(name="A", cmd="./a" if a_cmd is None else a_cmd),
        b=measure.EngineSpec(name="B", cmd="./b" if b_cmd is None else b_cmd),
        profile_name="calibration",
        profile=measure.resolve_profile("calibration"),
        mode=mode,
        pairs=pairs if mode == "fixed" else None,
        max_pairs=10 if mode == "sprt" else None,
        sprt={"elo0": 0.0, "elo1": 10.0, "alpha": 0.05, "beta": 0.05}
        if mode == "sprt"
        else None,
        fastchess=fake,
        out_dir=root / f"out-{tag}",
        srand_override=None,
        quiet=True,
    )


def mutate(lines: list, old: str, new: str) -> list:
    out = [line.replace(old, new) for line in lines]
    assert out != lines, (old, lines)
    return out


class BytesPath:
    """os.PathLike с bytes-__fspath__ (b"./engine")."""

    def __init__(self, value=b"./engine"):
        self.value = value

    def __fspath__(self):
        return self.value


class BadPath:
    def __fspath__(self) -> int:
        return 123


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
