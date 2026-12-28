"""Audio in: microphone, wake word, recording, speech to text."""

import importlib.util
import sys
import types

# openWakeWord's package imports its verifier-training module on import, and with it scipy and scikit-learn
# (~130 MB that stayed for as long as Jarvis ran). Jarvis only detects the wake word, so that module is
# a stand-in here that loads the real one the first time anything in it is used (scripts/train_my_voice.py).
_NAME = "openwakeword.custom_verifier_model"
if _NAME not in sys.modules and (_spec := importlib.util.find_spec("openwakeword")) and _spec.submodule_search_locations:
    _real: list = []

    def _load_real():
        if not _real:
            path = f"{list(_spec.submodule_search_locations)[0]}/custom_verifier_model.py"
            spec = importlib.util.spec_from_file_location(_NAME + "_real", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            _real.append(module)
        return _real[0]

    _stub = types.ModuleType(_NAME)
    _stub.train_custom_verifier = lambda *a, **k: _load_real().train_custom_verifier(*a, **k)
    def _getattr(name: str):
        # The import system asks modules for __path__, __spec__... : those must not load the real one.
        if name.startswith("__"):
            raise AttributeError(name)
        return getattr(_load_real(), name)

    _stub.__getattr__ = _getattr
    sys.modules[_NAME] = _stub
