import logging
import math
from pathlib import Path
from typing import Optional, Union
from pydantic import BaseModel, Field

from config.settings import get_settings

logger = logging.getLogger("Transcriber")

# In-process model cache to avoid reloading Whisper or re-probing CUDA on repeated calls
_WHISPER_MODEL_CACHE: dict[tuple[str, str, str], object] = {}
_CUDA_PROBED_OK: Optional[bool] = None


def clear_whisper_cache() -> None:
    """Release cached Whisper models from RAM."""
    _WHISPER_MODEL_CACHE.clear()

class SubtitleSegment(BaseModel):
    id: int
    start: float
    end: float
    text: str

    @property
    def start_srt_time(self) -> str:
        return format_timestamp_srt(self.start)

    @property
    def end_srt_time(self) -> str:
        return format_timestamp_srt(self.end)

class TranscriptionResult(BaseModel):
    file_path: Path
    srt_path: Path
    language: str
    language_probability: float
    duration_seconds: float
    segments: list[SubtitleSegment] = Field(default_factory=list)

    @property
    def full_text(self) -> str:
        return " ".join(seg.text for seg in self.segments)

def format_timestamp_srt(seconds: float) -> str:
    """Format seconds into standard SRT timestamp: HH:MM:SS,mmm"""
    if seconds < 0:
        seconds = 0.0
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    millis = int(round((seconds - int(seconds)) * 1000))
    if millis >= 1000:
        secs += 1
        millis = 0
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"

