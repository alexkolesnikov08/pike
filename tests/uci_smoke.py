#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Дымовой тест UCI-протокола. Только стандартная библиотека."""

from __future__ import annotations

import collections
import os
import queue
import re
import shlex
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

MOVE_RE = re.compile(
    r"^bestmove ([a-h][1-8][a-h][1-8][qrbn]?|0000)(?: ponder ([a-h][1-8][a-h][1-8][qrbn]?))?$"
)

UCI_MOVE_RE = r"[a-h][1-8][a-h][1-8][qrbn]?"
# Формат поисковых info-строк движка (uci.cpp on_info):
# info depth D score (cp C|mate M) nodes N time T [pv move...]
INFO_DEPTH_RE = re.compile(
    r"^info depth ([0-9]+) score (cp -?[0-9]+|mate -?[0-9]+) nodes ([0-9]+) time ([0-9]+)"
    r"(?: pv (" + UCI_MOVE_RE + r"(?: " + UCI_MOVE_RE + r")*))?$"
)

# Точная perft-строка движка (uci.cpp cmd_perft): полная строка с проверкой
# глубины и числа узлов по helper match_perft. Подстрочные ожидания для perft
# не годится: подстрока совпала бы и с чужим числом узлов (десятки на конце),
# и с поисковой info-строкой из бэклога.
PERFT_RE = re.compile(
    r"^info string perft depth ([0-9]+) nodes ([0-9]+) time_ms ([0-9]+) nps ([0-9]+)$"
)


def _bounded_int_value(token: str) -> int | None:
    # Безопасный int() для уже проверенных regex токенов -?[0-9]+: строка
    # из >4300 цифр роняет int() ValueError (лимит CPython), поэтому
    # сначала нормализуем ведущие нули и отсекаем по длине цифр значения
    # заведомо вне int/uint64 диапазона движка (реальные depth/nodes/
    # time/score/counts много меньше 10**18), int() вызываем только на
    # короткой строке и дополнительно страхуемся try/except.
    negative = token.startswith("-")
    digits = token[1:] if negative else token
    digits = digits.lstrip("0")
    if len(digits) > 18:
        return None
    try:
        value = int(digits) if digits else 0
    except (ValueError, OverflowError):
        return None
    return -value if negative else value


def match_perft(line: str, depth: int, nodes: int) -> bool:
    """Строка — в точности perft depth/nodes движка, без лишних токенов."""
    m = PERFT_RE.match(line)
    if m is None:
        return False
    matched_depth = _bounded_int_value(m.group(1))
    matched_nodes = _bounded_int_value(m.group(2))
    return (
        matched_depth is not None
        and matched_nodes is not None
        and matched_depth == depth
        and matched_nodes == nodes
    )


def validate_info_depth_line(line: str) -> list[str]:
    """Проверить формат info depth-строки; вернуть PV-ходы (пустой = pv нет).

    Отвергает мусор: нечисловые/отрицательные nodes/time, mate 0,
    не-UCI ходы в pv, лишние токены. AssertionError с контекстом строки.
    """
    m = INFO_DEPTH_RE.match(line)
    assert m is not None, f"invalid info depth line: {line!r}"
    # Гигантские числа (тысячи цифр) обязаны отвергаться AssertionError,
    # а не ронять int() ValueError за лимитом CPython в 4300 цифр:
    # все преобразования — через _bounded_int_value с отказом None.
    depth = _bounded_int_value(m.group(1))
    assert depth is not None and depth >= 1, f"info depth must be >= 1: {line!r}"
    score_kind, score_raw = m.group(2).split(" ")
    score = _bounded_int_value(score_raw)
    assert score is not None, f"info score out of range: {line!r}"
    if score_kind == "mate":
        assert score != 0, f"mate 0 is not a valid mate score: {line!r}"
    # nodes/time в regex — только [0-9]+, т.е. >= 0 по построению; проверяем
    # явно, чтобы контракт читался без regex.
    nodes = _bounded_int_value(m.group(3))
    assert nodes is not None and nodes >= 0, f"negative nodes: {line!r}"
    time_value = _bounded_int_value(m.group(4))
    assert time_value is not None and time_value >= 0, f"negative time: {line!r}"
    pv_raw = m.group(5)
    return pv_raw.split(" ") if pv_raw else []


def assert_pv0_matches_bestmove(pv: list[str] | None, line: str) -> None:
    """pv[0] последнего info depth текущего поиска == ход в bestmove.

    pv=None — info в этом поиске не было (стоп до первой итерации,
    терминальный корень без PV и т.п.): проверять нечего. pv=[] —
    info была, но без pv: допустимо только для терминальных корней с
    bestmove 0000; обычный ход при пустом PV — ошибка (мутант «info
    depth без pv» иначе вакуумизировал проверку). Непустой PV —
    первый ход обязан совпасть с bestmove.
    """
    if pv is None:
        return
    assert line.startswith("bestmove "), line
    move = line.split()[1] if len(line.split()) > 1 else ""
    if not pv:
        assert move == "0000", (
            f"empty PV with non-zero bestmove {move!r} (line={line!r})"
        )
        return
    assert pv[0] == move, (
        f"bestmove {move!r} != pv[0] {pv[0]!r} (pv={pv!r}, line={line!r})"
    )


def _strict_int_token(token: str) -> int | None:
    # Как from_chars в движке: необязательный минус и цифры, без «плюса»,
    # пробелов и хвоста; переполнение int движок тоже отвергает. Не должна
    # бросать исключений ни на каких входах: гигантский токен (тысячи
    # цифр) _bounded_int_value отсекает по длине до int(), значения вне
    # int32 здесь отвергаются диапазоном.
    if not isinstance(token, str) or re.fullmatch(r"-?[0-9]+", token) is None:
        return None
    value = _bounded_int_value(token)
    if value is None or value < -(2**31) or value > 2**31 - 1:
        return None
    return value


def is_valid_fen_tokens(tokens: list[str]) -> bool:
    """Строгая проверка FEN по правилам Position::parse_fen движка.

    Достаточно для тестовых сценариев: все 6 полей, размещение без соседних
    цифр и нулей, по одному королю, пешки не на крайних горизонталях,
    материальные лимиты, права рокировки с королём/ладьёй на местах, EP-поле
    с вражеской пешкой, счётчики, король не-ходящей стороны не под шахом.
    """
    if len(tokens) != 6:
        return False
    placement, side, castling, ep, half_s, full_s = tokens
    half = _strict_int_token(half_s)
    full = _strict_int_token(full_s)
    if half is None or half < 0 or full is None or full < 1:
        return False
    if side not in ("w", "b"):
        return False
    white = side == "w"
    rows = placement.split("/")
    if len(rows) != 8:
        return False
    board = ["."] * 64
    counts: dict[str, int] = {}
    for row_index, row in enumerate(rows):
        rank = 7 - row_index
        file = 0
        prev_digit = False
        for ch in row:
            if ch in "12345678":
                if prev_digit:
                    return False
                prev_digit = True
                file += int(ch)
                if file > 8:
                    return False
            elif ch in "pnbrqkPNBRQK":
                prev_digit = False
                if file > 7:
                    return False
                board[rank * 8 + file] = ch
                counts[ch] = counts.get(ch, 0) + 1
                file += 1
            else:
                return False
        if file != 8:
            return False
    if counts.get("K", 0) != 1 or counts.get("k", 0) != 1:
        return False
    for sq, piece in enumerate(board):
        if piece in ("P", "p") and sq // 8 in (0, 7):
            return False
    for is_white in (True, False):
        if is_white:
            pawns = counts.get("P", 0)
            total = sum(counts.get(c, 0) for c in "PNBRQK")
            extra = (
                max(0, counts.get("Q", 0) - 1)
                + max(0, counts.get("R", 0) - 2)
                + max(0, counts.get("B", 0) - 2)
                + max(0, counts.get("N", 0) - 2)
            )
        else:
            pawns = counts.get("p", 0)
            total = sum(counts.get(c, 0) for c in "pnbrqk")
            extra = (
                max(0, counts.get("q", 0) - 1)
                + max(0, counts.get("r", 0) - 2)
                + max(0, counts.get("b", 0) - 2)
                + max(0, counts.get("n", 0) - 2)
            )
        if pawns > 8 or total > 16 or extra > 8 - pawns:
            return False
    if castling != "-":
        if (
            not castling
            or len(set(castling)) != len(castling)
            or any(c not in "KQkq" for c in castling)
        ):
            return False
        homes = {
            "K": (board[4], board[7], "K", "R"),
            "Q": (board[4], board[0], "K", "R"),
            "k": (board[60], board[63], "k", "r"),
            "q": (board[60], board[56], "k", "r"),
        }
        for right in castling:
            king_cell, rook_cell, king, rook = homes[right]
            if king_cell != king or rook_cell != rook:
                return False
    if ep != "-":
        if re.fullmatch(r"[a-h][1-8]", ep) is None:
            return False
        ep_file = ord(ep[0]) - ord("a")
        ep_rank = int(ep[1]) - 1
        expected_rank = 5 if white else 2
        if ep_rank != expected_rank or board[ep_rank * 8 + ep_file] != ".":
            return False
        pawn_rank = ep_rank - 1 if white else ep_rank + 1
        start_rank = ep_rank + 1 if white else ep_rank - 1
        if board[pawn_rank * 8 + ep_file] != ("p" if white else "P"):
            return False
        if board[start_rank * 8 + ep_file] != ".":
            return False
    enemy_king = "k" if white else "K"
    return not _square_attacked(board, board.index(enemy_king), white)


def is_valid_position_command(tokens: list[str]) -> bool:
    """Валидность position по cmd_position движка (ключевые слова и ходы —
    без учёта регистра, ходы применяются последовательно независимым оракулом)."""
    if len(tokens) < 2:
        return False
    keyword = tokens[1].lower()
    moves: list[str]
    if keyword == "startpos":
        current = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
        rest = tokens[2:]
        if not rest:
            moves = []
        elif rest[0].lower() == "moves":
            moves = rest[1:]
        else:
            return False
    elif keyword == "fen":
        moves_index = next(
            (i for i in range(2, len(tokens)) if tokens[i].lower() == "moves"),
            None,
        )
        fen_tokens = tokens[2:] if moves_index is None else tokens[2:moves_index]
        if not is_valid_fen_tokens(fen_tokens):
            return False
        current = " ".join(fen_tokens)
        moves = [] if moves_index is None else tokens[moves_index + 1 :]
    else:
        return False
    for token in moves:
        nxt = apply_legal_move_independent(current, token.lower())
        if nxt is None:
            return False
        current = nxt
    return True


def is_valid_setoption_command(tokens: list[str]) -> bool:
    """Валидность setoption по cmd_setoption: Hash (1..512), Move Overhead
    (0..5000), Ponder/Syzygy (строгое значение) и SyzygyPath (строка — весь
    остаток строки после value). Прочий name и отсутствующее/битое value
    движок молча или с ошибкой отвергает, поиск не глуша. Для не-строковых
    опций токены после value движок игнорирует."""
    if len(tokens) < 2 or tokens[1].lower() != "name":
        return False
    value_index = next(
        (i for i in range(2, len(tokens)) if tokens[i].lower() == "value"), None
    )
    if value_index is None:
        return False
    name = " ".join(tokens[2:value_index]).lower()
    if name == "syzygypath":
        return True
    if value_index + 1 >= len(tokens):
        return False
    value = _strict_int_token(tokens[value_index + 1])
    if name == "hash":
        return value is not None and 1 <= value <= 512
    if name == "move overhead":
        return value is not None and 0 <= value <= 5000
    if name == "ponder":
        return len(tokens) == value_index + 2 and tokens[value_index + 1].lower() in (
            "true",
            "false",
        )
    if name == "syzygyprobedepth":
        return value is not None and 1 <= value <= 100
    if name == "syzygy50moverule":
        return len(tokens) == value_index + 2 and tokens[value_index + 1].lower() in (
            "true",
            "false",
        )
    if name == "syzygyprobelimit":
        return value is not None and 0 <= value <= 7
    return False


def is_valid_perft_command(tokens: list[str]) -> bool:
    """Валидность perft по cmd_perft: без токенов — глубина 1 по умолчанию,
    иначе ровно один токен строго 1..6 и никаких лишних токенов."""
    if len(tokens) == 1:
        return True
    if len(tokens) != 2:
        return False
    depth = _strict_int_token(tokens[1])
    return depth is not None and 1 <= depth <= 6


def is_valid_suppress_command(tokens: list[str]) -> bool:
    """Команда реально глушит поиск в движке (не отправлена с ошибкой)."""
    if not tokens:
        return False
    cmd = tokens[0].lower()
    if cmd in ("ucinewgame", "bench", "quit"):
        return True
    if cmd == "position":
        return is_valid_position_command(tokens)
    if cmd == "setoption":
        return is_valid_setoption_command(tokens)
    if cmd == "perft":
        return is_valid_perft_command(tokens)
    return False


# R26: sentinel внутреннего барьера в очереди вывода. Reader-поток кладёт
# его вместо internal readyok (ответа на внутренний isready, дописанный
# send() после активной подавляющей команды): всё до sentinel в FIFO —
# старые/подавленные выводы, всё после — новые поиски/команды. Потребители
# очереди обрабатывают sentinel и continue, не показывая его тестам.
_INTERNAL_BARRIER = object()

# R28 HIGH: вид ожидаемого поиска по токенам go. finite-поиск может
# естественно завершиться до обработки подавляющей команды (его
# queued bestmove законно поглощается до барьера, R25/R26). infinite
# сам не завершается, ponder без ponderhit/stop не ищет и bestmove
# при подавлении печатать не должен: такой bestmove до барьера —
# ошибка протокола (мутант stop_search(true) в подавляющей команде).
_NON_NATURAL_SEARCH_KINDS = frozenset({"infinite", "ponder", "ponder_infinite"})


def _search_kind(tokens: list[str]) -> str:
    lowered = [t.lower() for t in tokens[1:]]
    has_infinite = "infinite" in lowered
    has_ponder = "ponder" in lowered
    if has_ponder and has_infinite:
        return "ponder_infinite"
    if has_ponder:
        return "ponder"
    if has_infinite:
        return "infinite"
    return "finite"


def _line_matches_prefix(line: str, prefix: str) -> bool:
    # R28 MEDIUM: readyok/uciok reader распознаёт только точно; префикс
    # без завершающего пробела для прочих токенов — граница токена
    # (line == prefix или prefix + пробел), но не подстрока токена.
    if prefix in ("readyok", "uciok"):
        return line == prefix
    if prefix.endswith(" "):
        return line.startswith(prefix)
    return line == prefix or line.startswith(prefix + " ")


def _make_sh_wrapper(wrapper_path: str, interpreter: str, script_path: str) -> str:
    # R28 LOW: wrapper /bin/sh вместо голого #!{sys.executable}: ядро
    # режет shebang по пробелу в пути интерпретатора, а quoted exec —
    # нет. Python-код лежит в соседнем .py, wrapper лишь стартует его.
    with open(wrapper_path, "w", encoding="utf-8") as f:
        f.write("#!/bin/sh\n")
        f.write(
            f"exec {shlex.quote(interpreter)} {shlex.quote(script_path)} \"$@\"\n"
        )
    os.chmod(wrapper_path, 0o755)
    return wrapper_path


# R27: readyok, пришедший при пустой очереди ожиданий (лишний/дублирующий/
# несанкционированный readyok — нарушение протокола). Reader кладёт этот
# sentinel вместо строки "readyok": фантомный readyok не должен
# удовлетворять будущий/текущий wait. Все потребители при его получении
# поднимают AssertionError с контекстом (протокол-ошибка движка).
_UNEXPECTED_READYOK = object()


class Engine:
    def __init__(self, path: str) -> None:
        self.proc = subprocess.Popen(
            [path],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        # None в очереди — sentinel EOF: поток чтения stdout кладёт его после
        # конца stdout, чтобы ожидающие не висели до дедлайна при смерти движка.
        # Sentinel одноразовый, поэтому факт EOF дополнительно сохраняется
        # в self.eof: любой потребитель, встретивший None (или увидевший
        # eof при пустой очереди), обязан видеть его в последующих вызовах.
        self.eof = False
        # Очередь вывода: строки движка, None (EOF) и _INTERNAL_BARRIER.
        self.queue: queue.Queue[str | None | object] = queue.Queue()
        # bestmove, встреченные попутно чужим wait_line/expect_prefix
        # (например, до readyok/perft-строки) и потому потерянные для
        # вызывающего: сохраняем их здесь, чтобы проверки ниже их не теряли.
        self.unexpected_bestmoves: list[str] = []
        # PV последнего info depth (None — info ещё не было). Сбрасывается
        # после принятого bestmove в _check_info_depth_line и в send() на
        # валидных подавляющих командах (position/ucinewgame/setoption/
        # perft/bench/quit глушат поиск без bestmove), но НЕ на новом go:
        # info старого поиска, уже потреблённая до нового go, обязана
        # свериться с bestmove старого поиска, который движок эмитит
        # первым после замены (R17); info нового поиска перезапишет pv
        # до своего bestmove.
        # R26: внутренний барьер после каждой активной подавляющей команды.
        # После подавления АКТИВНОГО поиска в stdin движка send() сразу
        # дописывает внутреннюю isready: движок обрабатывает команды
        # последовательно (stop/join старого поиска, все старые выводы уже
        # в stdout), печатает readyok, и только потом читает следующие
        # команды (включая go). Этот readyok — точная FIFO-граница: всё до
        # него — старые/подавленные выводы (backlog info любой глубины и
        # старый bestmove любого происхождения поглощаются, см.
        # _check_info_depth_line и _internal_barrier_pending ниже), всё
        # после — новые поиски, проверяемые строго. Бюджет старых bestmove
        # R24/R25 заменён этим барьером: у него нет переоценки, поэтому
        # первый bestmove нового поиска никогда не поглощается молча и
        # счётчик ожидаемых не течёт (R26 MEDIUM diff/UCI).
        # До фактического потребления барьера потребительская проекция
        # флагов _stale_pv_suppressed (фаза до следующего go) и
        # _awaiting_fresh_pv (фаза после go) запрещает обновлять pv из
        # backlog; _handle_internal_barrier их снимает в точке барьера в
        # FIFO, не трогая _expected_bestmoves (go, отправленные после
        # подавляющей команды, стоят за барьером и проверяются строго).
        # Валидная подавляющая команда на ПОКОЕ (активного поиска нет,
        # backlog невозможен, подавление не активно) барьер НЕ ставит и
        # подавление НЕ включает: иначе обычная последовательность
        # position -> go на праздно стоящем движке слепо пропускала бы
        # сверку pv[0]==bestmove первого поиска. Повторная валидная
        # подавляющая команда, пока подавление активно или барьер ещё не
        # потреблён, сохраняет подавление и ставит ещё один барьер.
        # Активность ведёт счётчик _expected_bestmoves (go, чей bestmove
        # ещё не потреблён и не подавлен): send(go) его наращивает
        # оптимистично, потребление bestmove и отклонение go (явные
        # info string из cmd_go, см. _GO_REJECTION_PREFIXES) — убывают;
        # _search_active — его ненулевое состояние. Невалидные
        # подавляющие команды состояние не трогают: поиск продолжается,
        # его PV валидируется как раньше.
        self.current_search_pv: list[str] | None = None
        self._stale_pv_suppressed = False
        self._awaiting_fresh_pv = False
        self._search_active = False
        self._expected_bestmoves = 0
        # Порядковые номера строк в send(): каждая непустая строка —
        # очередной номер (включая внутренний isready). Ожидания readyok
        # в порядке отправленных строк: ("internal"/"external", seq).
        # Reader при строке readyok берёт следующее ожидание: internal
        # кладёт в очередь _INTERNAL_BARRIER, external — обычную строку
        # "readyok" (и её seq в _external_readyok_seqs для обработчика
        # внешних барьеров в _check_info_depth_line). Номер последней
        # реально подавляющей команды — в _last_suppress_order.
        # _internal_barrier_pending — сколько внутренних барьеров уже
        # отправлено send(), но ещё не потреблено потребителями: пока он
        # ненулевой, приходящий bestmove — старый/подавленный.
        self._command_seq = 0
        self._readyok_expectations: collections.deque[tuple[str, int]] = (
            collections.deque()
        )
        # R27: RLock держит регистрацию ожиданий И запись в stdin одним
        # критическим участком в send() (reader берёт ожидание под тем же
        # lock): readyok из pipe не может прочитаться до регистрации
        # своего ожидания и наоборот. RLock, а не Lock: send() внутри
        # участка ещё берёт lock точечно при append ожиданий.
        self._readyok_lock = threading.RLock()
        # R27: баланс isready/readyok для диагностики лишнего readyok:
        # отправленных isready (external + internal) и полученных readyok.
        self._isready_sent = 0
        self._readyok_received = 0
        self._external_readyok_seqs: collections.deque[int] = collections.deque()
        self._internal_barrier_pending = 0
        self._last_suppress_order = 0
        # R28 HIGH: виды ожидаемых поисков (FIFO, длина синхронизирована
        # с _expected_bestmoves) и флаги незавершимых подавлений:
        # _barrier_non_natural — по одному на pending-барьер,
        # _stale_non_natural — текущая фаза подавления, _quit_non_natural —
        # quit при незавершимом поиске (барьера нет, движок умирает).
        self._expected_kinds: collections.deque[str] = collections.deque()
        self._barrier_non_natural: collections.deque[bool] = collections.deque()
        self._stale_non_natural = False
        self._quit_non_natural = False
        self._last_suppress_command = ""
        self.stderr_lines: list[str] = []
        self.stdout_thread = threading.Thread(target=self._read_stdout, daemon=True)
        self.stderr_thread = threading.Thread(target=self._read_stderr, daemon=True)
        self.stdout_thread.start()
        self.stderr_thread.start()

    def _read_stdout(self) -> None:
        assert self.proc.stdout is not None
        try:
            for raw_line in self.proc.stdout:
                line = raw_line.rstrip("\n")
                if line == "readyok":
                    # Внутренние ожидания (R26) reader различает здесь:
                    # send() регистрирует ожидание и пишет stdin под
                    # _readyok_lock одним участком (R27), поэтому к
                    # моменту ответа движка ожидание уже в очереди, а
                    # reader не может снять его в середине регистрации.
                    # Internal readyok тестам невидим: вместо строки в
                    # очередь ложится sentinel _INTERNAL_BARRIER в той же
                    # FIFO-позиции. External (тестовый isready) — обычная
                    # строка "readyok", а её seq запоминается для
                    # обработчика внешних барьеров при потреблении.
                    # R27: readyok при пустой очереди ожиданий — лишний/
                    # дублирующий (протокол-нарушитель): вместо обычной
                    # строки в очередь ложится _UNEXPECTED_READYOK, и
                    # потребители поднимают AssertionError. Фантомный
                    # "readyok" будущий wait удовлетворить не сможет, а
                    # internal sentinel дубль при пустой очереди не
                    # сдвигает (он просто некому сдвигать: ожидания нет).
                    with self._readyok_lock:
                        self._readyok_received += 1
                        expectation = (
                            self._readyok_expectations.popleft()
                            if self._readyok_expectations
                            else None
                        )
                        if expectation is None:
                            item: object = _UNEXPECTED_READYOK
                        elif expectation[0] == "internal":
                            item = _INTERNAL_BARRIER
                        else:
                            self._external_readyok_seqs.append(expectation[1])
                            item = "readyok"
                    self.queue.put(item)
                    continue
                self.queue.put(line)
        finally:
            self.eof = True
            self.queue.put(None)

    def _eof_error(self, context: str, seen: list[str]) -> AssertionError:
        # EOF на stdout: движок мёртв (или закрыл stdout). Даём потоку stderr
        # короткий шанс дописать последние строки и собираем код возврата.
        self.stderr_thread.join(timeout=0.2)
        returncode = self.proc.poll()
        if returncode is None:
            try:
                returncode = self.proc.wait(timeout=0.2)
            except subprocess.TimeoutExpired:
                returncode = None
        return AssertionError(
            f"engine stdout EOF while waiting for {context}; "
            f"returncode={returncode!r}; seen={seen!r}; "
            f"stderr={list(self.stderr_lines)!r}"
        )

    def _unexpected_readyok_error(self, seen: list[str]) -> AssertionError:
        # R27: лишний/дублирующий readyok (очередь ожиданий пуста в
        # reader). Строгая ошибка: такой readyok не выдаётся тестам как
        # обычный "readyok" и не может дать ложного pass.
        return AssertionError(
            "unexpected readyok (protocol error: readyok without a "
            f"pending isready expectation); isready_sent={self._isready_sent}; "
            f"readyok_received={self._readyok_received}; seen={seen!r}"
        )

    def _bestmove_before_barrier_error(self, line: str) -> AssertionError:
        # R28 HIGH: bestmove незавершимого (infinite/ponder без hit)
        # поиска, эмитированный самой подавляющей командой до
        # внутреннего барьера. Движок обязан глушить его без bestmove
        # (stop_search(false)/suppress_bestmove_): это не queued
        # естественного завершения конечного поиска, а регрессия.
        return AssertionError(
            f"bestmove from non-terminating search emitted by suppressing "
            f"command {self._last_suppress_command!r} before internal barrier: "
            f"{line!r}; internal_barrier_pending={self._internal_barrier_pending}; "
            f"barrier_non_natural={list(self._barrier_non_natural)!r}; "
            f"quit_non_natural={self._quit_non_natural!r}"
        )

    def _read_stderr(self) -> None:
        assert self.proc.stderr is not None
        for line in self.proc.stderr:
            self.stderr_lines.append(line.rstrip("\n"))

    def _handle_internal_barrier(self) -> None:
        # R26: потребление внутреннего барьера в FIFO-точке. Движок уже
        # выполнил подавляющую команду (stop/join старого поиска) и все
        # старые выводы стоят в очереди ДО sentinel, поэтому подавление
        # здесь заканчивается: флаги снимаются, stale PV сбрасывается.
        # _expected_bestmoves НЕ трогаем: go, отправленные после
        # подавляющей команды, обрабатываются движком только за барьером,
        # их info/bestmove проверяются строго. current_search_pv в норме
        # уже None (сброшен send() подавляющей команды, backlog-info до
        # барьера игнорировалась); явный сброс здесь дополнительно
        # закрывает replay при нескольких барьерах в очереди подряд
        # (несколько send до потребления): info поиска между барьерами
        # могла временно обновить pv после снятия флагов первым
        # барьером, но её поиск уже подавлен следующей командой.
        if self._internal_barrier_pending > 0:
            self._internal_barrier_pending -= 1
        if self._barrier_non_natural:
            self._barrier_non_natural.popleft()
        # R28: фаза подавления незавершимого поиска живёт, пока жив
        # хотя бы один оставшийся pending-барьер с таким флагом.
        self._stale_non_natural = any(self._barrier_non_natural)
        self._stale_pv_suppressed = False
        self._awaiting_fresh_pv = False
        self.current_search_pv = None
        self._search_active = self._expected_bestmoves > 0

    def _check_info_depth_line(self, line: str) -> bool:
        # R27: возвращает True, если строка ПОЛНОСТЬЮ поглощена (старый
        # вывод подавленного поиска до внутреннего sentinel-барьера) и
        # потребитель обязан её проигнорировать: не добавлять в
        # seen/lines, не проверять predicate, не класть в
        # unexpected_bestmoves/stash, не кидать assert_quiet/duplicate и
        # не обновлять PV/счётчики. False — обычная обработка ниже.
        # Глобальная валидация формата всех info depth-строк, которые
        # видят потребители очереди (wait_line/collect_for и др.), плюс
        # сверка pv[0] последнего info с ходом следующего bestmove.
        # Сброс — здесь после bestmove и в send() на подавляющих командах
        # (см. __init__ про backlog); на новом go pv НЕ сбрасываем, иначе
        # уже потреблённая info старого поиска не сверится с его
        # bestmove при замене поиска (R17).
        if line.startswith("info depth "):
            pv = validate_info_depth_line(line)
            if self._internal_barrier_pending > 0:
                # R27: backlog старого/подавленного поиска до sentinel
                # поглощается ПРОЗРАЧНО (формат выше всё ещё валидируется,
                # PV не обновляется): иначе потребители видели бы старую
                # info в seen/lines и assert_quiet падал на ней.
                return True
            if self._stale_pv_suppressed or self._awaiting_fresh_pv:
                # Backlog подавленного поиска (любая глубина, включая 1)
                # неотличим от info следующего поиска, поэтому до
                # ближайшего bestmove PV не доверяем и не обновляем:
                # иначе backlog depth 1 ложно принят за свежий PV
                # shortcut/нулевого бюджета без info. R27: поглощается
                # прозрачно и здесь (страховочно — в норме эту фазу
                # перехватывает ветка pending > 0 выше).
                return True
            self.current_search_pv = pv
        elif line.startswith("bestmove "):
            if self._internal_barrier_pending > 0:
                # R28 HIGH: подавляемая очередь содержала незавершимый
                # поиск (infinite / ponder без ponderhit/stop) — он не
                # мог естественно завершиться до подавляющей команды,
                # поэтому bestmove до барьера напечатала сама команда.
                # R28: проверяем флаг ПЕРВОГО pending-барьера (FIFO-
                # сегмент перед ним), а не any: при двух suppress подряд
                # без потребления queued bestmove конечного поиска стоит
                # перед первым (finite) барьером, хотя второй подавляет
                # уже infinite-поиск (R23-сценарий).
                first_barrier_non_natural = (
                    self._barrier_non_natural[0]
                    if self._barrier_non_natural
                    else self._stale_non_natural
                )
                if first_barrier_non_natural:
                    raise self._bestmove_before_barrier_error(line)
                # R26/R27: внутренний барьер ещё не потреблён — движок не
                # обработал следующий go до барьерного readyok, значит
                # этот bestmove старый/подавленный (queued, в pipe или
                # эмитированный после position до обработки suppress —
                # без разницы, FIFO ставит его до sentinel). Поглощаем
                # прозрачно (return True), НЕ трогая _expected_bestmoves
                # (это счётчик go после подавляющей команды), флаги,
                # _search_active и current_search_pv и пропуская
                # pv[0]-сверку: иначе generic-ветка приняла бы его за
                # bestmove нового go, а потребители — за результат
                # ожидания (seen/predicate/unexpected/duplicate).
                # После барьера pending обнуляется потреблением
                # sentinel, и bestmove нового поиска проверяется строго.
                return True
            if self._stale_pv_suppressed and not self._awaiting_fresh_pv:
                # R28 HIGH: quit (барьера нет) или страховочная stale-фаза
                # при незавершимом поиске: bestmove не поглощать молча.
                if self._stale_non_natural or self._quit_non_natural:
                    raise self._bestmove_before_barrier_error(line)
                # R23: старый/подавленный queued bestmove (поиск уже
                # завершился до подавляющей команды, его bestmove лежал
                # в очереди непотреблённым; нового go после подавления
                # ещё не было — иначе фаза была бы _awaiting_fresh_pv).
                # Поглощаем его безопасно: pv-сверку пропускаем,
                # _stale_pv_suppressed НЕ снимаем (следующий backlog
                # подавить обязан), _expected_bestmoves не декрементим
                # (после подавления он 0 — не уводим в минус),
                # current_search_pv не трогаем (после подавления None),
                # _search_active не активируем. Снимет подавление
                # внутренний барьер (pending-ветка выше обычно перехватывает
                # такой bestmove первой; эта — страховочная).
                return True
            # Состояние сбрасываем ДО сверки: AssertionError на
            # mismatch не должен оставлять висеть активность/PV.
            pv_to_check = (
                None
                if (self._stale_pv_suppressed or self._awaiting_fresh_pv)
                else self.current_search_pv
            )
            self.current_search_pv = None
            self._stale_pv_suppressed = False
            self._stale_non_natural = False
            self._awaiting_fresh_pv = False
            if self._expected_bestmoves > 0:
                self._expected_bestmoves -= 1
                if self._expected_kinds:
                    self._expected_kinds.popleft()
            self._search_active = self._expected_bestmoves > 0
            assert_pv0_matches_bestmove(pv_to_check, line)
            return False
        elif line == "info string mate not supported" and (
            self._internal_barrier_pending > 0
        ):
            # R27: mate-warning старого go (поиск подавлен до барьера)
            # поглощается прозрачно, как его info/bestmove. Warning
            # НОВОГО go стоит в FIFO после sentinel (pending уже снят
            # его потреблением) и обрабатывается обычно ниже (False).
            # Прочие info string НЕ поглощаются: perft-строка подавляющей
            # perft и ошибки команд — легитимный вывод до sentinel,
            # тесты его ждут (см. perft/bench-сценарии).
            return True
        elif line == "readyok":
            # Внешний readyok (тестовый isready): internal reader уже
            # превратил в sentinel, сюда попадают только внешние строки.
            # Seq этого readyok reader положил в _external_readyok_seqs
            # (readyok без ожидания reader в очередь строк не кладёт —
            # R27 _UNEXPECTED_READYOK, сюда не попадает). Флаги снимаем только если
            # isready был отправлен ПОСЛЕ последней активной подавляющей
            # команды и in-flight поиска нет (_expected_bestmoves == 0):
            # тогда пустой барьер между suppress и этим isready уже
            # обработан внутренним sentinel раньше в FIFO, и очистка
            # здесь — безвредное повторение. Pipelined isready ДО
            # подавляющей команды (seq < _last_suppress_order) readyok
            # печатает до backlog — флаги не трогаем. Внешний readyok при
            # активном go (expected > 0) тоже не трогаем: awaiting уже
            # снят внутренним барьером до info этого поиска, а сам поиск
            # проверяется строго по своему info/bestmove (R26 сценарий
            # «старый bestmove поглощён в awaiting -> readyok при
            # активном B» больше не нормализует счётчик задним числом).
            isready_order = (
                self._external_readyok_seqs.popleft()
                if self._external_readyok_seqs
                else 0
            )
            if (
                isready_order > self._last_suppress_order
                and self._expected_bestmoves == 0
            ):
                self._stale_pv_suppressed = False
                self._stale_non_natural = False
                self._awaiting_fresh_pv = False
                self._search_active = False
        elif line.startswith(self._GO_REJECTION_PREFIXES):
            # Отклонённый go (только явные ошибки разбора из cmd_go
            # движка): поиск этим go не запускался, оптимистичный
            # инкремент счётчика в send() отменяем. На покое счётчик
            # возвращается к нулю; во время активного поиска остаётся
            # текущий поиск (движок невалидный go не применяет и старый
            # не глушит). «mate not supported» сюда НЕ входит: это
            # валидный fallback-поиск, его bestmove ещё впереди. Ошибки
            # position/setoption/perft — тоже не сюда: они go не
            # отменяют. PV и флаги подавления не трогаем.
            # R26: барьера здесь нет — ошибка отклонённого go стоит в
            # FIFO после внутреннего барьера подавляющей команды, если
            # go шёл после неё, поэтому к её потреблению флаги уже
            # сняты барьером, а оптимистичный инкремент этого go просто
            # отменяется. Бюджетных остатков больше нет.
            # R28 MEDIUM: старый rejection (go до подавляющей команды,
            # его info string стоит до внутреннего sentinel) поглощается
            # прозрачно: иначе он декрементит счётчик НОВОГО go,
            # отправленного после барьера, и сбрасывает его активность.
            if self._internal_barrier_pending > 0:
                return True
            if self._expected_bestmoves > 0:
                self._expected_bestmoves -= 1
                if self._expected_kinds:
                    self._expected_kinds.pop()
            self._search_active = self._expected_bestmoves > 0
        return False

    # Команды, глушащие поиск без bestmove: stale pv после них сбрасываем.
    _SUPPRESS_PV_COMMANDS = frozenset(
        {"position", "ucinewgame", "setoption", "perft", "bench", "quit"}
    )

    # Явные сообщения движка об отклонённом go (cmd_go в uci.cpp
    # возвращает ошибку до start_search): invalid/missing value,
    # битый/пустой searchmoves. Других info string с отказом go нет:
    # «mate not supported» — успешный fallback-поиск, а ошибки
    # position/setoption/perft текущий go не отменяют.
    _GO_REJECTION_PREFIXES = (
        "info string invalid value for ",
        "info string missing value for ",
        "info string invalid move in searchmoves",
        "info string searchmoves requires at least one move",
    )

    def send(self, command: str) -> None:
        # Валидные подавляющие команды глушат поиск без bestmove, поэтому
        # их send() сбрасывает stale pv. Если поиск активен (счётчик
        # ожидаемых bestmove > 0) или подавление уже активно
        # (_stale_pv_suppressed/_awaiting_fresh_pv/_internal_barrier_pending
        # — backlog ещё не смыт барьером), после него может лежать
        # backlog, и send() запрещает backlog воскрешать pv до барьера.
        # R26: для такой команды (кроме quit — движок выходит и readyok
        # не напечатает) в stdin сразу ПОСЛЕ неё дописывается внутренняя
        # isready в той же записи: движок последовательно выполняет
        # suppress (stop/join, все старые выводы уже в stdout до этой
        # точки), печатает readyok, и только потом читает последующие
        # команды. Reader превращает этот readyok в sentinel (см.
        # __init__), который потребители обрабатывают прозрачно.
        # Если движок на покое и подавление не активно, backlog
        # невозможен: только сбрасываем pv и гарантируем, что
        # подавление выключено, чтобы следующий обычный go проверялся
        # строго; внутренний барьер на покое не нужен и не ставится.
        # Невалидные position/setoption/perft движок отвергает без
        # stop_search: PV-состояние и барьер не трогаем.
        # На go pv НЕ сбрасываем (R17, см. _check_info_depth_line), на
        # stop — тоже: stop печатает bestmove, который сам сверится с pv
        # и сбросит его. ponderhit не трогаем. Любой go оптимистично
        # метит поиск активным и наращивает счётчик ожидаемых bestmove;
        # если движок go отклонит, потребление его ошибочной info string
        # инкремент отменит (см. _check_info_depth_line). Команды
        # регистронезависимы и могут идти несколькими строками в одном
        # send (состояние обновляется последовательно по строкам, а
        # барьер вставляется после КАЖДОЙ такой подавляющей строки).
        # R27: регистрация ожиданий readyok и запись/flush в stdin —
        # один критический участок под _readyok_lock (reader снимает
        # ожидание под тем же lock). Readyok физически может прийти
        # только после flush, а к этому моменту его ожидание уже
        # зарегистрировано; наоборот, reader не снимет ожидание в
        # середине регистрации. RLock допускает вложенные with ниже.
        with self._readyok_lock:
            out_lines: list[str] = []
            for raw in command.splitlines():
                tokens = raw.strip().split()
                if not tokens:
                    out_lines.append(raw)
                    continue
                self._command_seq += 1
                seq = self._command_seq
                cmd = tokens[0].lower()
                needs_barrier = False
                barrier_non_natural = False
                if cmd in self._SUPPRESS_PV_COMMANDS and is_valid_suppress_command(tokens):
                    self.current_search_pv = None
                    if (
                        self._expected_bestmoves > 0
                        or self._stale_pv_suppressed
                        or self._awaiting_fresh_pv
                    ):
                        # R28 HIGH: запоминаем, был ли среди подавляемых
                        # незавершимый поиск (или он был в уже pending
                        # барьерах этой фазы подавления). Именно он
                        # отличает естественный конечный queued bestmove
                        # от bestmove самой подавляющей команды.
                        # Если с прошлого подавления стартовал новый поиск,
                        # флаг определяет только он; повторное подавление
                        # без нового go наследует флаг текущей фазы.
                        if self._expected_kinds:
                            barrier_non_natural = any(
                                k in _NON_NATURAL_SEARCH_KINDS
                                for k in self._expected_kinds
                            )
                        else:
                            barrier_non_natural = (
                                self._stale_non_natural
                                or any(self._barrier_non_natural)
                                or self._quit_non_natural
                            )
                        self._last_suppress_command = raw.strip()
                        self._last_suppress_order = seq
                        self._stale_pv_suppressed = True
                        self._stale_non_natural = barrier_non_natural
                        if cmd == "quit":
                            self._quit_non_natural = (
                                self._quit_non_natural or barrier_non_natural
                            )
                        self._awaiting_fresh_pv = False
                        self._expected_bestmoves = 0
                        self._expected_kinds.clear()
                        needs_barrier = cmd != "quit"
                    else:
                        self._stale_pv_suppressed = False
                        self._stale_non_natural = False
                        self._awaiting_fresh_pv = False
                    self._search_active = False
                elif cmd == "go":
                    self._expected_bestmoves += 1
                    self._expected_kinds.append(_search_kind(tokens))
                    self._search_active = True
                    if self._stale_pv_suppressed:
                        self._stale_pv_suppressed = False
                        self._awaiting_fresh_pv = True
                elif cmd == "ponderhit":
                    # R28: после hit ponder-поиск реально ищет с лимитами
                    # go (finite), а ponder_infinite становится infinite.
                    self._expected_kinds = collections.deque(
                        "finite"
                        if k == "ponder"
                        else "infinite"
                        if k == "ponder_infinite"
                        else k
                        for k in self._expected_kinds
                    )
                elif cmd == "stop":
                    # R28: stop сам легитимно вызывает bestmove активного
                    # (последнего) поиска — его природа становится конечной.
                    if self._expected_kinds:
                        self._expected_kinds[-1] = "finite"
                if cmd == "isready":
                    with self._readyok_lock:
                        self._readyok_expectations.append(("external", seq))
                        self._isready_sent += 1
                out_lines.append(raw)
                if needs_barrier:
                    # Ожидание кладём ДО записи в stdin (вся запись ниже,
                    # всё ещё под lock), в том же порядке строк, что и сам
                    # внутренний isready.
                    self._command_seq += 1
                    with self._readyok_lock:
                        self._readyok_expectations.append(
                            ("internal", self._command_seq)
                        )
                        self._isready_sent += 1
                    self._internal_barrier_pending += 1
                    self._barrier_non_natural.append(barrier_non_natural)
                    out_lines.append("isready")
            assert self.proc.stdin is not None
            self.proc.stdin.write("\n".join(out_lines) + "\n")
            self.proc.stdin.flush()

    def wait_line(self, predicate, timeout: float, context: str) -> tuple[str, list[str]]:
        deadline = time.monotonic() + timeout
        seen: list[str] = []
        while True:
            # Сохраняемый EOF: предыдущий потребитель уже мог съесть None.
            if self.eof and self.queue.empty():
                raise self._eof_error(context, seen)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AssertionError(f"timeout waiting for {context}; seen={seen!r}")
            try:
                line = self.queue.get(timeout=remaining)
            except queue.Empty:
                continue
            if line is None:
                self.eof = True
                raise self._eof_error(context, seen)
            if line is _INTERNAL_BARRIER:
                self._handle_internal_barrier()
                continue
            if line is _UNEXPECTED_READYOK:
                raise self._unexpected_readyok_error(seen)
            assert isinstance(line, str)
            # R27: поглощённая старая строка невидима: без seen, без
            # predicate и без stash в unexpected_bestmoves.
            if self._check_info_depth_line(line):
                continue
            seen.append(line)
            if predicate(line):
                return line, seen
            if line.startswith("bestmove "):
                # Строка не та, что ждали, и вызывающий код её может
                # выбросить (часто seen уходит в `_`): не теряем bestmove.
                self.unexpected_bestmoves.append(line)

    def _assert_no_stashed_bestmove(self) -> None:
        assert not self.unexpected_bestmoves, (
            f"unexpected bestmove while waiting for other output: "
            f"{self.unexpected_bestmoves!r}"
        )

    def acknowledge_bestmoves(self, lines: list[str]) -> None:
        # Осознанно «погасить» уже проверенные вызывающим bestmove
        # (U4-стресс: один bestmove до readyok там допустим и разобран).
        for line in lines:
            if line.startswith("bestmove ") and line in self.unexpected_bestmoves:
                self.unexpected_bestmoves.remove(line)

    def expect_prefix(self, prefix: str, timeout: float = 2.0) -> str:
        # R28 MEDIUM: строгий матч (см. _line_matches_prefix): "readyok"
        # не принимает "readyokgarbage"/"readyok ", иначе ожидание
        # осталось бы в очереди и рассинхронизировало следующий readyok.
        line, _ = self.wait_line(
            lambda s: _line_matches_prefix(s, prefix), timeout, prefix
        )
        self._assert_no_stashed_bestmove()
        return line

    def collect_for(self, timeout: float) -> list[str]:
        # Собрать всё, что придёт за окно. bestmove здесь всегда неожиданен:
        # он уходит в unexpected_bestmoves, а не только в возвращённый список.
        deadline = time.monotonic() + timeout
        lines: list[str] = []
        while True:
            if self.eof and self.queue.empty():
                return lines
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return lines
            try:
                line = self.queue.get(timeout=remaining)
            except queue.Empty:
                return lines
            if line is None:  # sentinel EOF: движок мёртв, больше строк не будет
                self.eof = True
                return lines
            if line is _INTERNAL_BARRIER:
                self._handle_internal_barrier()
                continue
            if line is _UNEXPECTED_READYOK:
                raise self._unexpected_readyok_error(lines)
            assert isinstance(line, str)
            if self._check_info_depth_line(line):
                continue
            lines.append(line)
            if line.startswith("bestmove "):
                self.unexpected_bestmoves.append(line)

    def drain_queue(self) -> list[str]:
        # После wait_exit stdout уже закрыт и поток чтения остановлен:
        # очередь конечна, забираем всё без ожидания. R28 LOW: если
        # процесс уже вышел, а reader ещё жив, очередь может быть
        # частичной — ждём reader (cap 5 с) и падаем, если он завис,
        # чтобы ассерты «нет info/bestmove» не прошли по обрезанной очереди.
        if self.proc.poll() is not None and self.stdout_thread.is_alive():
            self.stdout_thread.join(timeout=5.0)
            assert not self.stdout_thread.is_alive(), (
                "stdout reader still alive after engine exit in drain_queue"
            )
        lines: list[str] = []
        while True:
            try:
                line = self.queue.get_nowait()
            except queue.Empty:
                return lines
            if line is None:  # sentinel EOF: сохраняем факт для wait_line
                self.eof = True
                return lines
            if line is _INTERNAL_BARRIER:
                self._handle_internal_barrier()
                continue
            if line is _UNEXPECTED_READYOK:
                raise self._unexpected_readyok_error(lines)
            assert isinstance(line, str)
            if self._check_info_depth_line(line):
                continue
            lines.append(line)

    def wait_exit(self, timeout: float) -> int:
        code = self.proc.wait(timeout=timeout)
        # R28 LOW: reader-потоки обязаны завершиться после выхода
        # процесса с запасом 5 с; зависший reader — ошибка, а не
        # частичная очередь в последующих drain/assert_no_extra.
        self.stdout_thread.join(timeout=5.0)
        self.stderr_thread.join(timeout=5.0)
        assert not self.stdout_thread.is_alive(), (
            "stdout reader still alive after engine exit in wait_exit"
        )
        assert not self.stderr_thread.is_alive(), (
            "stderr reader still alive after engine exit in wait_exit"
        )
        return code

    def assert_no_extra_bestmove(self, timeout: float = 0.1) -> None:
        self._assert_no_stashed_bestmove()
        deadline = time.monotonic() + timeout
        while True:
            if self.eof and self.queue.empty():
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            try:
                line = self.queue.get(timeout=remaining)
            except queue.Empty:
                return
            if line is None:  # sentinel EOF: дублей после смерти движка быть не может
                self.eof = True
                return
            if line is _INTERNAL_BARRIER:
                self._handle_internal_barrier()
                continue
            if line is _UNEXPECTED_READYOK:
                raise self._unexpected_readyok_error(list(self.unexpected_bestmoves))
            assert isinstance(line, str)
            if self._check_info_depth_line(line):
                continue
            if line.startswith("bestmove "):
                raise AssertionError(f"duplicate bestmove: {line!r}")

    def assert_quiet(self, timeout: float = 0.02) -> None:
        self._assert_no_stashed_bestmove()
        deadline = time.monotonic() + timeout
        seen: list[str] = []
        while True:
            if self.eof and self.queue.empty():
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            try:
                line = self.queue.get(timeout=remaining)
            except queue.Empty:
                return
            if line is None:  # sentinel EOF: тихого движка после смерти не проверяем
                self.eof = True
                return
            if line is _INTERNAL_BARRIER:
                self._handle_internal_barrier()
                continue
            if line is _UNEXPECTED_READYOK:
                raise self._unexpected_readyok_error(seen)
            assert isinstance(line, str)
            if self._check_info_depth_line(line):
                continue
            seen.append(line)
            if line.startswith("bestmove ") or line.startswith("info depth "):
                raise AssertionError(f"unexpected search output: {seen!r}")

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=2)
        self.stdout_thread.join(timeout=1.0)
        self.stderr_thread.join(timeout=1.0)


