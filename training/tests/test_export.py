"""Тесты экспорта B1 в PKBN v1 и чтения формата."""

from __future__ import annotations

import struct
import sys
from pathlib import Path

import numpy as np
import pytest
import torch

TRAINING_DIR = Path(__file__).resolve().parents[1]
if str(TRAINING_DIR) not in sys.path:
    sys.path.insert(0, str(TRAINING_DIR))

from pike_train.data import INPUT_SIZE
from pike_train.export import (
    HEADER_FORMAT,
    HEADER_SIZE,
    MAGIC,
    VERSION,
    export_model,
    forward_network,
    read_network,
)
from pike_train.model import B1


def _tiny_model() -> B1:
    torch.manual_seed(7)
    return B1(hidden=(8, 4), activation="silu").eval()


def test_export_roundtrip_matches_torch(tmp_path: Path) -> None:
    model = _tiny_model()
    out = tmp_path / "tiny.pkbn"
    info = export_model(model, out)
    assert info["activation"] == "silu"
    assert info["layers"] == [[INPUT_SIZE, 8], [8, 4], [4, 1]]
    data = out.read_bytes()
    assert data[:4] == MAGIC
    header = struct_unpack(data)
    assert header[1] == VERSION
    assert header[8] == len(data) - HEADER_SIZE

    net = read_network(out)
    rng = np.random.default_rng(1)
    x = rng.random((3, INPUT_SIZE), dtype=np.float32)
    with torch.no_grad():
        expected = model(torch.from_numpy(x)).numpy()
    actual = forward_network(net, x)
    np.testing.assert_allclose(actual, expected, rtol=1e-5, atol=1e-5)


def struct_unpack(data: bytes) -> tuple:
    return struct.unpack(HEADER_FORMAT, data[:HEADER_SIZE])


def test_export_rejects_checksum_and_magic(tmp_path: Path) -> None:
    out = tmp_path / "tiny.pkbn"
    export_model(_tiny_model(), out)
    data = bytearray(out.read_bytes())
    data[-1] ^= 0x01
    bad = tmp_path / "bad.pkbn"
    bad.write_bytes(bytes(data))
    with pytest.raises(ValueError, match="sha256|размер"):
        read_network(bad)
    data[0:4] = b"NOPE"
    bad.write_bytes(bytes(data))
    with pytest.raises(ValueError):
        read_network(bad)
