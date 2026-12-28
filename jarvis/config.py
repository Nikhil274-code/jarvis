import copy
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.yaml"
_read: dict[Path, tuple[tuple, dict]] = {}   # path -> (what the file looked like, what was in it)


def load_config(path: Path = CONFIG_PATH) -> dict:
    """A copy each time, for the caller to change. The file is only read again once it has changed: parsing it takes 8 ms, and one request asked for it
    several times over (26 December)."""
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")
    stat = path.stat()
    now = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
    if (kept := _read.get(path)) and kept[0] == now:
        return copy.deepcopy(kept[1])
    with path.open() as f:
        config = yaml.safe_load(f)
    if not isinstance(config, dict):
        raise ValueError(f"{path} must contain a YAML mapping, got {type(config).__name__}")
    _read[path] = (now, config)
    return copy.deepcopy(config)
