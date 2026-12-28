"""Saves an 8-bit copy of the Whisper model Jarvis hears with, made from the 16-bit one already downloaded, into
models/whisper-large-v3-turbo-8bit. Loaded from there, Whisper takes ~0.8 GB instead of ~1.5 GB and never holds both
copies at once (for the 8 GB budget, 2026-12-10). Hearing was checked to be as good: tmp/whisper_8bit_check.py.

    .venv/bin/python scripts/make_whisper_8bit.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import mlx.core as mx  # noqa: E402
import mlx.nn as nn  # noqa: E402
from huggingface_hub import snapshot_download  # noqa: E402
from mlx.utils import tree_flatten  # noqa: E402
from mlx_whisper.load_models import load_model  # noqa: E402

SOURCE = "mlx-community/whisper-large-v3-turbo"
OUT = Path(__file__).resolve().parent.parent / "models" / "whisper-large-v3-turbo-8bit"
QUANT = {"group_size": 64, "bits": 8}

src = Path(snapshot_download(SOURCE, local_files_only=True))  # the copy already on this Mac; nothing is downloaded
model = load_model(str(src), mx.float16)
nn.quantize(model, **QUANT,
            class_predicate=lambda _, m: isinstance(m, (nn.Linear, nn.Embedding)) and m.weight.shape[-1] % 64 == 0)
OUT.mkdir(parents=True, exist_ok=True)
mx.save_safetensors(str(OUT / "weights.safetensors"), dict(tree_flatten(model.parameters())))
config = json.loads((src / "config.json").read_text())
config["quantization"] = QUANT
(OUT / "config.json").write_text(json.dumps(config, indent=1))
size = (OUT / "weights.safetensors").stat().st_size / 2**20
print(f"saved {OUT} ({size:.0f} MB)")
