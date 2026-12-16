import os
import shutil
import subprocess
from pathlib import Path
from typing import Optional
from pydantic import BaseModel, Field

from config.runtime_paths import (
    get_bundle_dir,
    get_user_data_dir,
    is_packaged_mode,
    reset_runtime_caches,
    resolve_ffmpeg_binary,
    set_configured_ffmpeg_paths,
    windows_subprocess_flags,
)


def _default_writable_assets_dir() -> Path:
    if is_packaged_mode():
        return get_user_data_dir() / "assets"
    return get_user_data_dir() / "output" / "assets"


def _default_state_file() -> Path:
    if is_packaged_mode():
        return get_user_data_dir() / "settings" / "studio_state.json"
    return get_user_data_dir() / "output" / "projects" / ".studio_state.json"


class Settings(BaseModel):
    # Read-only bundled resources (repo root in dev; executable folder in packaged builds)
    packaged_mode: bool = Field(default_factory=is_packaged_mode)
    base_dir: Path = Field(default_factory=get_bundle_dir)
    assets_dir: Path = Field(default_factory=lambda: get_bundle_dir() / "assets")
    music_dir: Path = Field(default_factory=lambda: get_bundle_dir() / "music")

    # Per-user writable data directories (repo root in dev; %LOCALAPPDATA%\AI Video Editor in packaged mode)
    user_data_dir: Path = Field(default_factory=get_user_data_dir)
    settings_dir: Path = Field(default_factory=lambda: get_user_data_dir() / "settings")
    state_file: Path = Field(default_factory=_default_state_file)
    autosaves_dir: Path = Field(default_factory=lambda: get_user_data_dir() / "autosaves")
    logs_dir: Path = Field(default_factory=lambda: get_user_data_dir() / "logs")
    cache_dir: Path = Field(default_factory=lambda: get_user_data_dir() / "cache")
    writable_assets_dir: Path = Field(default_factory=_default_writable_assets_dir)
    whisper_models_dir: Path = Field(default_factory=lambda: get_user_data_dir() / "models" / "whisper")

    input_dir: Path = Field(default_factory=lambda: get_user_data_dir() / "input" / "raw_footage")
    output_dir: Path = Field(default_factory=lambda: get_user_data_dir() / "output")
    clips_dir: Path = Field(default_factory=lambda: get_user_data_dir() / "output" / "clips")
    merged_dir: Path = Field(default_factory=lambda: get_user_data_dir() / "output" / "merged")
    audio_dir: Path = Field(default_factory=lambda: get_user_data_dir() / "output" / "audio")
    subtitles_dir: Path = Field(default_factory=lambda: get_user_data_dir() / "output" / "subtitles")
    edl_dir: Path = Field(default_factory=lambda: get_user_data_dir() / "output" / "edl")
    highlights_dir: Path = Field(default_factory=lambda: get_user_data_dir() / "output" / "highlights")
    previews_dir: Path = Field(default_factory=lambda: get_user_data_dir() / "previews")
    projects_dir: Path = Field(default_factory=lambda: get_user_data_dir() / "output" / "projects")
    motion_dir: Path = Field(default_factory=lambda: get_user_data_dir() / "output" / "motion_graphics")
    exports_dir: Path = Field(default_factory=lambda: get_user_data_dir() / "output" / "exports")
    
    # Binary executables & execution
    ffmpeg_bin: str = Field(default_factory=lambda: resolve_ffmpeg_binary("ffmpeg"))
    ffprobe_bin: str = Field(default_factory=lambda: resolve_ffmpeg_binary("ffprobe"))
    ffmpeg_timeout_sec: int = 1800  # 30-minute default timeout for long renders

    # Hardware acceleration preferences
    enable_nvenc: bool = True
    nvenc_preset: str = "p4"  # Balance between speed and quality for RTX 3050 (p1 to p7)
    cpu_preset: str = "veryfast"
    
    # Preview settings
    preview_height: int = 480
    preview_fps: int = 30
    preview_crf: int = 28

    # Phase 8: Speech & Audio Settings
    whisper_model: str = "base"
    whisper_device: str = "auto"  # "auto", "cpu", "cuda"
    whisper_compute_type: str = "int8"
    silence_noise_threshold_db: float = -30.0
    silence_duration_threshold_sec: float = 0.5
    silence_padding_sec: float = 0.1
    ducking_volume: float = 0.2  # Music volume during speech (20%)
    ducking_attack_ms: int = 150
    ducking_release_ms: int = 350

    # Phase 9 & 10C: AI Visual & Styling Settings
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_fallback_models: list[str] = Field(
        default_factory=lambda: ["gemini-3.1-flash-lite", "gemini-4-hydrogen", "gemini-3.6-flash"]
    )
    gemini_allow_api: bool = False  # Disabled by default; explicit opt-in required
    gemini_max_output_tokens: int = 1500
    gemini_daily_call_limit: int = 20  # Free-tier safety cap per day
    gemini_timeout_sec: float = 45.0   # Bounded per-attempt timeout
    gemini_max_retries: int = 0        # Single fast attempt per model; failover chain handles retries
    gemini_max_contact_sheets: int = 3 # Up to 3 x (3x2) = 18 adaptive timestamped frames
    default_subtitle_preset: str = "bold_yellow"
    vertical_resolution: tuple[int, int] = (1080, 1920)

    def ensure_directories(self) -> None:
        """Create writable project directories without ever modifying read-only bundle dirs."""
        writable_dirs = [
            self.user_data_dir,
            self.settings_dir,
            self.autosaves_dir,
            self.logs_dir,
            self.cache_dir,
            self.writable_assets_dir,
            self.whisper_models_dir,
            self.output_dir,
            self.clips_dir,
            self.merged_dir,
            self.audio_dir,
            self.subtitles_dir,
            self.edl_dir,
            self.highlights_dir,
            self.previews_dir,
            self.projects_dir,
            self.motion_dir,
            self.exports_dir,
        ]
        if not self.packaged_mode:
            writable_dirs.extend([self.input_dir, self.assets_dir, self.music_dir])
        for path in writable_dirs:
            path.mkdir(parents=True, exist_ok=True)

    def resolve_canvas_dimensions(self, aspect_ratio: str = "16:9", quality: str = "1080p") -> tuple[int, int]:
        """Resolve canonical target (width, height) for 16:9 or 9:16 across preview/720p/1080p/4k."""
        ratio = (aspect_ratio or "16:9").strip().lower()
        tier = (quality or "1080p").strip().lower()
        table = {
            ("16:9", "preview"): (854, 480),
            ("16:9", "480p"): (854, 480),
            ("16:9", "720p"): (1280, 720),
            ("16:9", "1080p"): (1920, 1080),
            ("16:9", "4k"): (3840, 2160),
            ("9:16", "preview"): (480, 854),
            ("9:16", "480p"): (480, 854),
            ("9:16", "720p"): (720, 1280),
            ("9:16", "1080p"): (1080, 1920),
            ("9:16", "4k"): (2160, 3840),
        }
        if (ratio, tier) in table:
            return table[(ratio, tier)]
        raise ValueError(
            f"Unsupported aspect_ratio='{aspect_ratio}' or quality='{quality}'. "
            f"Expected 16:9|9:16 and preview|480p|720p|1080p|4k."
        )

    def refresh_ffmpeg_binaries(
        self,
        ffmpeg_path: Optional[str] = None,
        ffprobe_path: Optional[str] = None,
    ) -> tuple[str, str]:
        """Update configured external FFmpeg/FFprobe binaries and clear cached encoder probes."""
        set_configured_ffmpeg_paths(ffmpeg_path, ffprobe_path)
        self.ffmpeg_bin = resolve_ffmpeg_binary("ffmpeg")
        self.ffprobe_bin = resolve_ffmpeg_binary("ffprobe")
        _nvenc_cache.clear()
        _encoder_stdout_cache.clear()
        return self.ffmpeg_bin, self.ffprobe_bin

    def _probe_encoders_output(self) -> str:
        cache_key = self.ffmpeg_bin
        if cache_key in _encoder_stdout_cache:
            return _encoder_stdout_cache[cache_key]
        try:
            result = subprocess.run(
                [self.ffmpeg_bin, "-hide_banner", "-encoders"],
                capture_output=True,
                text=True,
                check=False,
                creationflags=windows_subprocess_flags(),
            )
            out = result.stdout or ""
        except Exception:
            out = ""
        _encoder_stdout_cache[cache_key] = out
        return out

    def is_encoder_available(self, encoder_name: str) -> bool:
        """Check if FFmpeg supports a given video/audio encoder (cached per process)."""
        if not self.enable_nvenc and "nvenc" in encoder_name:
            return False
        cache_key = f"{self.ffmpeg_bin}:{encoder_name}"
        if cache_key in _nvenc_cache:
            return _nvenc_cache[cache_key]
        available = encoder_name in self._probe_encoders_output()
        _nvenc_cache[cache_key] = available
        return available

    def is_nvenc_available(self) -> bool:
        """Check if FFmpeg has working NVENC h264 encoder (cached per process)."""
        return self.is_encoder_available("h264_nvenc")

    def is_hevc_nvenc_available(self) -> bool:
        """Check if FFmpeg has working NVENC h265/hevc encoder (cached per process)."""
        return self.is_encoder_available("hevc_nvenc")

    def get_video_encoder(self, prefer_nvenc: bool = True) -> list[str]:
        """Return optimal encoder parameters based on hardware availability."""
        if prefer_nvenc and self.is_nvenc_available():
            return ["-c:v", "h264_nvenc", "-preset", self.nvenc_preset, "-cq", "23"]
        return ["-c:v", "libx264", "-preset", self.cpu_preset, "-crf", "23"]

    def _normalize_encoder_preset(self, preset: Optional[str], is_nvenc: bool) -> str:
        nvenc_map = {
            "ultrafast": "p1", "superfast": "p2", "veryfast": "p3",
            "faster": "p3", "fast": "p4", "medium": "p5",
            "slow": "p6", "slower": "p7", "veryslow": "p7",
        }
        cpu_map = {
            "p1": "ultrafast", "p2": "veryfast", "p3": "faster",
            "p4": "fast", "p5": "medium", "p6": "slow", "p7": "slower",
        }
        raw = (preset or (self.nvenc_preset if is_nvenc else self.cpu_preset)).strip().lower()
        if is_nvenc:
            if raw in {"p1", "p2", "p3", "p4", "p5", "p6", "p7"}:
                return raw
            return nvenc_map.get(raw, self.nvenc_preset)
        if raw in set(nvenc_map.keys()):
            return raw
        return cpu_map.get(raw, self.cpu_preset)

    def get_video_encoder_args(
        self,
        codec: str = "h264",
        prefer_nvenc: bool = True,
        preset: Optional[str] = None,
        cq: Optional[int] = None,
        bitrate_kbps: Optional[int] = None,
    ) -> list[str]:
        """Return FFmpeg video encoder args for H.264 or H.265 with NVENC/CPU fallback."""
        c = (codec or "h264").strip().lower()
        q_val = str(cq if cq is not None else 23)
        use_hevc = c in ("h265", "hevc")
        if use_hevc:
            if prefer_nvenc and self.is_hevc_nvenc_available():
                args = ["-c:v", "hevc_nvenc", "-preset", self._normalize_encoder_preset(preset, True)]
                args.extend(["-b:v", f"{bitrate_kbps}k"] if bitrate_kbps else ["-cq", q_val])
                args.extend(["-tag:v", "hvc1"])
                return args
            if self.is_encoder_available("libx265"):
                args = ["-c:v", "libx265", "-preset", self._normalize_encoder_preset(preset, False)]
                args.extend(["-b:v", f"{bitrate_kbps}k"] if bitrate_kbps else ["-crf", q_val])
                args.extend(["-tag:v", "hvc1"])
                return args
        # Default or H.264 fallback if H.265 encoder missing
        if prefer_nvenc and self.is_nvenc_available():
            args = ["-c:v", "h264_nvenc", "-preset", self._normalize_encoder_preset(preset, True)]
            args.extend(["-b:v", f"{bitrate_kbps}k"] if bitrate_kbps else ["-cq", q_val])
            return args
        args = ["-c:v", "libx264", "-preset", self._normalize_encoder_preset(preset, False)]
        args.extend(["-b:v", f"{bitrate_kbps}k"] if bitrate_kbps else ["-crf", q_val])
        return args

    def assert_safe_destination(self, destination: Path) -> None:
        """
        Enforce strict non-destructive rule: never allow writing into raw_footage,
        and in packaged mode never allow writing into the read-only application bundle dir.
        """
        dest_resolved = destination.resolve()
        input_resolved = self.input_dir.resolve()
        if dest_resolved == input_resolved or input_resolved in dest_resolved.parents:
            raise PermissionError(
                f"SAFETY VIOLATION: Refusing to write to raw footage directory: {destination}"
            )
        if self.packaged_mode:
            bundle_resolved = self.base_dir.resolve()
            user_resolved = self.user_data_dir.resolve()
            if bundle_resolved != user_resolved and (
                dest_resolved == bundle_resolved or bundle_resolved in dest_resolved.parents
            ):
                raise PermissionError(
                    f"SAFETY VIOLATION: Refusing to write to read-only bundle directory: {destination}"
                )

    def get_safe_output_path(self, target: Path, overwrite: bool = False) -> Path:
        """
        Verify destination safety and generate a unique numbered filename
        if file already exists and overwrite is False.
        """
        self.assert_safe_destination(target)
        if overwrite or not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            return target
        
        # Add index suffix: name_1.ext, name_2.ext
        stem = target.stem
        suffix = target.suffix
        parent = target.parent
        counter = 1
        while True:
            candidate = parent / f"{stem}_{counter}{suffix}"
            if not candidate.exists():
                return candidate
            counter += 1

_nvenc_cache: dict[str, bool] = {}
_encoder_stdout_cache: dict[str, str] = {}
_settings_instance = None

def get_settings() -> Settings:
    global _settings_instance
    if _settings_instance is None:
        _settings_instance = Settings()
        _settings_instance.ensure_directories()
    return _settings_instance


def reset_settings() -> None:
    """Clear cached settings, encoder probes, and FFmpeg resolution caches (for tests/mode switches)."""
    global _settings_instance
    _settings_instance = None
    _nvenc_cache.clear()
    _encoder_stdout_cache.clear()
    reset_runtime_caches()
