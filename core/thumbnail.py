import re
import tempfile
from pathlib import Path
from typing import Optional, Union
from config.settings import get_settings
from core.ffmpeg_runner import FFmpegRunner, SAR_NORMALIZE_FILTER
from core.metadata import extract_metadata


def _format_tile_timestamp(seconds: float) -> str:
    """Format seconds as MM:SS for contact sheet tile overlays (escaped for drawtext)."""
    m = int(seconds // 60)
    s = int(seconds % 60)
    return f"{m:02d}\\:{s:02d}"


def generate_thumbnail(
    video_path: Union[str, Path],
    output_path: Optional[Union[str, Path]] = None,
    timestamp: Optional[float] = None,
    width: Optional[int] = None,
    height: Optional[int] = None,
    overwrite: bool = False
) -> Path:
    """
    Generate a high-quality JPEG or PNG thumbnail at a specific timestamp.
    If timestamp is omitted, the midpoint of the video is captured.
    """
    settings = get_settings()
    runner = FFmpegRunner()
    src = Path(video_path).resolve()

    if not src.exists():
        raise FileNotFoundError(f"Source video not found: {src}")

    meta = extract_metadata(src)
    if not meta.has_video:
        raise ValueError(f"File has no video stream: {src}")

    if timestamp is None:
        timestamp = max(0.5, meta.duration_seconds / 2.0)
    elif timestamp > meta.duration_seconds:
        timestamp = max(0.0, meta.duration_seconds - 0.1)

    if output_path is None:
        target = settings.previews_dir / f"{src.stem}_thumb_{int(timestamp)}s.jpg"
    else:
        target = Path(output_path)

    final_output = settings.get_safe_output_path(target, overwrite=overwrite)

    vf_filters = [SAR_NORMALIZE_FILTER]
    if width and height:
        vf_filters.append(f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2")
    elif width:
        vf_filters.append(f"scale={width}:-2")
    elif height:
        vf_filters.append(f"scale=-2:{height}")

    cmd = [
        "-ss", str(timestamp),
        "-i", str(src),
        "-frames:v", "1",
        "-q:v", "2",
        "-vf", ",".join(vf_filters),
        str(final_output)
    ]

    runner.run_ffmpeg(cmd, description=f"Generate thumbnail for {src.name} at {timestamp:.2f}s")
    return final_output


def generate_thumbnail_grid(
    video_path: Union[str, Path],
    output_path: Optional[Union[str, Path]] = None,
    rows: int = 2,
    cols: int = 3,
    frame_width: int = 480,
    overwrite: bool = False
) -> Path:
    """
    Generate a contact-sheet / storyboard image showing evenly spaced frames in a grid.
    """
    settings = get_settings()
    runner = FFmpegRunner()
    src = Path(video_path).resolve()

    if not src.exists():
        raise FileNotFoundError(f"Source video not found: {src}")

    meta = extract_metadata(src)
    if not meta.has_video:
        raise ValueError(f"File has no video stream: {src}")

    total_frames_needed = rows * cols
    if meta.duration_seconds <= 0:
        raise ValueError("Video duration is zero or invalid.")

    fps_rate = total_frames_needed / meta.duration_seconds

    if output_path is None:
        target = settings.previews_dir / f"{src.stem}_storyboard_{cols}x{rows}.jpg"
    else:
        target = Path(output_path)

    final_output = settings.get_safe_output_path(target, overwrite=overwrite)

    vf = f"fps={fps_rate},{SAR_NORMALIZE_FILTER},scale={frame_width}:-2,tile={cols}x{rows}"

    cmd = [
        "-i", str(src),
        "-frames:v", "1",
        "-vf", vf,
        "-q:v", "2",
        str(final_output)
    ]

    runner.run_ffmpeg(cmd, description=f"Generate {cols}x{rows} storyboard for {src.name}")
    return final_output


def detect_scene_timestamps(
    video_path: Union[str, Path],
    threshold: float = 0.25,
) -> list[float]:
    """
    Detect visual scene-change timestamps across the full video using FFmpeg's scene filter.
    Runs lightweight fast decode without writing output video.
    """
    runner = FFmpegRunner()
    src = Path(video_path).resolve()
    if not src.exists():
        raise FileNotFoundError(f"Source video not found: {src}")

    cmd = [
        "-i", str(src),
        "-vf", f"select='gt(scene,{threshold})',showinfo",
        "-an",
        "-f", "null",
        "-"
    ]
    res = runner.run_ffmpeg(cmd, description=f"Detect visual scene changes in {src.name}")
    re_pts = re.compile(r"pts_time:\s*([0-9.]+)")
    timestamps: list[float] = []
    for line in res.stderr.splitlines():
        if "pts_time:" in line:
            m = re_pts.search(line)
            if m:
                timestamps.append(round(float(m.group(1)), 2))
    return timestamps


def select_adaptive_timestamps(
    duration: float,
    scene_timestamps: list[float],
    target_frames: int
) -> list[float]:
    """
    Stratified adaptive sampling: divides [0, duration] into target_frames equal
    windows and selects a real scene-change timestamp inside each window when
    present, falling back to the window boundary otherwise. Guarantees full-video
    coverage from beginning to ending while capturing visual transitions.
    """
    if duration <= 0 or target_frames <= 0:
        return [0.0]

    step = duration / target_frames
    selected: list[float] = []
    sorted_scenes = sorted(ts for ts in scene_timestamps if 0.0 <= ts < duration - 0.15)

    for i in range(target_frames):
        win_start = i * step
        win_end = min(duration - 0.15, (i + 1) * step)
        if i == 0:
            selected.append(0.0)
            continue

        in_window = [ts for ts in sorted_scenes if win_start <= ts < win_end]
        if in_window:
            selected.append(round(in_window[0], 2))
        else:
            selected.append(round(min(duration - 0.15, win_start), 2))

    return sorted(selected)


def generate_adaptive_contact_sheets(
    video_path: Union[str, Path],
    max_grids: Optional[int] = None,
    rows: int = 2,
    cols: int = 3,
    frame_width: int = 480,
    scene_threshold: float = 0.25,
    overwrite: bool = True
) -> tuple[list[Path], list[float]]:
    """
    Generate 1..max_grids timestamped contact sheets combining FFmpeg scene
    detection with uniform sampling across the full video duration.
    Returns (list_of_grid_paths, list_of_sampled_timestamps).
    """
    settings = get_settings()
    runner = FFmpegRunner()
    src = Path(video_path).resolve()

    if not src.exists():
        raise FileNotFoundError(f"Source video not found: {src}")

    meta = extract_metadata(src)
    if not meta.has_video or meta.duration_seconds <= 0:
        raise ValueError(f"Invalid video stream in {src}")

    dur = meta.duration_seconds
    cap_grids = max_grids if max_grids is not None else settings.gemini_max_contact_sheets
    if dur <= 30.0:
        num_grids = 1
    elif dur <= 180.0:
        num_grids = min(2, cap_grids)
    else:
        num_grids = min(3, cap_grids)

    frames_per_grid = rows * cols
    total_frames = num_grids * frames_per_grid

    scene_ts = detect_scene_timestamps(src, threshold=scene_threshold)
    sampled_ts = select_adaptive_timestamps(dur, scene_ts, total_frames)

    font_path = Path("C:/Windows/Fonts/arial.ttf")
    has_font = font_path.exists()

    grid_paths: list[Path] = []
    with tempfile.TemporaryDirectory(prefix="adaptive_tiles_") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        tile_paths: list[Path] = []

        for idx, ts in enumerate(sampled_ts):
            tile_path = tmp_dir / f"tile_{idx:03d}.jpg"
            vf_parts = [SAR_NORMALIZE_FILTER, f"scale={frame_width}:-2"]
            if has_font:
                ts_label = _format_tile_timestamp(ts)
                vf_parts.append(
                    f"drawtext=fontfile='C\\:/Windows/Fonts/arial.ttf':"
                    f"text='{ts_label}':fontcolor=yellow:fontsize=24:"
                    f"box=1:boxcolor=black@0.75:x=10:y=10"
                )
            runner.run_ffmpeg(
                [
                    "-ss", str(ts),
                    "-i", str(src),
                    "-frames:v", "1",
                    "-vf", ",".join(vf_parts),
                    "-q:v", "3",
                    str(tile_path),
                ],
                description=f"Extract adaptive tile {idx + 1}/{len(sampled_ts)} at {ts:.2f}s",
                show_progress=False,
            )
            tile_paths.append(tile_path)

        # Stitch tiles into num_grids contact sheets (rows x cols)
        for g_idx in range(num_grids):
            chunk = tile_paths[g_idx * frames_per_grid : (g_idx + 1) * frames_per_grid]
            target = settings.previews_dir / f"{src.stem}_storyboard_adaptive_{g_idx + 1}of{num_grids}.jpg"
            final_grid = settings.get_safe_output_path(target, overwrite=overwrite)

            cmd = []
            for tp in chunk:
                cmd.extend(["-i", str(tp)])

            # Use hstack + vstack so tiles stitch reliably even if input counts vary
            inputs_str = "".join(f"[{i}:v]" for i in range(len(chunk)))
            if len(chunk) == rows * cols:
                row_filters = []
                for r in range(rows):
                    row_in = "".join(f"[{r * cols + c}:v]" for c in range(cols))
                    row_filters.append(f"{row_in}hstack=inputs={cols}[row{r}]")
                vstack_in = "".join(f"[row{r}]" for r in range(rows))
                fc = ";".join(row_filters) + f";{vstack_in}vstack=inputs={rows}[grid]"
                cmd.extend(["-filter_complex", fc, "-map", "[grid]", "-q:v", "2", str(final_grid)])
            else:
                fc = f"{inputs_str}hstack=inputs={len(chunk)}[grid]"
                cmd.extend(["-filter_complex", fc, "-map", "[grid]", "-q:v", "2", str(final_grid)])

            runner.run_ffmpeg(cmd, description=f"Assemble adaptive storyboard grid {g_idx + 1}/{num_grids}", show_progress=False)
            grid_paths.append(final_grid)

    return grid_paths, sampled_ts


def generate_image_thumbnail(
    image_path: Union[str, Path],
    output_path: Optional[Union[str, Path]] = None,
    width: int = 320,
    height: int = 180,
    overwrite: bool = False,
) -> Path:
    """Generate a scaled aspect-preserved JPEG preview thumbnail for an image asset."""
    settings = get_settings()
    runner = FFmpegRunner()
    src = Path(image_path).resolve()
    if not src.exists():
        raise FileNotFoundError(f"Source image not found: {src}")

    target = Path(output_path) if output_path else settings.previews_dir / f"{src.stem}_img_thumb.jpg"
    final_output = settings.get_safe_output_path(target, overwrite=overwrite)
    vf = f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=#10131A"
    runner.run_ffmpeg(
        ["-i", str(src), "-frames:v", "1", "-vf", vf, "-q:v", "3", str(final_output)],
        description=f"Generate image thumbnail for {src.name}",
        show_progress=False,
    )
    return final_output


def generate_audio_waveform_thumbnail(
    audio_path: Union[str, Path],
    output_path: Optional[Union[str, Path]] = None,
    width: int = 480,
    height: int = 160,
    overwrite: bool = False,
) -> Path:
    """Generate an oscilloscope/waveform PNG preview for an audio or video-audio track using FFmpeg showwavespic."""
    settings = get_settings()
    runner = FFmpegRunner()
    src = Path(audio_path).resolve()
    if not src.exists():
        raise FileNotFoundError(f"Source audio not found: {src}")

    meta = extract_metadata(src)
    if not meta.has_audio:
        raise ValueError(f"File contains no audio stream: {src}")

    target = Path(output_path) if output_path else settings.previews_dir / f"{src.stem}_waveform.png"
    final_output = settings.get_safe_output_path(target, overwrite=overwrite)
    fc = f"aformat=channel_layouts=mono,showwavespic=s={width}x{height}:colors=#10B981|#34D399"
    runner.run_ffmpeg(
        ["-i", str(src), "-filter_complex", fc, "-frames:v", "1", str(final_output)],
        description=f"Generate waveform thumbnail for {src.name}",
        show_progress=False,
    )
    return final_output
