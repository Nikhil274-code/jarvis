from jarvis.brain.base import Brain


def make_brain(config: dict) -> Brain:
    """The brain as the main process uses it: the model itself runs in the model process."""
    from jarvis.brain.remote import RemoteBrain
    return RemoteBrain(config)


def make_local_brain(config: dict) -> Brain:
    """The model in this process (the model process's side of RemoteBrain)."""
    backend = config["brain"]["backend"]
    if backend == "gemma_mlx":
        from jarvis.brain.gemma_mlx import GemmaMLXBrain
        return GemmaMLXBrain(config)
    if backend == "qwen_mlx":
        from jarvis.brain.qwen_mlx import QwenMLXBrain
        return QwenMLXBrain(config)
    if backend == "lfm_mlx":
        from jarvis.brain.lfm_mlx import LfmMLXBrain
        return LfmMLXBrain(config)
    raise ValueError(f"Unknown brain.backend {backend!r} in config.yaml (known: gemma_mlx, qwen_mlx, lfm_mlx)")
