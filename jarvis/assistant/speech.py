"""Offline speech-to-text with faster-whisper (optional dependency)."""
from __future__ import annotations

import io
import threading

import config

_model = None
_lock = threading.Lock()


def available() -> bool:
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        return False
    return True


def _get_model():
    global _model
    with _lock:
        if _model is None:
            from faster_whisper import WhisperModel

            device = config.WHISPER_DEVICE
            if device == "auto":
                try:
                    import ctranslate2

                    device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
                except Exception:  # noqa: BLE001
                    device = "cpu"
            compute = "float16" if device == "cuda" else "int8"
            _model = WhisperModel(config.WHISPER_MODEL, device=device, compute_type=compute)
        return _model


def warm_up() -> None:
    if available():
        _get_model()


def transcribe(audio: bytes) -> str:
    """Transcribe an audio clip (webm/ogg/wav - anything ffmpeg/PyAV can decode)."""
    model = _get_model()
    segments, _info = model.transcribe(
        io.BytesIO(audio),
        language="en" if config.WHISPER_MODEL.endswith(".en") else None,
        beam_size=1,
        vad_filter=True,
        initial_prompt=f"{config.ASSISTANT_NAME}, hey {config.ASSISTANT_NAME}.",
    )
    return " ".join(s.text.strip() for s in segments).strip()
