"""Download the wake-word model files into the folder named in config.yaml."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from openwakeword.utils import download_models  # noqa: E402

from jarvis.config import ROOT, load_config  # noqa: E402

ww = load_config()["wakeword"]
target = ROOT / ww["model_dir"]
download_models([ww["model"]], target_directory=str(target))
for tflite in target.glob("*.tflite"):  # Jarvis runs the ONNX versions only
    tflite.unlink()
print(f"Wake-word models are in {target}")
