"""Gemma 4 E4B's per-layer embedding table (1.5 GB of its 4.3 GB of weights) read from the model file on disk
instead of held in memory.

Each token needs only its own row of the table (~6 KB), so the table stays in the file, mapped read-only: macOS
keeps the rows in use in its file cache and doesn't count them against Jarvis. The rows are dequantized on the GPU
exactly as mlx's QuantizedEmbedding does, so the model's output is unchanged bit for bit.
"""

import json
import struct

import mlx.core as mx
import mlx.nn as nn
import numpy as np

DTYPES = {"U32": np.uint32, "BF16": np.uint16, "F16": np.float16, "F32": np.float32}  # bf16 is viewed below


def _tensors(path: str) -> tuple[dict, int]:
    """A safetensors file's header (name -> dtype, shape, byte range) and where its data starts."""
    with open(path, "rb") as f:
        size = struct.unpack("<Q", f.read(8))[0]
        return json.loads(f.read(size)), 8 + size


def _mapped(path: str, header: dict, start: int, name: str) -> np.ndarray:
    info = header[name]
    begin, end = info["data_offsets"]
    dtype = DTYPES[info["dtype"]]
    return np.memmap(path, dtype=dtype, mode="r", offset=start + begin, shape=tuple(info["shape"]))


class DiskQuantizedEmbedding(nn.Module):
    """Stands in for nn.QuantizedEmbedding; its arrays are numpy views of the file, which mlx doesn't see as
    parameters, so loading and evaluating the model never reads them into memory."""

    def __init__(self, path: str, prefix: str, group_size: int, bits: int, mode: str = "affine"):
        super().__init__()
        header, start = _tensors(path)
        self.group_size, self.bits, self.mode = group_size, bits, mode
        self._weight = _mapped(path, header, start, f"{prefix}.weight")
        self._scales = _mapped(path, header, start, f"{prefix}.scales")
        self._biases = _mapped(path, header, start, f"{prefix}.biases") if f"{prefix}.biases" in header else None
        self._bf16 = header[f"{prefix}.scales"]["dtype"] == "BF16"

    def _rows(self, table: np.ndarray, ids: np.ndarray) -> mx.array:
        rows = mx.array(np.ascontiguousarray(table[ids]))
        return rows.view(mx.bfloat16) if self._bf16 and table is not self._weight else rows

    def __call__(self, x: mx.array) -> mx.array:
        ids = np.array(x)  # waits for the token ids; each is one row of the file
        return mx.dequantize(self._rows(self._weight, ids), scales=self._rows(self._scales, ids),
                             biases=self._rows(self._biases, ids) if self._biases is not None else None,
                             group_size=self.group_size, bits=self.bits, mode=self.mode)


def offload_per_layer_embedding(model, model_file: str, quantization: dict) -> bool:
    """Swaps the loaded (still lazy, unread) table for the on-disk one. False if this model has none."""
    inner = getattr(getattr(model, "language_model", None), "model", None)
    if inner is None or getattr(inner, "embed_tokens_per_layer", None) is None:
        return False
    if not isinstance(inner.embed_tokens_per_layer, nn.QuantizedEmbedding):
        return False
    inner.embed_tokens_per_layer = DiskQuantizedEmbedding(
        model_file, "language_model.model.embed_tokens_per_layer", quantization["group_size"],
        quantization["bits"], quantization.get("mode", "affine"))
    return True
