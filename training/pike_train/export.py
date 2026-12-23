"""Экспорт B1 в версионный бинарный формат для C++-инференса (PKBN v1)."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
from pathlib import Path

import numpy as np
import torch
from torch import nn

from .config import load_config
from .data import INPUT_SIZE
from .model import build_model

MAGIC = b"PKBN"
VERSION = 1
ARCH_B1 = 1
ACTIVATION_CODES = {"relu": 0, "silu": 1, "gelu": 2}
HEADER_FORMAT = "<4sIIIIIIIQ32s"
HEADER_SIZE = struct.calcsize(HEADER_FORMAT)
LAYER_HEADER_FORMAT = "<II"


def _activation(x: np.ndarray, name: str) -> np.ndarray:
    if name == "relu":
        return np.maximum(x, 0.0)
    if name == "silu":
        return x / (1.0 + np.exp(-x))
    if name == "gelu":
        return 0.5 * x * (1.0 + np.vectorize(math.erf)(x / math.sqrt(2.0)))
    raise ValueError(f"неизвестная активация: {name!r}")


def export_model(model: nn.Module, path: str | Path) -> dict:
    """Записать B1 (только Linear + активация, без dropout/norm) в PKBN v1."""
    if not hasattr(model, "net") or not isinstance(model.net, nn.Sequential):
        raise ValueError("экспорт поддерживает только B1 с nn.Sequential")
    linears: list[nn.Linear] = []
    for module in model.net:
        if isinstance(module, nn.Dropout) or isinstance(module, nn.LayerNorm):
            raise ValueError("экспорт B1 с dropout/LayerNorm не поддерживается")
        if isinstance(module, nn.Linear):
            linears.append(module)
    if len(linears) < 2:
        raise ValueError("в B1 должно быть минимум два Linear-слоя")
    activation = getattr(model, "activation", None)
    if activation not in ACTIVATION_CODES:
        raise ValueError(f"неизвестная активация модели: {activation!r}")
    first_in = linears[0].in_features
    last_out = linears[-1].out_features
    if first_in != INPUT_SIZE or last_out != 1:
        raise ValueError(f"неожиданные размеры B1: вход {first_in}, выход {last_out}")
    for prev, nxt in zip(linears, linears[1:], strict=False):
        if prev.out_features != nxt.in_features:
            raise ValueError("размеры Linear-слоёв не стыкуются")

    payload = bytearray()
    for layer in linears:
        out_dim, in_dim = layer.out_features, layer.in_features
        weight = layer.weight.detach().cpu().contiguous().numpy().astype("<f4", copy=False)
        bias = layer.bias.detach().cpu().contiguous().numpy().astype("<f4", copy=False)
        if weight.shape != (out_dim, in_dim) or bias.shape != (out_dim,):
            raise ValueError("неожиданная форма весов Linear-слоя")
        payload += struct.pack(LAYER_HEADER_FORMAT, out_dim, in_dim)
        payload += weight.tobytes(order="C")
        payload += bias.tobytes(order="C")

    digest = hashlib.sha256(payload).digest()
    header = struct.pack(
        HEADER_FORMAT,
        MAGIC,
        VERSION,
        ARCH_B1,
        ACTIVATION_CODES[activation],
        INPUT_SIZE,
        1,
        len(linears),
        0,
        len(payload),
        digest,
    )
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + bytes(payload))
    data = path.read_bytes()
    return {
        "path": str(path),
        "sha256": hashlib.sha256(data).hexdigest(),
        "size": len(data),
        "activation": activation,
        "layers": [[layer.in_features, layer.out_features] for layer in linears],
    }


def read_network(path: str | Path) -> dict:
    """Прочитать PKBN v1 обратно (для тестов и Python-эталона)."""
    data = Path(path).read_bytes()
    if len(data) < HEADER_SIZE:
        raise ValueError("файл сети короче заголовка")
    fields = struct.unpack(HEADER_FORMAT, data[:HEADER_SIZE])
    (
        magic,
        version,
        arch,
        activation_code,
        input_size,
        output_size,
        num_layers,
        _reserved,
        payload_size,
        digest,
    ) = fields
    if magic != MAGIC or version != VERSION or arch != ARCH_B1:
        raise ValueError("неподдерживаемый заголовок сети")
    payload = data[HEADER_SIZE:]
    if len(payload) != payload_size or hashlib.sha256(payload).digest() != digest:
        raise ValueError("размер или sha256 payload не совпали")
    names = {code: name for name, code in ACTIVATION_CODES.items()}
    if activation_code not in names:
        raise ValueError("неизвестная активация в заголовке")
    layers: list[tuple[np.ndarray, np.ndarray]] = []
    offset = 0
    for _ in range(num_layers):
        if offset + struct.calcsize(LAYER_HEADER_FORMAT) > len(payload):
            raise ValueError("усечённый заголовок слоя")
        out_dim, in_dim = struct.unpack(
            LAYER_HEADER_FORMAT, payload[offset : offset + struct.calcsize(LAYER_HEADER_FORMAT)]
        )
        offset += struct.calcsize(LAYER_HEADER_FORMAT)
        w_bytes = out_dim * in_dim * 4
        b_bytes = out_dim * 4
        if offset + w_bytes + b_bytes > len(payload):
            raise ValueError("усечённый payload слоя")
        weight = np.frombuffer(payload, dtype="<f4", count=out_dim * in_dim, offset=offset)
        weight = weight.reshape(out_dim, in_dim).astype(np.float32)
        offset += w_bytes
        bias = np.frombuffer(payload, dtype="<f4", count=out_dim, offset=offset).astype(np.float32)
        offset += b_bytes
        layers.append((weight, bias))
    if offset != len(payload):
        raise ValueError("лишние байты payload")
    return {
        "activation": names[activation_code],
        "input_size": input_size,
        "output_size": output_size,
        "layers": layers,
    }


def forward_network(network: dict, x: np.ndarray) -> np.ndarray:
    """Плотный forward по прочитанной сети: x — массив [n, input_size]."""
    h = np.asarray(x, dtype=np.float32)
    activation = network["activation"]
    for idx, (weight, bias) in enumerate(network["layers"]):
        h = h @ weight.T + bias
        if idx + 1 < len(network["layers"]):
            h = _activation(h, activation).astype(np.float32)
    return h.reshape(-1)


def main() -> None:
    parser = argparse.ArgumentParser(description="Экспорт B1 PyTorch -> PKBN v1")
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--weights", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    cfg = load_config(args.config)
    model = build_model(cfg)
    state = torch.load(args.weights, map_location="cpu", weights_only=True)
    model.load_state_dict(state)
    model.eval()
    info = export_model(model, args.out)
    print(json.dumps(info, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
