from fractions import Fraction
from pathlib import Path
from typing import Optional, Union
from pydantic import BaseModel, Field

from core.ffmpeg_runner import FFmpegRunner

class VideoStreamInfo(BaseModel):
    codec_name: str
    codec_long_name: Optional[str] = None
    width: int
    height: int
    fps: float
    fps_fraction: str
    pixel_format: Optional[str] = None
    sample_aspect_ratio: str = "1:1"
    display_aspect_ratio: Optional[str] = None
    rotation: int = 0
    bitrate: Optional[int] = None
    total_frames: Optional[int] = None

    @property
    def display_width(self) -> int:
        w, h = self.width, self.height
        try:
            sar_val = float(Fraction(self.sample_aspect_ratio.replace(":", "/"))) if self.sample_aspect_ratio not in ("", "0:1") else 1.0
        except (ZeroDivisionError, ValueError):
            sar_val = 1.0
        eff_w = int(round(w * sar_val))
        if abs(self.rotation) % 180 == 90:
            return h
        return eff_w

    @property
    def display_height(self) -> int:
        w, h = self.width, self.height
        try:
            sar_val = float(Fraction(self.sample_aspect_ratio.replace(":", "/"))) if self.sample_aspect_ratio not in ("", "0:1") else 1.0
        except (ZeroDivisionError, ValueError):
            sar_val = 1.0
        eff_w = int(round(w * sar_val))
        if abs(self.rotation) % 180 == 90:
            return eff_w
        return h

class AudioStreamInfo(BaseModel):
    codec_name: str
    codec_long_name: Optional[str] = None
    sample_rate: int
    channels: int
    bitrate: Optional[int] = None

class MediaMetadata(BaseModel):
    file_path: Path
    file_name: str
    file_size_bytes: int
    duration_seconds: float
    format_name: str
    total_bitrate: Optional[int] = None
    video: Optional[VideoStreamInfo] = None
    audio: Optional[AudioStreamInfo] = None

    @property
    def has_video(self) -> bool:
        return self.video is not None

    @property
    def has_audio(self) -> bool:
        return self.audio is not None

    @property
    def resolution_str(self) -> str:
        if self.video:
            return f"{self.video.width}x{self.video.height}"
        return "N/A"

    @property
    def aspect_ratio(self) -> float:
        if self.video and self.video.display_height > 0:
            return round(self.video.display_width / self.video.display_height, 2)
        return 0.0

    @property
    def is_vertical(self) -> bool:
        if self.video:
            return self.video.display_height > self.video.display_width
        return False

def extract_metadata(file_path: Union[str, Path]) -> MediaMetadata:
    """
    Extract comprehensive metadata from a video or audio file using FFprobe.
    """
    path = Path(file_path).resolve()
    runner = FFmpegRunner()
    raw = runner.run_ffprobe(path)

    format_info = raw.get("format", {})
    streams = raw.get("streams", [])

    duration = float(format_info.get("duration", 0.0))
    size = int(format_info.get("size", path.stat().st_size if path.exists() else 0))
    total_bitrate = int(format_info["bit_rate"]) if "bit_rate" in format_info else None

    video_info = None
    audio_info = None

    for s in streams:
        codec_type = s.get("codec_type")
        if codec_type == "video" and video_info is None:
            # Parse fps from avg_frame_rate or r_frame_rate
            fps_str = s.get("avg_frame_rate", s.get("r_frame_rate", "30/1"))
            try:
                fps_val = float(Fraction(fps_str))
            except (ZeroDivisionError, ValueError):
                fps_val = 30.0

            # Parse rotation from side_data_list or tags
            rotation = 0
            for sd in s.get("side_data_list", []):
                if "rotation" in sd:
                    try:
                        rotation = int(round(float(sd["rotation"])))
                    except (TypeError, ValueError):
                        pass
            if rotation == 0 and "rotate" in s.get("tags", {}):
                try:
                    rotation = int(round(float(s["tags"]["rotate"])))
                except (TypeError, ValueError):
                    pass

            sar_str = s.get("sample_aspect_ratio") or "1:1"
            if sar_str in ("0:1", "N/A", ""):
                sar_str = "1:1"
            dar_str = s.get("display_aspect_ratio")
            if dar_str in ("0:1", "N/A", ""):
                dar_str = None

            video_info = VideoStreamInfo(
                codec_name=s.get("codec_name", "unknown"),
                codec_long_name=s.get("codec_long_name"),
                width=int(s.get("width", 0)),
                height=int(s.get("height", 0)),
                fps=round(fps_val, 2),
                fps_fraction=fps_str,
                pixel_format=s.get("pix_fmt"),
                sample_aspect_ratio=sar_str,
                display_aspect_ratio=dar_str,
                rotation=rotation,
                bitrate=int(s["bit_rate"]) if "bit_rate" in s else None,
                total_frames=int(s["nb_frames"]) if "nb_frames" in s else None
            )

        elif codec_type == "audio" and audio_info is None:
            audio_info = AudioStreamInfo(
                codec_name=s.get("codec_name", "unknown"),
                codec_long_name=s.get("codec_long_name"),
                sample_rate=int(s.get("sample_rate", 0)),
                channels=int(s.get("channels", 0)),
                bitrate=int(s["bit_rate"]) if "bit_rate" in s else None
            )

    return MediaMetadata(
        file_path=path,
        file_name=path.name,
        file_size_bytes=size,
        duration_seconds=duration,
        format_name=format_info.get("format_name", "unknown"),
        total_bitrate=total_bitrate,
        video=video_info,
        audio=audio_info
    )