def bestmove_predicate(line: str) -> bool:
    return line.startswith("bestmove ")


def parse_bestmove(line: str) -> tuple[str, str | None]:
    """Разобрать bestmove [ponder R]: вернуть (ход, предсказанный ответ R)."""
    m = MOVE_RE.match(line)
    assert m is not None, f"bad bestmove line: {line!r}"
    return m.group(1), m.group(2)


def assert_live_bestmove(line: str) -> None:
    # Играбельная позиция: ход обязан быть настоящим, не 0000.
    # 0000 допустим только в терминальной позиции мата/пата.
    best, _ponder = parse_bestmove(line)
    assert best != "0000", f"no move in a playable position: {line!r}"


def current_fen(engine: Engine) -> str:
    engine.send("d")
    line, seen = engine.wait_line(lambda s: s.startswith("fen: "), 2.0, "display fen")
    assert not any(s.startswith("bestmove ") for s in seen), seen
    _, key_seen = engine.wait_line(lambda s: s.startswith("key: "), 2.0, "display key")
    assert not any(s.startswith("bestmove ") for s in key_seen), key_seen
    return line


def expect_go_rejected(engine: Engine, command: str, needle: str) -> None:
    engine.send(command)
    line, seen = engine.wait_line(
        lambda s: s.startswith("info string "), 2.0, f"error message for {command!r}"
    )
    assert needle in line, f"{command}: {line!r}"
    assert not any(s.startswith("info depth ") for s in seen), (command, seen)
    engine.send("isready")
    _, after = engine.wait_line(lambda s: s == "readyok", 5.0, "readyok after rejected go")
    combined = seen + after
    assert not any(s.startswith("info depth ") for s in combined), (command, combined)
    assert not any(s.startswith("bestmove ") for s in combined), (command, combined)
    # 13-й цикл: отклонённая go не печатает mate-warning (fallback-поиска нет).
    assert not any("mate not supported" in s for s in combined), (command, combined)
    engine.assert_quiet(0.03)


def _square_attacked(board: list[str], sq: int, by_white: bool) -> bool:
    # Атака на клетку sq фигурами цвета by_white на доске board
    # (индекс: rank*8+file, rank 0 — первая горизонталь).
    file, rank = sq % 8, sq // 8
    pawn_rank = rank - 1 if by_white else rank + 1
    if 0 <= pawn_rank < 8:
        pawn = "P" if by_white else "p"
        for df in (-1, 1):
            f = file + df
            if 0 <= f < 8 and board[pawn_rank * 8 + f] == pawn:
                return True
    knight = "N" if by_white else "n"
    for df, dr in ((1, 2), (2, 1), (-1, 2), (-2, 1), (1, -2), (2, -1), (-1, -2), (-2, -1)):
        f, r = file + df, rank + dr
        if 0 <= f < 8 and 0 <= r < 8 and board[r * 8 + f] == knight:
            return True
    king = "K" if by_white else "k"
    for df in (-1, 0, 1):
        for dr in (-1, 0, 1):
            if df == 0 and dr == 0:
                continue
            f, r = file + df, rank + dr
            if 0 <= f < 8 and 0 <= r < 8 and board[r * 8 + f] == king:
                return True
    for dirs, kinds in (
        (((1, 0), (-1, 0), (0, 1), (0, -1)), "rq"),
        (((1, 1), (1, -1), (-1, 1), (-1, -1)), "bq"),
    ):
        for df, dr in dirs:
            f, r = file + df, rank + dr
            while 0 <= f < 8 and 0 <= r < 8:
                piece = board[r * 8 + f]
                if piece != ".":
                    if piece.isupper() == by_white and piece.lower() in kinds:
                        return True
                    break
                f += df
                r += dr
    return False


def is_legal_move_independent(fen: str, uci_move: str) -> bool:
    # Независимый от движка оракул легальности хода по FEN (stdlib only):
    # паттерны фигур, блокировки, взятия (в т.ч. en passant и промоушен),
    # рокировка и проверка «свой король не под шахом» после хода.
    if not re.fullmatch(r"[a-h][1-8][a-h][1-8][qrbn]?", uci_move):
        return False
    # R25: единый строгий разбор FEN (_parse_fen_parts == движковый
    # Position::parse_fen): ровно 6 полей, без соседних цифр в
    # размещении, счётчики halfmove>=0/fullmove>=1 в int32. Раньше здесь
    # принимались 4-польные FEN и «44» в ряду — рассинхрон с apply_*.
    parsed = _parse_fen_parts(fen)
    if parsed is None:
        return False
    board, white, rights, ep_sq, _halfmove, _fullmove = parsed
    castling = rights
    from_file = ord(uci_move[0]) - ord("a")
    from_rank = int(uci_move[1]) - 1
    to_file = ord(uci_move[2]) - ord("a")
    to_rank = int(uci_move[3]) - 1
    from_sq = from_rank * 8 + from_file
    to_sq = to_rank * 8 + to_file
    promo = uci_move[4] if len(uci_move) == 5 else None
    piece = board[from_sq]
    if piece == "." or piece.isupper() != white or from_sq == to_sq:
        return False
    ptype = piece.lower()
    target = board[to_sq]
    if target != "." and (target.isupper() == white or target.lower() == "k"):
        return False
    reaching_last = ptype == "p" and to_rank == (7 if white else 0)
    if ptype == "p":
        if reaching_last != (promo is not None):
            return False
    elif promo is not None:
        return False
    df = to_file - from_file
    dr = to_rank - from_rank
    is_ep = False
    is_castle = False
    kingside = False
    rook_from = rook_to = -1
    if ptype == "p":
        direction = 1 if white else -1
        start_rank = 1 if white else 6
        if df == 0 and dr == direction and target == ".":
            pass
        elif (
            df == 0
            and dr == 2 * direction
            and from_rank == start_rank
            and target == "."
            and board[(from_rank + direction) * 8 + from_file] == "."
        ):
            pass
        elif abs(df) == 1 and dr == direction and target != ".":
            pass
        elif abs(df) == 1 and dr == direction and to_sq == ep_sq:
            if board[from_rank * 8 + to_file] != ("p" if white else "P"):
                return False
            is_ep = True
        else:
            return False
    elif ptype == "n":
        if (abs(df), abs(dr)) not in ((1, 2), (2, 1)):
            return False
    elif ptype in "brq":
        if ptype == "b" and not (df != 0 and abs(df) == abs(dr)):
            return False
        if ptype == "r" and not ((df == 0) != (dr == 0)):
            return False
        if ptype == "q" and not (df == 0 or dr == 0 or abs(df) == abs(dr)):
            return False
        step_file = (df > 0) - (df < 0)
        step_rank = (dr > 0) - (dr < 0)
        f, r = from_file + step_file, from_rank + step_rank
        while (f, r) != (to_file, to_rank):
            if board[r * 8 + f] != ".":
                return False
            f += step_file
            r += step_rank
    elif ptype == "k":
        if max(abs(df), abs(dr)) == 1:
            pass
        elif dr == 0 and abs(df) == 2:
            is_castle = True
        else:
            return False
    if is_castle:
        start_rank = 0 if white else 7
        kingside = to_file > from_file
        right = ("K" if kingside else "Q") if white else ("k" if kingside else "q")
        rook_file = 7 if kingside else 0
        rook_from = start_rank * 8 + rook_file
        rook_to = start_rank * 8 + (5 if kingside else 3)
        if (
            from_file != 4
            or from_rank != start_rank
            or to_rank != start_rank
            or right not in castling
            or board[rook_from] != ("R" if white else "r")
        ):
            return False
        for f in range(min(from_file, rook_file) + 1, max(from_file, rook_file)):
            if board[start_rank * 8 + f] != ".":
                return False
        for f in (from_file, 5 if kingside else 3, to_file):
            if _square_attacked(board, start_rank * 8 + f, not white):
                return False
    new_board = board[:]
    new_board[from_sq] = "."
    if is_ep:
        new_board[from_rank * 8 + to_file] = "."
    new_board[to_sq] = (promo.upper() if white else promo) if promo else piece
    if is_castle:
        new_board[rook_from] = "."
        new_board[rook_to] = "R" if white else "r"
    king_piece = "K" if white else "k"
    if king_piece not in new_board:
        return False
    return not _square_attacked(new_board, new_board.index(king_piece), not white)


def _parse_fen_parts(
    fen: str,
) -> tuple[list[str], bool, set[str], int | None, int, int] | None:
    parts = fen.split()
    # R25: строгость Position::parse_fen движка. Ровно 6 полей:
    # отсутствующие счётчики раньше подставлялись 0/1, отрицательный
    # halfmove и fullmove=0 принимались, соседние цифры рядов
    # суммировались («44» -> 8). Теперь валидность целиком делегируем
    # is_valid_fen_tokens (та же движковая строгость: размещение без
    # соседних цифр и цифр вне 1..8, каждый ряд ровно 8 клеток,
    # halfmove>=0, fullmove>=1, оба <= INT_MAX, права/EP/материал) —
    # _parse_fen_parts, is_legal_move_independent,
    # apply_legal_move_independent и is_valid_fen_tokens не расходятся.
    # На невалидном FEN возвращаем None (не бросаем).
    if len(parts) != 6 or not is_valid_fen_tokens(parts):
        return None
    rows = parts[0].split("/")
    board = ["."] * 64
    for row_index, row in enumerate(rows):
        rank = 7 - row_index
        file = 0
        for ch in row:
            if ch in "12345678":
                file += int(ch)
            elif ch in "pnbrqkPNBRQK" and file < 8:
                board[rank * 8 + file] = ch
                file += 1
            else:
                return None
        if file != 8:
            return None
    ep_sq = None
    if parts[3] != "-":
        if not re.fullmatch(r"[a-h][1-8]", parts[3]):
            return None
        ep_sq = (int(parts[3][1]) - 1) * 8 + (ord(parts[3][0]) - ord("a"))
    rights = set() if parts[2] == "-" else set(parts[2])
    # Счётчики — строго ASCII-целые в int32, как в движке (диапазон
    # проверен is_valid_fen_tokens; здесь только значения). int() принял
    # бы арабские цифры ('١' -> 1), а на '²' упал бы — _strict_int_token.
    halfmove = _strict_int_token(parts[4])
    fullmove = _strict_int_token(parts[5])
    if halfmove is None or fullmove is None:
        return None
    return board, parts[1] == "w", rights, ep_sq, halfmove, fullmove


