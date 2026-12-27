"""Free Voice Agent helper: filler-word cleanup and optional local faster-whisper STT."""

from __future__ import annotations

import re
import tempfile
from pathlib import Path

FILLER_RE = re.compile(r"\b(um+|uh+|er+|ah+|like,?\s+|you know,?\s+)\b", re.IGNORECASE)


def clean_filler_words(text: str) -> str:
    cleaned = FILLER_RE.sub("", text)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    if cleaned and cleaned[-1] not in ".?!":
        cleaned += "."
    return cleaned[:1].upper() + cleaned[1:] if cleaned else ""


def transcribe_audio_local(audio_bytes: bytes, model_size: str = "base") -> tuple[str, str]:
    try:
        from faster_whisper import WhisperModel  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "Local faster-whisper is not installed. Use Browser Web Speech API (default on Vercel) "
            "or run `pip install faster-whisper` locally."
        ) from exc

    with tempfile.NamedTemporaryFile(suffix=".webm", delete=False) as tmp:
        tmp.write(audio_bytes)
        tmp_path = Path(tmp.name)

    try:
        model = WhisperModel(model_size, device="cpu", compute_type="int8")
        segments, _ = model.transcribe(str(tmp_path), beam_size=1)
        raw = " ".join(seg.text.strip() for seg in segments).strip()
        return raw, clean_filler_words(raw)
    finally:
        tmp_path.unlink(missing_ok=True)
