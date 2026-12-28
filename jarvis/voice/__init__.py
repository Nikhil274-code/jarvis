from jarvis.voice.base import Speaker

ENGINES = ("elevenlabs", "kokoro", "macos_say", "silent")


def make_speaker(config: dict) -> Speaker:
    vc = config["voice"]
    engine = vc["engine"]
    if engine == "elevenlabs":
        from jarvis.voice.elevenlabs import ElevenLabsSpeaker
        return ElevenLabsSpeaker(vc)
    if engine == "kokoro":
        from jarvis.voice.kokoro import KokoroSpeaker
        return KokoroSpeaker()
    if engine == "macos_say":
        from jarvis.voice.macos_say import MacSaySpeaker
        return MacSaySpeaker(vc)
    if engine == "silent":
        from jarvis.voice.base import SilentSpeaker
        return SilentSpeaker()
    raise ValueError(f"Unknown voice.engine {engine!r} in config.yaml (known: {', '.join(ENGINES)})")