def apply_legal_move_independent(fen: str, uci_move: str) -> str | None:
    """Применить легальный ход к FEN независимым оракулом; None — нелегален.

    Легальность целиком делегируется is_legal_move_independent, здесь —
    только механика обновления доски/прав рокировки/EP/счётчиков.
    """
    if not is_legal_move_independent(fen, uci_move):
        return None
    parsed = _parse_fen_parts(fen)
    if parsed is None:
        return None
    board, white, rights, ep_sq, halfmove, fullmove = parsed
    from_sq = (int(uci_move[1]) - 1) * 8 + (ord(uci_move[0]) - ord("a"))
    to_sq = (int(uci_move[3]) - 1) * 8 + (ord(uci_move[2]) - ord("a"))
    promo = uci_move[4] if len(uci_move) == 5 else None
    piece = board[from_sq]
    target = board[to_sq]
    ptype = piece.lower()
    is_ep = ptype == "p" and to_sq == ep_sq and target == "."
    is_castle = ptype == "k" and abs(to_sq % 8 - from_sq % 8) == 2
    captured = target != "." or is_ep
    new_board = board[:]
    new_board[from_sq] = "."
    if is_ep:
        new_board[(from_sq // 8) * 8 + (to_sq % 8)] = "."
    new_board[to_sq] = (promo.upper() if white else promo) if promo else piece
    if is_castle:
        kingside = (to_sq % 8) > (from_sq % 8)
        rook_from = (from_sq // 8) * 8 + (7 if kingside else 0)
        rook_to = (from_sq // 8) * 8 + (5 if kingside else 3)
        new_board[rook_to] = new_board[rook_from]
        new_board[rook_from] = "."
    if piece == "K":
        rights.discard("K")
        rights.discard("Q")
    elif piece == "k":
        rights.discard("k")
        rights.discard("q")
    for sq, right in ((0, "Q"), (7, "K"), (56, "q"), (63, "k")):
        if from_sq == sq or to_sq == sq:
            rights.discard(right)
    castling = "".join(c for c in "KQkq" if c in rights) or "-"
    new_ep = "-"
    if ptype == "p" and abs(to_sq // 8 - from_sq // 8) == 2:
        ep_file = chr(ord("a") + from_sq % 8)
        ep_rank = (from_sq // 8 + (1 if white else -1)) + 1
        new_ep = f"{ep_file}{ep_rank}"
    # Движок насыщает счётчики на INT_MAX (position.cpp): без min() FEN с
    # 2147483647 + тихий ход дал бы 2147483648, который _strict_int_token
    # отвергает, и валидная position ложно считалась невалидной.
    new_half = 0 if ptype == "p" or captured else min(2147483647, halfmove + 1)
    new_full = min(2147483647, fullmove + (0 if white else 1))
    rows_out = []
    for rank in range(7, -1, -1):
        row = ""
        empty = 0
        for file in range(8):
            cell = new_board[rank * 8 + file]
            if cell == ".":
                empty += 1
            else:
                if empty:
                    row += str(empty)
                    empty = 0
                row += cell
        if empty:
            row += str(empty)
        rows_out.append(row)
    side = "b" if white else "w"
    return f"{'/'.join(rows_out)} {side} {castling} {new_ep} {new_half} {new_full}"


def assert_legal_pv(fen: str, moves: list[str], context: str = "") -> str:
    """Каждый ход PV обязан быть легальным ходом на ходящейся позиции."""
    current = fen
    for index, move in enumerate(moves):
        nxt = apply_legal_move_independent(current, move)
        assert nxt is not None, (
            f"illegal PV move #{index} {move!r} in {current!r} "
            f"(pv={moves!r}, {context})"
        )
        current = nxt
    return current


_fen_has_legal_move_cache: dict[str, bool] = {}


def fen_has_legal_move(fen: str) -> bool:
    """Есть ли на FEN хотя бы один легальный ход (терминальность).

    Независимый перебор UCI-кандидатов через is_legal_move_independent:
    все клетки from/to, промоушен-суффикс только «q» (если ход с
    промоушеном легален с q, он существует — вид фигуры на легальность
    самой пешки не влияет). Результат кэшируется по FEN: oracle зовётся
    из assert_pvs_legal_for_fen для многих строк одного поиска.
    Невалидный FEN — False (вызывающие тесты передают только валидные).
    """
    cached = _fen_has_legal_move_cache.get(fen)
    if cached is not None:
        return cached
    result = False
    parsed = _parse_fen_parts(fen)
    if parsed is not None:
        board, white, _rights, _ep, _half, _full = parsed
        for from_sq, piece in enumerate(board):
            if piece == "." or piece.isupper() != white:
                continue
            from_uci = f"{'abcdefgh'[from_sq % 8]}{from_sq // 8 + 1}"
            for to_file in "abcdefgh":
                for to_rank in "12345678":
                    cand = f"{from_uci}{to_file}{to_rank}"
                    if is_legal_move_independent(fen, cand + "q") or (
                        is_legal_move_independent(fen, cand)
                    ):
                        result = True
                        break
                if result:
                    break
            if result:
                break
    _fen_has_legal_move_cache[fen] = result
    return result


def assert_pvs_legal_for_fen(
    fen: str,
    lines: list[str],
    context: str,
    *,
    allow_empty_pv: bool = False,
) -> None:
    # R25: пустой PV вакуумизировал проверку (assert_legal_pv([]) пуст):
    # мутант «info depth без pv» на обычной позиции проходил все
    # PV-проверки. Пустой PV легитимен только на терминальной позиции
    # (мат/пат: нет легальных ходов) — там bestmove 0000 и ходов нет.
    # Особые сценарии без легальных корневых ходов (например,
    # searchmoves, отфильтровавший все ходы) сюда не попадают:
    # движок валидирует searchmoves по легальности, пустой разрешённый
    # список отклоняет до поиска, поэтому info без pv на позиции с
    # легальными ходами — всегда ошибка; явный allow_empty_pv оставлен
    # для будущих документированных исключений.
    for line in lines:
        if line.startswith("info depth "):
            pv = validate_info_depth_line(line)
            if not pv and not allow_empty_pv and fen_has_legal_move(fen):
                raise AssertionError(
                    f"пустой PV на нетерминальной позиции (fen={fen!r}): "
                    f"{context}: {line!r}"
                )
            assert_legal_pv(fen, pv, f"{context}: {line!r}")


MATE_WARNING = "info string mate not supported"


def assert_mate_warning_before_search_output(
    seen_warn: list[str], later_lines: list[str], context: str
) -> None:
    # R24 LOW: на idle-движке fallback-warning обязан быть ПЕРВЫМ выводом
    # поиска: ни info depth, ни bestmove до него быть не должно (мутант
    # «warning после первой info» иначе пропускал info мимо PV-оракула).
    # Относительный порядок проверяем по объединённой последовательности.
    assert not any(s.startswith("info depth ") for s in seen_warn), (
        context,
        seen_warn,
    )
    assert not any(s.startswith("bestmove ") for s in seen_warn), (
        context,
        seen_warn,
    )
    combined = list(seen_warn) + list(later_lines)
    warn_indexes = [i for i, s in enumerate(combined) if s == MATE_WARNING]
    assert warn_indexes, (context, combined)
    # R25 LOW: контракт — ровно ОДИН warning на команду go (движок
    # печатает его по одному bool-флагу разбора, повторные токены mate
    # второго не дают). Раньше проверялся только первый индекс, и
    # [warn, info..., warn, bestmove] проходил.
    assert len(warn_indexes) == 1, (
        f"mate warning must appear exactly once: {context!r}",
        combined,
    )
    warn_index = warn_indexes[0]
    for i, s in enumerate(combined):
        if s.startswith("info depth ") or s.startswith("bestmove "):
            assert warn_index < i, (
                f"mate warning must precede search output: {context!r}",
                combined,
            )


def check_info_and_pv_selftests() -> None:
    # Валидные строки: pv возвращается списком, пустой pv допустим.
    assert validate_info_depth_line(
        "info depth 1 score cp 0 nodes 0 time 0 pv e2e4"
    ) == ["e2e4"]
    assert validate_info_depth_line(
        "info depth 3 score mate -1 nodes 10 time 5"
    ) == []
    assert validate_info_depth_line(
        "info depth 2 score cp -123 nodes 999 time 0 pv e2e4 e7e5"
    ) == ["e2e4", "e7e5"]
    invalid_lines = [
        "info depth 3 score cp abc nodes 10 time -5 pv e2e5 e2e5",
        "info depth 1 score mate 0 nodes 10 time 0",
        "info depth 1 score mate -0 nodes 10 time 0",
        "info depth 1 score cp 0 nodes -1 time 0",
        "info depth 1 score cp 0 nodes 10 time 0 pv e2e5x",
        "info depth 1 score cp 0 nodes 10 time 0 pv 0000",
        "info depth 1 score cp 0 nodes 10 time 0 pv e9e4",
        "info depth 1 score cp 0 nodes 10 time 0 extra",
        "info depth 0 score cp 0 nodes 0 time 0",
        "info depth 1 score cp +5 nodes 0 time 0",
        # Unicode-цифры не ASCII: \d в regex принял бы арабские, [0-9] — нет.
        "info depth ١ score cp 0 nodes 0 time 0 pv e2e4",
        "info depth 1 score cp ٠ nodes 0 time 0 pv e2e4",
        "info depth 1 score mate ١ nodes 0 time 0",
        "info depth 1 score cp 0 nodes ١٠ time 0 pv e2e4",
        "info depth 1 score cp 0 nodes 0 time ١ pv e2e4",
        "info depth 1 score cp 0 nodes ² time 0 pv e2e4",
    ]
    for line in invalid_lines:
        try:
            validate_info_depth_line(line)
        except AssertionError:
            pass
        else:
            raise AssertionError(f"validator accepted invalid line: {line!r}")

    # INFO_DEPTH_RE матчит только ASCII-цифры ([0-9], не Unicode \d).
    for arabic_line in (
        "info depth ١ score cp 0 nodes 0 time 0 pv e2e4",
        "info depth 1 score cp 0 nodes ١٠ time 0",
        "info depth 1 score cp 0 nodes 0 time ١",
    ):
        assert INFO_DEPTH_RE.match(arabic_line) is None, arabic_line

    # R23 LOW: гигантские числа не роняют int() ValueError за лимитом
    # CPython в 4300 цифр — везде отказ (None/False/AssertionError).
    huge = "9" * 5000
    assert _strict_int_token(huge) is None
    assert _strict_int_token("-" + huge) is None
    assert _strict_int_token("0008") == 8
    assert _strict_int_token("0" * 5000 + "1") == 1
    assert _strict_int_token("2147483647") == 2**31 - 1
    assert _strict_int_token("2147483648") is None
    assert _strict_int_token("-2147483648") == -(2**31)
    for huge_counter_fen in (
        f"4k3/8/8/8/8/8/8/4K3 w - - {huge} 1",
        f"4k3/8/8/8/8/8/8/4K3 w - - 0 {huge}",
    ):
        assert not is_valid_fen_tokens(huge_counter_fen.split()), huge_counter_fen
        assert _parse_fen_parts(huge_counter_fen) is None, huge_counter_fen
    assert not is_valid_suppress_command(
        f"setoption name Hash value {huge}".split()
    )
    assert not is_valid_suppress_command(f"perft {huge}".split())
    for huge_line in (
        f"info depth {huge} score cp 0 nodes 0 time 0 pv e2e4",
        f"info depth 1 score cp {huge} nodes 0 time 0 pv e2e4",
        f"info depth 1 score cp -{huge} nodes 0 time 0 pv e2e4",
        f"info depth 1 score mate {huge} nodes 0 time 0 pv e2e4",
        f"info depth 1 score mate -{huge} nodes 0 time 0 pv e2e4",
        f"info depth 1 score cp 0 nodes {huge} time 0 pv e2e4",
        f"info depth 1 score cp 0 nodes 0 time {huge} pv e2e4",
    ):
        try:
            validate_info_depth_line(huge_line)
        except AssertionError:
            pass
        else:
            raise AssertionError(f"validator accepted huge-number line: {huge_line!r}")
    assert not match_perft(
        f"info string perft depth {huge} nodes 20 time_ms 0 nps 0", 1, 20
    )
    assert not match_perft(
        f"info string perft depth 1 nodes {huge} time_ms 0 nps 0", 1, 20
    )

    # Сверка pv[0] c bestmove: совпадение и отсутствие PV проходят,
    # подменённый PV обязан падать.
    assert_pv0_matches_bestmove(["e2e4", "e7e5"], "bestmove e2e4")
    assert_pv0_matches_bestmove(None, "bestmove e2e4")
    assert_pv0_matches_bestmove([], "bestmove 0000")
    try:
        assert_pv0_matches_bestmove(["d2d4", "e7e5"], "bestmove e2e4")
    except AssertionError:
        pass
    else:
        raise AssertionError("pv[0]/bestmove check accepted a substituted PV")
    # R25 MEDIUM: пустой PV с обычным bestmove — ошибка, не пропуск:
    # мутант «info depth без pv» иначе вакуумизировал сверку.
    try:
        assert_pv0_matches_bestmove([], "bestmove e2e4")
    except AssertionError:
        pass
    else:
        raise AssertionError("empty PV with real bestmove was accepted")

    # R25 MEDIUM: пустой PV на нетерминальной позиции — ошибка оракула;
    # на терминальной (мат/пат) пуст допустим. validate_info_depth_line
    # для info без pv остаётся терминальным форматом (см. выше []).
    startpos = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
    assert fen_has_legal_move(startpos)
    mated_fen = "7k/6Q1/6K1/8/8/8/8/8 b - - 0 1"
    assert not fen_has_legal_move(mated_fen)
    # Пат: чёрные не под шахом, ходить некуда (пешка/король зажаты —
    # классический пат: 7k/5Q2/6K1/8/8/8/8/8 b).
    stalemate_fen = "7k/5Q2/6K1/8/8/8/8/8 b - - 0 1"
    assert not fen_has_legal_move(stalemate_fen)
    try:
        assert_pvs_legal_for_fen(
            startpos,
            ["info depth 1 score cp 0 nodes 1 time 0"],
            "selftest empty pv on playable position",
        )
    except AssertionError as exc:
        assert "пустой PV" in str(exc), exc
    else:
        raise AssertionError("empty PV on non-terminal position was accepted")
    assert_pvs_legal_for_fen(
        mated_fen,
        ["info depth 1 score mate -1 nodes 0 time 0"],
        "selftest empty pv on mated position",
    )
    assert_pvs_legal_for_fen(
        stalemate_fen,
        ["info depth 1 score cp 0 nodes 0 time 0"],
        "selftest empty pv on stalemated position",
    )
    assert_pvs_legal_for_fen(
        startpos,
        ["info depth 1 score cp 0 nodes 1 time 0 pv e2e4"],
        "selftest non-empty pv on playable position",
    )

    # R25 LOW: mate-warning ровно один и до поискового вывода; повтор
    # warning в окне (даже после info) — ошибка.
    assert_mate_warning_before_search_output(
        [MATE_WARNING],
        ["info depth 1 score cp 0 nodes 0 time 0 pv e2e4", "bestmove e2e4"],
        "selftest mate warning single",
    )
    for bad_warn, bad_later in (
        ([MATE_WARNING], [MATE_WARNING, "bestmove e2e4"]),
        (
            [MATE_WARNING],
            ["info depth 1 score cp 0 nodes 0 time 0 pv e2e4", MATE_WARNING, "bestmove e2e4"],
        ),
        ([MATE_WARNING, MATE_WARNING], ["bestmove e2e4"]),
    ):
        try:
            assert_mate_warning_before_search_output(
                bad_warn, bad_later, "selftest mate warning duplicate"
            )
        except AssertionError:
            pass
        else:
            raise AssertionError(f"duplicate mate warning accepted: {bad_warn} {bad_later}")

    start = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
    # Легальные последовательности принимаются, включая рокировку и EP.
    assert_legal_pv(start, ["e2e4", "e7e5", "g1f3", "b8c6"], "selftest")
    assert_legal_pv(
        start,
        ["e2e4", "e7e5", "g1f3", "b8c6", "f1c4", "g8f6", "e1g1"],
        "selftest castling",
    )
    assert_legal_pv(
        start, ["e2e4", "a7a6", "e4e5", "d7d5", "e5d6"], "selftest en passant"
    )
    final = assert_legal_pv(
        "4k3/P7/8/8/8/8/8/4K3 w - - 0 1", ["a7a8q"], "selftest promotion"
    )
    assert final.startswith("Q3k3/"), final
    # Нелегальные последовательности отвергаются.
    for moves in (
        ["e2e5"],
        ["e2e4", "e2e5"],
        ["e2e4", "e7e5", "g1f3", "g1f3"],
        ["e2e4", "e7e5", "e4e5"],
    ):
        try:
            assert_legal_pv(start, moves, "selftest illegal")
        except AssertionError:
            pass
        else:
            raise AssertionError(f"PV check accepted illegal sequence: {moves!r}")


def check_legal_oracle_selftests() -> None:
    start = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
    cases = [
        (start, "e2e4", True),
        (start, "e2e5", False),
        (start, "a1a1", False),
        (start, "g1f3", True),
        (start, "e1e2", False),  # клетка занята своей пешкой
        (start, "a1a2", False),  # занята своей пешкой
        (start, "d1h5", False),  # путь слона/ферзя перекрыт
        (start, "e2e4q", False),  # промоушен не на последней горизонтали
        # Рокировка через битое поле f1 запрещена, короткая в другую сторону — нет.
        ("4k3/8/8/8/8/8/5r2/R3K2R w KQ - 0 1", "e1g1", False),
        ("4k3/8/8/8/8/8/5r2/R3K2R w KQ - 0 1", "e1c1", True),
        # Между королём и ладьёй пусто — рокировка легальна.
        ("4k3/8/8/8/8/8/8/R3K2R w KQ - 0 1", "e1g1", True),
        # En passant: легален при EP-поле и вражеской пешке рядом; без EP — нет.
        ("4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1", "e5d6", True),
        ("4k3/8/8/3pP3/8/8/8/4K3 w - - 0 1", "e5d6", False),
        # EP снятие обеих пешек открывает горизонталь королю от ладьи h5.
        ("8/8/8/KPp4r/1R3p1k/8/4P1P1/8 w - c6 0 1", "b5c6", False),
        # Промоушен требует суффикс на последней горизонтали.
        ("4k3/P7/8/8/8/8/8/4K3 w - - 0 1", "a7a8q", True),
        ("4k3/P7/8/8/8/8/8/4K3 w - - 0 1", "a7a8n", True),
        ("4k3/P7/8/8/8/8/8/4K3 w - - 0 1", "a7a8", False),
        # Взятие чужого короля нелегально даже с промоушеном.
        ("4k3/3P4/8/8/8/8/8/4K3 w - - 0 1", "d7e8q", False),
    ]
    for fen, move, expected in cases:
        actual = is_legal_move_independent(fen, move)
        assert actual == expected, (fen, move, expected, actual)

    # ASCII-строгость FEN-оракула: '١'/'٧' (арабские) и '²' в размещении
    # не засчитываются как пустые клетки и не роняют оракул ValueError.
    # Старый isdigit() считал '٧' семёркой (строка ниже валидна) и падал
    # на int('²'). Валидный ASCII-аналог для сравнения:
    assert is_valid_fen_tokens(
        "4k3/8/8/8/8/8/7p/4K2R w - - 0 1".split()
    )
    for bad_fen in (
        "4k3/8/8/8/8/8/٧p/4K2R w - - 0 1",
        "4k3/8/8/8/8/8/²p/4K2R w - - 0 1",
        "4k3/8/8/8/8/8/7p/4K2R w - - ١ 1",
        "4k3/8/8/8/8/8/7p/4K2R w - - ² 1",
    ):
        assert not is_valid_fen_tokens(bad_fen.split()), bad_fen
        assert _parse_fen_parts(bad_fen) is None, bad_fen
        assert apply_legal_move_independent(bad_fen, "h1h2") is None, bad_fen
    assert not is_legal_move_independent(
        "4k3/P7/8/8/٧p/8/8/4K3 w - - 0 1", "a7a8q"
    )
    assert not is_legal_move_independent(
        "4k3/P7/8/8/²p/8/8/4K3 w - - 0 1", "a7a8q"
    )
    assert apply_legal_move_independent(
        "4k3/P7/8/8/٧p/8/8/4K3 w - - 0 1", "a7a8q"
    ) is None

    # R24 LOW: счётчики насыщаются на INT_MAX, как в движке: FEN с
    # halfmove=fullmove=2147483647 + тихие ходы обязаны оставаться
    # валидными и не уходить в 2147483648 (_strict_int_token его режет).
    int_max_fen = "4k3/8/8/8/8/8/8/4K3 w - - 2147483647 2147483647"
    assert is_valid_fen_tokens(int_max_fen.split()), int_max_fen
    assert _parse_fen_parts(int_max_fen) is not None, int_max_fen
    saturated = assert_legal_pv(
        int_max_fen, ["e1e2", "e8e7"], "selftest INT_MAX saturation"
    )
    assert saturated.split()[4:] == ["2147483647", "2147483647"], saturated
    assert is_valid_position_command(
        ["position", "fen"] + int_max_fen.split() + ["moves", "e1e2", "e8e7"]
    ), int_max_fen
    assert_pvs_legal_for_fen(
        int_max_fen,
        ["info depth 1 score cp 0 nodes 0 time 0 pv e1e2 e8e7"],
        "selftest INT_MAX saturation pv",
    )

    # R25 LOW: строгий FEN-оракул согласованно отвергает отсутствующие
    # счётчики, отрицательный halfmove, fullmove=0 и соседние цифры
    # («44» в ряду) во всех путях: tokens/parse/legal/apply/position.
    for bad_fen in (
        "4k3/8/8/8/8/8/8/4K3 w - -",
        "4k3/8/8/8/8/8/8/4K3 w - - 0",
        "4k3/8/8/8/8/8/8/4K3 w - - -1 1",
        "4k3/8/8/8/8/8/8/4K3 w - - 0 0",
        "4k3/8/8/8/8/8/8/4K3 w - - 0 -1",
        "4k3/8/8/8/8/8/8/4K3 w - - 2147483648 1",
        "4k3/44/8/8/8/8/8/4K3 w - - 0 1",
    ):
        assert not is_valid_fen_tokens(bad_fen.split()), bad_fen
        assert _parse_fen_parts(bad_fen) is None, bad_fen
        assert not is_legal_move_independent(bad_fen, "e1e2"), bad_fen
        assert apply_legal_move_independent(bad_fen, "e1e2") is None, bad_fen
        assert not is_valid_position_command(
            ["position", "fen"] + bad_fen.split()
        ), bad_fen


def check_engine_death_fails_fast() -> None:
    # Временный «движок»: пишет в stderr и умирает с кодом 7. wait_line обязан
    # упасть быстро по sentinel EOF (а не по дедлайну 5 с) и показать в
    # сообщении код возврата и stderr; остальные потребители очереди обязаны
    # sentinel не печатать и не падать на нём.
    # Скрипт — /bin/sh, а не python: старт интерпретатора под нагрузкой
    # изредка занимает секунды (наблюдался единичный замер 3.2 с), и тест
    # измерял бы запуск python, а не обработку EOF.
    # R28 LOW: замер — только после marker-файла, который скрипт создаёт
    # сразу после старта и ПЕРЕД stderr/exit: ожидание marker (до 10 с,
    # poll 5 мс) идёт вне замера, таймер стартует у уже запущенного
    # скрипта, и пороги 1.5/2.0 с измеряют именно EOF-путь, а не старт shell.
    with tempfile.TemporaryDirectory() as tmp:
        marker = os.path.join(tmp, "dying-started.marker")
        script = os.path.join(tmp, "dying_engine.sh")
        with open(script, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\n")
            f.write(f"printf '' > {shlex.quote(marker)}\n")
            f.write("printf 'boom-error\\n' >&2\n")
            f.write("exit 7\n")
        os.chmod(script, 0o755)

        def wait_marker() -> None:
            deadline = time.monotonic() + 10.0
            while not os.path.exists(marker):
                assert time.monotonic() < deadline, "dying script never created marker"
                time.sleep(0.005)

        def fresh_engine() -> Engine:
            if os.path.exists(marker):
                os.unlink(marker)
            return Engine(script)

        dead = fresh_engine()
        try:
            wait_marker()
            started = time.perf_counter()
            try:
                dead.wait_line(lambda s: True, 5.0, "line from dying engine")
            except AssertionError as exc:
                elapsed = time.perf_counter() - started
                message = str(exc)
            else:
                raise AssertionError("wait_line did not fail on dying engine")
            # Замер после marker: скрипту осталось лишь stderr+exit, поэтому
            # sentinel EOF обязан прийти быстро, а не по дедлайну 5 с.
            assert elapsed < 1.5, f"wait_line on dying engine took {elapsed:.2f} s"
            assert "returncode=7" in message, message
            assert "boom-error" in message, message
            assert "line from dying engine" in message, message
            assert "timeout waiting" not in message, message
            # После смерти движка тихие проверки не падают и не печатают sentinel.
            assert dead.assert_no_extra_bestmove(0.05) is None
            assert dead.assert_quiet(0.05) is None
            # Регрессия 12-го цикла: sentinel одноразовый — collect_for после
            # wait_line съедал его, и следующий wait_line снова ждал весь
            # дедлайн. Факт EOF обязан сохраниться: второй wait_line падает
            # быстро с returncode/stderr, а не по таймауту.
            assert dead.collect_for(0.2) == []
            started = time.perf_counter()
            try:
                dead.wait_line(lambda s: True, 5.0, "second line from dying engine")
            except AssertionError as exc:
                elapsed2 = time.perf_counter() - started
                message2 = str(exc)
            else:
                raise AssertionError("second wait_line did not fail on dying engine")
            assert elapsed2 < 2.0, f"second wait_line on dying engine took {elapsed2:.2f} s"
            assert "returncode=7" in message2, message2
            assert "boom-error" in message2, message2
            assert "second line from dying engine" in message2, message2
            assert "timeout waiting" not in message2, message2
        finally:
            dead.close()

        # collect_for на свежеумершем движке возвращает собранное (пусто)
        # сразу по sentinel, а не ждёт всё окно. Замер — после marker.
        dead2 = fresh_engine()
        try:
            wait_marker()
            started = time.perf_counter()
            assert dead2.collect_for(5.0) == []
            assert time.perf_counter() - started < 1.5
        finally:
            dead2.close()

        # drain_queue после wait_exit не возвращает sentinel как строку и
        # сохраняет факт EOF: следующий wait_line падает быстро, не по дедлайну.
        dead3 = fresh_engine()
        try:
            wait_marker()
            assert dead3.wait_exit(timeout=5.0) == 7
            assert dead3.drain_queue() == []
            started = time.perf_counter()
            try:
                dead3.wait_line(lambda s: True, 5.0, "line after drain_queue")
            except AssertionError as exc:
                elapsed3 = time.perf_counter() - started
                message3 = str(exc)
            else:
                raise AssertionError("wait_line after drain_queue did not fail")
            assert elapsed3 < 2.0, f"wait_line after drain_queue took {elapsed3:.2f} s"
            assert "timeout waiting" not in message3, message3
            assert "returncode=7" in message3, message3
            assert "boom-error" in message3, message3
        finally:
            dead3.close()


def check_stale_pv_after_suppression_selftests() -> None:
    # Регрессии 18/19-го циклов: stale PV после подавленного поиска.
    # Фейковый движок детерминированно воспроизводит backlog любой
    # глубины: на валидную position/setoption/perft он печатает info
    # depth 1 старого поиска, на ucinewgame — depth 2 (строка уже была
    # в полёте), затем go movetime 0 отдаёт shortcut-bestmove без info.
    # Без сброса/подавления в send() backlog перезаписывал бы pv после
    # очистки и ловился ложный mismatch h1g2 != g1f3; эвристика
    # «первый depth 1 свежий» принимала бы backlog depth 1 за PV нового
    # shortcut-поиска с тем же ложным падением. Отдельные instances
    # проверяют, что R17 не ослаб (новый go НЕ сбрасывает pv, bestmove
    # старого поиска != pv[0] падает), что невалидные подавляющие
    # команды PV не трогают, а валидные — подавляют. Отдельные instances
    # на покое проверяют обратное: валидная подавляющая команда без
    # активного поиска сверку не отключает (go idlepvs: pv d2d4 при
    # bestmove e2e4 падает), а отклонённый go активность не оставляет
    # и активный поиск не глушит (go rejected).
    # Прямые проверки валидаторов подавляющих команд и match_perft.
    assert is_valid_suppress_command("position startpos".split())
    assert is_valid_suppress_command("POSITION STARTPOS MOVES E2E4".split())
    assert is_valid_suppress_command(
        "position fen rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1 moves e2e4".split()
    )
    assert is_valid_suppress_command("setoption name Hash value 512".split())
    assert is_valid_suppress_command("SETOPTION NAME HASH VALUE 8".split())
    assert is_valid_suppress_command("setoption name Move Overhead value 0".split())
    assert is_valid_suppress_command("setoption name Move Overhead value 5000".split())
    assert is_valid_suppress_command("SETOPTION NAME MOVE OVERHEAD VALUE 30".split())
    assert is_valid_suppress_command("setoption name Ponder value true".split())
    assert is_valid_suppress_command("SETOPTION NAME PONDER VALUE false".split())
    assert is_valid_suppress_command(
        "setoption name SyzygyPath value /tmp/with spaces:/other".split()
    )
    assert is_valid_suppress_command("setoption name SyzygyPath value".split())
    assert is_valid_suppress_command("setoption name SyzygyProbeDepth value 100".split())
    assert is_valid_suppress_command("setoption name Syzygy50MoveRule value false".split())
    assert is_valid_suppress_command("setoption name SyzygyProbeLimit value 0".split())
    assert is_valid_suppress_command("perft 6".split())
    assert is_valid_suppress_command("ucinewgame".split())
    assert is_valid_suppress_command("bench".split())
    assert is_valid_suppress_command("quit".split())
    for bad in (
        "position",
        "position fen bad",
        "position fen 8/8/8/8/8/8/8/8 w - - 0 1",
        "position fen rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1 extra",
        "position startpos extra",
        "position startpos moves e2e5",
        "position startpos moves e2e4 extra",
        "setoption name Hash value 0",
        "setoption name Hash value 513",
        "setoption name Hash value 999",
        "setoption name Hash value abc",
        "setoption name Hash value 64abc",
        "setoption name Hash",
        "setoption name Move Overhead value -1",
        "setoption name Move Overhead value 5001",
        "setoption name Move Overhead value abc",
        "setoption name Move Overhead value 30abc",
        "setoption name Move Overhead",
        "setoption name Ponder value yes",
        "setoption name Ponder value 1",
        "setoption name Ponder",
        "setoption name Move value 100",
        "setoption name Threads value 4",
        "setoption name SyzygyPath",
        "setoption name SyzygyProbeDepth value 0",
        "setoption name SyzygyProbeDepth value 101",
        "setoption name SyzygyProbeDepth value abc",
        "setoption name Syzygy50MoveRule value maybe",
        "setoption name SyzygyProbeLimit value 8",
        "perft 0",
        "perft 7",
        "perft 1 extra",
        "perft abc",
    ):
        assert not is_valid_suppress_command(bad.split()), bad
    assert match_perft("info string perft depth 3 nodes 8902 time_ms 1 nps 8902", 3, 8902)
    assert match_perft("info string perft depth 1 nodes 20 time_ms 0 nps 0", 1, 20)
    for line, depth, nodes in (
        (f"info string perft depth 3 nodes {8902 * 10} time_ms 1 nps 1", 3, 8902),
        (f"info string perft depth 1 nodes {20 * 10} time_ms 1 nps 1", 1, 20),
        ("info string perft depth 3 nodes 8902 time_ms 1 nps 1 extra", 3, 8902),
        ("info string perft depth 2 nodes 8902 time_ms 1 nps 1", 3, 8902),
        ("info depth 3 score cp 0 nodes 8902 time 1 pv e2e4", 3, 8902),
        # Unicode-цифры PERFT_RE не матчит ([0-9], не \d).
        ("info string perft depth ٣ nodes 8902 time_ms 1 nps 1", 3, 8902),
        ("info string perft depth 3 nodes ٨٩٠٢ time_ms 1 nps 1", 3, 8902),
        ("info string perft depth 3 nodes 8902 time_ms ١ nps 1", 3, 8902),
        ("info string perft depth 3 nodes 8902 time_ms 1 nps ١", 3, 8902),
    ):
        assert not match_perft(line, depth, nodes), line
    for arabic_perft in (
        "info string perft depth ٣ nodes 8902 time_ms 1 nps 1",
        "info string perft depth 3 nodes ٨٩٠٢ time_ms 1 nps 1",
        "info string perft depth 3 nodes 8902 time_ms ١ nps 1",
        "info string perft depth 3 nodes 8902 time_ms 1 nps ١",
    ):
        assert PERFT_RE.match(arabic_perft) is None, arabic_perft
    with tempfile.TemporaryDirectory() as tmp:
        script = os.path.join(tmp, "fake_engine.py")
        with open(script, "w", encoding="utf-8") as f:
            # R28 LOW: код фейка лежит в .py, запуск — через /bin/sh
            # wrapper с quoted sys.executable (см. _make_sh_wrapper ниже):
            # голый #!{sys.executable} ломается о пробел в пути.
            f.write("import sys\n")
            f.write("pending_old = False\n")
            f.write("late_old = False\n")
            f.write("dup_readyok = False\n")
            f.write("pending_mate = False\n")
            f.write("emit_on_suppress = False\n")
            f.write("for raw in sys.stdin:\n")
            f.write("    low = raw.strip().lower()\n")
            # R28 LOW: 'go racelate' проверяем ПЕРВЫМ: раньше он стоял
            # после startswith('go race') и ветка late_old была мертва.
            f.write("    if low.startswith('go racelate'):\n")
            f.write("        late_old = True\n")
            f.write(
                "        print('info depth 1 score cp 0 nodes 0 time 0 pv g1f3', flush=True)\n"
            )
            # R27: 'go race' — алиас raceposition (старый bestmove на position).
            f.write("    elif low.startswith('go race'):\n")
            f.write("        pending_old = True\n")
            f.write(
                "        print('info depth 1 score cp 0 nodes 0 time 0 pv g1f3', flush=True)\n"
            )
            f.write("    elif low.startswith('go infinite'):\n")
            f.write(
                "        print('info depth 1 score cp 0 nodes 0 time 0 pv g1f3', flush=True)\n"
            )
            f.write("    elif low.startswith('go mutant'):\n")
            # R28 HIGH: мутант stop_search(true): на следующую подавляющую
            # команду печатает bestmove. Сценарии шлют 'go mutant infinite'
            # или 'go mutant ponder' — вид в Engine незавершимый.
            f.write("        emit_on_suppress = True\n")
            f.write(
                "        print('info depth 1 score cp 0 nodes 0 time 0 pv g1f3', flush=True)\n"
            )
            f.write("    elif low.startswith('go newsearch'):\n")
            # R28 MEDIUM diff: info нового поиска без bestmove (как infinite).
            f.write(
                "        print('info depth 1 score cp 0 nodes 0 time 0 pv g1f3', flush=True)\n"
            )
            f.write("    elif low.startswith('go garbagereadyok'):\n")
            # R28 MEDIUM: мусорные readyok-подобные строки перед настоящим.
            f.write("        print('readyokgarbage', flush=True)\n")
            f.write("        print('readyok ', flush=True)\n")
            f.write("    elif low.startswith('go movetime'):\n")
            # R26: late_old больше не эмитится здесь: настоящий движок не
            # может напечатать старый bestmove после внутреннего барьера
            # (isready между position и go обработан раньше go). Старый
            # bestmove pipe-гонки эмитится на position ниже, а go читает
            # его уже из очереди/pipe, когда send(go) давно выполнен.
            f.write("        print('bestmove h1g2', flush=True)\n")
            f.write("    elif low.startswith('go normal'):\n")
            f.write(
                "        print('info depth 1 score cp 0 nodes 0 time 0 pv h1g2', flush=True)\n"
            )
            f.write("        print('bestmove h1g2', flush=True)\n")
            f.write("    elif low.startswith('go badpv'):\n")
            f.write(
                "        print('info depth 1 score cp 0 nodes 0 time 0 pv g1f3', flush=True)\n"
            )
            f.write("        print('bestmove h1g2', flush=True)\n")
            f.write("    elif low.startswith('go replacement'):\n")
            f.write("        print('bestmove e2e4', flush=True)\n")
            f.write("    elif low.startswith('go oldmate'):\n")
            # R28 LOW: старый mate-warning придёт на подавляющей position
            # (pending_mate ниже) — до внутреннего барьера.
            f.write("        pending_mate = True\n")
            f.write(
                "        print('info depth 1 score cp 0 nodes 0 time 0 pv g1f3', flush=True)\n"
            )
            f.write("    elif low.startswith('go old'):\n")
            f.write(
                "        print('info depth 1 score cp 0 nodes 0 time 0 pv e2e4', flush=True)\n"
            )
            f.write("        print('bestmove e2e4', flush=True)\n")
            f.write("    elif low == 'stop':\n")
            # R26: stop-bestmove совпадает с последним info PV (g1f3),
            # как у настоящего движка; раньше h1g2 проходил только из-за
            # маскировки awaiting в readyok-active-go сценарии.
            f.write("        print('bestmove g1f3', flush=True)\n")
            f.write("    elif low.startswith('go idlepvs'):\n")
            f.write(
                "        print('info depth 1 score cp 0 nodes 0 time 0 pv d2d4', flush=True)\n"
            )
            f.write("        print('bestmove e2e4', flush=True)\n")
            f.write("    elif low.startswith('go rejected'):\n")
            f.write(
                "        print('info string invalid value for depth: 0', flush=True)\n"
            )
            f.write("    elif low.startswith('go dupreadyok'):\n")
            # R27: следующий isready напечатает readyok дважды.
            f.write("        dup_readyok = True\n")
            f.write(
                "        print('info depth 1 score cp 0 nodes 0 time 0 pv g1f3', flush=True)\n"
            )
            f.write("    elif low.startswith('go unsolicitedready'):\n")
            # R27: readyok без всякого isready (очередь ожиданий пуста).
            f.write(
                "        print('info depth 1 score cp 0 nodes 0 time 0 pv g1f3', flush=True)\n"
            )
            f.write("        print('readyok', flush=True)\n")
            f.write("    elif low == 'dupreadyok':\n")
            # R27 idle-вариант: взвести дубль без поискового вывода.
            f.write("        dup_readyok = True\n")
            f.write("    elif low == 'isready':\n")
            f.write("        print('readyok', flush=True)\n")
            f.write("        if dup_readyok:\n")
            f.write("            print('readyok', flush=True)\n")
            f.write("            dup_readyok = False\n")
            f.write(
                "    elif low in ('position fen bad', 'position startpos moves e2e5',"
                " 'setoption name hash value 999', 'perft 7', 'perft 1 extra'):\n"
            )
            f.write("        print('bestmove e2e4', flush=True)\n")
            f.write("    elif low.startswith('ucinewgame'):\n")
            f.write(
                "        print('info depth 2 score cp 0 nodes 10 time 0 pv g1f3 g8f6', flush=True)\n"
            )
            f.write("        if emit_on_suppress:\n")
            f.write("            print('bestmove g1f3', flush=True)\n")
            f.write("            emit_on_suppress = False\n")
            f.write(
                "    elif low.startswith(('position', 'setoption', 'perft')):\n"
            )
            f.write("        if pending_mate:\n")
            f.write("            print('info string mate not supported', flush=True)\n")
            f.write("            pending_mate = False\n")
            f.write(
                "        print('info depth 1 score cp 0 nodes 0 time 0 pv g1f3', flush=True)\n"
            )
            f.write("        if pending_old or late_old:\n")
            f.write("            print('bestmove e2e4', flush=True)\n")
            f.write("            pending_old = False\n")
            f.write("            late_old = False\n")
            f.write("        if emit_on_suppress:\n")
            f.write("            print('bestmove g1f3', flush=True)\n")
            f.write("            emit_on_suppress = False\n")
            f.write("    elif low.startswith('bench'):\n")
            f.write("        if emit_on_suppress:\n")
            f.write("            print('bestmove g1f3', flush=True)\n")
            f.write("            emit_on_suppress = False\n")
            f.write("    elif low == 'quit':\n")
            f.write("        if emit_on_suppress:\n")
            f.write("            print('bestmove g1f3', flush=True)\n")
            f.write("            emit_on_suppress = False\n")
            f.write("        break\n")
        # R28 LOW: исполняемый wrapper, а не голый shebang с sys.executable.
        script = _make_sh_wrapper(
            os.path.join(tmp, "fake_engine"), os.path.abspath(sys.executable), script
        )

        fake = Engine(script)
        try:
            fake.send("go infinite")
            _, seen = fake.wait_line(
                lambda s: s.startswith("info depth "), 5.0, "fake info g1f3"
            )
            assert fake.current_search_pv == ["g1f3"], (seen, fake.current_search_pv)
            # (a) Backlog именно depth 1 + подавление + shortcut без info:
            # backlog нельзя принять за свежий PV нового поиска.
            fake.send("position startpos")
            assert fake.current_search_pv is None, fake.current_search_pv
            fake.send("go movetime 0")
            line, seen = fake.wait_line(
                bestmove_predicate, 5.0, "fake shortcut bestmove h1g2"
            )
            assert line == "bestmove h1g2", (line, seen)
            # R27: backlog depth 1 поглощён прозрачно — в seen его нет.
            assert seen == ["bestmove h1g2"], seen
            # (e) Обычный поиск с info после подавления не ломается;
            # (d) следующий bestmove возвращает доверенное состояние:
            # обычный mismatch info/bestmove без подавления ловится.
            fake.send("go normal")
            line, seen = fake.wait_line(
                bestmove_predicate, 5.0, "fake normal bestmove h1g2"
            )
            assert line == "bestmove h1g2", (line, seen)
            fake.send("go badpv")
            try:
                fake.wait_line(bestmove_predicate, 5.0, "fake badpv bestmove mismatch")
            except AssertionError as exc:
                assert "g1f3" in str(exc) and "h1g2" in str(exc), exc
            else:
                raise AssertionError("pv[0]/bestmove mismatch after suppression was not caught")
        finally:
            fake.close()

        # (b) Backlog depth 2 через ucinewgame + shortcut без info.
        fake_backlog2 = Engine(script)
        try:
            fake_backlog2.send("go infinite")
            fake_backlog2.wait_line(
                lambda s: s.startswith("info depth "), 5.0, "fake info g1f3 backlog2"
            )
            assert fake_backlog2.current_search_pv == ["g1f3"], fake_backlog2.current_search_pv
            fake_backlog2.send("ucinewgame")
            assert fake_backlog2.current_search_pv is None, fake_backlog2.current_search_pv
            fake_backlog2.send("go movetime 0")
            line, seen = fake_backlog2.wait_line(
                bestmove_predicate, 5.0, "fake shortcut after depth2 backlog"
            )
            assert line == "bestmove h1g2", (line, seen)
            # R27: backlog depth 2 поглощён прозрачно.
            assert seen == ["bestmove h1g2"], seen
        finally:
            fake_backlog2.close()

        fake_old = Engine(script)
        try:
            fake_old.send("go infinite")
            fake_old.wait_line(
                lambda s: s.startswith("info depth "), 5.0, "fake info g1f3 old"
            )
            assert fake_old.current_search_pv == ["g1f3"], fake_old.current_search_pv
            fake_old.send("go replacement")
            assert fake_old.current_search_pv == ["g1f3"], fake_old.current_search_pv
            try:
                fake_old.wait_line(
                    bestmove_predicate, 5.0, "fake old bestmove mismatch"
                )
            except AssertionError as exc:
                assert "g1f3" in str(exc) and "e2e4" in str(exc), exc
            else:
                raise AssertionError("R17 pv[0]/bestmove mismatch was not caught")
        finally:
            fake_old.close()

        # Невалидные подавляющие команды поиск не глушат: PV активного
        # поиска не сбрасывается, и bestmove с несовпадающим PV ловится
        # (не вакуумный проход на pv=None).
        for bad_cmd in (
            "position fen bad",
            "position startpos moves e2e5",
            "setoption name Hash value 999",
            "perft 7",
            "perft 1 extra",
        ):
            fake_bad = Engine(script)
            try:
                fake_bad.send("go infinite")
                fake_bad.wait_line(
                    lambda s: s.startswith("info depth "), 5.0, f"fake info before {bad_cmd!r}"
                )
                assert fake_bad.current_search_pv == ["g1f3"], (
                    bad_cmd,
                    fake_bad.current_search_pv,
                )
                fake_bad.send(bad_cmd)
                assert fake_bad.current_search_pv == ["g1f3"], (
                    bad_cmd,
                    fake_bad.current_search_pv,
                )
                try:
                    fake_bad.wait_line(
                        bestmove_predicate, 5.0, f"fake continued bestmove after {bad_cmd!r}"
                    )
                except AssertionError as exc:
                    assert "g1f3" in str(exc) and "e2e4" in str(exc), (bad_cmd, exc)
                else:
                    raise AssertionError(
                        f"mismatch after invalid suppress suppressed {bad_cmd!r} was not caught"
                    )
            finally:
                fake_bad.close()

        # Валидные подавляющие команды поиск глушат: PV сброшен, backlog
        # не воскрешает его, shortcut-bestmove расхождения не даёт.
        for good_cmd in (
            "position startpos",
            "setoption name Hash value 8",
            "perft 1",
            "ucinewgame",
        ):
            fake_good = Engine(script)
            try:
                fake_good.send("go infinite")
                fake_good.wait_line(
                    lambda s: s.startswith("info depth "), 5.0, f"fake info before {good_cmd!r}"
                )
                assert fake_good.current_search_pv == ["g1f3"], (
                    good_cmd,
                    fake_good.current_search_pv,
                )
                fake_good.send(good_cmd)
                assert fake_good.current_search_pv is None, (
                    good_cmd,
                    fake_good.current_search_pv,
                )
                fake_good.send("go movetime 0")
                line, seen = fake_good.wait_line(
                    bestmove_predicate, 5.0, f"fake shortcut after valid {good_cmd!r}"
                )
                assert line == "bestmove h1g2", (good_cmd, line, seen)
            finally:
                fake_good.close()

        # (f) Валидная подавляющая команда на покое (активного поиска
        # нет и backlog быть не может) НЕ отключает PV-сверку: следующий
        # go с чужим pv[0]=d2d4 при bestmove e2e4 обязан падать. Каждый
        # случай — отдельный Engine, состояние берётся только из этой
        # последовательности.
        for idle_cmd in (
            "position startpos",
            "ucinewgame",
            "setoption name Hash value 8",
            "perft 1",
        ):
            fake_idle = Engine(script)
            try:
                assert not fake_idle._search_active, idle_cmd
                assert fake_idle._expected_bestmoves == 0, idle_cmd
                fake_idle.send(idle_cmd)
                assert fake_idle.current_search_pv is None, idle_cmd
                assert not fake_idle._search_active, idle_cmd
                assert not fake_idle._stale_pv_suppressed, idle_cmd
                assert not fake_idle._awaiting_fresh_pv, idle_cmd
                fake_idle.send("go idlepvs")
                assert fake_idle._search_active, idle_cmd
                assert not fake_idle._awaiting_fresh_pv, idle_cmd
                try:
                    fake_idle.wait_line(
                        bestmove_predicate, 5.0, f"fake idle bestmove after {idle_cmd!r}"
                    )
                except AssertionError as exc:
                    assert "d2d4" in str(exc) and "e2e4" in str(exc), (idle_cmd, exc)
                else:
                    raise AssertionError(
                        f"pv[0]/bestmove mismatch after idle {idle_cmd!r} was not caught"
                    )
                # Mismatch сбросил активность/PV до падения (см.
                # _check_info_depth_line): экземпляр снова на покое.
                assert not fake_idle._search_active, idle_cmd
                assert fake_idle._expected_bestmoves == 0, idle_cmd
                assert fake_idle.current_search_pv is None, idle_cmd
            finally:
                fake_idle.close()

        # Отклонённый go на покое: оптимистичная активность из send()
        # отменяется потреблённой ошибочной info string, и последующая
        # обычная position снова считается idle (сверка не слепнет).
        fake_rejected = Engine(script)
        try:
            fake_rejected.send("go rejected")
            assert fake_rejected._search_active, "go rejected must pend optimistically"
            line, seen = fake_rejected.wait_line(
                lambda s: s.startswith("info string "), 5.0, "fake rejected go error"
            )
            assert line == "info string invalid value for depth: 0", (line, seen)
            assert not fake_rejected._search_active, seen
            assert fake_rejected._expected_bestmoves == 0, seen
            fake_rejected.send("position startpos")
            assert not fake_rejected._stale_pv_suppressed, "idle position after rejected go"
            assert not fake_rejected._awaiting_fresh_pv, "idle position after rejected go"
            fake_rejected.send("go idlepvs")
            assert fake_rejected._search_active
            assert not fake_rejected._awaiting_fresh_pv
            try:
                fake_rejected.wait_line(
                    bestmove_predicate, 5.0, "fake bestmove after rejected go on idle"
                )
            except AssertionError as exc:
                assert "d2d4" in str(exc) and "e2e4" in str(exc), exc
            else:
                raise AssertionError("pv[0]/bestmove mismatch after rejected go was not caught")
        finally:
            fake_rejected.close()

        # Отклонённый go во время активного поиска его НЕ глушит:
        # отменяется только собственный оптимистичный инкремент,
        # текущий поиск остаётся активным, поэтому последующая валидная
        # position по-прежнему считается активным подавлением с backlog.
        fake_rejected_active = Engine(script)
        try:
            fake_rejected_active.send("go infinite")
            fake_rejected_active.wait_line(
                lambda s: s.startswith("info depth "), 5.0, "fake info before rejected go"
            )
            assert fake_rejected_active.current_search_pv == ["g1f3"]
            fake_rejected_active.send("go rejected")
            assert fake_rejected_active._expected_bestmoves == 2
            line, seen = fake_rejected_active.wait_line(
                lambda s: s.startswith("info string "), 5.0, "fake rejected go during search"
            )
            assert line == "info string invalid value for depth: 0", (line, seen)
            assert fake_rejected_active._search_active, seen
            assert fake_rejected_active._expected_bestmoves == 1, seen
            assert fake_rejected_active.current_search_pv == ["g1f3"], seen
            assert not fake_rejected_active._stale_pv_suppressed, seen
            assert not fake_rejected_active._awaiting_fresh_pv, seen
            fake_rejected_active.send("position startpos")
            assert fake_rejected_active.current_search_pv is None
            assert fake_rejected_active._stale_pv_suppressed
            assert not fake_rejected_active._search_active
            fake_rejected_active.send("go movetime 0")
            line, seen = fake_rejected_active.wait_line(
                bestmove_predicate, 5.0, "fake shortcut after rejected go + suppression"
            )
            assert line == "bestmove h1g2", (line, seen)
        finally:
            fake_rejected_active.close()

        # Повторная валидная подавляющая команда до потребления backlog
        # и до следующего bestmove подавление НЕ сбрасывает: счётчик уже
        # обнулён первой командой, но _stale_pv_suppressed ещё активно,
        # backlog depth 1 в очереди быть не может воскрешён в PV.
        fake_double_suppress = Engine(script)
        try:
            fake_double_suppress.send("go infinite")
            fake_double_suppress.wait_line(
                lambda s: s.startswith("info depth "), 5.0, "fake info before double suppress"
            )
            assert fake_double_suppress.current_search_pv == ["g1f3"]
            fake_double_suppress.send("position startpos")
            assert fake_double_suppress.current_search_pv is None
            assert fake_double_suppress._stale_pv_suppressed
            assert not fake_double_suppress._search_active
            assert fake_double_suppress._expected_bestmoves == 0
            # Backlog от первой position ещё не потреблён: вторая
            # валидная подавляющая команда обязана сохранить подавление.
            fake_double_suppress.send("position startpos")
            assert fake_double_suppress.current_search_pv is None
            assert fake_double_suppress._stale_pv_suppressed, (
                "second idle suppress must preserve active suppression"
            )
            assert not fake_double_suppress._awaiting_fresh_pv
            assert not fake_double_suppress._search_active
            fake_double_suppress.send("go movetime 0")
            assert fake_double_suppress._awaiting_fresh_pv
            line, seen = fake_double_suppress.wait_line(
                bestmove_predicate, 5.0, "fake shortcut after double suppression"
            )
            assert line == "bestmove h1g2", (line, seen)
            # R27: backlog обеих position поглощён прозрачно.
            assert seen == ["bestmove h1g2"], seen
            # R26: внутренний барьер между подавляющими командами и go
            # потреблён до shortcut-bestmove: awaiting уже снят барьером
            # (а не поглощением bestmove), счётчик go декрементирован
            # generic-веткой, барьеров не осталось.
            assert not fake_double_suppress._awaiting_fresh_pv, seen
            assert not fake_double_suppress._stale_pv_suppressed, seen
            assert fake_double_suppress._expected_bestmoves == 0, seen
            assert fake_double_suppress._internal_barrier_pending == 0, seen
            fake_double_suppress.send("isready")
            fake_double_suppress.wait_line(
                lambda s: s == "readyok", 5.0, "fake readyok after double suppression shortcut"
            )
            assert not fake_double_suppress._awaiting_fresh_pv
            assert not fake_double_suppress._stale_pv_suppressed
            assert fake_double_suppress._expected_bestmoves == 0
            # После барьера доверие восстановлено: mismatch ловится.
            fake_double_suppress.send("go badpv")
            try:
                fake_double_suppress.wait_line(
                    bestmove_predicate, 5.0, "fake badpv after double suppression"
                )
            except AssertionError as exc:
                assert "g1f3" in str(exc) and "h1g2" in str(exc), exc
            else:
                raise AssertionError("pv[0]/bestmove mismatch after double suppression caught not")
        finally:
            fake_double_suppress.close()

        # Отклонённый go ПОСЛЕ активного подавления: его info string
        # лишь отменяет оптимистичный инкремент; _awaiting_fresh_pv при
        # этом сохраняется (bestmove, смывающего backlog, не было), и
        # следующая валидная подавляющая команда подавление сохраняет,
        # а не считает движок idle. Shortcut без info не падает ложно,
        # после его bestmove сверка снова строгая.
        fake_rej_after_suppress = Engine(script)
        try:
            fake_rej_after_suppress.send("go infinite")
            fake_rej_after_suppress.wait_line(
                lambda s: s.startswith("info depth "), 5.0, "fake info before rej-after-suppress"
            )
            assert fake_rej_after_suppress.current_search_pv == ["g1f3"]
            fake_rej_after_suppress.send("position startpos")
            assert fake_rej_after_suppress._stale_pv_suppressed
            fake_rej_after_suppress.send("go rejected")
            assert fake_rej_after_suppress._search_active
            assert fake_rej_after_suppress._awaiting_fresh_pv
            assert fake_rej_after_suppress._expected_bestmoves == 1
            line, seen = fake_rej_after_suppress.wait_line(
                lambda s: s.startswith("info string "), 5.0, "fake rejected go after suppression"
            )
            assert line == "info string invalid value for depth: 0", (line, seen)
            assert not fake_rej_after_suppress._search_active, seen
            assert fake_rej_after_suppress._expected_bestmoves == 0, seen
            # R26: внутренний барьер после position стоит в FIFO до
            # ошибки rejected go: backlog дренирован барьером, awaiting
            # снят им ещё до потребления ошибки.
            assert not fake_rej_after_suppress._awaiting_fresh_pv, seen
            assert fake_rej_after_suppress._internal_barrier_pending == 0, seen
            assert fake_rej_after_suppress.current_search_pv is None, seen
            # Следующая position на покое — честный idle (барьер дренировал
            # backlog); новый активный поиск снова подавляется строго.
            fake_rej_after_suppress.send("position startpos")
            assert not fake_rej_after_suppress._stale_pv_suppressed, seen
            assert not fake_rej_after_suppress._awaiting_fresh_pv, seen
            fake_rej_after_suppress.send("go infinite")
            fake_rej_after_suppress.wait_line(
                lambda s: s.startswith("info depth "),
                5.0,
                "fake info before suppress after rejected go",
            )
            assert fake_rej_after_suppress.current_search_pv == ["g1f3"]
            fake_rej_after_suppress.send("position startpos")
            assert fake_rej_after_suppress._stale_pv_suppressed, (
                "suppress of active search after rejected go must distrust backlog"
            )
            assert fake_rej_after_suppress._internal_barrier_pending == 1
            assert not fake_rej_after_suppress._awaiting_fresh_pv
            fake_rej_after_suppress.send("go movetime 0")
            assert fake_rej_after_suppress._awaiting_fresh_pv
            line, seen = fake_rej_after_suppress.wait_line(
                bestmove_predicate, 5.0, "fake shortcut after rejected go post-suppression"
            )
            assert line == "bestmove h1g2", (line, seen)
            # R27: backlog поглощён прозрачно.
            assert seen == ["bestmove h1g2"], seen
            # R26: как в double-suppress — внутренний барьер снял
            # awaiting до shortcut-bestmove; строгость уже восстановлена.
            assert not fake_rej_after_suppress._awaiting_fresh_pv, seen
            assert fake_rej_after_suppress._internal_barrier_pending == 0, seen
            fake_rej_after_suppress.send("isready")
            fake_rej_after_suppress.wait_line(
                lambda s: s == "readyok", 5.0, "fake readyok after rej-after-suppress shortcut"
            )
            assert not fake_rej_after_suppress._awaiting_fresh_pv
            assert fake_rej_after_suppress._expected_bestmoves == 0
            fake_rej_after_suppress.send("go badpv")
            try:
                fake_rej_after_suppress.wait_line(
                    bestmove_predicate, 5.0, "fake badpv after rej-after-suppress shortcut"
                )
            except AssertionError as exc:
                assert "g1f3" in str(exc) and "h1g2" in str(exc), exc
            else:
                raise AssertionError("pv[0]/bestmove mismatch after rejected go post-suppression not caught")
        finally:
            fake_rej_after_suppress.close()

        # Барьер readyok до следующего go: backlog подавленного поиска
        # уже вычитан перед строкой readyok, поэтому подавление снимается
        # и следующий go с чужим pv[0] ловится строго. Без readyok тот же
        # backlog не даёт ложного падения на shortcut — сценарии выше.
        fake_readyok = Engine(script)
        try:
            fake_readyok.send("go infinite")
            fake_readyok.wait_line(
                lambda s: s.startswith("info depth "), 5.0, "fake info before readyok barrier"
            )
            assert fake_readyok.current_search_pv == ["g1f3"]
            fake_readyok.send("position startpos")
            assert fake_readyok._stale_pv_suppressed
            assert not fake_readyok._awaiting_fresh_pv
            fake_readyok.send("isready")
            line, seen = fake_readyok.wait_line(
                lambda s: s == "readyok", 5.0, "fake readyok after suppression"
            )
            assert line == "readyok", (line, seen)
            # R27: backlog до внутреннего барьера поглощён прозрачно.
            assert seen == ["readyok"], seen
            assert not fake_readyok._stale_pv_suppressed, seen
            assert not fake_readyok._awaiting_fresh_pv, seen
            fake_readyok.send("go badpv")
            try:
                fake_readyok.wait_line(
                    bestmove_predicate, 5.0, "fake badpv after readyok barrier"
                )
            except AssertionError as exc:
                assert "g1f3" in str(exc) and "h1g2" in str(exc), exc
            else:
                raise AssertionError("pv[0]/bestmove mismatch after readyok barrier was not caught")
        finally:
            fake_readyok.close()

        # Pipelined isready ДО подавляющей команды: readyok печатается
        # движком (фейком) до обработки position и до её backlog info,
        # поэтому потребление такого readyok подавление НЕ снимает, а
        # backlog после readyok игнорируется и shortcut без info не
        # падает ложно. Оба порядка отправки: одна многострочная
        # команда и два send подряд без ожидания readyok.
        for pipelined_multiline in (True, False):
            fake_pipe = Engine(script)
            try:
                fake_pipe.send("go infinite")
                fake_pipe.wait_line(
                    lambda s: s.startswith("info depth "),
                    5.0,
                    "fake info before pipelined isready",
                )
                assert fake_pipe.current_search_pv == ["g1f3"]
                if pipelined_multiline:
                    fake_pipe.send("isready\nposition startpos")
                else:
                    fake_pipe.send("isready")
                    fake_pipe.send("position startpos")
                assert fake_pipe._stale_pv_suppressed, pipelined_multiline
                assert not fake_pipe._awaiting_fresh_pv, pipelined_multiline
                line, seen = fake_pipe.wait_line(
                    lambda s: s == "readyok",
                    5.0,
                    "fake pipelined readyok before suppression",
                )
                assert line == "readyok", (pipelined_multiline, line, seen)
                assert fake_pipe._stale_pv_suppressed, (
                    "pipelined readyok before suppress must not clear flags",
                    pipelined_multiline,
                    seen,
                )
                assert not fake_pipe._awaiting_fresh_pv, seen
                assert fake_pipe.current_search_pv is None, seen
                fake_pipe.send("go movetime 0")
                line, seen = fake_pipe.wait_line(
                    bestmove_predicate,
                    5.0,
                    "fake shortcut after pipelined readyok",
                )
                assert line == "bestmove h1g2", (pipelined_multiline, line, seen)
                # R27: backlog старого поиска пришёл после readyok, но
                # до внутреннего sentinel — поглощён прозрачно (нет в
                # seen), а не принят за свежий PV.
                assert seen == ["bestmove h1g2"], seen
                assert not fake_pipe._stale_pv_suppressed, seen
                # R26: внутренний барьер после position потреблён до
                # shortcut-bestmove и снял awaiting; внешний pipelined
                # readyok до подавляющей команды флаги не трогал.
                assert not fake_pipe._awaiting_fresh_pv, seen
                assert fake_pipe._internal_barrier_pending == 0, seen
                fake_pipe.send("isready")
                fake_pipe.wait_line(
                    lambda s: s == "readyok", 5.0, "fake readyok after pipelined shortcut"
                )
                assert not fake_pipe._awaiting_fresh_pv, seen
                assert fake_pipe._expected_bestmoves == 0, seen
            finally:
                fake_pipe.close()

        # go rejected ПОСЛЕ подавления + readyok: ошибка потреблена
        # (expected=0, поиск неактивен), но _awaiting_fresh_pv ещё
        # истинно. isready после подавления/отклонённого go дренирует
        # backlog на readyok: matched readyok снимает ОБА флага, и
        # следующий go с чужим pv[0] ловится строго.
        fake_rej_readyok = Engine(script)
        try:
            fake_rej_readyok.send("go infinite")
            fake_rej_readyok.wait_line(
                lambda s: s.startswith("info depth "),
                5.0,
                "fake info before rejected+readyok",
            )
            assert fake_rej_readyok.current_search_pv == ["g1f3"]
            fake_rej_readyok.send("position startpos")
            assert fake_rej_readyok._stale_pv_suppressed
            fake_rej_readyok.send("go rejected")
            assert fake_rej_readyok._awaiting_fresh_pv
            assert fake_rej_readyok._expected_bestmoves == 1
            line, seen = fake_rej_readyok.wait_line(
                lambda s: s.startswith("info string "),
                5.0,
                "fake rejected go before readyok",
            )
            assert line == "info string invalid value for depth: 0", (line, seen)
            assert not fake_rej_readyok._search_active, seen
            assert fake_rej_readyok._expected_bestmoves == 0, seen
            # R26: внутренний барьер после position стоит в FIFO до
            # ошибки отклонённого go, поэтому awaiting снят барьером ещё
            # до потребления ошибки (раньше оставался до внешнего readyok).
            assert not fake_rej_readyok._awaiting_fresh_pv, seen
            assert fake_rej_readyok._internal_barrier_pending == 0, seen
            fake_rej_readyok.send("isready")
            line, seen = fake_rej_readyok.wait_line(
                lambda s: s == "readyok", 5.0, "fake readyok after rejected go"
            )
            assert line == "readyok", (line, seen)
            assert not fake_rej_readyok._stale_pv_suppressed, seen
            assert not fake_rej_readyok._awaiting_fresh_pv, (
                "readyok after rejected go must clear awaiting too",
                seen,
            )
            fake_rej_readyok.send("go badpv")
            try:
                fake_rej_readyok.wait_line(
                    bestmove_predicate, 5.0, "fake badpv after rejected+readyok"
                )
            except AssertionError as exc:
                assert "g1f3" in str(exc) and "h1g2" in str(exc), exc
            else:
                raise AssertionError(
                    "pv[0]/bestmove mismatch after rejected go + readyok was not caught"
                )
        finally:
            fake_rej_readyok.close()

        # R23 medium: уже завершившийся старый поиск (go old) успел
        # положить info/bestmove e2e4 в очередь, но они не потреблены;
        # затем валидная position подавляет (stale, expected=0), go
        # infinite переводит в awaiting, вторая position fen подавляет
        # снова (stale, expected=0), isready ставится после неё.
        # При потреблении очереди старый queued bestmove обязан
        # поглотиться, НЕ снимая stale и не трогая счётчик: иначе
        # backlog-info второго подавленного поиска воскреснет в PV и
        # ложно упадёт на shortcut bestmove h1g2. Matched readyok
        # (порядок > последней подавляющей, expected==0) снимает stale.
        fake_r23 = Engine(script)
        try:
            fake_r23.send("go old")
            fake_r23.send("position startpos")
            assert fake_r23._stale_pv_suppressed
            assert not fake_r23._awaiting_fresh_pv
            assert fake_r23._expected_bestmoves == 0
            assert fake_r23.current_search_pv is None
            fake_r23.send("go infinite")
            assert fake_r23._awaiting_fresh_pv
            assert fake_r23._expected_bestmoves == 1
            fake_r23.send("position fen 7k/8/8/8/8/8/8/K7 w - - 0 1")
            assert fake_r23._stale_pv_suppressed
            assert not fake_r23._awaiting_fresh_pv
            assert fake_r23._expected_bestmoves == 0
            assert fake_r23.current_search_pv is None
            fake_r23.send("isready")
            # R27: старый queued info/bestmove, backlog обоих подавлений
            # и info подавленного go infinite поглощаются ПРОЗРАЧНО до
            # своих sentinel: wait_line на readyok возвращает только его,
            # stale/awaiting/счётчик при этом не трогаются поглощением
            # (снимаются только потреблением барьеров).
            assert fake_r23._internal_barrier_pending == 2
            line, seen = fake_r23.wait_line(
                lambda s: s == "readyok", 5.0, "fake R23 readyok after suppressions"
            )
            assert line == "readyok", (line, seen)
            assert seen == ["readyok"], seen
            assert fake_r23.current_search_pv is None, seen
            assert not fake_r23._stale_pv_suppressed, (
                "internal barriers consumed before external readyok must clear stale",
                seen,
            )
            assert not fake_r23._awaiting_fresh_pv, seen
            assert fake_r23._expected_bestmoves == 0, seen
            assert fake_r23._internal_barrier_pending == 0, seen
            # Shortcut без info не падает ложно на старом PV.
            fake_r23.send("go movetime 0")
            line, seen = fake_r23.wait_line(
                bestmove_predicate, 5.0, "fake R23 shortcut bestmove h1g2"
            )
            assert line == "bestmove h1g2", (line, seen)
            # Строгая сверка восстановлена: mismatch ловится.
            fake_r23.send("go badpv")
            try:
                fake_r23.wait_line(
                    bestmove_predicate, 5.0, "fake R23 badpv mismatch"
                )
            except AssertionError as exc:
                assert "g1f3" in str(exc) and "h1g2" in str(exc), exc
            else:
                raise AssertionError("pv[0]/bestmove mismatch after R23 was not caught")
        finally:
            fake_r23.close()

        # R23 LOW / R26: внешний readyok при in-flight go. Внутренний
        # барьер после position стоит в FIFO ДО info нового go, поэтому
        # к внешнему readyok awaiting уже снят барьером, а info нового
        # поиска — доверенный свежий PV (поиск стартовал за барьером).
        # Внешний readyok сам при _expected_bestmoves > 0 ничего не
        # нормализует задним числом. Завершает поиск stop с совпадающим
        # bestmove, строгая сверка затем ловит badpv.
        fake_readyok_active = Engine(script)
        try:
            fake_readyok_active.send("go infinite")
            fake_readyok_active.wait_line(
                lambda s: s.startswith("info depth "),
                5.0,
                "fake info before readyok-active-go",
            )
            assert fake_readyok_active.current_search_pv == ["g1f3"]
            fake_readyok_active.send("position startpos")
            assert fake_readyok_active._stale_pv_suppressed
            fake_readyok_active.send("go infinite")
            assert fake_readyok_active._awaiting_fresh_pv
            assert fake_readyok_active._expected_bestmoves == 1
            fake_readyok_active.send("isready")
            line, seen = fake_readyok_active.wait_line(
                lambda s: s == "readyok", 5.0, "fake readyok during active go"
            )
            assert line == "readyok", (line, seen)
            # R26: awaiting снят внутренним барьером (не внешним readyok),
            # info go infinite за барьером — доверенный PV нового поиска.
            assert not fake_readyok_active._awaiting_fresh_pv, seen
            assert not fake_readyok_active._stale_pv_suppressed, seen
            assert fake_readyok_active._expected_bestmoves == 1, seen
            assert fake_readyok_active._search_active, seen
            assert fake_readyok_active._internal_barrier_pending == 0, seen
            assert fake_readyok_active.current_search_pv == ["g1f3"], seen
            fake_readyok_active.send("stop")
            line, seen = fake_readyok_active.wait_line(
                bestmove_predicate, 5.0, "fake stop bestmove after readyok-active-go"
            )
            assert line == "bestmove g1f3", (line, seen)
            assert not fake_readyok_active._awaiting_fresh_pv, seen
            assert not fake_readyok_active._stale_pv_suppressed, seen
            assert fake_readyok_active._expected_bestmoves == 0, seen
            fake_readyok_active.send("go badpv")
            try:
                fake_readyok_active.wait_line(
                    bestmove_predicate, 5.0, "fake badpv after readyok-active-go stop"
                )
            except AssertionError as exc:
                assert "g1f3" in str(exc) and "h1g2" in str(exc), exc
            else:
                raise AssertionError(
                    "pv[0]/bestmove mismatch after readyok-active-go was not caught"
                )
        finally:
            fake_readyok_active.close()

        # R24 medium: queued bestmove уже завершившегося поиска (go old:
        # info/bestmove e2e4 лежат в очереди непотреблёнными) поглощается
        # и в фазе _awaiting_fresh_pv. До фикса generic-ветка принимала
        # его за bestmove нового go infinite: декрементила
        # _expected_bestmoves в 0 и снимала awaiting, следующая валидная
        # position классифицировалась idle (без stale), backlog-info
        # поиска2 принимался за доверенный PV, и shortcut go movetime 0
        # ложно падал bestmove h1g2 != pv[0] e2e4/g1f3.
        fake_r24 = Engine(script)
        try:
            fake_r24.send("go old")
            line, seen_oldinfo = fake_r24.wait_line(
                lambda s: s.startswith("info depth "),
                5.0,
                "fake R24 old info e2e4",
            )
            assert line == "info depth 1 score cp 0 nodes 0 time 0 pv e2e4", (
                line,
                seen_oldinfo,
            )
            assert fake_r24.current_search_pv == ["e2e4"], seen_oldinfo
            # R26: ждать reader-поток не нужно — старый bestmove стоит в
            # FIFO до внутреннего барьера position независимо от того,
            # успел ли reader поставить его в очередь к моменту send().
            fake_r24.send("position startpos")
            assert fake_r24._stale_pv_suppressed
            assert not fake_r24._awaiting_fresh_pv
            assert fake_r24._expected_bestmoves == 0
            assert fake_r24.current_search_pv is None
            assert fake_r24._internal_barrier_pending == 1, (
                "internal barrier pending after first suppression",
            )
            fake_r24.send("go infinite")
            assert fake_r24._awaiting_fresh_pv
            assert fake_r24._expected_bestmoves == 1
            assert fake_r24._search_active
            # R27: старый queued bestmove в awaiting-фазе поглощается
            # прозрачно и юнитно видим: _check возвращает True, а
            # awaiting/expected/search_active/PV не тронуты. Реальный
            # queued bestmove поглотится так же при потреблении очереди
            # ниже (wait_line его больше не возвращает).
            assert fake_r24._check_info_depth_line("bestmove e2e4") is True
            assert fake_r24._check_info_depth_line(
                "info depth 1 score cp 0 nodes 0 time 0 pv e2e4"
            ) is True
            assert fake_r24._internal_barrier_pending == 1
            assert fake_r24._awaiting_fresh_pv, (
                "old queued bestmove in awaiting must not clear awaiting"
            )
            assert not fake_r24._stale_pv_suppressed
            assert fake_r24._expected_bestmoves == 1
            assert fake_r24._search_active
            assert fake_r24.current_search_pv is None
            # Второе подавление активного поиска2 — уже не idle.
            fake_r24.send("position fen 7k/8/8/8/8/8/8/K7 w - - 0 1")
            assert fake_r24._stale_pv_suppressed
            assert not fake_r24._awaiting_fresh_pv
            assert fake_r24._expected_bestmoves == 0
            assert fake_r24.current_search_pv is None
            fake_r24.send("isready")
            line, seen = fake_r24.wait_line(
                lambda s: s == "readyok", 5.0, "fake R24 readyok after suppressions"
            )
            assert line == "readyok", (line, seen)
            # R27: старый queued bestmove + backlog position1 + info
            # go infinite + backlog position2 поглощены прозрачно:
            # в seen ничего из них нет, PV не воскресает.
            assert seen == ["readyok"], seen
            assert fake_r24.current_search_pv is None, seen
            assert not fake_r24._stale_pv_suppressed, seen
            assert not fake_r24._awaiting_fresh_pv, seen
            assert fake_r24._expected_bestmoves == 0, seen
            assert fake_r24._internal_barrier_pending == 0, seen
            # Shortcut без info не падает ложно на backlog-PV.
            fake_r24.send("go movetime 0")
            line, seen = fake_r24.wait_line(
                bestmove_predicate, 5.0, "fake R24 shortcut bestmove h1g2"
            )
            assert line == "bestmove h1g2", (line, seen)
            # Строгая сверка восстановлена: mismatch ловится.
            fake_r24.send("go badpv")
            try:
                fake_r24.wait_line(
                    bestmove_predicate, 5.0, "fake R24 badpv mismatch"
                )
            except AssertionError as exc:
                assert "g1f3" in str(exc) and "h1g2" in str(exc), exc
            else:
                raise AssertionError(
                    "pv[0]/bestmove mismatch after R24 was not caught"
                )
        finally:
            fake_r24.close()

        # R25a: движок эмитит старый bestmove уже ПОСЛЕ получения
        # подавляющей position (go raceposition ставит фейку флаг;
        # position печатает backlog info + bestmove e2e4 старого
        # поиска). R26: внутренний барьер после position стоит в FIFO
        # между backlog и go normal: старый bestmove потребляется при
        # ненулевом pending (awaiting/expected не трогаются), затем
        # sentinel снимает awaiting, а настоящий bestmove go normal
        # проверяется generic-веткой строго; go badpv ловится.
        fake_r25a = Engine(script)
        try:
            fake_r25a.send("go raceposition")
            fake_r25a.wait_line(
                lambda s: s.startswith("info depth "), 5.0, "fake R25a old info"
            )
            assert fake_r25a.current_search_pv == ["g1f3"]
            assert fake_r25a._expected_bestmoves == 1
            fake_r25a.send("position startpos")
            assert fake_r25a._stale_pv_suppressed
            assert fake_r25a._expected_bestmoves == 0
            assert fake_r25a._internal_barrier_pending == 1
            fake_r25a.send("go normal")
            assert fake_r25a._awaiting_fresh_pv
            assert fake_r25a._expected_bestmoves == 1
            # R27: одиночный wait_line(bestmove) поглощает старый
            # backlog+bestmove прозрачно (их нет в seen, stash пуст) и
            # возвращает настоящий bestmove go normal; awaiting снят
            # потреблением sentinel на пути к нему.
            line, seen = fake_r25a.wait_line(
                bestmove_predicate, 5.0, "fake R25a fresh bestmove (old absorbed)"
            )
            assert line == "bestmove h1g2", (line, seen)
            assert seen == [
                "info depth 1 score cp 0 nodes 0 time 0 pv h1g2",
                "bestmove h1g2",
            ], seen
            assert not fake_r25a.unexpected_bestmoves, seen
            assert fake_r25a._internal_barrier_pending == 0, seen
            assert fake_r25a.current_search_pv is None, seen
            assert not fake_r25a._awaiting_fresh_pv, seen
            assert fake_r25a._expected_bestmoves == 0, seen
            fake_r25a.send("isready")
            fake_r25a.wait_line(lambda s: s == "readyok", 5.0, "fake R25a readyok")
            fake_r25a.send("go badpv")
            try:
                fake_r25a.wait_line(
                    bestmove_predicate, 5.0, "fake R25a badpv mismatch"
                )
            except AssertionError as exc:
                assert "g1f3" in str(exc) and "h1g2" in str(exc), exc
            else:
                raise AssertionError("pv[0]/bestmove mismatch after R25a was not caught")
        finally:
            fake_r25a.close()

        # R25b: pipe-гонка — старый bestmove ещё лежит в pipe/очереди,
        # когда send(position) и send(go) уже выполнены (фейк эмитит его
        # на position до барьерного readyok, как настоящий движок;
        # детерминированно, без sleep). Внутренний барьер обязан
        # поглотить его в awaiting так же, как R25a, а не принять за
        # bestmove нового поиска.
        fake_r25b = Engine(script)
        try:
            fake_r25b.send("go racelate")
            fake_r25b.wait_line(
                lambda s: s.startswith("info depth "), 5.0, "fake R25b old info"
            )
            assert fake_r25b._expected_bestmoves == 1
            fake_r25b.send("position startpos")
            assert fake_r25b._stale_pv_suppressed
            assert fake_r25b._internal_barrier_pending == 1
            fake_r25b.send("go movetime 0")
            assert fake_r25b._awaiting_fresh_pv
            assert fake_r25b._expected_bestmoves == 1
            # R27: одиночный wait_line(bestmove) возвращает bestmove
            # НОВОГО shortcut-поиска; поздний старый bestmove поглощён
            # прозрачно, в seen/stash его нет.
            line, seen = fake_r25b.wait_line(
                bestmove_predicate, 5.0, "fake R25b fresh shortcut bestmove"
            )
            assert line == "bestmove h1g2", (line, seen)
            assert seen == ["bestmove h1g2"], seen
            assert not fake_r25b.unexpected_bestmoves, seen
            assert fake_r25b._internal_barrier_pending == 0, seen
            assert not fake_r25b._awaiting_fresh_pv, seen
            assert fake_r25b._expected_bestmoves == 0, seen
            fake_r25b.send("isready")
            fake_r25b.wait_line(lambda s: s == "readyok", 5.0, "fake R25b readyok")
            fake_r25b.send("go badpv")
            try:
                fake_r25b.wait_line(
                    bestmove_predicate, 5.0, "fake R25b badpv mismatch"
                )
            except AssertionError as exc:
                assert "g1f3" in str(exc) and "h1g2" in str(exc), exc
            else:
                raise AssertionError("pv[0]/bestmove mismatch after R25b was not caught")
        finally:
            fake_r25b.close()

        # R26 (MEDIUM diff): повторные go infinite -> position ->
        # position; go badpv БЕЗ isready. Старая бюджетная модель
        # поглощала первый bestmove нового поиска, expected тёк в 1 и
        # строгость никогда не возвращалась. Внутренний барьер между
        # подавляющими командами и go обязан возвращать строгость в
        # каждой итерации: mismatch pv g1f3 / bestmove h1g2 ловится 3
        # раза подряд без единого внешнего isready.
        fake_r26_repeat = Engine(script)
        try:
            for iteration in range(3):
                fake_r26_repeat.send("go infinite")
                fake_r26_repeat.wait_line(
                    lambda s: s.startswith("info depth "),
                    5.0,
                    f"fake R26 repeat info iteration {iteration}",
                )
                assert fake_r26_repeat.current_search_pv == ["g1f3"], iteration
                fake_r26_repeat.send("position startpos")
                fake_r26_repeat.send("position startpos")
                fake_r26_repeat.send("go badpv")
                try:
                    fake_r26_repeat.wait_line(
                        bestmove_predicate,
                        5.0,
                        f"fake R26 repeat badpv iteration {iteration}",
                    )
                except AssertionError as exc:
                    assert "g1f3" in str(exc) and "h1g2" in str(exc), (iteration, exc)
                else:
                    raise AssertionError(
                        f"R26 repeated suppression iteration {iteration}: "
                        "pv[0]/bestmove mismatch was not caught"
                    )
                assert fake_r26_repeat._internal_barrier_pending == 0, iteration
                assert fake_r26_repeat._expected_bestmoves == 0, iteration
                assert not fake_r26_repeat._awaiting_fresh_pv, iteration
                assert not fake_r26_repeat._stale_pv_suppressed, iteration
        finally:
            fake_r26_repeat.close()

        # R26 (MEDIUM UCI): go A -> suppress A -> go B infinite ->
        # старый bestmove A поглощён в awaiting -> внешний isready/
        # readyok при активном B -> position, подавляющая B ->
        # backlog B игнорируется внутренним барьером -> shortcut
        # go movetime 0 (bestmove h1g2) без ложного падения; следующий
        # go badpv mismatch ловится. Старая модель: external readyok
        # нормировал expected в 0 и снимал флаги, подавляющая B
        # считалась idle, backlog B загрязнял PV shortcut-поиска.
        fake_r26_uci = Engine(script)
        try:
            fake_r26_uci.send("go raceposition")
            fake_r26_uci.wait_line(
                lambda s: s.startswith("info depth "),
                5.0,
                "fake R26 UCI old info",
            )
            assert fake_r26_uci.current_search_pv == ["g1f3"]
            fake_r26_uci.send("position startpos")
            assert fake_r26_uci._internal_barrier_pending == 1
            assert fake_r26_uci._expected_bestmoves == 0
            fake_r26_uci.send("go infinite")
            assert fake_r26_uci._awaiting_fresh_pv
            assert fake_r26_uci._expected_bestmoves == 1
            fake_r26_uci.send("isready")
            # R27: старый bestmove A — перед барьером в FIFO: поглощён
            # прозрачно (нет в seen/stash); внешний readyok при активном
            # B возвращает только info B за барьером (доверенный PV).
            line, seen = fake_r26_uci.wait_line(
                lambda s: s == "readyok", 5.0, "fake R26 UCI external readyok during B"
            )
            assert line == "readyok", (line, seen)
            assert not fake_r26_uci._awaiting_fresh_pv, seen
            assert fake_r26_uci._internal_barrier_pending == 0, seen
            assert fake_r26_uci._expected_bestmoves == 1, seen
            assert fake_r26_uci._search_active, seen
            assert fake_r26_uci.current_search_pv == ["g1f3"], seen
            # Подавляющая B — активная (expected==1): внутренний барьер.
            fake_r26_uci.send("position startpos")
            assert fake_r26_uci._stale_pv_suppressed
            assert fake_r26_uci._internal_barrier_pending == 1
            assert fake_r26_uci._expected_bestmoves == 0
            assert fake_r26_uci.current_search_pv is None
            fake_r26_uci.send("go movetime 0")
            assert fake_r26_uci._awaiting_fresh_pv
            line, seen = fake_r26_uci.wait_line(
                bestmove_predicate, 5.0, "fake R26 UCI shortcut after suppressing B"
            )
            assert line == "bestmove h1g2", (line, seen)
            # R27: backlog B поглощён прозрачно.
            assert seen == ["bestmove h1g2"], seen
            assert not fake_r26_uci._awaiting_fresh_pv, seen
            assert fake_r26_uci._internal_barrier_pending == 0, seen
            assert fake_r26_uci._expected_bestmoves == 0, seen
            fake_r26_uci.send("go badpv")
            try:
                fake_r26_uci.wait_line(
                    bestmove_predicate, 5.0, "fake R26 UCI badpv mismatch"
                )
            except AssertionError as exc:
                assert "g1f3" in str(exc) and "h1g2" in str(exc), exc
            else:
                raise AssertionError("pv[0]/bestmove mismatch after R26 UCI was not caught")
        finally:
            fake_r26_uci.close()

        # R27 (MEDIUM): поглощение прозрачно для ВСЕХ потребителей.
        # Конечный/гонка-поиск уже положил info+bestmove старого поиска
        # в очередь (go old: до position; go raceposition: на position),
        # активная position ставит внутренний барьер. Каждый потребитель
        # первым встречным обязан поглотить старое молча: без seen/stash,
        # без predicate, без unexpected/duplicate и без assert_quiet.
        # После барьера новый поиск проверяется строго (badpv ловится).
        def assert_fake_badpv(f_engine: Engine, label: str) -> None:
            f_engine.send("go badpv")
            try:
                f_engine.wait_line(
                    bestmove_predicate, 5.0, f"fake {label} badpv mismatch"
                )
            except AssertionError as exc:
                assert "g1f3" in str(exc) and "h1g2" in str(exc), (label, exc)
            else:
                raise AssertionError(
                    f"pv[0]/bestmove mismatch after {label} was not caught"
                )

        for consumer in (
            "wait_line_readyok",
            "expect_prefix",
            "assert_quiet",
            "collect_for",
            "assert_no_extra_bestmove",
        ):
            fake_r27c = Engine(script)
            try:
                fake_r27c.send("go raceposition")
                fake_r27c.wait_line(
                    lambda s: s.startswith("info depth "),
                    5.0,
                    f"fake R27 {consumer} old info",
                )
                assert fake_r27c.current_search_pv == ["g1f3"], consumer
                assert fake_r27c._expected_bestmoves == 1, consumer
                fake_r27c.send("position startpos")
                assert fake_r27c._internal_barrier_pending == 1, consumer
                assert fake_r27c._expected_bestmoves == 0, consumer
                if consumer == "wait_line_readyok":
                    fake_r27c.send("isready")
                    line, seen = fake_r27c.wait_line(
                        lambda s: s == "readyok", 5.0, "fake R27 wait_line readyok"
                    )
                    assert line == "readyok", (consumer, line, seen)
                    assert seen == ["readyok"], (consumer, seen)
                elif consumer == "expect_prefix":
                    fake_r27c.send("isready")
                    assert fake_r27c.expect_prefix("readyok", 5.0) == "readyok", consumer
                elif consumer == "assert_quiet":
                    fake_r27c.assert_quiet(0.5)
                elif consumer == "collect_for":
                    assert fake_r27c.collect_for(0.5) == [], consumer
                else:
                    fake_r27c.assert_no_extra_bestmove(0.5)
                # Старое поглощено: stash пуст, барьер потреблён, PV нет.
                assert not fake_r27c.unexpected_bestmoves, consumer
                assert fake_r27c._internal_barrier_pending == 0, consumer
                assert fake_r27c.current_search_pv is None, consumer
                assert fake_r27c._expected_bestmoves == 0, consumer
                assert not fake_r27c._stale_pv_suppressed, consumer
                assert not fake_r27c._awaiting_fresh_pv, consumer
                # Движок жив, внешний readyok работает, новый поиск строгий.
                fake_r27c.send("isready")
                assert fake_r27c.expect_prefix("readyok", 5.0) == "readyok", consumer
                fake_r27c.send("go movetime 0")
                line, seen = fake_r27c.wait_line(
                    bestmove_predicate, 5.0, f"fake R27 {consumer} new shortcut"
                )
                assert line == "bestmove h1g2", (consumer, line, seen)
                assert seen == ["bestmove h1g2"], (consumer, seen)
                assert_fake_badpv(fake_r27c, f"R27 consumer={consumer}")
            finally:
                fake_r27c.close()

        # R27: уже завершённый поиск (go old: info/bestmove в pipe ещё
        # до position) -> подавляющая position -> assert_quiet первым
        # потребителем: поглощает всё до sentinel, не падает.
        fake_r27q = Engine(script)
        try:
            fake_r27q.send("go old")
            fake_r27q.send("position startpos")
            assert fake_r27q._internal_barrier_pending == 1
            fake_r27q.assert_quiet(0.5)
            assert not fake_r27q.unexpected_bestmoves
            assert fake_r27q._internal_barrier_pending == 0
            assert fake_r27q.current_search_pv is None
            fake_r27q.send("go movetime 0")
            line, seen = fake_r27q.wait_line(
                bestmove_predicate, 5.0, "fake R27 queued-old shortcut"
            )
            assert line == "bestmove h1g2", (line, seen)
            assert_fake_badpv(fake_r27q, "R27 queued old")
        finally:
            fake_r27q.close()

        # R27 (явный сценарий задания): go race -> position (барьер
        # pending) -> go movetime 0 -> ОДИНОЧНЫЙ wait_line(bestmove)
        # возвращает bestmove НОВОГО поиска h1g2, а не старый e2e4.
        fake_r27race = Engine(script)
        try:
            fake_r27race.send("go race")
            fake_r27race.wait_line(
                lambda s: s.startswith("info depth "), 5.0, "fake R27 race old info"
            )
            assert fake_r27race._expected_bestmoves == 1
            fake_r27race.send("position startpos")
            assert fake_r27race._internal_barrier_pending == 1
            fake_r27race.send("go movetime 0")
            assert fake_r27race._awaiting_fresh_pv
            assert fake_r27race._expected_bestmoves == 1
            line, seen = fake_r27race.wait_line(
                bestmove_predicate, 5.0, "fake R27 race single wait_line bestmove"
            )
            assert line == "bestmove h1g2", (line, seen)
            assert seen == ["bestmove h1g2"], seen
            assert not fake_r27race.unexpected_bestmoves, seen
            assert fake_r27race._expected_bestmoves == 0, seen
            assert fake_r27race._internal_barrier_pending == 0, seen
            assert_fake_badpv(fake_r27race, "R27 race")
        finally:
            fake_r27race.close()

        # R27 (LOW): readyok без ожидания (очередь ожиданий пуста).
        # Фейк печатает readyok на go unsolicitedready без isready:
        # reader ставит _UNEXPECTED_READYOK, wait_line поднимает
        # протокольную ошибку вместо фантомного "readyok". После этого
        # подавление и строгий новый поиск работают как обычно:
        # лишний readyok внутренний sentinel не сдвигал.
        fake_r27u = Engine(script)
        try:
            fake_r27u.send("go unsolicitedready")
            fake_r27u.wait_line(
                lambda s: s.startswith("info depth "),
                5.0,
                "fake R27 unsolicited info",
            )
            try:
                fake_r27u.wait_line(
                    lambda s: s == "readyok", 5.0, "fake R27 unsolicited readyok"
                )
            except AssertionError as exc:
                assert "unexpected readyok" in str(exc), exc
            else:
                raise AssertionError("unsolicited readyok was accepted as readyok")
            fake_r27u.send("position startpos")
            assert fake_r27u._internal_barrier_pending == 1
            fake_r27u.send("go movetime 0")
            line, seen = fake_r27u.wait_line(
                bestmove_predicate, 5.0, "fake R27 unsolicited shortcut"
            )
            assert line == "bestmove h1g2", (line, seen)
            assert seen == ["bestmove h1g2"], seen
            assert_fake_badpv(fake_r27u, "R27 unsolicited readyok")
        finally:
            fake_r27u.close()

        # R27 (LOW): дубль readyok на idle isready. Первый readyok —
        # настоящий ответ, второй при пустой очереди ожиданий —
        # _UNEXPECTED_READYOK: второй wait_line поднимает ошибку, а не
        # возвращает фантомный readyok. После ошибки движок исправно
        # отвечает на новый isready (потерянного ожидания нет).
        fake_r27d = Engine(script)
        try:
            fake_r27d.send("dupreadyok")
            fake_r27d.send("isready")
            line, seen = fake_r27d.wait_line(
                lambda s: s == "readyok", 5.0, "fake R27 duplicate first readyok"
            )
            assert line == "readyok", (line, seen)
            try:
                fake_r27d.wait_line(
                    lambda s: s == "readyok", 5.0, "fake R27 duplicate second readyok"
                )
            except AssertionError as exc:
                assert "unexpected readyok" in str(exc), exc
            else:
                raise AssertionError("duplicate readyok was accepted as phantom readyok")
            fake_r27d.send("isready")
            assert fake_r27d.expect_prefix("readyok", 5.0) == "readyok"
        finally:
            fake_r27d.close()

        # R27 (LOW): дубль readyok при pipelined position\nisready на
        # активном поиске. Ожиданий два (internal+external), readyok
        # три: первый завершает внутренний барьер строго после backlog
        # (seen чист — sentinel не сдвинут дублем в этой раскладке),
        # второй удовлетворяет внешний wait как обычный "readyok"
        # (UCI не даёт ID, отличить второй от настоящего нельзя),
        # третий при пустой очереди — _UNEXPECTED_READYOK, и СЛЕДУЮЩИЙ
        # потребитель (assert_quiet) поднимает протокольную ошибку:
        # молчаливого ложного pass сценарий не даёт. UCI без ID не
        # позволяет строго сопоставить readyok с isready при pipelined
        # дублях — это принятое ограничение, закрытое обнаружением на
        # следующем потребителе и балансом sent/received в тексте ошибки.
        fake_r27p = Engine(script)
        try:
            fake_r27p.send("go dupreadyok")
            fake_r27p.wait_line(
                lambda s: s.startswith("info depth "),
                5.0,
                "fake R27 pipelined dup info",
            )
            assert fake_r27p._expected_bestmoves == 1
            fake_r27p.send("position startpos\nisready")
            assert fake_r27p._internal_barrier_pending == 1
            line, seen = fake_r27p.wait_line(
                lambda s: s == "readyok", 5.0, "fake R27 pipelined dup readyok"
            )
            assert line == "readyok", (line, seen)
            # Backlog поглощён до sentinel: дубль границу не сдвинул.
            assert seen == ["readyok"], seen
            assert fake_r27p._internal_barrier_pending == 0, seen
            assert fake_r27p.current_search_pv is None, seen
            try:
                fake_r27p.assert_quiet(2.0)
            except AssertionError as exc:
                assert "unexpected readyok" in str(exc), exc
            else:
                raise AssertionError("pipelined duplicate readyok passed silently")
            fake_r27p.send("isready")
            assert fake_r27p.expect_prefix("readyok", 5.0) == "readyok"
            fake_r27p.send("go movetime 0")
            line, seen = fake_r27p.wait_line(
                bestmove_predicate, 5.0, "fake R27 pipelined dup shortcut"
            )
            assert line == "bestmove h1g2", (line, seen)
            assert_fake_badpv(fake_r27p, "R27 pipelined duplicate readyok")
        finally:
            fake_r27p.close()

        # R27 (LOW): нормальный pipelined пара isready подряд — два
        # настоящих readyok, баланс точный, лишнего нет.
        fake_r27ok = Engine(script)
        try:
            fake_r27ok.send("isready\nisready")
            fake_r27ok.wait_line(
                lambda s: s == "readyok", 5.0, "fake R27 pipelined first readyok"
            )
            fake_r27ok.wait_line(
                lambda s: s == "readyok", 5.0, "fake R27 pipelined second readyok"
            )
            assert fake_r27ok._isready_sent == fake_r27ok._readyok_received, (
                fake_r27ok._isready_sent,
                fake_r27ok._readyok_received,
            )
            fake_r27ok.assert_quiet(0.05)
        finally:
            fake_r27ok.close()

        # R28 HIGH: мутант stop_search(true) — bestmove самой подавляющей
        # команды при незавершимом поиске не поглощается молча, а падает
        # явным AssertionError у любого потребителя. Для конечного поиска
        # то же поглощение сохранено сценариями R25a/R27 race выше.
        for go_cmd, suppress_cmd in (
            ("go mutant infinite", "position startpos"),
            ("go mutant infinite", "ucinewgame"),
            ("go mutant infinite", "perft 1"),
            ("go mutant infinite", "bench"),
            ("go mutant ponder", "position startpos"),
        ):
            fake_mutant = Engine(script)
            try:
                fake_mutant.send(go_cmd)
                fake_mutant.wait_line(
                    lambda s: s.startswith("info depth "),
                    5.0,
                    f"fake R28 mutant info {go_cmd!r}",
                )
                assert fake_mutant._expected_kinds, (go_cmd, suppress_cmd)
                fake_mutant.send(suppress_cmd)
                assert fake_mutant._internal_barrier_pending == 1, (
                    go_cmd,
                    suppress_cmd,
                )
                fake_mutant.send("isready")
                try:
                    fake_mutant.wait_line(
                        lambda s: s == "readyok",
                        5.0,
                        f"fake R28 mutant readyok after {suppress_cmd!r}",
                    )
                except AssertionError as exc:
                    assert "bestmove from non-terminating search" in str(exc), (
                        go_cmd,
                        suppress_cmd,
                        exc,
                    )
                    assert suppress_cmd.split()[0] in str(exc), (
                        go_cmd,
                        suppress_cmd,
                        exc,
                    )
                else:
                    raise AssertionError(
                        f"bestmove on suppress {suppress_cmd!r} of {go_cmd!r} "
                        "was absorbed silently (mutant not caught)"
                    )
            finally:
                fake_mutant.close()

        # R28 HIGH: тот же мутант на quit при infinite (барьера нет,
        # bestmove стоит после quit в stale-фазе): drain_queue падает.
        fake_mutant_quit = Engine(script)
        try:
            fake_mutant_quit.send("go mutant infinite")
            fake_mutant_quit.wait_line(
                lambda s: s.startswith("info depth "),
                5.0,
                "fake R28 mutant quit info",
            )
            fake_mutant_quit.send("quit")
            assert fake_mutant_quit._quit_non_natural
            assert fake_mutant_quit.wait_exit(5.0) == 0
            try:
                fake_mutant_quit.drain_queue()
            except AssertionError as exc:
                assert "bestmove from non-terminating search" in str(exc), exc
                assert "quit" in str(exc), exc
            else:
                raise AssertionError("bestmove on quit absorbed silently (mutant not caught)")
        finally:
            fake_mutant_quit.close()

        # R28 MEDIUM: expect_prefix("readyok") строгий. Мусор
        # readyokgarbage/readyok<space> настоящий readyok не подменяет
        # и ожидание в очереди не рассинхронизирует; настоящий приходит.
        assert _line_matches_prefix("readyok", "readyok")
        assert not _line_matches_prefix("readyokgarbage", "readyok")
        assert not _line_matches_prefix("readyok ", "readyok")
        assert not _line_matches_prefix("uciokx", "uciok")
        assert _line_matches_prefix("bestmove e2e4", "bestmove")
        assert _line_matches_prefix("id name Pike", "id name ")
        fake_garbage = Engine(script)
        try:
            fake_garbage.send("go garbagereadyok")
            fake_garbage.send("isready")
            assert fake_garbage.expect_prefix("readyok", 5.0) == "readyok"
            assert fake_garbage._isready_sent == fake_garbage._readyok_received, (
                fake_garbage._isready_sent,
                fake_garbage._readyok_received,
            )
            fake_garbage.send("go movetime 0")
            line, seen = fake_garbage.wait_line(
                bestmove_predicate, 5.0, "fake R28 garbage-readyok shortcut"
            )
            assert line == "bestmove h1g2", (line, seen)
        finally:
            fake_garbage.close()

        # R28 MEDIUM diff: старый go-rejection до барьера не отменяет
        # новый go после барьера. go rejected -> position (барьер) ->
        # go newsearch (info g1f3 за барьером): потребление старого
        # rejection и backlog-info до sentinel счётчик/активность
        # нового поиска не трогают, PV нового поиска доверенный; затем
        # подавляющая position классифицируется активной (барьер).
        fake_r28rej = Engine(script)
        try:
            fake_r28rej.send("go rejected")
            fake_r28rej.send("position startpos")
            assert fake_r28rej._internal_barrier_pending == 1
            fake_r28rej.send("go newsearch")
            assert fake_r28rej._expected_bestmoves == 1
            line, seen = fake_r28rej.wait_line(
                lambda s: s.startswith("info depth "),
                5.0,
                "fake R28 new search info after old rejection",
            )
            assert line == "info depth 1 score cp 0 nodes 0 time 0 pv g1f3", (line, seen)
            assert seen == [line], seen
            assert fake_r28rej._expected_bestmoves == 1, seen
            assert fake_r28rej._search_active, seen
            assert fake_r28rej._expected_kinds == collections.deque(["finite"]), seen
            assert fake_r28rej.current_search_pv == ["g1f3"], seen
            assert fake_r28rej._internal_barrier_pending == 0, seen
            fake_r28rej.send("position startpos")
            assert fake_r28rej._stale_pv_suppressed, (
                "suppress after old rejection must be active (barrier)"
            )
            assert fake_r28rej._internal_barrier_pending == 1, seen
            fake_r28rej.send("go movetime 0")
            line, seen = fake_r28rej.wait_line(
                bestmove_predicate, 5.0, "fake R28 shortcut after old rejection"
            )
            assert line == "bestmove h1g2", (line, seen)
            assert seen == ["bestmove h1g2"], seen
            # Юнит: rejection при pending поглощается без декремента.
            fake_r28rej.send("go infinite")
            fake_r28rej.send("position startpos")
            fake_r28rej.send("go movetime 0")
            assert fake_r28rej._expected_bestmoves == 1
            assert (
                fake_r28rej._check_info_depth_line(
                    "info string invalid value for depth: abc"
                )
                is True
            )
            assert fake_r28rej._expected_bestmoves == 1
            assert fake_r28rej._search_active
            line, seen = fake_r28rej.wait_line(
                bestmove_predicate, 5.0, "fake R28 drain after unit rejection"
            )
            assert line == "bestmove h1g2", (line, seen)
            assert_fake_badpv(fake_r28rej, "R28 old rejection")
        finally:
            fake_r28rej.close()

        # R28 LOW: старый info string mate not supported до барьера
        # поглощается прозрачно и не ломает следующее ожидание/strictness.
        fake_oldmate = Engine(script)
        try:
            fake_oldmate.send("go oldmate")
            fake_oldmate.wait_line(
                lambda s: s.startswith("info depth "),
                5.0,
                "fake R28 oldmate info",
            )
            assert fake_oldmate.current_search_pv == ["g1f3"]
            fake_oldmate.send("position startpos")
            assert fake_oldmate._internal_barrier_pending == 1
            fake_oldmate.send("go movetime 0")
            line, seen = fake_oldmate.wait_line(
                bestmove_predicate, 5.0, "fake R28 oldmate shortcut"
            )
            assert line == "bestmove h1g2", (line, seen)
            assert seen == ["bestmove h1g2"], seen
            assert not fake_oldmate.unexpected_bestmoves, seen
            assert_fake_badpv(fake_oldmate, "R28 old mate warning")
        finally:
            fake_oldmate.close()

        # R28 LOW: wrapper работает, даже когда путь интерпретатора
        # (symlink на sys.executable) и путь .py содержат пробелы.
        spaced_dir = os.path.join(tmp, "dir with space")
        os.mkdir(spaced_dir)
        spaced_py = os.path.join(spaced_dir, "fake engine.py")
        spaced_exe = os.path.join(spaced_dir, "python exe")
        # script сейчас — wrapper; исходный .py лежит рядом с тем же именем .py.
        py_source = os.path.join(tmp, "fake_engine.py")
        os.symlink(py_source, spaced_py)
        os.symlink(os.path.abspath(sys.executable), spaced_exe)
        spaced_wrapper = _make_sh_wrapper(
            os.path.join(spaced_dir, "fake wrapped"), spaced_exe, spaced_py
        )
        fake_spaced = Engine(spaced_wrapper)
        try:
            fake_spaced.send("isready")
            assert fake_spaced.expect_prefix("readyok", 5.0) == "readyok"
        finally:
            fake_spaced.close()


def assert_legal_ponder_reply(fen: str, line: str) -> None:
    """Если в bestmove есть ponder R, R обязан быть легален после хода best."""
    best, reply = parse_bestmove(line)
    if reply is None:
        return
    assert best != "0000", f"ponder on 0000: {line!r}"
    child = apply_legal_move_independent(fen, best)
    assert child is not None, f"illegal bestmove {best!r} in position {fen!r}: {line!r}"
    assert is_legal_move_independent(child, reply), (
        f"illegal ponder reply {reply!r} after {best!r} in {fen!r}: {line!r}"
    )


def assert_bestmove_move(line: str, expected_move: str) -> None:
    """bestmove с опциональным ponder имеет ожидаемый основной ход."""
    best, _ = parse_bestmove(line)
    assert best == expected_move, (line, expected_move)


def assert_legal_bestmove(engine: Engine, line: str) -> None:
    # Синтаксис проверяет assert_live_bestmove, легальность — независимый
    # Python-оракул по текущему FEN движка. Позицию движка не мутируем:
    # current_fen лишь печатает доску (d) и полностью потребляет вывод.
    assert_live_bestmove(line)
    move, _ = parse_bestmove(line)
    fen_line = current_fen(engine)
    assert fen_line.startswith("fen: "), fen_line
    fen = fen_line[len("fen: ") :]
    assert is_legal_move_independent(fen, move), (
        f"illegal bestmove {move!r} in position {fen!r}: {line!r}"
    )
    assert_legal_ponder_reply(fen, line)
    engine.assert_no_extra_bestmove(0.02)


STARTPOS_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
AFTER_E2E4_FEN = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1"


def run_ponder_until_hit(
    engine: Engine,
    cmd: str,
    *,
    expected_bestmove: str | None = None,
    mate_warning: bool = False,
    fen: str = STARTPOS_FEN,
) -> str:
    # go ponder до ponderhit/stop поиск НЕ запускает (поток ждёт, info
    # быть не должно) и bestmove не печатает; предупреждений
    # ponder/searchmoves при этом быть не должно.
    engine.send(cmd)
    if mate_warning:
        line, seen_warn = engine.wait_line(
            lambda s: s == "info string mate not supported",
            5.0,
            f"mate warning for {cmd!r}",
        )
        assert line == "info string mate not supported", (cmd, line)
        assert not any(s.startswith("bestmove ") for s in seen_warn), (cmd, seen_warn)
        assert not any(s.startswith("info depth ") for s in seen_warn), (cmd, seen_warn)
    window = engine.collect_for(0.3)
    assert not any(s.startswith("bestmove ") for s in window), (cmd, window)
    assert not any(s.startswith("info depth ") for s in window), (cmd, window)
    assert not any("ponder not supported" in s for s in window), (cmd, window)
    assert not any("searchmoves not supported" in s for s in window), (cmd, window)
    if not mate_warning:
        assert not any("mate not supported" in s for s in window), (cmd, window)
    engine.assert_no_extra_bestmove(0.02)
    engine.send("ponderhit")
    line, seen = engine.wait_line(
        bestmove_predicate, 5.0, f"bestmove after ponderhit {cmd!r}"
    )
    assert_pvs_legal_for_fen(fen, seen, f"ponder {cmd!r}")
    if mate_warning:
        assert_mate_warning_before_search_output(
            seen_warn, window + seen, f"ponder {cmd!r}"
        )
    if expected_bestmove is not None:
        assert_bestmove_move(line, expected_bestmove)
    assert_live_bestmove(line)
    engine.assert_no_extra_bestmove(0.02)
    return line


def measure_stop_latencies(
    engine: Engine,
    go_cmd: str,
    stop_cmd: str,
    warmup: int = 1,
    trials: int = 4,
) -> list[float]:
    # Замер stop/STOP: одиночный wall-clock замер от send до bestmove через
    # очередь reader-потока флейки под нагрузкой/ASan (планировщик может
    # задержать поток чтения >50 мс при исправном движке). Делаем прогрев +
    # trials замеров; вызывающий проверяет медиану <50 мс, а здесь каждый
    # отдельный отклик обязан быть <1000 мс (ловит зависание, не планировщик).
    # Активность поиска доказываем первой info depth, а не фиксированным sleep.
    latencies: list[float] = []
    for i in range(warmup + trials):
        engine.send("position startpos")
        engine.send(go_cmd)
        _, seen = engine.wait_line(
            lambda s: s.startswith("info depth "), 5.0, f"info for {go_cmd!r}"
        )
        assert_pvs_legal_for_fen(STARTPOS_FEN, seen, f"stop-latency info {go_cmd!r}")
        assert not any(s.startswith("bestmove ") for s in seen), seen
        # Короткая пауза: поиск уходит в следующую итерацию, stop ловим
        # уже не на завершении первой глубины. 50 мс x 10 проб = 0.5 с.
        time.sleep(0.05)
        # До stop bestmove быть не должно (в т.ч. stash из wait_line):
        # иначе замер засчитает уже лежащий в очереди bestmove. Окно
        # собираем явно (а не assert_no_extra_bestmove с отбрасыванием),
        # чтобы info-строки перед stop тоже проверял PV-оракул.
        pre_stop = engine.collect_for(0.03)
        assert not engine.unexpected_bestmoves, engine.unexpected_bestmoves
        assert not any(s.startswith("bestmove ") for s in pre_stop), pre_stop
        assert_pvs_legal_for_fen(
            STARTPOS_FEN, pre_stop, f"stop-latency pre-stop {go_cmd!r}"
        )
        # Замер начинаем только после проверки очереди выше.
        started = time.perf_counter()
        engine.send(stop_cmd)
        line, stop_seen = engine.wait_line(
            bestmove_predicate, 2.0, f"bestmove after {stop_cmd!r}"
        )
        assert_pvs_legal_for_fen(STARTPOS_FEN, stop_seen, f"stop-latency {stop_cmd!r}")
        latency_ms = (time.perf_counter() - started) * 1000.0
        assert_legal_bestmove(engine, line)
        assert latency_ms < 1000.0, (
            f"{stop_cmd} trial {i} too slow: {latency_ms:.1f} ms"
        )
        engine.assert_no_extra_bestmove(0.02)
        if i >= warmup:
            latencies.append(latency_ms)
    return latencies


def check_stop_latency(engine: Engine, go_cmd: str, stop_cmd: str) -> None:
    latencies = measure_stop_latencies(engine, go_cmd, stop_cmd)
    median_ms = statistics.median(latencies)
    print(
        f"{stop_cmd} latency: median {median_ms:.1f} ms, "
        f"best {min(latencies):.1f} ms, trials "
        f"{[round(x, 1) for x in latencies]} ms"
    )
    # METRICS требует stop <50 мс; проверяем медиану (устойчива к единичным
    # задержкам планировщика), каждый замер уже ограничен <1000 мс в helper.
    assert median_ms < 50.0, (
        f"{stop_cmd} median too slow: {median_ms:.1f} ms, trials={latencies!r}"
    )


def info_depths(lines: list[str]) -> list[int]:
    return [int(m.group(1)) for s in lines for m in [re.search(r"^info depth ([0-9]+)", s)] if m]


def info_nodes(lines: list[str]) -> list[int]:
    return [int(m.group(1)) for s in lines for m in [re.search(r" nodes ([0-9]+)", s)] if m]


def check_network_uci(binary: str) -> None:
    """EvalFile: загрузка фикстуры, ошибка с fallback и очистка через UCI."""
    fixture = Path(__file__).resolve().parent / "fixtures/network/tiny_b1_silu.pkbn"
    assert fixture.is_file(), fixture
    commands = (
        "uci\n"
        f"setoption name EvalFile value {fixture}\n"
        "isready\n"
        "setoption name EvalFile value /no/such/file.pkbn\n"
        "isready\n"
        "setoption name EvalFile value\n"
        "isready\n"
        "quit\n"
    )
    proc = subprocess.run(
        [binary],
        input=commands,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, (proc.returncode, proc.stderr)
    lines = proc.stdout.splitlines()
    assert any(
        line == "info string EvalFile loaded: B1 768->8->4->1 silu params=6193"
        for line in lines
    ), lines
    assert any(
        line.startswith("info string EvalFile load failed:")
        and line.endswith("(classical eval)")
        for line in lines
    ), lines
    assert "info string EvalFile cleared (classical eval)" in lines, lines
    assert lines.count("readyok") == 3, lines


def main() -> int:
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} /path/to/pike", file=sys.stderr)
        return 2

    check_legal_oracle_selftests()
    check_info_and_pv_selftests()
    check_engine_death_fails_fast()
    check_stale_pv_after_suppression_selftests()
    check_network_uci(sys.argv[1])
    engine = Engine(sys.argv[1])
    try:
        engine.send("uci")
        # ASan/Debug на CI медленно строит магические таблицы.
        name = engine.expect_prefix("id name ", 30.0)
        assert "Pike" in name, name
        _, uci_seen = engine.wait_line(lambda s: s == "uciok", 30.0, "uciok")
        assert any(
            s == "option name Hash type spin default 32 min 1 max 512" for s in uci_seen
        ), uci_seen
        assert any(
            s == "option name Move Overhead type spin default 30 min 0 max 5000"
            for s in uci_seen
        ), uci_seen
        assert any(
            s == "option name EvalFile type string default <empty>" for s in uci_seen
        ), uci_seen
        assert any(
            s == "option name Ponder type check default false" for s in uci_seen
        ), uci_seen
        assert any(
            s == "option name SyzygyPath type string default <empty>" for s in uci_seen
        ), uci_seen
        assert any(
            s == "option name SyzygyProbeDepth type spin default 1 min 1 max 100"
            for s in uci_seen
        ), uci_seen
        assert any(
            s == "option name Syzygy50MoveRule type check default true" for s in uci_seen
        ), uci_seen
        assert any(
            s == "option name SyzygyProbeLimit type spin default 7 min 0 max 7"
            for s in uci_seen
        ), uci_seen

        engine.send("isready")
        engine.expect_prefix("readyok", 10.0)

        # setoption Hash: валидное значение, затем строгий отказ на мусор.
        engine.send("setoption name Hash value 8")
        engine.send("isready")
        engine.expect_prefix("readyok", 10.0)
        # Hash 1/16/64 МБ: resize/clear через UCI без долгих поисков.
        for hash_mb in ("1", "16", "64"):
            engine.send(f"setoption name Hash value {hash_mb}")
            engine.send("isready")
            engine.expect_prefix("readyok", 10.0)
        for bad in ("0", "513", "64abc", "abc"):
            engine.send(f"setoption name Hash value {bad}")
            line, _ = engine.wait_line(
                lambda s: "invalid Hash value" in s, 2.0, "invalid Hash value message"
            )
            assert line == "info string invalid Hash value", line
        engine.send("ucinewgame")
        engine.send("isready")
        engine.expect_prefix("readyok", 10.0)

        # Перенос истории поиска между position/go и сброс на ucinewgame:
        # свежий state -> depth 4 startpos nodes 344; setoption Hash меняет
        # только TT (state сохраняется, затухает один раз) -> 316; после
        # ucinewgame (state и TT очищены) -> снова 344.
        def depth4_nodes() -> int:
            engine.send("position startpos")
            engine.send("go depth 4")
            line, seen = engine.wait_line(bestmove_predicate, 10.0, "bestmove depth 4 state")
            assert_legal_bestmove(engine, line)
            depth4 = [s for s in seen if s.startswith("info depth 4 ")]
            assert depth4, seen
            nodes = info_nodes([depth4[-1]])
            assert len(nodes) == 1, depth4[-1]
            engine.assert_no_extra_bestmove(0.02)
            return nodes[0]

        assert depth4_nodes() == 344
        engine.send("setoption name Hash value 8")
        engine.send("isready")
        engine.expect_prefix("readyok", 10.0)
        assert depth4_nodes() == 316
        engine.send("ucinewgame")
        engine.send("isready")
        engine.expect_prefix("readyok", 10.0)
        assert depth4_nodes() == 344

        # Move Overhead: UCI-опция 0..5000, валидация, сохранение через
        # ucinewgame и влияние на бюджет TM (но не на явный movetime).
        # 5000 при wtime=5000 и movestogo=1 даёт usable=0 -> soft=hard=0:
        # check_limits останавливает поиск до первой итерации, info depth нет
        # даже при depth 4. ucinewgame значение Move Overhead не сбрасывает.
        engine.send("setoption name Move Overhead value 5000")
        engine.send("ucinewgame")
        engine.send("isready")
        engine.expect_prefix("readyok", 10.0)
        engine.send("position startpos")
        engine.send("go wtime 5000 btime 5000 movestogo 1 depth 4")
        line, seen = engine.wait_line(bestmove_predicate, 5.0, "bestmove overhead 5000")
        assert_legal_bestmove(engine, line)
        assert not any(s.startswith("info depth ") for s in seen), (
            f"overhead 5000 не обнулил бюджет (или сбросился на ucinewgame): {seen!r}"
        )
        engine.assert_no_extra_bestmove(0.02)

        # 0: usable=5000, hard_cap=4025, depth 4 реально ищется и печатает
        # info depth 4.
        engine.send("setoption name Move Overhead value 0")
        engine.send("isready")
        engine.expect_prefix("readyok", 10.0)
        engine.send("position startpos")
        engine.send("go wtime 5000 btime 5000 movestogo 1 depth 4")
        line, seen = engine.wait_line(bestmove_predicate, 5.0, "bestmove overhead 0")
        assert_legal_bestmove(engine, line)
        assert info_depths(seen) and max(info_depths(seen)) == 4, seen
        engine.assert_no_extra_bestmove(0.02)

        # Невалидные значения отклоняются сообщением и не меняют текущее 0:
        # если бы 5001 применился, бюджет стал бы нулевым и info depth 4 не
        # было бы; -1/abc/64abc не должны приниматься молча.
        for bad in ("-1", "5001", "abc", "64abc"):
            engine.send(f"setoption name Move Overhead value {bad}")
            line, _ = engine.wait_line(
                lambda s: "invalid Move Overhead value" in s,
                2.0,
                "invalid Move Overhead value message",
            )
            assert line == "info string invalid Move Overhead value", line
        engine.send("position startpos")
        engine.send("go wtime 5000 btime 5000 movestogo 1 depth 4")
        line, seen = engine.wait_line(bestmove_predicate, 5.0, "bestmove after invalid overhead")
        assert_legal_bestmove(engine, line)
        assert info_depths(seen) and max(info_depths(seen)) == 4, seen
        engine.assert_no_extra_bestmove(0.02)

        # 100 при wtime=100, movestogo=1 -> usable=max(0, 100-100)=0 ->
        # нулевой бюджет без info depth (дефолтные 30 дали бы usable=70 и
        # ненулевой бюджет).
        engine.send("setoption name Move Overhead value 100")
        engine.send("isready")
        engine.expect_prefix("readyok", 10.0)
        engine.send("position startpos")
        engine.send("go wtime 100 btime 100 movestogo 1 depth 4")
        line, seen = engine.wait_line(bestmove_predicate, 5.0, "bestmove overhead 100")
        assert_legal_bestmove(engine, line)
        assert not any(s.startswith("info depth ") for s in seen), seen
        engine.assert_no_extra_bestmove(0.02)

        # Явный movetime не уменьшается на Move Overhead: при overhead 5000
        # go movetime 100 обязан идти до своего дедлайна (окно 80..1000 мс;
        # мутант, вычитающий overhead из movetime, вернулся бы мгновенно).
        engine.send("setoption name Move Overhead value 5000")
        engine.send("isready")
        engine.expect_prefix("readyok", 10.0)
        engine.send("position startpos")
        started = time.perf_counter()
        engine.send("go movetime 100")
        line, _ = engine.wait_line(bestmove_predicate, 3.0, "bestmove movetime with overhead")
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert_legal_bestmove(engine, line)
        assert 80.0 <= elapsed_ms < 1000.0, (
            f"go movetime 100 с Move Overhead 5000 вне окна 80..1000 мс: {elapsed_ms:.1f} ms"
        )
        engine.assert_no_extra_bestmove(0.02)

        # Вернуть дефолт для последующих TM-тестов.
        engine.send("setoption name Move Overhead value 30")
        engine.send("isready")
        engine.expect_prefix("readyok", 10.0)

        # Syzygy: опции, загрузка фикстур, TB-оценки, фильтрация/PV,
        # 50-ходовое правило, лимит, ucinewgame, пустой путь и валидация.
        fixture_dir = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "syzygy"
        assert fixture_dir.is_dir(), fixture_dir
        for bad_cmd, expected_msg in (
            ("setoption name SyzygyProbeDepth value 0",
             "info string invalid SyzygyProbeDepth value"),
            ("setoption name SyzygyProbeDepth value 101",
             "info string invalid SyzygyProbeDepth value"),
            ("setoption name SyzygyProbeDepth value abc",
             "info string invalid SyzygyProbeDepth value"),
            ("setoption name Syzygy50MoveRule value maybe",
             "info string invalid Syzygy50MoveRule value"),
            ("setoption name SyzygyProbeLimit value 8",
             "info string invalid SyzygyProbeLimit value"),
            ("setoption name SyzygyProbeLimit value -1",
             "info string invalid SyzygyProbeLimit value"),
            ("setoption name SyzygyPath",
             "info string invalid SyzygyPath value"),
        ):
            engine.send(bad_cmd)
            line, _ = engine.wait_line(
                lambda s, m=expected_msg: s == m, 2.0, expected_msg
            )
            assert line == expected_msg, (bad_cmd, line)

        # Многословный путь: несуществующий каталог с пробелами + фикстуры.
        engine.send(
            f"setoption name SyzygyPath value /no such syzygy dir:{fixture_dir}"
        )
        line, _ = engine.wait_line(
            lambda s: "Syzygy tables loaded" in s, 5.0, "Syzygy load message"
        )
        assert line == "info string Syzygy tables loaded: 7 WDL, 7 DTZ", line
        engine.send("isready")
        engine.expect_prefix("readyok", 10.0)

        def syzygy_go(
            fen: str, go_cmd: str, score_pattern: re.Pattern[str], label: str
        ) -> tuple[str, list[str]]:
            engine.send(f"position fen {fen}")
            engine.send(go_cmd)
            line, seen = engine.wait_line(bestmove_predicate, 10.0, label)
            assert_legal_bestmove(engine, line)
            infos = [s for s in seen if s.startswith("info depth ")]
            assert infos, (label, seen)
            for info_line in infos:
                validate_info_depth_line(info_line)
            last = infos[-1]
            assert score_pattern.search(last), (label, last)
            pv = validate_info_depth_line(last)
            best, _ = parse_bestmove(line)
            assert pv and pv[0] == best, (label, pv, best, last)
            assert_legal_pv(fen, pv, label)
            engine.assert_no_extra_bestmove(0.02)
            return line, pv

        kqk_win = "4k3/8/8/8/8/8/8/4KQ2 w - - 0 1"
        kqk_loss = "4k3/8/8/8/8/8/8/4KQ2 b - - 0 1"
        cp_tb_win = re.compile(r"\bscore cp 20000\b")
        cp_tb_loss = re.compile(r"\bscore cp -20000\b")
        cp_draw = re.compile(r"\bscore cp 0\b")

        line, pv = syzygy_go(kqk_win, "go depth 4", cp_tb_win, "syzygy KQvK win")
        assert len(pv) > 1, pv
        assert parse_bestmove(line)[0] == "f1f6", line
        syzygy_go(kqk_loss, "go depth 3", cp_tb_loss, "syzygy KQvK loss")
        _, draw_pv = syzygy_go(
            "4k3/8/8/8/8/8/8/4KB2 w - - 0 1",
            "go depth 2",
            cp_draw,
            "syzygy KBvK draw",
        )
        assert len(draw_pv) > 1, draw_pv
        syzygy_go(
            "4k3/8/8/8/8/8/1B6/4K2b w - - 0 1",
            "go depth 2",
            cp_draw,
            "syzygy KBvKB draw",
        )
        engine.send("position fen 7k/5Q2/6K1/8/8/8/8/8 b - - 0 1")
        engine.send("go depth 2")
        stale_line, stale_seen = engine.wait_line(
            bestmove_predicate, 5.0, "syzygy stalemate draw"
        )
        assert stale_line == "bestmove 0000", stale_line
        stale_infos = [s for s in stale_seen if s.startswith("info depth ")]
        assert stale_infos and cp_draw.search(stale_infos[-1]), stale_seen
        engine.assert_no_extra_bestmove(0.02)

        # 50-ходовое правило: при rule50=90 и включённом правиле — ничья,
        # при выключенном — TB-победа; ucinewgame сохраняет опции и таблицы.
        fen_rule50 = "4k3/8/8/8/8/8/8/4KQ2 w - - 90 1"
        syzygy_go(fen_rule50, "go depth 2", cp_draw, "syzygy rule50 draw")
        engine.send("setoption name Syzygy50MoveRule value false")
        engine.send("isready")
        engine.expect_prefix("readyok", 10.0)
        syzygy_go(fen_rule50, "go depth 2", cp_tb_win, "syzygy rule50 disabled")
        engine.send("ucinewgame")
        engine.send("isready")
        engine.expect_prefix("readyok", 10.0)
        syzygy_go(fen_rule50, "go depth 2", cp_tb_win, "syzygy ucinewgame keeps rule50")
        engine.send("setoption name Syzygy50MoveRule value true")
        engine.send("isready")
        engine.expect_prefix("readyok", 10.0)
        syzygy_go(kqk_win, "go depth 2", cp_tb_win, "syzygy ucinewgame keeps tables")

        # SyzygyProbeLimit=0 отключает таблицы (поведение как без TB).
        engine.send("setoption name SyzygyProbeLimit value 0")
        engine.send("isready")
        engine.expect_prefix("readyok", 10.0)
        engine.send(f"position fen {kqk_win}")
        engine.send("go depth 2")
        line, seen = engine.wait_line(bestmove_predicate, 5.0, "syzygy limit0")
        assert_legal_bestmove(engine, line)
        assert not any("score cp 20000" in s for s in seen), seen
        engine.assert_no_extra_bestmove(0.02)
        engine.send("setoption name SyzygyProbeLimit value 7")
        engine.send("isready")
        engine.expect_prefix("readyok", 10.0)
        syzygy_go(kqk_win, "go depth 2", cp_tb_win, "syzygy limit restored")

        # Валидный Syzygy-setoption во время активного поиска его глушит.
        engine.send("position startpos")
        engine.send("go infinite")
        time.sleep(0.1)
        engine.send("setoption name SyzygyProbeDepth value 2")
        engine.send("isready")
        engine.expect_prefix("readyok", 5.0)
        engine.assert_no_extra_bestmove(0.02)
        engine.send("setoption name SyzygyProbeDepth value 1")
        engine.send("isready")
        engine.expect_prefix("readyok", 10.0)

        # Пустой SyzygyPath отключает таблицы.
        engine.send("setoption name SyzygyPath value")
        line, _ = engine.wait_line(
            lambda s: "Syzygy tables loaded" in s, 5.0, "Syzygy clear message"
        )
        assert line == "info string Syzygy tables loaded: 0 WDL, 0 DTZ", line
        engine.send("isready")
        engine.expect_prefix("readyok", 10.0)
        engine.send(f"position fen {kqk_win}")
        engine.send("go depth 2")
        line, seen = engine.wait_line(bestmove_predicate, 5.0, "syzygy cleared")
        assert_legal_bestmove(engine, line)
        assert not any("score cp 20000" in s for s in seen), seen
        engine.assert_no_extra_bestmove(0.02)

        # setoption/ucinewgame во время go infinite не должны гоняться с TT:
        # поток поиска обязан остановиться до изменения таблицы.
        engine.send("position startpos")
        engine.send("go infinite")
        time.sleep(0.15)
        engine.send("setoption name Hash value 4")
        engine.send("isready")
        engine.expect_prefix("readyok", 10.0)
        engine.assert_no_extra_bestmove(0.02)
        engine.send("position startpos")
        engine.send("go depth 3")
        line, _ = engine.wait_line(bestmove_predicate, 5.0, "bestmove after setoption during infinite")
        assert_legal_bestmove(engine, line)
        engine.assert_no_extra_bestmove()

        engine.send("position startpos")
        engine.send("go infinite")
        time.sleep(0.15)
        engine.send("ucinewgame")
        engine.send("isready")
        engine.expect_prefix("readyok", 10.0)
        engine.assert_no_extra_bestmove(0.02)
        engine.send("position startpos")
        engine.send("go movetime 50")
        line, _ = engine.wait_line(bestmove_predicate, 5.0, "bestmove after ucinewgame during infinite")
        assert_legal_bestmove(engine, line)
        engine.assert_no_extra_bestmove()

        # U6: ошибочная position/perft не останавливает go infinite и не меняет pos_.
        engine.send("position startpos")
        engine.send("go infinite")
        time.sleep(0.15)
        engine.send("position startpos moves e2e5")
        line, _ = engine.wait_line(lambda s: "illegal move" in s, 2.0, "illegal move during infinite")
        assert "e2e5" in line, line
        engine.assert_no_extra_bestmove(0.02)
        engine.send("position fen bad")
        line, _ = engine.wait_line(lambda s: "invalid fen" in s, 2.0, "bad fen during infinite")
        assert line == "info string invalid fen", line
        engine.assert_no_extra_bestmove(0.02)
        engine.send("position fen 8/8/8/8/8/8/8/8 w - - 0 1")
        line, _ = engine.wait_line(lambda s: "invalid fen" in s, 2.0, "empty fen during infinite")
        assert line == "info string invalid fen", line
        engine.assert_no_extra_bestmove(0.02)
        engine.send("perft 7")
        engine.wait_line(lambda s: "must be 1..6" in s, 2.0, "perft 7 rejected during infinite")
        engine.assert_no_extra_bestmove(0.02)
        engine.send("perft 1 extra")
        engine.wait_line(lambda s: "unexpected token" in s, 2.0, "perft extra rejected")
        engine.assert_no_extra_bestmove(0.02)
        assert current_fen(engine) == (
            "fen: rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
        )
        engine.assert_no_extra_bestmove(0.02)
        engine.send("stop")
        line, _ = engine.wait_line(bestmove_predicate, 2.0, "bestmove after rejected commands")
        assert_legal_bestmove(engine, line)
        engine.assert_no_extra_bestmove(0.02)

        # Валидные position/perft по-прежнему останавливают поиск без bestmove.
        engine.send("position startpos")
        engine.send("go infinite")
        time.sleep(0.15)
        engine.send("position startpos moves e2e4")
        engine.send("isready")
        engine.expect_prefix("readyok", 5.0)
        engine.assert_no_extra_bestmove(0.02)
        assert current_fen(engine) == (
            "fen: rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1"
        )
        engine.send("go infinite")
        time.sleep(0.15)
        engine.send("perft 1")
        # Ждём именно perft-строку по полному формату и точному числу узлов:
        # поисковая info из бэклога раньше матчалась подстрочным ожиданием
        # ложно, а настоящая perft-строка потом съедалась
        # assert_no_extra_bestmove. Поисковые info перед perft-строкой
        # wait_line игнорирует как обычно; значение nodes проверяем явно.
        line, _perft_seen = engine.wait_line(
            lambda s: match_perft(s, 1, 20), 5.0, "perft 1 during infinite"
        )
        assert match_perft(line, 1, 20), line
        engine.assert_no_extra_bestmove(0.02)

        # go nodes: лимит узлов в info не превышен.
        engine.send("position startpos")
        engine.send("go nodes 100")
        line, seen = engine.wait_line(bestmove_predicate, 5.0, "bestmove nodes 100")
        nodes_values = info_nodes(seen)
        assert nodes_values and max(nodes_values) <= 100, nodes_values
        assert_pvs_legal_for_fen(
            "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
            seen,
            "go nodes 100",
        )
        assert_legal_bestmove(engine, line)
        engine.assert_no_extra_bestmove(0.02)

        # T14: go depth 3 — максимальная глубина info <= 3; bench signature.
        engine.send("position startpos")
        engine.send("go depth 3")
        line, seen = engine.wait_line(bestmove_predicate, 5.0, "bestmove depth 3")
        depth_values = info_depths(seen)
        assert depth_values and max(depth_values) <= 3, depth_values
        assert_pvs_legal_for_fen(
            "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
            seen,
            "go depth 3",
        )
        assert_legal_bestmove(engine, line)
        engine.assert_no_extra_bestmove(0.02)

        bench_started = time.perf_counter()
        engine.send("bench")
        sig, _ = engine.wait_line(
            lambda s: s.startswith("Nodes searched : "), 45.0, "bench signature"
        )
        assert sig == "Nodes searched : 4900724", sig
        time_line, _ = engine.wait_line(
            lambda s: s.startswith("time_ms : "), 5.0, "bench time"
        )
        print(
            f"bench: {sig} ({time_line}, "
            f"{(time.perf_counter() - bench_started) * 1000:.1f} ms wall)"
        )
        engine.assert_no_extra_bestmove(0.02)

        engine.send("position startpos")
        engine.send("perft 3")
        line, _ = engine.wait_line(lambda s: match_perft(s, 3, 8902), 10.0, "perft 3")
        assert match_perft(line, 3, 8902), line
        print("perft:", line)

        engine.send("perft 7")
        engine.wait_line(lambda s: "must be 1..6" in s, 5.0, "perft depth limit")

        engine.send("position startpos moves e2e4 e7e5 g1f3")
        engine.send("go movetime 50")
        line, movetime_seen = engine.wait_line(bestmove_predicate, 2.0, "bestmove movetime")
        assert_pvs_legal_for_fen(
            "rnbqkbnr/pppp1ppp/8/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R b KQkq - 1 2",
            movetime_seen,
            "go movetime 50 after e2e4 e7e5 g1f3",
        )
        assert_legal_bestmove(engine, line)
        print("movetime:", line)
        engine.assert_no_extra_bestmove()

        # stop должен отвечать быстро, в том числе в режиме infinite
        # (METRICS: медиана <50 мс; одиночный замер флейки под нагрузкой).
        check_stop_latency(engine, "go infinite", "stop")

        # T5: ошибочные position не меняют позицию и не принимают плохой FEN/хвост.
        engine.send("position startpos moves e2e4 e7e5 g1f3")
        base_fen = current_fen(engine)
        assert base_fen == (
            "fen: rnbqkbnr/pppp1ppp/8/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R b KQkq - 1 2"
        ), base_fen
        for cmd, needle in [
            ("position startpos moves e2e5", "illegal move: e2e5"),
            ("position startpos moves e2e4x", "illegal move: e2e4x"),
            ("position startpos moves e2e4q", "illegal move: e2e4q"),
            ("position fen bad", "invalid fen"),
            ("position fen 8/8/8/8/8/8/8/8 w - - 0 1", "invalid fen"),
            (
                "position fen r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/"
                "PPPBBPPP/R3K2R w KQkq - 0 1 extra",
                "invalid fen",
            ),
            ("position startpos moves e2e4 extra", "illegal move: extra"),
            ("position startpos extra", "unexpected token after startpos: extra"),
        ]:
            engine.send(cmd)
            line, _ = engine.wait_line(
                lambda s: s.startswith("info string "), 2.0, f"position error for {cmd!r}"
            )
            assert needle in line, (cmd, line)
            if needle == "invalid fen":
                assert line == "info string invalid fen", line
            fen_after = current_fen(engine)
            assert fen_after == base_fen, (cmd, fen_after, base_fen)

        # Валидная position startpos moves ... всё ещё работает.
        engine.send("position startpos moves e2e4")
        assert current_fen(engine) == (
            "fen: rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1"
        )
        engine.send("perft 1")
        line, _ = engine.wait_line(lambda s: match_perft(s, 1, 20), 5.0, "perft 1 after valid move")
        assert match_perft(line, 1, 20), line

        # В мате/пате движок обязан отдать bestmove 0000.
        engine.send("position fen 7k/6Q1/6K1/8/8/8/8/8 b - - 0 1")
        engine.send("go movetime 1")
        line, _ = engine.wait_line(bestmove_predicate, 2.0, "bestmove in terminal position")
        assert line == "bestmove 0000", line
        engine.assert_no_extra_bestmove()

        # В уже заматованной позиции info не должен печатать mate 0:
        # конвенция |mate| >= 1 (здесь mate -1), bestmove 0000.
        engine.send("position fen 7k/6Q1/6K1/8/8/8/8/8 b - - 0 1")
        engine.send("go depth 1")
        line, seen = engine.wait_line(
            bestmove_predicate, 2.0, "bestmove 0000 in mated position depth 1"
        )
        assert line == "bestmove 0000", (line, seen)
        mate_values = [
            int(m.group(1))
            for s in seen
            for m in [re.search(r"\bmate (-?[0-9]+)\b", s)]
            if m
        ]
        assert mate_values and all(v == -1 for v in mate_values), seen
        # PV здесь пуст (ходов нет) — пустой pv допустим валидатором.
        assert_pvs_legal_for_fen(
            "7k/6Q1/6K1/8/8/8/8/8 b - - 0 1", seen, "mated position depth 1"
        )
        engine.assert_no_extra_bestmove()

        # Регрессия flood в терминальной позиции: go infinite в мате не
        # должен порождать поток info depth (было 64 строки); до stop нет
        # bestmove, после stop — единственный bestmove 0000 без лишнего вывода.
        engine.send("position fen 7k/6Q1/6K1/8/8/8/8/8 b - - 0 1")
        engine.send("go infinite")
        window = engine.collect_for(0.2)
        assert not any(s.startswith("bestmove ") for s in window), window
        assert not engine.unexpected_bestmoves, engine.unexpected_bestmoves
        info_lines = [s for s in window if s.startswith("info depth ")]
        assert len(info_lines) <= 1, window
        engine.send("stop")
        line, stop_seen = engine.wait_line(
            bestmove_predicate, 2.0, "bestmove 0000 after terminal infinite stop"
        )
        assert line == "bestmove 0000", line
        total_info = info_lines + [s for s in stop_seen if s.startswith("info depth ")]
        assert len(total_info) <= 1, window + stop_seen
        assert all(
            s.startswith("info depth ") or s.startswith("bestmove ")
            for s in window + stop_seen
        ), window + stop_seen
        engine.assert_no_extra_bestmove(0.02)
        engine.assert_quiet(0.05)
        engine.send("position startpos")

        # go infinite не должен присылать bestmove до stop, даже если мат найден.
        engine.send("position fen 7k/8/6K1/8/8/8/8/1Q6 w - - 0 1")
        engine.send("go infinite")
        time.sleep(0.2)
        engine.assert_no_extra_bestmove(0.1)
        engine.send("stop")
        line, mate_seen = engine.wait_line(bestmove_predicate, 2.0, "bestmove after infinite mate")
        assert_pvs_legal_for_fen(
            "7k/8/6K1/8/8/8/8/1Q6 w - - 0 1", mate_seen, "go infinite mate"
        )
        assert_bestmove_move(line, "b1b8")
        engine.assert_no_extra_bestmove()

        # Mate в 1 на глубине 1: числовое значение mate обязано быть
        # ровно 1 (regex не трогает cp-строки, их здесь нет).
        engine.send("position fen 7k/8/6K1/8/8/8/8/1Q6 w - - 0 1")
        engine.send("go depth 1")
        line, mate1_seen = engine.wait_line(
            bestmove_predicate, 2.0, "bestmove mate in 1 depth 1"
        )
        assert_bestmove_move(line, "b1b8")
        mate1_values = [
            int(m.group(1))
            for s in mate1_seen
            for m in [re.search(r"\bmate (-?[0-9]+)\b", s)]
            if m
        ]
        assert mate1_values == [1], mate1_seen
        assert_pvs_legal_for_fen(
            "7k/8/6K1/8/8/8/8/1Q6 w - - 0 1", mate1_seen, "mate in 1 depth 1"
        )
        engine.assert_no_extra_bestmove()

        # 14-й цикл: shortcut единственного хода вживую (item 7) и
        # подавление его info при ponder + подавляющей команде (item 3).
        # Позиция с ровно одним легальным ходом h1g2: проверяем оракулом
        # перебором всех UCI-ходов-кандидатов.
        single_fen = "7k/8/8/8/8/8/6q1/7K w - - 0 1"
        single_legal = []
        for _ff in "abcdefgh":
            for _fr in "12345678":
                for _tf in "abcdefgh":
                    for _tr in "12345678":
                        for _promo in ("", "q"):
                            _cand = f"{_ff}{_fr}{_tf}{_tr}{_promo}"
                            if is_legal_move_independent(single_fen, _cand):
                                single_legal.append(_cand)
        assert single_legal == ["h1g2"], single_legal

        # Обычный go movetime 1000: одиночный ход считается честно на
        # depth 1 (nodes > 0) и bestmove отдаётся быстро, без углубления.
        # Kxg2 оставляет K vs K, поэтому score cp 0 здесь настоящий.
        engine.send(f"position fen {single_fen}")
        started = time.perf_counter()
        engine.send("go movetime 1000")
        line, single_seen = engine.wait_line(
            bestmove_predicate, 2.0, "bestmove single-move depth 1"
        )
        single_elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert_bestmove_move(line, "h1g2")
        assert single_elapsed_ms < 1000.0, (
            f"single-move search too slow: {single_elapsed_ms:.1f} ms"
        )
        single_infos = [s for s in single_seen if s.startswith("info depth ")]
        assert len(single_infos) == 1, single_seen
        assert "score cp 0" in single_infos[0], single_infos
        assert "nodes 0" not in single_infos[0], single_infos
        assert validate_info_depth_line(single_infos[0]) == ["h1g2"], single_infos
        assert_pvs_legal_for_fen(single_fen, single_seen, "single move depth 1")
        assert_legal_bestmove(engine, line)
        engine.assert_no_extra_bestmove(0.02)

        # Одиночный ход, ставящий мат (через searchmoves): оценка — mate 1,
        # а не выдуманный cp 0; глубина ограничена одной итерацией.
        mate_single_fen = "7k/8/6K1/8/8/8/8/1Q6 w - - 0 1"
        engine.send(f"position fen {mate_single_fen}")
        engine.send("go searchmoves b1b8 depth 4")
        line, mate_single_seen = engine.wait_line(
            bestmove_predicate, 2.0, "bestmove single-move mate"
        )
        assert_bestmove_move(line, "b1b8")
        mate_single_infos = [
            s for s in mate_single_seen if s.startswith("info depth ")
        ]
        assert len(mate_single_infos) == 1, mate_single_seen
        assert "depth 1 score mate 1" in mate_single_infos[0], mate_single_infos
        assert "nodes 0" not in mate_single_infos[0], mate_single_infos
        assert validate_info_depth_line(mate_single_infos[0]) == ["b1b8"], (
            mate_single_infos
        )
        assert_pvs_legal_for_fen(
            mate_single_fen, mate_single_seen, "single-move mate depth 1"
        )
        engine.assert_no_extra_bestmove(0.02)

        # Shortcut при истёкшем дедлайне: go movetime 0 на одноходовой
        # позиции обязан отдать bestmove h1g2 без единой info depth
        # (мутант «только внешний stop» в shortcut напечатал бы info).
        engine.send(f"position fen {single_fen}")
        engine.send("go movetime 0")
        line, deadline_seen = engine.wait_line(
            bestmove_predicate, 2.0, "bestmove single shortcut movetime 0"
        )
        assert_bestmove_move(line, "h1g2")
        assert not any(s.startswith("info depth ") for s in deadline_seen), deadline_seen
        engine.assert_quiet(0.05)
        engine.assert_no_extra_bestmove(0.02)

        # Регрессия 18-го цикла: stale PV после подавленного поиска.
        # go infinite с потреблённой info (pv[0] = g1f3) глушится
        # position на одноходовую позицию, затем go movetime 0 отдаёт
        # shortcut-bestmove без info. Без сброса pv в send() на
        # подавляющей команде (и без подавления backlog info старого
        # поиска в _check_info_depth_line) здесь был ложный
        # AssertionError bestmove h1g2 != pv[0] g1f3. Backlog-info в
        # seen ниже — строки старого поиска до подавления, поэтому
        # оракул по single_fen к seen не применяем.
        engine.send("position startpos")
        engine.send("go infinite")
        first_info, infinite_seen = engine.wait_line(
            lambda s: s.startswith("info depth "), 5.0, "info for stale pv infinite"
        )
        stale_pv = validate_info_depth_line(first_info)
        assert stale_pv and stale_pv[0] != "h1g2", (first_info, stale_pv)
        assert_pvs_legal_for_fen(STARTPOS_FEN, infinite_seen, "stale pv infinite")
        engine.send(f"position fen {single_fen}")
        assert engine.current_search_pv is None, engine.current_search_pv
        engine.send("go movetime 0")
        line, stale_seen = engine.wait_line(
            bestmove_predicate, 2.0, "bestmove after stale pv suppression"
        )
        assert_bestmove_move(line, "h1g2")
        assert_legal_bestmove(engine, line)
        engine.assert_no_extra_bestmove(0.02)

        # ponderhit на той же позиции без подавления: info/bestmove есть.
        engine.send(f"position fen {single_fen}")
        line = run_ponder_until_hit(
            engine,
            "go ponder movetime 50",
            expected_bestmove="h1g2",
            fen=single_fen,
        )
        assert_legal_bestmove(engine, line)

        # Подавление ponder на позиции с одним ходом: до readyok/ответа
        # perft не должно быть info depth старой позиции и bestmove,
        # движок после каждого сценария жив и отвечает.
        for suppress_cmd in (
            "position startpos",
            "ucinewgame",
            "setoption name Hash value 4",
            "perft 1",
        ):
            engine.send(f"position fen {single_fen}")
            engine.send("go ponder movetime 50")
            window = engine.collect_for(0.3)
            assert not any(s.startswith("info depth ") for s in window), (
                suppress_cmd,
                window,
            )
            assert not any(s.startswith("bestmove ") for s in window), (
                suppress_cmd,
                window,
            )
            engine.send(suppress_cmd)
            engine.send("isready")
            _, suppressed_seen = engine.wait_line(
                lambda s: s == "readyok", 5.0, f"readyok after ponder suppressed by {suppress_cmd!r}"
            )
            assert not any(s.startswith("info depth ") for s in suppressed_seen), (
                suppress_cmd,
                suppressed_seen,
            )
            assert not any(s.startswith("bestmove ") for s in suppressed_seen), (
                suppress_cmd,
                suppressed_seen,
            )
            engine.assert_no_extra_bestmove(0.02)
            if suppress_cmd == "perft 1":
                # perft 1 на единственном ходе: ровно один узел-лист.
                assert any(match_perft(s, 1, 1) for s in suppressed_seen), suppressed_seen
        engine.send("setoption name Hash value 8")
        engine.send("isready")
        engine.expect_prefix("readyok", 5.0)
        engine.assert_no_extra_bestmove(0.02)

        # quit во время ponder на позиции с одним ходом: выход без
        # info depth и без bestmove.
        single_quit_engine = Engine(sys.argv[1])
        try:
            single_quit_engine.send("uci")
            single_quit_engine.expect_prefix("uciok", 30.0)
            single_quit_engine.send(f"position fen {single_fen}")
            single_quit_engine.send("go ponder movetime 50")
            window = single_quit_engine.collect_for(0.25)
            assert not any(s.startswith("info depth ") for s in window), window
            assert not any(s.startswith("bestmove ") for s in window), window
            single_quit_engine.send("quit")
            code = single_quit_engine.wait_exit(5.0)
            assert code == 0, f"single ponder quit exit code {code}"
            assert not single_quit_engine.stdout_thread.is_alive()
            assert not single_quit_engine.stderr_thread.is_alive()
            drained = single_quit_engine.drain_queue()
            assert not any(s.startswith("info depth ") for s in drained), drained
            assert not any(s.startswith("bestmove ") for s in drained), drained
            single_quit_engine.assert_no_extra_bestmove(0.05)
            assert not single_quit_engine.stderr_lines, single_quit_engine.stderr_lines
        finally:
            single_quit_engine.close()

        # Ponder: до ponderhit/stop поиск не запускается (info нет вообще),
        # после ponderhit идёт обычный поиск с лимитами от этого момента.
        engine.send("position startpos")
        line = run_ponder_until_hit(engine, "go ponder movetime 50")
        assert_legal_bestmove(engine, line)

        # R6: бюджет movetime считается от ponderhit, а не от go ponder.
        # До hit (0.4 с > movetime 200 мс) поиска/вывода нет вообще; после
        # hit движок реально ищет ~200 мс, поэтому bestmove не мгновенный.
        # Нижний порог 120 мс с запасом ниже 200 мс (дедлайн по стенным
        # часам, на ASan не укорачивается), но отсекает мутанта «дедлайн от
        # go ponder» (bestmove сразу после hit, <<120 мс); верхний 2000 мс
        # с запасом над ~200 мс под ASan/нагрузку.
        engine.send("position startpos")
        engine.send("go ponder movetime 200")
        window = engine.collect_for(0.4)
        assert not any(s.startswith("bestmove ") for s in window), window
        assert not any(s.startswith("info depth ") for s in window), window
        engine.assert_no_extra_bestmove(0.02)
        started = time.perf_counter()
        engine.send("ponderhit")
        line, ponder_seen = engine.wait_line(
            bestmove_predicate, 5.0, "bestmove after timed ponderhit"
        )
        assert_pvs_legal_for_fen(STARTPOS_FEN, ponder_seen, "ponder movetime 200")
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert_legal_bestmove(engine, line)
        assert 120.0 <= elapsed_ms < 2000.0, (
            f"ponder movetime 200 после ponderhit: {elapsed_ms:.1f} ms вне окна "
            f"[120, 2000) мс (бюджет мог посчитаться от go ponder)"
        )
        engine.assert_no_extra_bestmove(0.02)

        # R5: ponder+infinite с depth-лимитом после ponderhit завершается
        # по лимиту и печатает bestmove сразу, без stop (оба порядка слов).
        for cmd in ("go ponder infinite depth 1", "go infinite ponder depth 1"):
            engine.send("position startpos")
            engine.send(cmd)
            window = engine.collect_for(0.3)
            assert not any(s.startswith("bestmove ") for s in window), (cmd, window)
            assert not any(s.startswith("info depth ") for s in window), (cmd, window)
            assert not any("ponder not supported" in s for s in window), (cmd, window)
            engine.assert_no_extra_bestmove(0.02)
            started = time.perf_counter()
            engine.send("ponderhit")
            line, ponder_seen = engine.wait_line(
                bestmove_predicate, 2.0, f"bestmove after ponderhit {cmd!r} without stop"
            )
            assert_pvs_legal_for_fen(STARTPOS_FEN, ponder_seen, f"ponder {cmd!r}")
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            assert elapsed_ms < 2000.0, f"{cmd}: ponderhit bestmove too slow {elapsed_ms:.1f} ms"
            assert_legal_bestmove(engine, line)
            engine.assert_no_extra_bestmove(0.02)

        # 8-й цикл: go ponder infinite с явным временем после ponderhit
        # завершается по этому лимиту (movetime / TM по wtime-btime) и
        # печатает bestmove сразу, без stop; до hit ни info, ни bestmove.
        # R25 LOW: проверяем и НИЖНЮЮ границу после ponderhit: мутант,
        # якорящий дедлайн на момент go ponder (окно до hit 0.3 с >
        # бюджета), после hit отдавал бы bestmove почти мгновенно и
        # проходил только по верхней границе. Бюджеты (search стартует
        # после hit, дедлайн от старта поиска): movetime 50 — hard=50 мс,
        # поиск идёт до дедлайна, пол 25 мс (половина, стенoclock на
        # ASan не укорачивается); wtime/btime 100 по compute_time_budget:
        # usable=70, base=3, hard=min(max(9,20),56)=20, soft=20, новая
        # итерация не стартует после soft/2 — пол 8 мс ниже soft/2 с
        # запасом. Мгновенный мутантный возврат (истёкший дедлайн,
        # fallback без итераций) — единицы мс.
        for cmd, min_ms in (
            ("go ponder infinite movetime 50", 25.0),
            ("go ponder infinite wtime 100 btime 100", 8.0),
        ):
            engine.send("position startpos")
            engine.send(cmd)
            window = engine.collect_for(0.3)
            assert not any(s.startswith("bestmove ") for s in window), (cmd, window)
            assert not any(s.startswith("info depth ") for s in window), (cmd, window)
            engine.assert_no_extra_bestmove(0.02)
            started = time.perf_counter()
            engine.send("ponderhit")
            line, ponder_seen = engine.wait_line(
                bestmove_predicate, 2.0, f"bestmove after ponderhit {cmd!r} without stop"
            )
            assert_pvs_legal_for_fen(STARTPOS_FEN, ponder_seen, f"ponder timed {cmd!r}")
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            assert min_ms <= elapsed_ms < 2000.0, (
                f"{cmd}: ponderhit bestmove вне окна [{min_ms:.0f}, 2000) мс: "
                f"{elapsed_ms:.1f} ms (бюджет мог посчитаться от go ponder)"
            )
            assert_legal_bestmove(engine, line)
            engine.assert_no_extra_bestmove(0.02)

        # go infinite movetime 0: дедлайн уже истёк при старте поиска,
        # корректный движок не печатает ни одной info depth до stop
        # (мутант, игнорирующий movetime в infinite, начнёт итерации).
        engine.send("position startpos")
        engine.send("go infinite movetime 0")
        window = engine.collect_for(0.2)
        assert not any(s.startswith("info depth ") for s in window), window
        assert not any(s.startswith("bestmove ") for s in window), window
        assert_pvs_legal_for_fen(STARTPOS_FEN, window, "go infinite movetime 0 window")
        pre_stop = engine.collect_for(0.02)
        assert not engine.unexpected_bestmoves, engine.unexpected_bestmoves
        assert not any(s.startswith("info depth ") for s in pre_stop), pre_stop
        assert not any(s.startswith("bestmove ") for s in pre_stop), pre_stop
        assert_pvs_legal_for_fen(
            STARTPOS_FEN, pre_stop, "go infinite movetime 0 pre-stop"
        )
        engine.send("stop")
        line, zero_seen = engine.wait_line(
            bestmove_predicate, 2.0, "bestmove after stop for plain infinite movetime 0"
        )
        assert not any(s.startswith("info depth ") for s in zero_seen), zero_seen
        assert_legal_bestmove(engine, line)
        engine.assert_no_extra_bestmove(0.02)

        # Plain go infinite movetime без ponder: внутренний поиск завершается
        # по лимиту, но по контракту infinite bestmove — только после stop.
        engine.send("position startpos")
        engine.send("go infinite movetime 50")
        window = engine.collect_for(0.3)
        assert not any(s.startswith("bestmove ") for s in window), window
        assert not engine.unexpected_bestmoves, engine.unexpected_bestmoves
        assert_pvs_legal_for_fen(
            STARTPOS_FEN, window, "go infinite movetime 50 window"
        )
        pre_stop = engine.collect_for(0.02)
        assert not engine.unexpected_bestmoves, engine.unexpected_bestmoves
        assert not any(s.startswith("bestmove ") for s in pre_stop), pre_stop
        assert_pvs_legal_for_fen(
            STARTPOS_FEN, pre_stop, "go infinite movetime 50 pre-stop"
        )
        engine.send("stop")
        line, infinite_seen = engine.wait_line(
            bestmove_predicate, 2.0, "bestmove after stop for plain infinite movetime"
        )
        assert_pvs_legal_for_fen(STARTPOS_FEN, infinite_seen, "go infinite movetime 50")
        assert_legal_bestmove(engine, line)
        engine.assert_no_extra_bestmove(0.02)

        # Отдельно: stop во время ponder сразу даёт bestmove.
        engine.send("position startpos")
        engine.send("go ponder movetime 50")
        window = engine.collect_for(0.3)
        assert not any(s.startswith("bestmove ") for s in window), window
        assert not any("ponder not supported" in s for s in window), window
        engine.assert_no_extra_bestmove(0.02)
        engine.send("stop")
        line, ponder_stop_seen = engine.wait_line(bestmove_predicate, 5.0, "bestmove after ponder stop")
        assert_pvs_legal_for_fen(STARTPOS_FEN, ponder_stop_seen, "ponder stop")
        assert_legal_bestmove(engine, line)
        engine.assert_no_extra_bestmove(0.02)

        # position/ucinewgame во время ponder глушат bestmove: после readyok
        # лишнего вывода нет, а движок сразу обслуживает новый поиск.
        for suppress_cmd in ("position startpos", "ucinewgame"):
            engine.send("position startpos")
            engine.send("go ponder movetime 50")
            window = engine.collect_for(0.3)
            assert not any(s.startswith("bestmove ") for s in window), window
            assert not any("ponder not supported" in s for s in window), window
            engine.send(suppress_cmd)
            engine.send("isready")
            engine.expect_prefix("readyok", 5.0)
            engine.assert_no_extra_bestmove(0.1)
            engine.send("go depth 1")
            line, suppressed_seen = engine.wait_line(
                bestmove_predicate, 5.0, f"bestmove after ponder suppressed by {suppress_cmd!r}"
            )
            assert_pvs_legal_for_fen(STARTPOS_FEN, suppressed_seen, "after ponder suppressed")
            assert_legal_bestmove(engine, line)
            engine.assert_no_extra_bestmove(0.02)

        # ponder + searchmoves: ход ограничен, bestmove ждёт ponderhit.
        engine.send("position startpos")
        line = run_ponder_until_hit(
            engine,
            "go ponder searchmoves e2e4 movetime 50",
            expected_bestmove="e2e4",
        )
        assert_legal_bestmove(engine, line)

        # ponder + mate: warning mate, затем ожидание ponderhit/stop.
        engine.send("position startpos")
        line = run_ponder_until_hit(
            engine, "go ponder mate 3 depth 1", mate_warning=True
        )
        assert_legal_bestmove(engine, line)

        # Остальные порядки ponder с searchmoves/mate.
        for cmd, expected, mate_warn in [
            ("go searchmoves e2e4 ponder movetime 50", "e2e4", False),
            ("go mate 3 ponder movetime 50", None, True),
            ("go ponder mate 3 movetime 50", None, True),
        ]:
            engine.send("position startpos")
            line = run_ponder_until_hit(
                engine, cmd, expected_bestmove=expected, mate_warning=mate_warn
            )
            assert_legal_bestmove(engine, line)

        # Новый валидный go во время ponder: сначала bestmove старого
        # ponder-поиска, затем bestmove нового. Легальность обоих ходов
        # проверяем только после второго bestmove: position-команды проверки
        # во время нового поиска подавили бы его.
        engine.send("position startpos")
        engine.send("go ponder movetime 50")
        window = engine.collect_for(0.3)
        assert not any(s.startswith("bestmove ") for s in window), window
        assert not any("ponder not supported" in s for s in window), window
        engine.send("go depth 1")
        old_line, old_seen = engine.wait_line(
            bestmove_predicate, 5.0, "old ponder bestmove on new go"
        )
        new_line, new_seen = engine.wait_line(
            bestmove_predicate, 5.0, "new bestmove after ponder replaced by go"
        )
        assert_pvs_legal_for_fen(STARTPOS_FEN, old_seen, "old ponder on new go")
        assert_pvs_legal_for_fen(STARTPOS_FEN, new_seen, "new go after ponder")
        assert_live_bestmove(old_line)
        assert_live_bestmove(new_line)
        assert_legal_bestmove(engine, old_line)
        assert_legal_bestmove(engine, new_line)
        engine.assert_no_extra_bestmove(0.02)

        # quit во время ponder на отдельном движке: выход без bestmove.
        ponder_engine = Engine(sys.argv[1])
        try:
            ponder_engine.send("uci")
            ponder_engine.expect_prefix("uciok", 30.0)
            ponder_engine.send("position startpos")
            ponder_engine.send("go ponder movetime 50")
            window = ponder_engine.collect_for(0.25)
            assert not any(s.startswith("bestmove ") for s in window), window
            assert not any("ponder not supported" in s for s in window), window
            ponder_engine.send("quit")
            code = ponder_engine.wait_exit(5.0)
            assert code == 0, f"ponder quit exit code {code}"
            assert not ponder_engine.stdout_thread.is_alive()
            assert not ponder_engine.stderr_thread.is_alive()
            ponder_engine.assert_no_extra_bestmove(0.1)
            assert not ponder_engine.stderr_lines, ponder_engine.stderr_lines
        finally:
            ponder_engine.close()


        # P3.1 (#37): настоящий pondering. bestmove печатает предсказанный
        # ответ `ponder R`; по go ponder с позицией после нашего хода движок
        # сразу ищет P+M+R и не тратит наш бюджет до ponderhit.
        engine.send("setoption name Ponder value true")
        engine.send("isready")
        engine.expect_prefix("readyok", 10.0)
        engine.send("setoption name Ponder value false")
        engine.send("ucinewgame")
        engine.send("setoption name Ponder value maybe")
        line, _ = engine.wait_line(
            lambda s: s == "info string invalid Ponder value",
            2.0,
            "invalid Ponder value message",
        )
        assert line == "info string invalid Ponder value", line
        engine.send("isready")
        engine.expect_prefix("readyok", 10.0)

        def fresh_prediction() -> tuple[str, str, str]:
            engine.send("ucinewgame")
            engine.send("position startpos")
            engine.send("go depth 3")
            pred_line, pred_seen = engine.wait_line(
                bestmove_predicate, 10.0, "bestmove with ponder prediction"
            )
            assert_legal_bestmove(engine, pred_line)
            pred_best, pred_reply = parse_bestmove(pred_line)
            assert pred_best != "0000" and pred_reply is not None, pred_line
            child_fen = apply_legal_move_independent(STARTPOS_FEN, pred_best)
            assert child_fen is not None, pred_line
            assert is_legal_move_independent(child_fen, pred_reply), pred_line
            after_reply = apply_legal_move_independent(child_fen, pred_reply)
            assert after_reply is not None, pred_line
            assert_pvs_legal_for_fen(STARTPOS_FEN, pred_seen, "prediction pv")
            return pred_best, pred_reply, after_reply

        # (а) формат bestmove ... ponder R: R легален после best; (б) go ponder
        # с предсказанием реально ищет до ponderhit (info depth/nodes идут,
        # bestmove нет), после ponderhit бюджет считается от hit.
        best, reply, ponder_fen = fresh_prediction()
        engine.send(f"position startpos moves {best}")
        engine.send("go ponder wtime 5000 btime 5000 winc 0 binc 0")
        window = engine.collect_for(0.35)
        assert not any(s.startswith("bestmove ") for s in window), window
        assert info_depths(window), window
        assert any(n > 0 for n in info_nodes(window)), window
        assert_pvs_legal_for_fen(ponder_fen, window, "real ponder before hit")
        started = time.perf_counter()
        engine.send("ponderhit")
        line, after_hit = engine.wait_line(
            bestmove_predicate, 5.0, "bestmove after real ponderhit"
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert_pvs_legal_for_fen(ponder_fen, after_hit, "real ponder after hit")
        assert_live_bestmove(line)
        real_move, _ = parse_bestmove(line)
        assert is_legal_move_independent(ponder_fen, real_move), (line, ponder_fen)
        assert_legal_ponder_reply(ponder_fen, line)
        assert elapsed_ms < 1500.0, f"ponderhit bestmove too slow: {elapsed_ms:.1f} ms"
        engine.assert_no_extra_bestmove(0.02)

        # (б2) продолжение того же поиска: до hit уже идёт depth 1, после hit
        # глубины продолжаются (2..8), а не начинаются заново с depth 1.
        best, reply, ponder_fen = fresh_prediction()
        engine.send(f"position startpos moves {best}")
        engine.send("go ponder depth 8")
        first_info, first_seen = engine.wait_line(
            lambda s: s.startswith("info depth "), 10.0, "first ponder info depth"
        )
        assert_pvs_legal_for_fen(ponder_fen, first_seen, "ponder depth8 first info")
        max_before = max(info_depths(first_seen))
        assert not any(s.startswith("bestmove ") for s in first_seen), first_seen
        engine.send("ponderhit")
        line, after_hit = engine.wait_line(
            bestmove_predicate, 10.0, "bestmove after depth8 ponderhit"
        )
        after_depths = info_depths(after_hit)
        assert after_depths, after_hit
        assert min(after_depths) > max_before, (max_before, after_depths)
        assert_pvs_legal_for_fen(ponder_fen, after_hit, "ponder depth8 after hit")
        real_move, _ = parse_bestmove(line)
        assert is_legal_move_independent(ponder_fen, real_move), (line, ponder_fen)
        assert_legal_ponder_reply(ponder_fen, line)
        engine.assert_no_extra_bestmove(0.02)

        # searchmoves при настоящем pondering: список валидируется и
        # применяется в позиции после предсказанного ответа R (наш ход).
        best, reply, ponder_fen = fresh_prediction()
        engine.send(f"position startpos moves {best}")
        engine.send("go ponder searchmoves e2e4 d2d4 depth 1")
        window = engine.collect_for(0.25)
        assert not any(s.startswith("bestmove ") for s in window), window
        assert info_depths(window) == [1], window
        assert_pvs_legal_for_fen(ponder_fen, window, "ponder searchmoves before hit")
        engine.send("ponderhit")
        line, after_hit = engine.wait_line(
            bestmove_predicate, 5.0, "bestmove after ponder searchmoves hit"
        )
        assert_pvs_legal_for_fen(ponder_fen, after_hit, "ponder searchmoves after hit")
        sm_move, _ = parse_bestmove(line)
        assert sm_move in ("e2e4", "d2d4"), (line, ponder_fen)
        assert is_legal_move_independent(ponder_fen, sm_move), (line, ponder_fen)
        assert_legal_ponder_reply(ponder_fen, line)
        engine.assert_no_extra_bestmove(0.02)

        # (е) movetime-бюджет после ponderhit: до hit movetime 150 не
        # действует (поиск идёт >150 мс, bestmove нет), после hit bestmove
        # приходит около 150 мс от hit (не мгновенно от старта pondering).
        best, reply, ponder_fen = fresh_prediction()
        engine.send(f"position startpos moves {best}")
        engine.send("go ponder movetime 150")
        window = engine.collect_for(0.45)
        assert not any(s.startswith("bestmove ") for s in window), window
        assert info_depths(window), window
        assert_pvs_legal_for_fen(ponder_fen, window, "ponder movetime before hit")
        started = time.perf_counter()
        engine.send("ponderhit")
        line, after_hit = engine.wait_line(
            bestmove_predicate, 5.0, "bestmove after movetime ponderhit"
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert_pvs_legal_for_fen(ponder_fen, after_hit, "ponder movetime after hit")
        real_move, _ = parse_bestmove(line)
        assert is_legal_move_independent(ponder_fen, real_move), (line, ponder_fen)
        assert_legal_ponder_reply(ponder_fen, line)
        assert 80.0 <= elapsed_ms < 1200.0, (
            f"ponder movetime 150 after hit: {elapsed_ms:.1f} ms (must count from hit)"
        )
        engine.assert_no_extra_bestmove(0.02)

        # (в) stop до ponderhit прерывает идущий ponder-поиск и отдаёт
        # bestmove (в позиции после предсказанного ответа) без зависания.
        best, reply, ponder_fen = fresh_prediction()
        engine.send(f"position startpos moves {best}")
        engine.send("go ponder movetime 5000")
        window = engine.collect_for(0.25)
        assert not any(s.startswith("bestmove ") for s in window), window
        assert info_depths(window), window
        started = time.perf_counter()
        engine.send("stop")
        line, stop_seen = engine.wait_line(
            bestmove_predicate, 2.0, "bestmove after stop during real ponder"
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert elapsed_ms < 1000.0, f"stop during ponder too slow: {elapsed_ms:.1f} ms"
        assert_pvs_legal_for_fen(ponder_fen, stop_seen, "stop during real ponder")
        real_move, _ = parse_bestmove(line)
        assert is_legal_move_independent(ponder_fen, real_move), (line, ponder_fen)
        assert_legal_ponder_reply(ponder_fen, line)
        engine.assert_no_extra_bestmove(0.02)

        # (в2) поиск завершился по depth до hit: bestmove ждёт hit/stop.
        best, reply, ponder_fen = fresh_prediction()
        engine.send(f"position startpos moves {best}")
        engine.send("go ponder depth 1")
        window = engine.collect_for(0.3)
        assert info_depths(window) == [1], window
        assert not any(s.startswith("bestmove ") for s in window), window
        engine.send("ponderhit")
        line, done_seen = engine.wait_line(
            bestmove_predicate, 2.0, "bestmove after completed ponder + hit"
        )
        assert_pvs_legal_for_fen(ponder_fen, done_seen, "completed ponder hit")
        real_move, _ = parse_bestmove(line)
        assert is_legal_move_independent(ponder_fen, real_move), (line, ponder_fen)
        assert_legal_ponder_reply(ponder_fen, line)
        engine.assert_no_extra_bestmove(0.02)

        # (г) position/ucinewgame во время настоящего pondering глушат
        # поиск/ bestmove без зависания; ucinewgame сбрасывает предсказание.
        for suppress_cmd in ("position startpos", "ucinewgame"):
            best, reply, ponder_fen = fresh_prediction()
            engine.send(f"position startpos moves {best}")
            engine.send("go ponder movetime 5000")
            window = engine.collect_for(0.25)
            assert info_depths(window), window
            assert not any(s.startswith("bestmove ") for s in window), window
            engine.send(suppress_cmd)
            engine.send("isready")
            engine.expect_prefix("readyok", 5.0)
            engine.assert_no_extra_bestmove(0.05)
            if suppress_cmd == "ucinewgame":
                # Предсказание сброшено: go ponder без валидного R — fallback
                # (до ponderhit поиск не идёт).
                engine.send(f"position startpos moves {best}")
                engine.send("go ponder depth 1")
                fallback_window = engine.collect_for(0.25)
                assert not any(
                    s.startswith("info depth ") for s in fallback_window
                ), (suppress_cmd, fallback_window)
                engine.send("ponderhit")
                line, _ = engine.wait_line(
                    bestmove_predicate, 5.0, "bestmove after fallback ponder post-newgame"
                )
                assert_legal_bestmove(engine, line)
            else:
                engine.send("go depth 1")
                line, _ = engine.wait_line(
                    bestmove_predicate, 5.0, "bestmove after ponder suppressed by position"
                )
                assert_legal_bestmove(engine, line)
            engine.assert_no_extra_bestmove(0.02)

        # Стандартный UCI-поток pondering: GUI присылает position ...
        # moves M R (последний ход — ход-пондер R), то есть pos_ уже после
        # M+R и теперь наш ход. Движок обязан сразу искать P+M+R, не
        # дожидаясь ponderhit, и не применять R повторно. Это регрессия
        # критического бага #37: раньше такой поток считался fallback и до
        # ponderhit не печатал info depth.
        best, reply, ponder_fen = fresh_prediction()
        engine.send(f"position startpos moves {best} {reply}")
        engine.send("go ponder wtime 5000 btime 5000 winc 0 binc 0")
        window = engine.collect_for(0.35)
        assert not any(s.startswith("bestmove ") for s in window), window
        assert info_depths(window), (
            f"standard ponder (position ... moves M R) did not search before "
            f"ponderhit: {window!r}"
        )
        assert any(n > 0 for n in info_nodes(window)), window
        assert_pvs_legal_for_fen(ponder_fen, window, "standard real ponder before hit")
        started = time.perf_counter()
        engine.send("ponderhit")
        line, after_hit = engine.wait_line(
            bestmove_predicate, 5.0, "bestmove after standard ponderhit"
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert_pvs_legal_for_fen(ponder_fen, after_hit, "standard real ponder after hit")
        assert_live_bestmove(line)
        real_move, _ = parse_bestmove(line)
        assert is_legal_move_independent(ponder_fen, real_move), (line, ponder_fen)
        assert_legal_ponder_reply(ponder_fen, line)
        assert elapsed_ms < 1500.0, f"standard ponderhit bestmove too slow: {elapsed_ms:.1f} ms"
        engine.assert_no_extra_bestmove(0.02)

        # Стандартный поток: продолжение того же поиска (глубины растут, а
        # не начинаются заново после ponderhit).
        best, reply, ponder_fen = fresh_prediction()
        engine.send(f"position startpos moves {best} {reply}")
        engine.send("go ponder depth 8")
        first_info, first_seen = engine.wait_line(
            lambda s: s.startswith("info depth "), 10.0, "standard ponder first info depth"
        )
        assert_pvs_legal_for_fen(ponder_fen, first_seen, "standard ponder depth8 first info")
        max_before = max(info_depths(first_seen))
        assert not any(s.startswith("bestmove ") for s in first_seen), first_seen
        engine.send("ponderhit")
        line, after_hit = engine.wait_line(
            bestmove_predicate, 10.0, "bestmove after standard depth8 ponderhit"
        )
        after_depths = info_depths(after_hit)
        assert after_depths, after_hit
        assert min(after_depths) > max_before, (max_before, after_depths)
        assert_pvs_legal_for_fen(ponder_fen, after_hit, "standard ponder depth8 after hit")
        real_move, _ = parse_bestmove(line)
        assert is_legal_move_independent(ponder_fen, real_move), (line, ponder_fen)
        assert_legal_ponder_reply(ponder_fen, line)
        engine.assert_no_extra_bestmove(0.02)

        # Стандартный поток: searchmoves валидируется в pos_ (уже после
        # M+R), без повторного применения R, и ограничивает корневые ходы.
        best, reply, ponder_fen = fresh_prediction()
        engine.send(f"position startpos moves {best} {reply}")
        engine.send("go ponder searchmoves e2e4 d2d4 depth 1")
        window = engine.collect_for(0.25)
        assert not any(s.startswith("bestmove ") for s in window), window
        assert info_depths(window) == [1], window
        assert_pvs_legal_for_fen(ponder_fen, window, "standard ponder searchmoves before hit")
        engine.send("ponderhit")
        line, after_hit = engine.wait_line(
            bestmove_predicate, 5.0, "bestmove after standard ponder searchmoves hit"
        )
        assert_pvs_legal_for_fen(ponder_fen, after_hit, "standard ponder searchmoves after hit")
        sm_move, _ = parse_bestmove(line)
        assert sm_move in ("e2e4", "d2d4"), (line, ponder_fen)
        assert is_legal_move_independent(ponder_fen, sm_move), (line, ponder_fen)
        assert_legal_ponder_reply(ponder_fen, line)
        engine.assert_no_extra_bestmove(0.02)

        # Стандартный поток: movetime-бюджет после hit отсчитывается от hit.
        best, reply, ponder_fen = fresh_prediction()
        engine.send(f"position startpos moves {best} {reply}")
        engine.send("go ponder movetime 150")
        window = engine.collect_for(0.45)
        assert not any(s.startswith("bestmove ") for s in window), window
        assert info_depths(window), window
        assert_pvs_legal_for_fen(ponder_fen, window, "standard ponder movetime before hit")
        started = time.perf_counter()
        engine.send("ponderhit")
        line, after_hit = engine.wait_line(
            bestmove_predicate, 5.0, "bestmove after standard movetime ponderhit"
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert_pvs_legal_for_fen(ponder_fen, after_hit, "standard ponder movetime after hit")
        real_move, _ = parse_bestmove(line)
        assert is_legal_move_independent(ponder_fen, real_move), (line, ponder_fen)
        assert_legal_ponder_reply(ponder_fen, line)
        assert 80.0 <= elapsed_ms < 1200.0, (
            f"standard ponder movetime 150 after hit: {elapsed_ms:.1f} ms "
            f"(must count from hit)"
        )
        engine.assert_no_extra_bestmove(0.02)

        # Стандартный поток: бюджет часов должен браться для нашей стороны
        # (после M+R ход белых): wtime 30 при overhead 30 даёт нулевой
        # бюджет, поэтому после hit bestmove почти мгновенный. Если бы движок
        # ошибочно взял btime (60000), поиск после hit шёл бы сотни мс.
        best, reply, ponder_fen = fresh_prediction()
        engine.send(f"position startpos moves {best} {reply}")
        engine.send("go ponder wtime 30 btime 60000 winc 0 binc 0 movestogo 100")
        window = engine.collect_for(0.2)
        assert info_depths(window), window
        assert not any(s.startswith("bestmove ") for s in window), window
        started = time.perf_counter()
        engine.send("ponderhit")
        line, after_hit = engine.wait_line(
            bestmove_predicate, 5.0, "bestmove after standard zero-budget ponderhit"
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert elapsed_ms < 300.0, (
            f"standard ponder wtime 30 after hit: {elapsed_ms:.1f} ms "
            f"(budget must use our side wtime, not btime)"
        )
        assert_pvs_legal_for_fen(ponder_fen, after_hit, "standard zero-budget after hit")
        real_move, _ = parse_bestmove(line)
        assert is_legal_move_independent(ponder_fen, real_move), (line, ponder_fen)
        assert_legal_ponder_reply(ponder_fen, line)
        engine.assert_no_extra_bestmove(0.02)

        # Стандартный поток: stop до ponderhit прерывает идущий поиск.
        best, reply, ponder_fen = fresh_prediction()
        engine.send(f"position startpos moves {best} {reply}")
        engine.send("go ponder movetime 5000")
        window = engine.collect_for(0.25)
        assert not any(s.startswith("bestmove ") for s in window), window
        assert info_depths(window), window
        started = time.perf_counter()
        engine.send("stop")
        line, stop_seen = engine.wait_line(
            bestmove_predicate, 2.0, "bestmove after stop during standard ponder"
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert elapsed_ms < 1000.0, f"stop during standard ponder too slow: {elapsed_ms:.1f} ms"
        assert_pvs_legal_for_fen(ponder_fen, stop_seen, "stop during standard ponder")
        real_move, _ = parse_bestmove(line)
        assert is_legal_move_independent(ponder_fen, real_move), (line, ponder_fen)
        assert_legal_ponder_reply(ponder_fen, line)
        engine.assert_no_extra_bestmove(0.02)

        # Стандартный поток: поиск завершился по depth до hit — bestmove ждёт hit.
        best, reply, ponder_fen = fresh_prediction()
        engine.send(f"position startpos moves {best} {reply}")
        engine.send("go ponder depth 1")
        window = engine.collect_for(0.3)
        assert info_depths(window) == [1], window
        assert not any(s.startswith("bestmove ") for s in window), window
        engine.send("ponderhit")
        line, done_seen = engine.wait_line(
            bestmove_predicate, 2.0, "bestmove after completed standard ponder + hit"
        )
        assert_pvs_legal_for_fen(ponder_fen, done_seen, "completed standard ponder hit")
        real_move, _ = parse_bestmove(line)
        assert is_legal_move_independent(ponder_fen, real_move), (line, ponder_fen)
        assert_legal_ponder_reply(ponder_fen, line)
        engine.assert_no_extra_bestmove(0.02)

        # Стандартный поток: position/ucinewgame во время pondering глушат
        # поиск/bestmove без зависания; ucinewgame сбрасывает предсказание.
        for suppress_cmd in ("position startpos", "ucinewgame"):
            best, reply, ponder_fen = fresh_prediction()
            engine.send(f"position startpos moves {best} {reply}")
            engine.send("go ponder movetime 5000")
            window = engine.collect_for(0.25)
            assert info_depths(window), window
            assert not any(s.startswith("bestmove ") for s in window), window
            engine.send(suppress_cmd)
            engine.send("isready")
            engine.expect_prefix("readyok", 5.0)
            engine.assert_no_extra_bestmove(0.05)
            if suppress_cmd == "ucinewgame":
                engine.send(f"position startpos moves {best} {reply}")
                engine.send("go ponder depth 1")
                fallback_window = engine.collect_for(0.25)
                assert not any(
                    s.startswith("info depth ") for s in fallback_window
                ), (suppress_cmd, fallback_window)
                engine.send("ponderhit")
                line, _ = engine.wait_line(
                    bestmove_predicate,
                    5.0,
                    "bestmove after standard fallback ponder post-newgame",
                )
                assert_legal_bestmove(engine, line)
            else:
                engine.send("go depth 1")
                line, _ = engine.wait_line(
                    bestmove_predicate, 5.0, "bestmove after standard ponder suppressed"
                )
                assert_legal_bestmove(engine, line)
            engine.assert_no_extra_bestmove(0.02)

        # Стандартный поток: несовпавший ход-пондер R — это fallback, а не
        # ложное срабатывание Child (до ponderhit info depth нет).
        best, reply, ponder_fen = fresh_prediction()
        child_fen = apply_legal_move_independent(STARTPOS_FEN, best)
        assert child_fen is not None
        other_reply = next(
            m
            for m in ("e7e5", "e7e6", "d7d5")
            if m != reply and is_legal_move_independent(child_fen, m)
        )
        engine.send(f"position startpos moves {best} {other_reply}")
        engine.send("go ponder depth 1")
        fallback_window = engine.collect_for(0.25)
        assert not any(
            s.startswith("info depth ") for s in fallback_window
        ), (other_reply, reply, fallback_window)
        engine.send("ponderhit")
        line, _ = engine.wait_line(
            bestmove_predicate, 5.0, "bestmove after standard mismatch fallback"
        )
        assert_legal_bestmove(engine, line)
        engine.assert_no_extra_bestmove(0.02)

        # Стандартный поток: тот же последний ход R, но другой ключ позиции
        # (другая партия) — Child не срабатывает (проверка key, а не только
        # last_move), это fallback.
        best, reply, ponder_fen = fresh_prediction()
        same_last_alt_white = None
        for candidate in ("e2e4", "d2d4", "g1f3", "b1c3"):
            if candidate == best:
                continue
            alt_fen = apply_legal_move_independent(STARTPOS_FEN, candidate)
            if alt_fen is not None and is_legal_move_independent(alt_fen, reply):
                same_last_alt_white = candidate
                break
        assert same_last_alt_white is not None
        engine.send(f"position startpos moves {same_last_alt_white} {reply}")
        engine.send("go ponder depth 1")
        fallback_window = engine.collect_for(0.25)
        assert not any(
            s.startswith("info depth ") for s in fallback_window
        ), (same_last_alt_white, reply, fallback_window)
        engine.send("ponderhit")
        line, _ = engine.wait_line(
            bestmove_predicate, 5.0, "bestmove after standard same-last-move fallback"
        )
        assert_legal_bestmove(engine, line)
        engine.assert_no_extra_bestmove(0.02)

        # U3/U5: строгий разбор go. mate — fallback с предупреждением и
        # поиском (см. ниже); searchmoves поддерживается, а его
        # невалидный/пустой список отклоняется без поиска.
        engine.send("position startpos")
        for cmd, needle in [
            ("go wtime abc movetime 20", "invalid value for wtime"),
            ("go wtime 100abc", "invalid value for wtime"),
            ("go movetime 20x", "invalid value for movetime"),
            ("go depth 1abc", "invalid value for depth"),
            ("go nodes 10x", "invalid value for nodes"),
            ("go wtime -1", "invalid value for wtime"),
            ("go btime -1", "invalid value for btime"),
            ("go winc -1", "invalid value for winc"),
            ("go binc -1", "invalid value for binc"),
            ("go movetime -1", "invalid value for movetime"),
            ("go depth -1", "invalid value for depth"),
            ("go depth 0", "invalid value for depth"),
            ("go nodes -1", "invalid value for nodes"),
            ("go nodes 0", "invalid value for nodes"),
            ("go movestogo 0", "invalid value for movestogo"),
            ("go movestogo -2", "invalid value for movestogo"),
            ("go depth 4294967297", "invalid value for depth"),
            ("go depth 2147483648", "invalid value for depth"),
            ("go movestogo 4294967296", "invalid value for movestogo"),
            ("go movestogo 2147483648", "invalid value for movestogo"),
            ("go wtime 9223372036854775808", "invalid value for wtime"),
            ("go nodes 9223372036854775808", "invalid value for nodes"),
            ("go depth", "missing value for depth"),
            ("go mate", "missing value for mate"),
            ("go mate abc", "invalid value for mate"),
            ("go mate 0", "invalid value for mate"),
            ("go mate -1", "invalid value for mate"),
            ("go mate 2147483648", "invalid value for mate"),
            ("go mate 9223372036854775808", "invalid value for mate"),
            # 13-й цикл: невалидная go с mate не печатает mate-warning.
            ("go mate 3 wtime abc", "invalid value for wtime"),
            ("go wtime 100 btime", "missing value for btime"),
            ("go wtime 100 depth 4294967297 movetime 20", "invalid value for depth"),
            # Верхний регистр: невалидные значения доказывают распознавание
            # ключевых слов без таймингов (игнор как неизвестного токена
            # запустил бы поиск, и expect_go_rejected упал бы).
            ("GO MOVETIME abc", "invalid value for movetime"),
            ("GO WTIME 100abc", "invalid value for wtime"),
            ("GO DEPTH 0", "invalid value for depth"),
            ("GO NODES 0", "invalid value for nodes"),
        ]:
            expect_go_rejected(engine, cmd, needle)

        # searchmoves теперь поддерживается: список ограничивает корневые
        # ходы, warning searchmoves not supported больше не печатается.
        engine.send("position startpos")
        engine.send("go searchmoves e2e4 depth 1")
        line, seen = engine.wait_line(
            bestmove_predicate, 5.0, "bestmove searchmoves e2e4 depth 1"
        )
        assert_bestmove_move(line, "e2e4")
        assert not any("searchmoves not supported" in s for s in seen), seen
        assert info_depths(seen) and max(info_depths(seen)) <= 1, seen
        assert_pvs_legal_for_fen(
            "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
            seen,
            "go searchmoves e2e4 depth 1",
        )
        assert_legal_bestmove(engine, line)
        engine.assert_no_extra_bestmove(0.02)

        engine.send("position startpos")
        engine.send("go searchmoves e2e4 d2d4 depth 1")
        line, seen = engine.wait_line(
            bestmove_predicate, 5.0, "bestmove searchmoves e2e4 d2d4 depth 1"
        )
        assert parse_bestmove(line)[0] in ("e2e4", "d2d4"), line
        assert not any("searchmoves not supported" in s for s in seen), seen
        assert info_depths(seen) and max(info_depths(seen)) <= 1, seen
        assert_pvs_legal_for_fen(
            "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
            seen,
            "go searchmoves e2e4 d2d4 depth 1",
        )
        assert_legal_bestmove(engine, line)
        engine.assert_no_extra_bestmove(0.02)

        # Лимиты после списка searchmoves разбираются и ограничивают поиск;
        # число после mate по-прежнему игнорируется как неизвестный токен.
        # Детерминирующая проверка применения часов после searchmoves
        # (18-й цикл, вместо окна [450,3000) мс, не дискриминировавшего
        # мутанта в ASan/Debug: fallback depth 6 там ~2454 мс попадал в
        # то же окно, что и корректный поиск ~1617 мс). Конфиг даёт
        # гарантированный нулевой бюджет по формуле compute_time_budget:
        # usable=max(0, 30-30)=0 <= 2, поэтому soft=hard=0. Корректный
        # движок проверяет истёкший дедлайн до первой итерации и НЕ
        # печатает ни одной info depth — только быстрый bestmove одним
        # из searchmoves (проверено на обычной и ASan сборках; wtime 30
        # и movestogo 100 валидны). Мутант, игнорирующий часы/TM после
        # searchmoves, уходит в fallback depth 6 и печатает info depth —
        # его ловит assert отсутствия info независимо от скорости машины.
        # Два хода в списке вместо одного: одиночный разрешённый ход
        # играется shortcut'ом без поиска, и бюджет там ничего не доказывает.
        engine.send("ucinewgame")
        engine.send("position startpos")
        started = time.perf_counter()
        engine.send("go searchmoves e2e4 d2d4 wtime 30 btime 30 movestogo 100")
        line, seen = engine.wait_line(
            bestmove_predicate, 5.0, "bestmove searchmoves e2e4 d2d4 wtime/btime"
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert parse_bestmove(line)[0] in ("e2e4", "d2d4"), line
        assert not any("searchmoves not supported" in s for s in seen), seen
        assert not any(s.startswith("info depth ") for s in seen), (
            f"searchmoves с нулевым бюджетом напечатал info depth "
            f"(часы после searchmoves могли не примениться; seen={seen!r})"
        )
        assert elapsed_ms < 2000.0, (
            f"searchmoves с нулевым бюджетом слишком медленный: "
            f"{elapsed_ms:.1f} ms (seen={seen!r})"
        )
        assert_pvs_legal_for_fen(STARTPOS_FEN, seen, "searchmoves wtime/btime")
        assert_legal_bestmove(engine, line)
        engine.assert_no_extra_bestmove(0.02)

        engine.send("position startpos")
        started = time.perf_counter()
        engine.send("go mate 3 wtime 100")
        warn_line, seen_warn = engine.wait_line(
            lambda s: s == "info string mate not supported",
            5.0,
            "mate warning for wtime fallback",
        )
        assert warn_line == "info string mate not supported", warn_line
        line, seen = engine.wait_line(
            bestmove_predicate, 5.0, "bestmove mate wtime fallback"
        )
        assert_mate_warning_before_search_output(
            seen_warn, seen, "go mate 3 wtime 100"
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert_legal_bestmove(engine, line)
        assert elapsed_ms < 2000.0, f"mate wtime fallback too slow {elapsed_ms:.1f} ms ({seen!r})"
        assert_pvs_legal_for_fen(STARTPOS_FEN, seen, "mate wtime fallback")
        engine.assert_no_extra_bestmove(0.02)

        # Доказуемо: wtime после mate применился (depth 16 без временного
        # лимита так быстро не закончился бы).
        engine.send("position startpos")
        started = time.perf_counter()
        engine.send("go mate 3 wtime 100 depth 16")
        warn_line, seen_warn = engine.wait_line(
            lambda s: s == "info string mate not supported",
            5.0,
            "mate warning for TM fallback",
        )
        assert warn_line == "info string mate not supported", warn_line
        line, seen = engine.wait_line(bestmove_predicate, 5.0, "bestmove mate TM fallback")
        assert_mate_warning_before_search_output(
            seen_warn, seen, "go mate 3 wtime 100 depth 16"
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert_legal_bestmove(engine, line)
        assert_pvs_legal_for_fen(STARTPOS_FEN, seen, "mate TM fallback")
        assert elapsed_ms < 1000.0, f"mate TM fallback ignored? {elapsed_ms:.1f} ms"
        depths = info_depths(seen)
        assert depths and max(depths) < 16, seen
        engine.assert_no_extra_bestmove(0.02)

        # Невалидный/пустой searchmoves отклоняется без поиска (как invalid
        # go); лимит после валидного списка по-прежнему разбирается строго.
        engine.send("position startpos")
        for cmd, needle in [
            ("go searchmoves e2e5 depth 1", "invalid move in searchmoves"),
            ("go searchmoves depth 1", "searchmoves requires at least one move"),
            ("go searchmoves", "searchmoves requires at least one move"),
            ("go searchmoves e2e4 depth abc", "invalid value for depth"),
        ]:
            expect_go_rejected(engine, cmd, needle)

        # mate по-прежнему fallback: warning mate not supported и обычный
        # поиск с остальными лимитами/дефолтом, без ограничения mate.
        engine.send("position startpos")
        for cmd, timeout in [
            ("go mate 3 depth 1", 5.0),
            ("go mate 3 movetime 50", 5.0),
            ("go mate 3", 15.0),
        ]:
            engine.send(cmd)
            line, seen_warn = engine.wait_line(
                lambda s: s == "info string mate not supported",
                5.0,
                f"mate warning for {cmd!r}",
            )
            assert line == "info string mate not supported", (cmd, line)
            assert not any(s.startswith("bestmove ") for s in seen_warn), (cmd, seen_warn)
            assert not any(s.startswith("info depth ") for s in seen_warn), (cmd, seen_warn)
            line, seen = engine.wait_line(
                bestmove_predicate, timeout, f"bestmove mate fallback {cmd!r}"
            )
            assert_mate_warning_before_search_output(seen_warn, seen, cmd)
            assert_pvs_legal_for_fen(STARTPOS_FEN, seen, f"mate fallback {cmd!r}")
            assert_legal_bestmove(engine, line)
            engine.assert_no_extra_bestmove(0.02)

        # R25 LOW: повторные токены mate — ровно один warning на команду
        # (парсер cmd_go строго читает аргумент каждого mate и печатает
        # предупреждение один раз после разбора).
        engine.send("position startpos")
        engine.send("go mate 3 mate 4 depth 1")
        line, seen_warn = engine.wait_line(
            lambda s: s == "info string mate not supported",
            5.0,
            "mate warning for repeated mate tokens",
        )
        assert line == "info string mate not supported", line
        assert not any(s.startswith("bestmove ") for s in seen_warn), seen_warn
        assert not any(s.startswith("info depth ") for s in seen_warn), seen_warn
        line, seen = engine.wait_line(
            bestmove_predicate, 5.0, "bestmove repeated mate fallback"
        )
        assert_mate_warning_before_search_output(
            seen_warn, seen, "go mate 3 mate 4 depth 1"
        )
        assert_pvs_legal_for_fen(STARTPOS_FEN, seen, "repeated mate fallback")
        assert_legal_bestmove(engine, line)
        engine.assert_no_extra_bestmove(0.02)

        # Комбинация searchmoves + mate: warning только про mate, корневой
        # ход ограничен списком searchmoves.
        engine.send("position startpos")
        engine.send("go searchmoves e2e4 mate 3 depth 1")
        line, seen_warn = engine.wait_line(
            lambda s: s == "info string mate not supported",
            5.0,
            "mate warning for searchmoves+mate",
        )
        assert line == "info string mate not supported", line
        assert not any("searchmoves not supported" in s for s in seen_warn), seen_warn
        assert not any(s.startswith("bestmove ") for s in seen_warn), seen_warn
        assert not any(s.startswith("info depth ") for s in seen_warn), seen_warn
        line, seen = engine.wait_line(
            bestmove_predicate, 5.0, "bestmove searchmoves+mate fallback"
        )
        assert_mate_warning_before_search_output(
            seen_warn, seen, "go searchmoves e2e4 mate 3 depth 1"
        )
        assert_pvs_legal_for_fen(
            STARTPOS_FEN, seen, "searchmoves+mate fallback"
        )
        assert_bestmove_move(line, "e2e4")
        assert not any("searchmoves not supported" in s for s in seen), seen
        assert_legal_bestmove(engine, line)
        engine.assert_no_extra_bestmove(0.02)

        # Невалидный go во время активного go infinite не должен останавливать
        # поиск и печатать bestmove: только валидный go останавливает старый
        # поиск (через start_search), ошибочный обязан вернуть ошибку и уйти.
        startpos_fen = "fen: rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
        engine.send("position startpos")
        engine.send("go infinite")
        time.sleep(0.15)
        for cmd, needle in [
            ("go wtime abc", "invalid value for wtime"),
            ("go mate 3 wtime abc", "invalid value for wtime"),
            ("go mate abc", "invalid value for mate"),
            ("go mate", "missing value for mate"),
            ("go depth 0", "invalid value for depth"),
            ("go searchmoves e2e5 depth 1", "invalid move in searchmoves"),
        ]:
            engine.send(cmd)
            line, seen_err = engine.wait_line(
                lambda s, n=needle: s.startswith("info string ") and n in s,
                2.0,
                f"error for {cmd!r} during infinite",
            )
            assert needle in line, (cmd, line)
            # Отклонённая go не печатает mate-warning (13-й цикл).
            assert not any("mate not supported" in s for s in seen_err), (cmd, seen_err)
            assert not any(s.startswith("bestmove ") for s in seen_err), (cmd, seen_err)
            engine.assert_no_extra_bestmove(0.05)
            # Следующую info depth после каждой ошибки не ждём: на глубокой
            # итерации/под нагрузкой она может прийти позже любого разумного
            # таймаута. Старого бага (bestmove немедленно) ловят проверки выше,
            # а жизнь поиска доказывает финальный stop (ниже).
            # Позиция не изменилась.
            assert current_fen(engine) == startpos_fen, cmd
            engine.assert_no_extra_bestmove(0.02)
        # После всех ошибок короткий отрезок вывода: bestmove до stop быть
        # не должно (наличие info depth в окне не требуем — глубокая итерация
        # может и не завершиться за окно).
        window = engine.collect_for(0.3)
        assert not any(s.startswith("bestmove ") for s in window), window
        engine.assert_no_extra_bestmove(0.02)
        engine.send("stop")
        line, _ = engine.wait_line(bestmove_predicate, 5.0, "bestmove after invalid go during infinite")
        assert_legal_bestmove(engine, line)
        engine.assert_no_extra_bestmove(0.02)

        # Валидные searchmoves/mate во время активного go infinite —
        # новый go: bestmove останавливаемого старого поиска, затем
        # info/bestmove нового. searchmoves warning не печатает и
        # ограничивает новый поиск; mate warning печатает до остановки старого.
        for cmd, warning, expected_new in [
            ("go searchmoves e2e4 movetime 50", None, "bestmove e2e4"),
            ("go mate 3 movetime 50", "info string mate not supported", None),
        ]:
            engine.send("position startpos")
            engine.send("go infinite")
            time.sleep(0.15)
            engine.send(cmd)
            seen_before_old: list[str] = []
            if warning is not None:
                line, seen_before_old = engine.wait_line(
                    lambda s, w=warning: s == w, 5.0, f"mate warning during infinite {cmd!r}"
                )
                assert line == warning, (cmd, line)
                assert not any(s.startswith("bestmove ") for s in seen_before_old), (
                    cmd,
                    seen_before_old,
                )
            old_line, old_seen = engine.wait_line(
                bestmove_predicate, 5.0, f"old bestmove stopped by {cmd!r}"
            )
            assert not any("searchmoves not supported" in s for s in seen_before_old + old_seen), (
                cmd,
                seen_before_old + old_seen,
            )
            if warning is not None:
                # Warning печатается до остановки старого поиска: его
                # индекс обязан быть раньше bestmove старого поиска.
                # Info старого infinite-поиска перед warning допустимы.
                combined_old = seen_before_old + old_seen
                # R25 LOW: ровно один warning и здесь (старый info
                # infinite-поиска перед ним допустим, bestmove — после).
                assert combined_old.count(warning) == 1, (cmd, combined_old)
                warn_index = combined_old.index(warning)
                assert all(
                    warn_index < i
                    for i, s in enumerate(combined_old)
                    if s.startswith("bestmove ")
                ), (cmd, combined_old)
            new_line, new_seen = engine.wait_line(
                bestmove_predicate, 5.0, f"new bestmove after {cmd!r} during infinite"
            )
            assert_pvs_legal_for_fen(
                STARTPOS_FEN, old_seen + new_seen, f"valid go during infinite {cmd!r}"
            )
            assert not any("searchmoves not supported" in s for s in new_seen), (cmd, new_seen)
            if warning is not None:
                assert warning not in new_seen, (cmd, new_seen)
            if expected_new is not None:
                assert_bestmove_move(new_line, expected_new.removeprefix("bestmove "))
            # Легальность обоих ходов проверяем после второго bestmove (см.
            # ponder+новый go выше): position-команды во время нового поиска
            # подавили бы его.
            assert_live_bestmove(old_line)
            assert_live_bestmove(new_line)
            assert_legal_bestmove(engine, old_line)
            assert_legal_bestmove(engine, new_line)
            engine.assert_no_extra_bestmove(0.02)

        # go infinite depth 1: дожидаемся info через wait_line (под нагрузкой/
        # на ASan она может прийти позже фиксированного окна), до stop нет
        # bestmove и нет глубины >= 2; поиск уже закончил глубину 1 и ждёт
        # stop, не углубляясь.
        engine.send("position startpos")
        engine.send("go infinite depth 1")
        first_info, seen = engine.wait_line(
            lambda s: s.startswith("info depth "), 5.0, "info for infinite depth 1"
        )
        assert not any(s.startswith("bestmove ") for s in seen), seen
        assert not engine.unexpected_bestmoves, engine.unexpected_bestmoves
        assert info_depths(seen) and max(info_depths(seen)) <= 1, seen
        # Небольшая проверка отсутствия углубления после первой info.
        window = engine.collect_for(0.15)
        assert not any(s.startswith("bestmove ") for s in window), window
        assert max(info_depths(window), default=0) <= 1, window
        engine.assert_no_extra_bestmove(0.02)
        engine.send("stop")
        line, stop_seen = engine.wait_line(bestmove_predicate, 2.0, "bestmove after infinite depth 1 stop")
        assert_legal_bestmove(engine, line)
        assert max(info_depths(seen + window + stop_seen), default=0) <= 1, seen + window + stop_seen
        engine.assert_no_extra_bestmove(0.02)

        # go infinite nodes 100: info дожидаемся через wait_line, до stop
        # нет bestmove, info nodes <= 100 и лимит не превышен дальше.
        engine.send("position startpos")
        engine.send("go infinite nodes 100")
        first_info, seen = engine.wait_line(
            lambda s: s.startswith("info depth ") and " nodes " in s,
            5.0,
            "info for infinite nodes 100",
        )
        assert not any(s.startswith("bestmove ") for s in seen), seen
        assert not engine.unexpected_bestmoves, engine.unexpected_bestmoves
        assert info_nodes(seen) and max(info_nodes(seen)) <= 100, seen
        # Небольшая проверка отсутствия превышения после первой info.
        window = engine.collect_for(0.15)
        assert not any(s.startswith("bestmove ") for s in window), window
        assert max(info_nodes(window), default=0) <= 100, window
        engine.assert_no_extra_bestmove(0.02)
        engine.send("stop")
        line, stop_seen = engine.wait_line(bestmove_predicate, 2.0, "bestmove after infinite nodes 100 stop")
        assert_legal_bestmove(engine, line)
        assert max(info_nodes(seen + window + stop_seen), default=0) <= 100, seen + window + stop_seen
        engine.assert_no_extra_bestmove(0.02)

        # Неизвестные токены по-прежнему игнорируются, лимиты после них работают.
        engine.send("go unknown_token depth 1")
        line, seen = engine.wait_line(bestmove_predicate, 5.0, "bestmove unknown token")
        assert_legal_bestmove(engine, line)
        assert info_depths(seen) and max(info_depths(seen)) == 1, seen
        engine.assert_no_extra_bestmove(0.02)

        # T4/U1: управление временем. Проверяем и нижнюю (movetime не режется
        # вдвое), и верхнюю границу времени хода.
        engine.send("position startpos")
        started = time.perf_counter()
        engine.send("go wtime 1000 btime 1000 winc 100 binc 100")
        line, tm_seen = engine.wait_line(bestmove_predicate, 3.0, "bestmove wtime/btime")
        assert_pvs_legal_for_fen(STARTPOS_FEN, tm_seen, "wtime/btime")
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert_legal_bestmove(engine, line)
        assert elapsed_ms < 1500.0, f"wtime/btime too slow: {elapsed_ms:.1f} ms"
        engine.assert_no_extra_bestmove(0.02)

        engine.send("position startpos")
        started = time.perf_counter()
        engine.send("go wtime 1000 btime 1000 movestogo 2")
        line, tm_seen = engine.wait_line(bestmove_predicate, 3.0, "bestmove movestogo 2")
        assert_pvs_legal_for_fen(STARTPOS_FEN, tm_seen, "movestogo 2")
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert_legal_bestmove(engine, line)
        assert elapsed_ms < 2000.0, f"movestogo 2 too slow: {elapsed_ms:.1f} ms"
        engine.assert_no_extra_bestmove(0.02)

        # Регрессия 7-го цикла: wtime 100 + большой movestogo раньше давал
        # soft=hard=0 и мгновенный fallback без info. Теперь минимум
        # kMinThink=20 мс (hard-cap 0.81*70=56 не режет): валидный bestmove
        # должен прийти заметно быстрее секунды. Непустую info строго не
        # требуем: при задержке планировщика >20 мс корректный поиск может
        # истечь по дедлайну до эмиссии первой info. Если info есть — она
        # валидируется ниже; если нет — требуем elapsed >= 15 мс (корректный
        # истёкший дедлайн даёт >= ~20 мс, нулевой бюджет мутанта обычно
        # возвращается заметно быстрее).
        engine.send("position startpos")
        started = time.perf_counter()
        engine.send("go wtime 100 btime 100 movestogo 100")
        line, seen = engine.wait_line(
            bestmove_predicate, 5.0, "bestmove wtime 100 movestogo 100"
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert_legal_bestmove(engine, line)
        assert elapsed_ms < 1000.0, f"wtime 100 movestogo 100 too slow: {elapsed_ms:.1f} ms"
        assert_pvs_legal_for_fen(STARTPOS_FEN, seen, "wtime 100 movestogo 100")
        if not info_depths(seen):
            assert elapsed_ms >= 15.0, (
                f"wtime 100 movestogo 100 without info returned too fast: {elapsed_ms:.1f} ms"
            )
        engine.assert_no_extra_bestmove(0.02)

        # R6, дискриминирующие окна TM (мутанты недопустимы):
        # - increment берётся по цвету стороны хода, не соперника;
        # - ветка movestogo>0 реально меняет знаменатель div в бюджете.
        # Формулы compute_time_budget: usable=wtime-30, base=usable/div+inc/2,
        # hard=min(3*base, 0.81*usable), soft обрезан hard'ом; поиск не
        # начинает следующую итерацию после soft/2 и всегда останавливается
        # жёстким дедлайном. Поэтому корректный бюджет даёт elapsed > soft/2
        # (дедлайны считаются по стенным часам движка и на ASan, там лишь
        # длиннее итерации — вплоть до hard), а мутант с чужим inc=0 или
        # div=20 упирается в hard ~294 мс. Пороги 450/600 мс лежат между
        # мутантным потолком (~294 мс + малая проверка дедлайна каждые 1024
        # узла) и корректным полом (soft/2 = 549/797 мс); верхние 3000 мс —
        # почти двукратный запас над корректным hard 1595 мс под ASan/нагрузку.
        for pos_cmd, go_cmd, min_ms, label in [
            # Белые: usable=1970, div=20, base=98+1000=1098, hard=1595,
            # soft/2=549. Ошибка «взять binc=0»: base=98, hard=294.
            (
                "position startpos",
                "go wtime 2000 btime 2000 winc 2000 binc 0",
                450.0,
                "winc белых (не binc соперника)",
            ),
            # Чёрные после e2e4: симметрично по binc.
            (
                "position startpos moves e2e4",
                "go wtime 2000 btime 2000 winc 0 binc 2000",
                450.0,
                "binc чёрных (не winc соперника)",
            ),
            # movestogo 1: div=1, base=1970, hard=1595, soft=1595, soft/2=797.
            # Мутант «всегда div=20»: base=98, hard=294.
            (
                "position startpos",
                "go wtime 2000 btime 2000 movestogo 1",
                600.0,
                "movestogo 1",
            ),
        ]:
            engine.send(pos_cmd)
            started = time.perf_counter()
            engine.send(go_cmd)
            line, tm_seen = engine.wait_line(bestmove_predicate, 5.0, f"bestmove {label}")
            tm_fen = AFTER_E2E4_FEN if "moves e2e4" in pos_cmd else STARTPOS_FEN
            assert_pvs_legal_for_fen(tm_fen, tm_seen, f"TM {label}")
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            assert_legal_bestmove(engine, line)
            assert min_ms <= elapsed_ms < 3000.0, (
                f"{label}: elapsed {elapsed_ms:.1f} ms вне окна "
                f"[{min_ms:.0f}, 3000) мс ({go_cmd!r})"
            )
            engine.assert_no_extra_bestmove(0.02)

        engine.send("position startpos")
        started = time.perf_counter()
        engine.send("go wtime 0 btime 0")
        line, tm_seen = engine.wait_line(bestmove_predicate, 3.0, "bestmove zero clock")
        assert_pvs_legal_for_fen(STARTPOS_FEN, tm_seen, "zero clock")
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert_legal_bestmove(engine, line)
        assert elapsed_ms < 1000.0, f"zero clock too slow: {elapsed_ms:.1f} ms"
        engine.assert_no_extra_bestmove(0.02)

        engine.send("position startpos")
        engine.send(
            "go wtime 9223372036854775807 btime 9223372036854775807 "
            "winc 9223372036854775807 binc 9223372036854775807"
        )
        time.sleep(0.05)
        engine.assert_no_extra_bestmove(0.02)
        started = time.perf_counter()
        engine.send("stop")
        line, huge_seen = engine.wait_line(bestmove_predicate, 3.0, "bestmove after huge clock stop")
        assert_pvs_legal_for_fen(STARTPOS_FEN, huge_seen, "huge clock stop")
        stop_ms = (time.perf_counter() - started) * 1000.0
        assert_legal_bestmove(engine, line)
        assert stop_ms < 1000.0, f"huge clock stop too slow: {stop_ms:.1f} ms"
        engine.assert_no_extra_bestmove(0.02)

        engine.send("position startpos")
        engine.send("go movetime 9223372036854775807")
        time.sleep(0.05)
        engine.assert_no_extra_bestmove(0.02)
        started = time.perf_counter()
        engine.send("stop")
        line, huge_seen = engine.wait_line(bestmove_predicate, 3.0, "bestmove after huge movetime stop")
        assert_pvs_legal_for_fen(STARTPOS_FEN, huge_seen, "huge movetime stop")
        stop_ms = (time.perf_counter() - started) * 1000.0
        assert_legal_bestmove(engine, line)
        assert stop_ms < 1000.0, f"huge movetime stop too slow: {stop_ms:.1f} ms"
        engine.assert_no_extra_bestmove(0.02)

        engine.send("position startpos")
        started = time.perf_counter()
        engine.send("go movetime 100")
        line, tm_seen = engine.wait_line(bestmove_predicate, 3.0, "bestmove movetime 100")
        assert_pvs_legal_for_fen(STARTPOS_FEN, tm_seen, "movetime 100")
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert_legal_bestmove(engine, line)
        assert 80.0 <= elapsed_ms < 1000.0, f"movetime 100 вне окна: {elapsed_ms:.1f} ms"
        engine.assert_no_extra_bestmove(0.02)

        # Чёрные на очереди: должен использоваться btime, а не wtime.
        engine.send("position startpos moves e2e4")
        started = time.perf_counter()
        engine.send("go wtime 600000 btime 100 depth 16")
        line, tm_seen = engine.wait_line(bestmove_predicate, 5.0, "bestmove black btime")
        assert_pvs_legal_for_fen(AFTER_E2E4_FEN, tm_seen, "black btime")
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert_legal_bestmove(engine, line)
        assert elapsed_ms < 1000.0, f"btime для чёрных не сработал: {elapsed_ms:.1f} ms"
        engine.assert_no_extra_bestmove(0.02)

        engine.send("position fen rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR b KQkq - 0 1")
        started = time.perf_counter()
        engine.send("go btime 100 depth 16")
        line, tm_seen = engine.wait_line(bestmove_predicate, 5.0, "bestmove black FEN btime")
        assert_pvs_legal_for_fen(
            "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR b KQkq - 0 1",
            tm_seen,
            "black FEN btime",
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert_legal_bestmove(engine, line)
        assert elapsed_ms < 1000.0, f"btime по FEN не сработал: {elapsed_ms:.1f} ms"
        engine.assert_no_extra_bestmove(0.02)

        # U1: TM при наличии depth: малые часы ограничивают поиск, а не depth 16.
        engine.send("position startpos")
        started = time.perf_counter()
        engine.send("go wtime 100 btime 100 depth 16")
        line, tm_seen = engine.wait_line(bestmove_predicate, 5.0, "bestmove TM with depth")
        assert_pvs_legal_for_fen(STARTPOS_FEN, tm_seen, "TM with depth")
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert_legal_bestmove(engine, line)
        assert elapsed_ms < 1000.0, f"TM не ограничил depth 16: {elapsed_ms:.1f} ms"
        engine.assert_no_extra_bestmove(0.02)

        # FEN + ходы.
        engine.send(
            "position fen r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1 "
            "moves e1g1"
        )
        line = current_fen(engine)
        expected = "fen: r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R4RK1 b kq - 1 1"
        assert line == expected, line
        assert engine.proc.poll() is None, "engine crashed on castling move"

        # R25 LOW: INT_MAX-счётчики вживую. Стартовая доска с
        # halfmove=fullmove=INT_MAX: движок обязан принять position
        # (оракул: валидная подавляющая команда, не «невалидная») и
        # насытить счётчики на INT_MAX вместо переполнения.
        # Тихие ходы конями g1f3 g8f6 насыщают ОБА счётчика — проверяем
        # показом `d`. Для поиска та же доска/счётчики с ходами пешек
        # e2e4 e7e5 (halfmove сбрасывается в 0, fullmove остаётся
        # насыщенным INT_MAX): go depth 1 даёт легальный bestmove и
        # легальный PV.
        # R26 LOW: сам INT_MAX-корень — известная ничья (halfmove>=100,
        # Fifty). После production-фикса fallback-ход входит в PV,
        # поэтому строгий оракул пустого PV на нетерминальных корнях
        # НЕ ослабляем: поиск прямо на этой позиции обязан отдать
        # info depth с непустым pv, pv[0]==bestmove (ниже).
        int_max_live_fen = (
            "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - "
            "2147483647 2147483647"
        )
        quiet_cmd = f"position fen {int_max_live_fen} moves g1f3 g8f6"
        assert is_valid_position_command(quiet_cmd.split()), quiet_cmd
        engine.send(quiet_cmd)
        assert current_fen(engine) == (
            "fen: rnbqkb1r/pppppppp/5n2/8/8/5N2/PPPPPPPP/RNBQKB1R w KQkq - "
            "2147483647 2147483647"
        )
        pawn_cmd = f"position fen {int_max_live_fen} moves e2e4 e7e5"
        assert is_valid_position_command(pawn_cmd.split()), pawn_cmd
        engine.send(pawn_cmd)
        saturated_fen = (
            "rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq e6 "
            "0 2147483647"
        )
        assert current_fen(engine) == f"fen: {saturated_fen}"
        engine.send("go depth 1")
        line, seen = engine.wait_line(
            bestmove_predicate, 5.0, "bestmove INT_MAX saturated position"
        )
        assert_pvs_legal_for_fen(saturated_fen, seen, "INT_MAX saturated depth 1")
        assert_legal_bestmove(engine, line)
        engine.assert_no_extra_bestmove(0.02)

        # R26 LOW: поиск на самих known-draw корнях. info depth обязан
        # нести непустой PV из одного fallback-хода, pv[0]==bestmove,
        # bestmove легален по независимому оракулу. Пустой PV здесь
        # недопустим: легальные ходы есть (fen_has_legal_move), bestmove
        # не 0000, fallback существует — строгий оракул сохранён.
        for draw_fen, go_cmd in (
            (int_max_live_fen, "go depth 1"),
            ("8/8/4k3/8/8/8/8/4K3 w - - 100 1", "go depth 1"),
        ):
            assert fen_has_legal_move(draw_fen), draw_fen
            engine.send(f"position fen {draw_fen}")
            engine.send(go_cmd)
            line, seen = engine.wait_line(
                bestmove_predicate, 5.0, f"bestmove known-draw root {draw_fen!r}"
            )
            assert_pvs_legal_for_fen(draw_fen, seen, f"known-draw root {go_cmd!r}")
            draw_infos = [s for s in seen if s.startswith("info depth ")]
            assert draw_infos, seen
            draw_move = line.split()[1]
            assert draw_move != "0000", (draw_fen, line, seen)
            for info_line in draw_infos:
                draw_pv = validate_info_depth_line(info_line)
                assert draw_pv, (draw_fen, info_line, seen)
                assert draw_pv[0] == draw_move, (draw_fen, info_line, line)
            assert is_legal_move_independent(draw_fen, draw_move), (
                draw_fen,
                line,
                seen,
            )
            engine.assert_no_extra_bestmove(0.02)

        # U7: регистронезависимость команд/опций, ключевые слова go и setoption;
        # FEN-часть (фигуры/права рокировки) не должна портиться.
        engine.send("UCI")
        name, uci_seen = engine.wait_line(lambda s: s == "uciok", 30.0, "uciok after UCI")
        assert any(s.startswith("id name Pike") for s in uci_seen), uci_seen
        assert name == "uciok"
        engine.send("IsReady")
        engine.expect_prefix("readyok", 5.0)
        engine.send("UCINEWGAME")
        engine.send("IsReady")
        engine.expect_prefix("readyok", 5.0)
        engine.send("SETOPTION NAME HASH VALUE 8")
        engine.send("SETOPTION name hash value 4")
        engine.send("IsReady")
        engine.expect_prefix("readyok", 5.0)
        engine.send("SETOPTION NAME HASH VALUE 0")
        line, _ = engine.wait_line(
            lambda s: "invalid Hash value" in s, 2.0, "invalid Hash value uppercase"
        )
        assert line == "info string invalid Hash value", line

        engine.send("POSITION STARTPOS MOVES e2e4")
        assert current_fen(engine) == (
            "fen: rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1"
        )
        # Регрессия 7-го цикла: ходы в position ... moves нормализуются к
        # нижнему регистру, как в searchmoves (E2E4/E2e4 раньше давали
        # "illegal move").
        for move_token in ("E2E4", "E2e4"):
            engine.send(f"position startpos moves {move_token}")
            assert current_fen(engine) == (
                "fen: rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1"
            ), move_token
        engine.send("PERFT 1")
        line, _ = engine.wait_line(lambda s: match_perft(s, 1, 20), 5.0, "PERFT 1")
        assert match_perft(line, 1, 20), line

        engine.send(
            "POSITION FEN r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/"
            "PPPBBPPP/R3K2R w KQkq - 0 1"
        )
        assert current_fen(engine) == (
            "fen: r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/"
            "PPPBBPPP/R3K2R w KQkq - 0 1"
        )

        engine.send("GO DEPTH 1")
        line, seen = engine.wait_line(bestmove_predicate, 5.0, "bestmove GO DEPTH 1")
        assert_legal_bestmove(engine, line)
        assert info_depths(seen) and max(info_depths(seen)) <= 1, seen
        engine.assert_no_extra_bestmove(0.02)

        # Окно 80..1000 мс — дополнительная проверка именно таймера movetime
        # (нижняя граница ловит досрочную остановку, верхняя — зависание).
        # Само распознавание MOVETIME детерминированно доказано reject-тестом
        # "GO MOVETIME abc" выше, без зависимости от скорости машины.
        engine.send("position startpos")
        started = time.perf_counter()
        engine.send("GO MOVETIME 100")
        line, _ = engine.wait_line(bestmove_predicate, 3.0, "bestmove GO MOVETIME")
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert_legal_bestmove(engine, line)
        assert 80.0 <= elapsed_ms < 1000.0, (
            f"GO MOVETIME 100 вне окна 80..1000 мс: {elapsed_ms:.1f} ms"
        )
        engine.assert_no_extra_bestmove(0.02)

        # Как lowercase-аналог TM+depth: малые часы в верхнем регистре
        # ограничивают поиск (быстро и глубина << 16), иначе depth 16
        # не уложился бы в окно. Распознавание ключевых слов верхнего
        # регистра при этом уже доказано reject-тестами выше
        # (GO MOVETIME/WTIME/DEPTH/NODES с невалидными значениями);
        # этот блок — лишь дополнительная тайминг-проверка их действия.
        engine.send("position startpos")
        started = time.perf_counter()
        engine.send("GO WTIME 100 BTIME 100 WINC 10 BINC 10 MOVETOGO 2 DEPTH 16")
        line, seen = engine.wait_line(bestmove_predicate, 5.0, "bestmove uppercase TM keywords")
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        assert_legal_bestmove(engine, line)
        assert elapsed_ms < 1000.0, (
            f"uppercase TM не ограничил DEPTH 16: {elapsed_ms:.1f} ms"
        )
        tm_depths = info_depths(seen)
        assert tm_depths and max(tm_depths) < 16, seen
        engine.assert_no_extra_bestmove(0.02)

        engine.send("position startpos")
        engine.send("GO NODES 100")
        line, seen = engine.wait_line(bestmove_predicate, 5.0, "bestmove GO NODES 100")
        nodes_values = info_nodes(seen)
        assert nodes_values and max(nodes_values) <= 100, nodes_values
        assert_legal_bestmove(engine, line)
        engine.assert_no_extra_bestmove(0.02)

        # STOP: та же медианная схема, что и у lowercase stop.
        check_stop_latency(engine, "GO INFINITE", "STOP")

        # U4: стресс на гонку suppress_bestmove при естественном завершении
        # конечного поиска: go depth 1 + немедленные position/ucinewgame.
        # Если поиск успел завершиться до команды, один bestmove допустим;
        # после readyok и дублей быть не должно.
        start_fen = "fen: rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
        e2e4_fen = "fen: rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1"
        for i in range(30):
            use_position = i % 2 == 0
            cmd = "position startpos moves e2e4" if use_position else "ucinewgame"
            expected_fen = e2e4_fen if use_position else start_fen
            engine.send("position startpos")
            engine.send(f"go depth 1\n{cmd}\nisready")
            _, seen = engine.wait_line(lambda s: s == "readyok", 5.0, "readyok in U4 stress")
            best = [s for s in seen if s.startswith("bestmove ")]
            assert len(best) <= 1, (i, cmd, seen)
            if best:
                assert_live_bestmove(best[0])
            # Допустимый единственный bestmove уже разобран выше: гасим его
            # в сохранённых неожиданных, иначе assert_no_extra_bestmove ниже
            # сработает ложно. В остальных местах гашения нет.
            engine.acknowledge_bestmoves(best)
            assert current_fen(engine) == expected_fen, (i, cmd)
            engine.assert_no_extra_bestmove(0.02)

        # Детерминированно активный поиск глушится position/ucinewgame:
        # go infinite сам не завершается, поэтому bestmove до readyok
        # невозможен без гонки с естественным концом конечного лимита.
        for cmd in ("position startpos moves e2e4", "ucinewgame"):
            engine.send("position startpos")
            engine.send(f"go infinite\n{cmd}\nisready")
            _, seen = engine.wait_line(
                lambda s: s == "readyok", 5.0, f"readyok infinite active {cmd}"
            )
            assert not any(s.startswith("bestmove ") for s in seen), (cmd, seen)
            engine.assert_no_extra_bestmove(0.02)

        # U4: go depth 1 + немедленные quit/EOF. Гонка: поиск глубиной 1
        # может легитимно успеть напечатать свой единственный bestmove до
        # того, как главный поток прочтёт quit/EOF и погасит поиск
        # (последовательное поведение, как в соседнем U4-стрессе выше).
        # Допустим <=1 валидный bestmove; дублей и любого вывода после
        # него/после выхода быть не должно, stderr пуст.
        for mode in ("quit", "eof"):
            stress = Engine(sys.argv[1])
            try:
                stress.send("uci")
                stress.expect_prefix("uciok", 30.0)
                stress.send("position startpos")
                if mode == "quit":
                    stress.send("go depth 1\nquit")
                else:
                    stress.send("go depth 1")
                    assert stress.proc.stdin is not None
                    stress.proc.stdin.close()
                code = stress.wait_exit(5.0)
                assert code == 0, f"{mode} stress exit code {code}"
                # wait_exit уже джойнил потоки чтения; добьёмся их конца,
                # чтобы очередь была точно финальной (stdout закрыт).
                stress.stdout_thread.join(timeout=2.0)
                stress.stderr_thread.join(timeout=2.0)
                assert not stress.stdout_thread.is_alive(), f"{mode}: stdout reader stuck"
                assert not stress.stderr_thread.is_alive(), f"{mode}: stderr reader stuck"
                drained = stress.drain_queue()
                stashed = list(stress.unexpected_bestmoves)
                drained_best = [s for s in drained if s.startswith("bestmove ")]
                best = drained_best + stashed
                assert len(best) <= 1, (mode, drained, stashed)
                if drained_best:
                    assert_live_bestmove(drained_best[0])
                    # Единственный bestmove — последняя строка: после него
                    # нет ни дублей, ни повторного поискового вывода.
                    assert drained[-1] == drained_best[0], (mode, drained)
                if stashed:
                    assert_live_bestmove(stashed[0])
                # Кроме info/bestmove, на этом отрезке движку печатать нечего.
                assert all(
                    s.startswith("info depth ") or s.startswith("bestmove ")
                    for s in drained
                ), (mode, drained)
                assert max(info_depths(drained), default=0) <= 1, (mode, drained)
                # Допустимый единственный bestmove разобран: гасим его в
                # сохранённых неожиданных, очередь уже осушена выше.
                stress.acknowledge_bestmoves(best)
                stress.assert_no_extra_bestmove(0.02)
                assert not stress.stderr_lines, (
                    f"{mode} stderr not empty: {stress.stderr_lines!r}"
                )
            finally:
                stress.close()

        # QUIT (регистронезависимо) во время infinite: процесс должен завершиться
        # чисто и быстро, без bestmove.
        engine.send("position startpos")
        engine.send("GO INFINITE")
        time.sleep(0.1)
        engine.send("QUIT")
        try:
            code = engine.wait_exit(2.0)
        except subprocess.TimeoutExpired:
            raise AssertionError("engine did not exit on QUIT during search") from None
        assert code == 0, f"exit code {code}"
        engine.assert_no_extra_bestmove(0.1)
        assert not engine.stderr_lines, f"stderr not empty: {engine.stderr_lines!r}"

        # EOF во время поиска: выход без bestmove и без зависания.
        eof_engine = Engine(sys.argv[1])
        try:
            eof_engine.send("uci")
            eof_engine.expect_prefix("uciok", 30.0)
            eof_engine.send("go infinite")
            time.sleep(0.1)
            assert eof_engine.proc.stdin is not None
            eof_engine.proc.stdin.close()
            code = eof_engine.wait_exit(3.0)
            assert code == 0, f"EOF exit code {code}"
            eof_engine.assert_no_extra_bestmove(0.2)
            assert not eof_engine.stderr_lines, f"stderr not empty: {eof_engine.stderr_lines!r}"
        finally:
            eof_engine.close()
    finally:
        engine.close()

    print("uci smoke ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
