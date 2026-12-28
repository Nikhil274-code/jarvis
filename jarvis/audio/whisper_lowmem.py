"""Whisper's audio encoder with mlx's fused attention.

The encoder always reads 30 s of audio (1,500 positions). mlx-whisper writes out each layer's full attention
table (20 heads x 1,500 x 1,500, plus a float32 copy for the softmax) only to throw it away; the fused kernel
never builds it. Each layer is also worked out as it is built. On 7 test sentences: same words, peak 1.46 -> 0.95 GB, 0.40 -> 0.31 s (tmp/results/2026-12-11-whisper-memory-both.txt).
"""

import mlx.core as mx
import mlx.nn as nn
from mlx_whisper import whisper

_original = {}
MODE = "both"  # fused attention, each layer worked out as it is built. "fused" / "layers": one of the two (for checks)


def _fused_block(block, x):
    a = block.attn
    h = block.attn_ln(x)
    n, t, d = h.shape
    heads = a.n_head

    def split(z):
        return z.reshape(n, t, heads, -1).transpose(0, 2, 1, 3)
    out = mx.fast.scaled_dot_product_attention(split(a.query(h)), split(a.key(h)), split(a.value(h)),
                                               scale=(d // heads) ** -0.5)
    x = x + a.out(out.transpose(0, 2, 1, 3).reshape(n, t, d))
    return x + block.mlp2(nn.gelu(block.mlp1(block.mlp_ln(x))))


def _encoder_call(self, x):
    x = nn.gelu(self.conv1(x))
    x = nn.gelu(self.conv2(x))
    assert x.shape[1:] == self._positional_embedding.shape, "incorrect audio shape"
    x = x + self._positional_embedding
    for block in self.blocks:
        if MODE in ("fused", "both"):
            x = _fused_block(block, x)
            if MODE == "both":
                mx.eval(x)
        else:
            x, _, _ = block(x)
            mx.eval(x)
    return self.ln_post(x)


def install():
    if not _original:
        _original["enc"] = whisper.AudioEncoder.__call__
    whisper.AudioEncoder.__call__ = _encoder_call


def uninstall():
    if _original:
        whisper.AudioEncoder.__call__ = _original["enc"]