def write_srt_file(segments: list[SubtitleSegment], output_path: Path) -> Path:
    """Write subtitle segments to an SRT file in standard format."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        for seg in segments:
            f.write(f"{seg.id}\n")
            f.write(f"{seg.start_srt_time} --> {seg.end_srt_time}\n")
            f.write(f"{seg.text.strip()}\n\n")
    return output_path

def _find_hf_hub_cache_dir() -> Path:
    import os
    hub_env = os.environ.get("HF_HUB_CACHE", "").strip()
    if hub_env:
        return Path(hub_env).expanduser()
    hf_home = os.environ.get("HF_HOME", "").strip()
    if hf_home:
        return Path(hf_home).expanduser() / "hub"
    return Path.home() / ".cache" / "huggingface" / "hub"


def get_whisper_model_status(model_size: str = "base") -> dict:
    """
    Inspect Whisper model availability across user-data storage and compatible
    HuggingFace cache without triggering any network download.
    """
    settings = get_settings()
    user_models_dir = settings.whisper_models_dir
    direct_dir = user_models_dir / model_size
    user_hf_repo = user_models_dir / f"models--Systran--faster-whisper-{model_size}"
    hf_hub_repo = _find_hf_hub_cache_dir() / f"models--Systran--faster-whisper-{model_size}"

    if (direct_dir / "model.bin").is_file():
        return {
            "model_size": model_size,
            "available_locally": True,
            "source": "user_data",
            "resolved_path": str(direct_dir),
            "download_target_dir": str(user_models_dir),
            "message": f"Model '{model_size}' found in user data ({direct_dir}).",
        }
    if user_hf_repo.exists() and any(user_hf_repo.rglob("model.bin")):
        return {
            "model_size": model_size,
            "available_locally": True,
            "source": "user_data_hf",
            "resolved_path": str(user_hf_repo),
            "download_target_dir": str(user_models_dir),
            "message": f"Model '{model_size}' found in user-data HF cache ({user_hf_repo}).",
        }
    if hf_hub_repo.exists() and any(hf_hub_repo.rglob("model.bin")):
        return {
            "model_size": model_size,
            "available_locally": True,
            "source": "hf_cache",
            "resolved_path": str(hf_hub_repo),
            "download_target_dir": str(user_models_dir),
            "message": f"Reusing compatible HuggingFace cached model '{model_size}'.",
        }
    return {
        "model_size": model_size,
        "available_locally": False,
        "source": "missing",
        "resolved_path": None,
        "download_target_dir": str(user_models_dir),
        "message": (
            f"Whisper model '{model_size}' is not installed locally. "
            f"Target download directory: {user_models_dir}"
        ),
    }


def _load_whisper_instance(
    model_size: str,
    device: str,
    compute_type: str,
    cpu_threads: int = 6,
    allow_download: bool = False,
):
    """
    Load WhisperModel from user-data storage first, then compatible HuggingFace local cache.
    Never starts a silent network download unless allow_download=True.
    """
    from faster_whisper import WhisperModel
    settings = get_settings()
    user_models_dir = settings.whisper_models_dir
    kwargs = {"device": device, "compute_type": compute_type}
    if device == "cpu":
        kwargs["cpu_threads"] = cpu_threads

    # 1. Direct unpacked model directory under user-data models/whisper/<size>
    direct_dir = user_models_dir / model_size
    if (direct_dir / "model.bin").is_file():
        return WhisperModel(str(direct_dir), local_files_only=True, **kwargs)

    # 2. Local HF cache inside user-data models/whisper/
    try:
        return WhisperModel(
            model_size,
            download_root=str(user_models_dir),
            local_files_only=True,
            **kwargs,
        )
    except Exception:
        pass

    # 3. Compatible existing system HuggingFace local cache
    try:
        return WhisperModel(model_size, local_files_only=True, **kwargs)
    except Exception as local_err:
        if not allow_download:
            raise FileNotFoundError(
                f"Whisper model '{model_size}' is not downloaded locally "
                f"(checked '{user_models_dir}' and HuggingFace cache). "
                f"Enable explicit download or place model files in '{user_models_dir}'."
            ) from local_err

    user_models_dir.mkdir(parents=True, exist_ok=True)
    logger.info("Downloading Whisper model '%s' into user-data dir: %s", model_size, user_models_dir)
    return WhisperModel(
        model_size,
        download_root=str(user_models_dir),
        local_files_only=False,
        **kwargs,
    )


def get_whisper_model(
    model_size: str = "base",
    device: str = "auto",
    compute_type: str = "int8",
    allow_download: bool = False,
):
    """
    Load faster-whisper model with in-process caching, local-cache-first lookup,
    and one-time CUDA availability probe with CPU INT8 fallback.
    """
    global _CUDA_PROBED_OK
    import ctranslate2

    chosen_device = device.lower()
    chosen_compute = compute_type

    if chosen_device == "auto":
        if _CUDA_PROBED_OK is None:
            if ctranslate2.get_cuda_device_count() > 0:
                try:
                    cuda_compute = "int8_float16" if "int8_float16" in ctranslate2.get_supported_compute_types("cuda") else "float16"
                    logger.info("Probing CUDA for WhisperModel (%s, %s)...", model_size, cuda_compute)
                    test_model = _load_whisper_instance(
                        model_size, "cuda", cuda_compute, allow_download=allow_download
                    )
                    import numpy as np
                    dummy_audio = np.zeros(1600, dtype=np.float32)
                    list(test_model.transcribe(dummy_audio, beam_size=1, vad_filter=False)[0])
                    logger.info("CUDA Whisper inference verified and cached.")
                    _CUDA_PROBED_OK = True
                    _WHISPER_MODEL_CACHE[(model_size, "cuda", cuda_compute)] = test_model
                    return test_model
                except Exception as e:
                    logger.info("CUDA acceleration unavailable (%s). Caching Ryzen CPU INT8 fallback.", e)
                    _CUDA_PROBED_OK = False
            else:
                _CUDA_PROBED_OK = False

        if _CUDA_PROBED_OK:
            cuda_compute = "int8_float16" if "int8_float16" in ctranslate2.get_supported_compute_types("cuda") else "float16"
            chosen_device = "cuda"
            chosen_compute = cuda_compute
        else:
            chosen_device = "cpu"
            chosen_compute = "int8"

    if chosen_device == "cpu" and chosen_compute not in {"int8", "float32"}:
        chosen_compute = "int8"

    cache_key = (model_size, chosen_device, chosen_compute)
    if cache_key in _WHISPER_MODEL_CACHE:
        logger.debug("Reusing cached WhisperModel: %s", cache_key)
        return _WHISPER_MODEL_CACHE[cache_key]

    logger.info("Initializing WhisperModel on %s (%s, compute_type=%s)...", chosen_device.upper(), model_size, chosen_compute)
    model = _load_whisper_instance(
        model_size,
        chosen_device,
        chosen_compute,
        cpu_threads=6,
        allow_download=allow_download,
    )
    _WHISPER_MODEL_CACHE[cache_key] = model
    return model

def transcribe_audio(
    media_path: Union[str, Path],
    output_srt: Optional[Union[str, Path]] = None,
    language: Optional[str] = None,
    model_size: str = "base",
    device: str = "auto",
    compute_type: str = "int8",
    word_timestamps: bool = False,
    overwrite: bool = False,
    allow_model_download: bool = False,
) -> TranscriptionResult:
    """
    Transcribe speech in video or audio file to timecoded subtitles.
    
    Args:
        media_path: Path to video or audio file.
        output_srt: Path to save the generated .srt file (optional).
        language: Language code ('en', 'hi', etc.) or None for auto-detection.
        model_size: Whisper model size ('tiny', 'base', 'small', 'medium').
        device: 'auto', 'cpu', or 'cuda'.
        compute_type: Quantization type ('int8', 'float16', etc.).
        word_timestamps: Whether to extract word-level timings.
        overwrite: Allow overwriting existing subtitle file.
    """
    settings = get_settings()
    src = Path(media_path).resolve()
    if not src.exists():
        raise FileNotFoundError(f"Source file not found: {src}")

    # Determine output SRT path
    if output_srt is None:
        target = settings.subtitles_dir / f"{src.stem}.srt"
    else:
        target = Path(output_srt)

    final_srt = settings.get_safe_output_path(target, overwrite=overwrite)

    # Load model
    model = get_whisper_model(
        model_size=model_size,
        device=device,
        compute_type=compute_type,
        allow_download=allow_model_download,
    )

    logger.info("Transcribing '%s' (language=%s)...", src.name, language or "auto-detect")
    segments_gen, info = model.transcribe(
        str(src),
        language=language if language and language.lower() != "auto" else None,
        beam_size=5,
        word_timestamps=word_timestamps,
        vad_filter=True,  # Built-in Voice Activity Detection to skip silence
        vad_parameters=dict(min_silence_duration_ms=500)
    )

    detected_lang = info.language
    lang_prob = round(info.language_probability, 3)
    duration = round(info.duration, 2)
    logger.info("Detected language: '%s' (confidence: %.1f%%)", detected_lang, lang_prob * 100)

    subtitle_segments = []
    seg_idx = 1
    for s in segments_gen:
        text = s.text.strip()
        if not text:
            continue
        subtitle_segments.append(
            SubtitleSegment(
                id=seg_idx,
                start=round(s.start, 3),
                end=round(s.end, 3),
                text=text
            )
        )
        seg_idx += 1

    # Write SRT file
    write_srt_file(subtitle_segments, final_srt)
    logger.info("Generated SRT subtitle at: %s (%d segments)", final_srt, len(subtitle_segments))

    return TranscriptionResult(
        file_path=src,
        srt_path=final_srt,
        language=detected_lang,
        language_probability=lang_prob,
        duration_seconds=duration,
        segments=subtitle_segments
    )
