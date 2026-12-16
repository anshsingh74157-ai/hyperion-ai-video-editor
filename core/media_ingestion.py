import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Literal, Optional, Union

from pydantic import BaseModel, Field

from config.runtime_paths import windows_subprocess_flags
from config.settings import get_settings
from core.ffmpeg_runner import FFmpegRunner
from core.metadata import MediaMetadata, extract_metadata
from core.thumbnail import (
    generate_audio_waveform_thumbnail,
    generate_image_thumbnail,
    generate_thumbnail,
    generate_thumbnail_grid,
)

logger = logging.getLogger("MediaIngestion")

VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".ts"}
AUDIO_EXTENSIONS = {".wav", ".mp3", ".aac", ".m4a", ".flac", ".ogg"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff"}


class IngestedMediaAsset(BaseModel):
    """Structured manifest record for one ingested video, audio, or image file."""
    asset_id: int
    file_path: Path
    file_name: str
    media_type: Literal["video", "audio", "image"]
    file_size_bytes: int
    sha256: str
    duration_seconds: float = 0.0
    width: int = 0
    height: int = 0
    display_width: int = 0
    display_height: int = 0
    fps: float = 0.0
    aspect_ratio: float = 0.0
    is_vertical: bool = False
    has_audio: bool = False
    video_codec: Optional[str] = None
    audio_codec: Optional[str] = None
    audio_sample_rate: Optional[int] = None
    audio_channels: Optional[int] = None
    category: str = "uncategorized"
    visual_signature: Optional[str] = None
    thumbnail_path: Optional[Path] = None
    waveform_path: Optional[Path] = None
    contact_sheet_path: Optional[Path] = None
    usable: bool = True
    is_duplicate: bool = False
    duplicate_of: Optional[Path] = None
    issues: list[str] = Field(default_factory=list)


class ProjectManifest(BaseModel):
    """Structured, non-destructive manifest of all ingested media for autonomous production."""
    project_name: str
    total_files_scanned: int = 0
    usable_videos: int = 0
    usable_audios: int = 0
    usable_images: int = 0
    duplicate_count: int = 0
    unusable_count: int = 0
    assets: list[IngestedMediaAsset] = Field(default_factory=list)
    manifest_path: Optional[Path] = None


def _compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest().upper()


def _detect_black_ratio_and_signature(
    video_path: Path,
    duration: float,
    runner: FFmpegRunner,
) -> tuple[float, Optional[str]]:
    """
    Detect proportion of black frames and compute a lightweight 8x8 grayscale
    perceptual visual signature at midpoint to catch re-encoded duplicate clips.
    """
    black_ratio = 0.0
    if duration > 0.2:
        try:
            res = runner.run_ffmpeg(
                [
                    "-i", str(video_path),
                    "-vf", "blackdetect=d=0.25:pix_th=0.10",
                    "-an", "-f", "null", "-",
                ],
                description=f"Check black frames in {video_path.name}",
                show_progress=False,
            )
            black_total = sum(
                float(m.group(1))
                for m in re.finditer(r"black_duration:([0-9]+(?:\.[0-9]+)?)", res.stderr)
            )
            black_ratio = min(1.0, black_total / max(0.25, duration))
        except Exception:
            black_ratio = 0.0

    # Lightweight perceptual 8x8 midpoint hash (64 raw uint8 pixels via pipe)
    sig: Optional[str] = None
    try:
        mid_t = max(0.0, duration * 0.5)
        import subprocess
        cmd = [
            runner.settings.ffmpeg_bin,
            "-hide_banner", "-loglevel", "error",
            "-ss", f"{mid_t:.3f}",
            "-i", str(video_path),
            "-frames:v", "1",
            "-vf", "scale=8:8:flags=area,format=gray",
            "-f", "rawvideo",
            "pipe:1",
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            check=False,
            timeout=15,
            creationflags=windows_subprocess_flags(),
        )
        if proc.returncode == 0 and len(proc.stdout) == 64:
            pixels = list(proc.stdout)
            avg = sum(pixels) / 64.0
            bits = "".join("1" if px >= avg else "0" for px in pixels)
            sig = f"{int(bits, 2):016x}"
    except Exception:
        sig = None

    return black_ratio, sig


def _categorize_video_clip(
    meta: MediaMetadata,
    black_ratio: float,
    file_name: str,
) -> str:
    """Categorize video clip by visual orientation, audio presence, duration, and filename cues."""
    low_name = file_name.lower()
    if any(k in low_name for k in ("broll", "b-roll", "cutaway", "closeup", "close_up")):
        return "broll_cutaway"
    if any(k in low_name for k in ("product", "food", "dish", "hero", "demo")):
        return "hero_product"
    if meta.is_vertical:
        return "vertical_reel_clip"
    if not meta.has_audio and meta.duration_seconds <= 15.0:
        return "silent_broll"
    if meta.duration_seconds >= 45.0 and meta.has_audio:
        return "long_form_presenter" if meta.aspect_ratio >= 1.4 else "long_form_clip"
    if black_ratio > 0.9:
        return "unusable_black"
    return "landscape_footage" if meta.has_audio else "landscape_broll"


def _categorize_audio_clip(file_path: Path, duration: float) -> str:
    low = str(file_path).lower()
    if "sound_effects" in low or "sfx" in low or duration < 3.0:
        return "sound_effect"
    if "voice" in low or "narration" in low or "vo_" in low:
        return "voiceover"
    return "music_track"


def ingest_media(
    sources: list[Union[str, Path]],
    project_name: str = "autonomous_project",
    generate_previews: bool = True,
    output_manifest_path: Optional[Union[str, Path]] = None,
    overwrite: bool = False,
) -> ProjectManifest:
    """
    Ingest multiple raw videos, audio tracks, and images without ever modifying originals.
    Extracts metadata, generates thumbnails/contact sheets, categorizes clips,
    and flags exact/near duplicates or unusable/black media in a ProjectManifest JSON.
    """
    settings = get_settings()
    runner = FFmpegRunner()

    # Expand files and directories deterministically
    candidate_files: list[Path] = []
    seen_paths: set[Path] = set()
    for s in sources:
        p = Path(s).resolve()
        if not p.exists():
            logger.warning("Skipping missing source path: %s", p)
            continue
        if p.is_dir():
            for child in sorted(p.rglob("*")):
                if child.is_file() and child.resolve() not in seen_paths:
                    seen_paths.add(child.resolve())
                    candidate_files.append(child.resolve())
        elif p.is_file() and p not in seen_paths:
            seen_paths.add(p)
            candidate_files.append(p)

    if not candidate_files:
        raise FileNotFoundError("No valid media files found across supplied sources.")

    assets: list[IngestedMediaAsset] = []
    seen_sha256: dict[str, Path] = {}
    seen_visual_sigs: dict[tuple[str, int, int, int], Path] = {}

    safe_proj = "".join(c if c.isalnum() or c in "-_" else "_" for c in project_name).strip("_") or "project"
    thumb_dir = settings.previews_dir / "manifests" / safe_proj
    thumb_dir.mkdir(parents=True, exist_ok=True)

    asset_counter = 0
    for fpath in candidate_files:
        ext = fpath.suffix.lower()
        if ext in VIDEO_EXTENSIONS:
            mtype: Literal["video", "audio", "image"] = "video"
        elif ext in AUDIO_EXTENSIONS:
            mtype = "audio"
        elif ext in IMAGE_EXTENSIONS:
            mtype = "image"
        else:
            continue

        asset_counter += 1
        sha = _compute_sha256(fpath)
        fsize = fpath.stat().st_size
        issues: list[str] = []
        usable = True
        is_dup = False
        dup_of: Optional[Path] = None

        if sha in seen_sha256:
            is_dup = True
            dup_of = seen_sha256[sha]
            issues.append(f"Exact SHA-256 duplicate of {dup_of.name}")
        else:
            seen_sha256[sha] = fpath

        if mtype == "video":
            try:
                meta = extract_metadata(fpath)
            except Exception as exc:
                usable = False
                issues.append(f"Corrupted or unreadable container: {exc}")
                assets.append(
                    IngestedMediaAsset(
                        asset_id=asset_counter,
                        file_path=fpath,
                        file_name=fpath.name,
                        media_type="video",
                        file_size_bytes=fsize,
                        sha256=sha,
                        category="unusable_corrupt",
                        usable=False,
                        is_duplicate=is_dup,
                        duplicate_of=dup_of,
                        issues=issues,
                    )
                )
                continue

            if not meta.has_video or meta.video.width <= 0 or meta.video.height <= 0:
                usable = False
                issues.append("Missing valid video stream")
            if meta.duration_seconds < 0.3:
                usable = False
                issues.append(f"Clip too short ({meta.duration_seconds:.2f}s < 0.30s)")

            black_ratio, vis_sig = _detect_black_ratio_and_signature(fpath, meta.duration_seconds, runner)
            if black_ratio >= 0.90:
                usable = False
                issues.append(f"Footage predominantly black ({black_ratio * 100:.0f}% black frames)")

            if vis_sig and not is_dup:
                sig_key = (vis_sig, meta.video.display_width, meta.video.display_height, int(round(meta.duration_seconds)))
                if sig_key in seen_visual_sigs:
                    is_dup = True
                    dup_of = seen_visual_sigs[sig_key]
                    issues.append(f"Perceptual visual duplicate of {dup_of.name}")
                else:
                    seen_visual_sigs[sig_key] = fpath

            cat = _categorize_video_clip(meta, black_ratio, fpath.name)
            thumb_p: Optional[Path] = None
            grid_p: Optional[Path] = None
            if usable and generate_previews:
                try:
                    t_target = thumb_dir / f"a{asset_counter:02d}_{fpath.stem}_thumb.jpg"
                    g_target = thumb_dir / f"a{asset_counter:02d}_{fpath.stem}_grid.jpg"
                    thumb_p = generate_thumbnail(fpath, output_path=t_target, overwrite=True)
                    grid_p = generate_thumbnail_grid(fpath, output_path=g_target, rows=2, cols=3, frame_width=320, overwrite=True)
                except Exception as exc:
                    issues.append(f"Preview generation skipped: {exc}")

            assets.append(
                IngestedMediaAsset(
                    asset_id=asset_counter,
                    file_path=fpath,
                    file_name=fpath.name,
                    media_type="video",
                    file_size_bytes=fsize,
                    sha256=sha,
                    duration_seconds=meta.duration_seconds,
                    width=meta.video.width,
                    height=meta.video.height,
                    display_width=meta.video.display_width,
                    display_height=meta.video.display_height,
                    fps=meta.video.fps,
                    aspect_ratio=meta.aspect_ratio,
                    is_vertical=meta.is_vertical,
                    has_audio=meta.has_audio,
                    video_codec=meta.video.codec_name if meta.video else None,
                    audio_codec=meta.audio.codec_name if meta.audio else None,
                    audio_sample_rate=meta.audio.sample_rate if meta.audio else None,
                    audio_channels=meta.audio.channels if meta.audio else None,
                    category=cat,
                    visual_signature=vis_sig,
                    thumbnail_path=thumb_p,
                    contact_sheet_path=grid_p,
                    usable=usable and not is_dup,
                    is_duplicate=is_dup,
                    duplicate_of=dup_of,
                    issues=issues,
                )
            )

        elif mtype == "audio":
            try:
                meta = extract_metadata(fpath)
                if not meta.has_audio or meta.duration_seconds <= 0.05:
                    usable = False
                    issues.append("Unreadable or empty audio stream")
                cat = _categorize_audio_clip(fpath, meta.duration_seconds)
                assets.append(
                    IngestedMediaAsset(
                        asset_id=asset_counter,
                        file_path=fpath,
                        file_name=fpath.name,
                        media_type="audio",
                        file_size_bytes=fsize,
                        sha256=sha,
                        duration_seconds=meta.duration_seconds,
                        has_audio=meta.has_audio,
                        audio_codec=meta.audio.codec_name if meta.audio else None,
                        audio_sample_rate=meta.audio.sample_rate if meta.audio else None,
                        audio_channels=meta.audio.channels if meta.audio else None,
                        category=cat,
                        usable=usable and not is_dup,
                        is_duplicate=is_dup,
                        duplicate_of=dup_of,
                        issues=issues,
                    )
                )
            except Exception as exc:
                assets.append(
                    IngestedMediaAsset(
                        asset_id=asset_counter,
                        file_path=fpath,
                        file_name=fpath.name,
                        media_type="audio",
                        file_size_bytes=fsize,
                        sha256=sha,
                        category="unusable_corrupt",
                        usable=False,
                        is_duplicate=is_dup,
                        duplicate_of=dup_of,
                        issues=[f"Audio probe error: {exc}"],
                    )
                )

        else:  # image
            try:
                meta = extract_metadata(fpath)
                w = meta.video.width if meta.has_video else 0
                h = meta.video.height if meta.has_video else 0
                if w <= 0 or h <= 0:
                    usable = False
                    issues.append("Invalid image dimensions")
                low_name = fpath.name.lower()
                cat = "logo_graphic" if any(k in low_name for k in ("logo", "badge", "icon", "watermark")) else "image_overlay"
                assets.append(
                    IngestedMediaAsset(
                        asset_id=asset_counter,
                        file_path=fpath,
                        file_name=fpath.name,
                        media_type="image",
                        file_size_bytes=fsize,
                        sha256=sha,
                        width=w,
                        height=h,
                        display_width=w,
                        display_height=h,
                        aspect_ratio=round(w / float(h), 4) if h else 0.0,
                        is_vertical=(h > w),
                        category=cat,
                        thumbnail_path=fpath,
                        usable=usable and not is_dup,
                        is_duplicate=is_dup,
                        duplicate_of=dup_of,
                        issues=issues,
                    )
                )
            except Exception as exc:
                assets.append(
                    IngestedMediaAsset(
                        asset_id=asset_counter,
                        file_path=fpath,
                        file_name=fpath.name,
                        media_type="image",
                        file_size_bytes=fsize,
                        sha256=sha,
                        category="unusable_corrupt",
                        usable=False,
                        is_duplicate=is_dup,
                        duplicate_of=dup_of,
                        issues=[f"Image probe error: {exc}"],
                    )
                )

    target = Path(output_manifest_path) if output_manifest_path else settings.projects_dir / f"{safe_proj}_manifest.json"
    final_manifest = settings.get_safe_output_path(target, overwrite=overwrite)

    manifest = ProjectManifest(
        project_name=project_name,
        total_files_scanned=len(assets),
        usable_videos=sum(1 for a in assets if a.media_type == "video" and a.usable),
        usable_audios=sum(1 for a in assets if a.media_type == "audio" and a.usable),
        usable_images=sum(1 for a in assets if a.media_type == "image" and a.usable),
        duplicate_count=sum(1 for a in assets if a.is_duplicate),
        unusable_count=sum(1 for a in assets if not a.usable and not a.is_duplicate),
        assets=assets,
        manifest_path=final_manifest,
    )
    with open(final_manifest, "w", encoding="utf-8") as f:
        json.dump(manifest.model_dump(mode="json"), f, indent=2)

    logger.info(
        "Ingested %d asset(s) for '%s': %d usable videos, %d audio, %d images, %d duplicates, %d unusable -> %s",
        manifest.total_files_scanned,
        project_name,
        manifest.usable_videos,
        manifest.usable_audios,
        manifest.usable_images,
        manifest.duplicate_count,
        manifest.unusable_count,
        final_manifest,
    )
    return manifest


def inspect_single_media_file(
    file_path: Union[str, Path],
    *,
    asset_id: int = 1,
    thumb_dir: Optional[Path] = None,
    generate_preview: bool = True,
    generate_waveform: bool = True,
) -> IngestedMediaAsset:
    """
    Lightweight single-file inspector reusing FFprobe metadata, SHA-256 hashing,
    and video/image/audio-waveform thumbnail generators without touching the source file.
    """
    settings = get_settings()
    fpath = Path(file_path).resolve()
    if not fpath.exists() or not fpath.is_file():
        raise FileNotFoundError(f"Media file not found: {fpath}")

    ext = fpath.suffix.lower()
    if ext in VIDEO_EXTENSIONS:
        mtype: Literal["video", "audio", "image"] = "video"
    elif ext in AUDIO_EXTENSIONS:
        mtype = "audio"
    elif ext in IMAGE_EXTENSIONS:
        mtype = "image"
    else:
        raise ValueError(f"Unsupported media file extension '{ext}': {fpath.name}")

    sha = _compute_sha256(fpath)
    fsize = fpath.stat().st_size
    out_dir = Path(thumb_dir) if thumb_dir else (settings.previews_dir / "media_bin")
    out_dir.mkdir(parents=True, exist_ok=True)
    stem_tag = f"{fpath.stem}_{sha[:8]}"

    meta = extract_metadata(fpath)
    issues: list[str] = []
    usable = True
    thumb_p: Optional[Path] = None
    wave_p: Optional[Path] = None

    if mtype == "video":
        if not meta.has_video or meta.video is None or meta.video.width <= 0 or meta.video.height <= 0:
            usable = False
            issues.append("Missing valid video stream")
        elif meta.duration_seconds <= 0.05:
            usable = False
            issues.append(f"Clip duration too short ({meta.duration_seconds:.2f}s)")
        cat = _categorize_video_clip(meta, 0.0, fpath.name)
        if usable and generate_preview:
            try:
                thumb_p = generate_thumbnail(
                    fpath,
                    output_path=out_dir / f"{stem_tag}_thumb.jpg",
                    height=180,
                    overwrite=True,
                )
            except Exception as exc:
                issues.append(f"Thumbnail skipped: {exc}")
        if usable and meta.has_audio and generate_waveform:
            try:
                wave_p = generate_audio_waveform_thumbnail(
                    fpath,
                    output_path=out_dir / f"{stem_tag}_wave.png",
                    overwrite=True,
                )
            except Exception:
                pass
        return IngestedMediaAsset(
            asset_id=asset_id,
            file_path=fpath,
            file_name=fpath.name,
            media_type="video",
            file_size_bytes=fsize,
            sha256=sha,
            duration_seconds=meta.duration_seconds,
            width=meta.video.width if meta.video else 0,
            height=meta.video.height if meta.video else 0,
            display_width=meta.video.display_width if meta.video else 0,
            display_height=meta.video.display_height if meta.video else 0,
            fps=meta.video.fps if meta.video else 0.0,
            aspect_ratio=meta.aspect_ratio,
            is_vertical=meta.is_vertical,
            has_audio=meta.has_audio,
            video_codec=meta.video.codec_name if meta.video else None,
            audio_codec=meta.audio.codec_name if meta.audio else None,
            audio_sample_rate=meta.audio.sample_rate if meta.audio else None,
            audio_channels=meta.audio.channels if meta.audio else None,
            category=cat,
            thumbnail_path=thumb_p,
            waveform_path=wave_p,
            usable=usable,
            issues=issues,
        )

    if mtype == "audio":
        if not meta.has_audio or meta.audio is None or meta.duration_seconds <= 0.05:
            usable = False
            issues.append("Unreadable or empty audio stream")
        cat = _categorize_audio_clip(fpath, meta.duration_seconds)
        if usable and (generate_preview or generate_waveform):
            try:
                wave_p = generate_audio_waveform_thumbnail(
                    fpath,
                    output_path=out_dir / f"{stem_tag}_wave.png",
                    overwrite=True,
                )
                thumb_p = wave_p
            except Exception as exc:
                issues.append(f"Waveform preview skipped: {exc}")
        return IngestedMediaAsset(
            asset_id=asset_id,
            file_path=fpath,
            file_name=fpath.name,
            media_type="audio",
            file_size_bytes=fsize,
            sha256=sha,
            duration_seconds=meta.duration_seconds,
            has_audio=meta.has_audio,
            audio_codec=meta.audio.codec_name if meta.audio else None,
            audio_sample_rate=meta.audio.sample_rate if meta.audio else None,
            audio_channels=meta.audio.channels if meta.audio else None,
            category=cat,
            thumbnail_path=thumb_p,
            waveform_path=wave_p,
            usable=usable,
            issues=issues,
        )

    # Image asset
    w = meta.video.width if meta.video else 0
    h = meta.video.height if meta.video else 0
    if w <= 0 or h <= 0:
        usable = False
        issues.append("Invalid image dimensions")
    low_name = fpath.name.lower()
    cat = "logo_graphic" if any(k in low_name for k in ("logo", "badge", "icon", "watermark")) else "image_overlay"
    if usable and generate_preview:
        try:
            thumb_p = generate_image_thumbnail(
                fpath,
                output_path=out_dir / f"{stem_tag}_img.jpg",
                overwrite=True,
            )
        except Exception:
            thumb_p = fpath
    return IngestedMediaAsset(
        asset_id=asset_id,
        file_path=fpath,
        file_name=fpath.name,
        media_type="image",
        file_size_bytes=fsize,
        sha256=sha,
        width=w,
        height=h,
        display_width=w,
        display_height=h,
        aspect_ratio=round(w / float(h), 4) if h else 0.0,
        is_vertical=(h > w),
        category=cat,
        thumbnail_path=thumb_p or fpath,
        usable=usable,
        issues=issues,
    )
