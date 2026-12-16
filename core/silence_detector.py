import json
import logging
import re
import tempfile
from pathlib import Path
from typing import Optional, Union
from pydantic import BaseModel, Field

from config.settings import get_settings
from core.ffmpeg_runner import FFmpegRunner
from core.metadata import extract_metadata

logger = logging.getLogger("SilenceDetector")

class TimeInterval(BaseModel):
    start: float
    end: float
    duration: float

class EditDecisionList(BaseModel):
    source_file: Path
    total_duration: float
    noise_threshold_db: float
    min_silence_duration_sec: float
    padding_sec: float
    silence_intervals: list[TimeInterval] = Field(default_factory=list)
    kept_intervals: list[TimeInterval] = Field(default_factory=list)
    total_silence_duration: float
    estimated_trimmed_duration: float
    edl_path: Optional[Path] = None

def detect_silence(
    media_path: Union[str, Path],
    noise_threshold_db: float = -30.0,
    min_silence_duration_sec: float = 0.5,
    padding_sec: float = 0.1,
    output_edl_path: Optional[Union[str, Path]] = None,
    overwrite: bool = False
) -> EditDecisionList:
    """
    Detect silent intervals in a media file using FFmpeg silencedetect,
    compute speech intervals with safety padding, and export an editable EDL JSON.
    """
    settings = get_settings()
    runner = FFmpegRunner()
    src = Path(media_path).resolve()

    if not src.exists():
        raise FileNotFoundError(f"Media file not found: {src}")

    meta = extract_metadata(src)
    total_duration = meta.duration_seconds
    if not meta.has_audio:
        raise ValueError(f"File contains no audio stream: {src}")

    # Run FFmpeg silencedetect
    filter_expr = f"silencedetect=noise={noise_threshold_db}dB:d={min_silence_duration_sec}"
    cmd = [
        "-i", str(src),
        "-af", filter_expr,
        "-vn",
        "-f", "null",
        "-"
    ]

    result = runner.run_ffmpeg(cmd, description=f"Detect silence in {src.name} (noise={noise_threshold_db}dB, d={min_silence_duration_sec}s)")
    stderr_text = result.stderr

    # Parse silencedetect lines from stderr
    # [silencedetect @ 00000...] silence_start: 1.234
    # [silencedetect @ 00000...] silence_end: 2.345 | silence_duration: 1.111
    re_start = re.compile(r"silence_start:\s*([0-9.]+)")
    re_end = re.compile(r"silence_end:\s*([0-9.]+)\s*\|\s*silence_duration:\s*([0-9.]+)")

    silence_list: list[TimeInterval] = []
    current_start: Optional[float] = None

    for line in stderr_text.splitlines():
        if "silence_start" in line:
            m_s = re_start.search(line)
            if m_s:
                current_start = float(m_s.group(1))
        elif "silence_end" in line:
            m_e = re_end.search(line)
            if m_e:
                end_val = float(m_e.group(1))
                dur_val = float(m_e.group(2))
                start_val = current_start if current_start is not None else max(0.0, end_val - dur_val)
                silence_list.append(TimeInterval(start=round(start_val, 3), end=round(end_val, 3), duration=round(dur_val, 3)))
                current_start = None

    # If stream ended during silence
    if current_start is not None and current_start < total_duration:
        dur = total_duration - current_start
        silence_list.append(TimeInterval(start=round(current_start, 3), end=round(total_duration, 3), duration=round(dur, 3)))

    # Compute kept speech intervals with padding
    kept_list: list[TimeInterval] = []
    cursor = 0.0

    for s in silence_list:
        speech_end = min(total_duration, s.start + padding_sec)
        speech_start = cursor
        if speech_end > speech_start + 0.05:  # Skip trivial intervals under 50ms
            kept_list.append(TimeInterval(
                start=round(speech_start, 3),
                end=round(speech_end, 3),
                duration=round(speech_end - speech_start, 3)
            ))
        cursor = max(0.0, s.end - padding_sec)

    if cursor < total_duration - 0.05:
        kept_list.append(TimeInterval(
            start=round(cursor, 3),
            end=round(total_duration, 3),
            duration=round(total_duration - cursor, 3)
        ))

    total_silence = sum(s.duration for s in silence_list)
    total_kept = sum(k.duration for k in kept_list)

    # Determine EDL path
    if output_edl_path is None:
        target = settings.edl_dir / f"{src.stem}_edl.json"
    else:
        target = Path(output_edl_path)

    final_edl_path = settings.get_safe_output_path(target, overwrite=overwrite)

    edl = EditDecisionList(
        source_file=src,
        total_duration=round(total_duration, 3),
        noise_threshold_db=noise_threshold_db,
        min_silence_duration_sec=min_silence_duration_sec,
        padding_sec=padding_sec,
        silence_intervals=silence_list,
        kept_intervals=kept_list,
        total_silence_duration=round(total_silence, 3),
        estimated_trimmed_duration=round(total_kept, 3),
        edl_path=final_edl_path
    )

    # Save JSON EDL
    with open(final_edl_path, "w", encoding="utf-8") as f:
        json.dump(edl.model_dump(mode="json"), f, indent=2)

    logger.info(
        "Silence detection complete: found %d silence pauses (%.2fs total). Kept %d segments (est: %.2fs). EDL saved: %s",
        len(silence_list), total_silence, len(kept_list), total_kept, final_edl_path
    )
    return edl

def _render_edl_chunk(
    runner: FFmpegRunner,
    src: Path,
    intervals: list[TimeInterval],
    out_file: Path,
    encoder_args: list[str],
    description: str,
) -> None:
    """Render a bounded batch of EDL intervals using -filter_complex_script."""
    filter_parts = []
    concat_inputs = []

    for idx, interval in enumerate(intervals):
        v_trim = f"[0:v]trim=start={interval.start}:end={interval.end},setpts=PTS-STARTPTS[v{idx}];"
        a_trim = f"[0:a]atrim=start={interval.start}:end={interval.end},asetpts=PTS-STARTPTS[a{idx}];"
        filter_parts.append(v_trim)
        filter_parts.append(a_trim)
        concat_inputs.append(f"[v{idx}][a{idx}]")

    num_parts = len(intervals)
    concat_line = f"{''.join(concat_inputs)}concat=n={num_parts}:v=1:a=1[vout][aout]"
    filter_parts.append(concat_line)
    full_filter = "\n".join(filter_parts)

    with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False, encoding="utf-8") as sf:
        sf.write(full_filter)
        script_path = Path(sf.name)

    try:
        # FFmpeg 7+/2026 uses '-/filter_complex <file>' (replaces legacy '-filter_complex_script')
        cmd = [
            "-i", str(src),
            "-/filter_complex", str(script_path),
            "-map", "[vout]",
            "-map", "[aout]",
            *encoder_args,
            "-c:a", "aac",
            "-b:a", "192k",
            str(out_file)
        ]
        try:
            runner.run_ffmpeg(cmd, description=description)
        except Exception as exc:
            if "Unrecognized option '/filter_complex'" in str(exc) or "Unrecognized option '-/filter_complex'" in str(exc):
                cmd[2] = "-filter_complex_script"
                runner.run_ffmpeg(cmd, description=description)
            else:
                raise
    finally:
        if script_path.exists():
            script_path.unlink()


def apply_edl_cuts(
    media_path: Union[str, Path],
    edl_path_or_obj: Union[str, Path, EditDecisionList, dict],
    output_path: Optional[Union[str, Path]] = None,
    chunk_size: int = 20,
    overwrite: bool = False
) -> Path:
    """
    Apply an approved or edited Edit Decision List (EDL) to remove silent sections,
    producing a jump-cut edited video with GPU NVENC hardware acceleration.
    Uses -filter_complex_script and chunked processing for arbitrarily long videos.
    """
    settings = get_settings()
    runner = FFmpegRunner()
    src = Path(media_path).resolve()

    if not src.exists():
        raise FileNotFoundError(f"Media file not found: {src}")

    # Load EDL
    if isinstance(edl_path_or_obj, EditDecisionList):
        edl_data = edl_path_or_obj
    elif isinstance(edl_path_or_obj, dict):
        edl_data = EditDecisionList(**edl_path_or_obj)
    else:
        edl_file = Path(edl_path_or_obj).resolve()
        if not edl_file.exists():
            raise FileNotFoundError(f"EDL file not found: {edl_file}")
        with open(edl_file, "r", encoding="utf-8") as f:
            edl_data = EditDecisionList(**json.load(f))

    if not edl_data.kept_intervals:
        raise ValueError("EDL contains no kept intervals! All audio would be deleted.")

    if output_path is None:
        target = settings.clips_dir / f"{src.stem}_jumpcut{src.suffix}"
    else:
        target = Path(output_path)

    final_output = settings.get_safe_output_path(target, overwrite=overwrite)
    encoder_args = settings.get_video_encoder(prefer_nvenc=True)
    intervals = edl_data.kept_intervals

    if len(intervals) <= chunk_size:
        _render_edl_chunk(
            runner,
            src,
            intervals,
            final_output,
            encoder_args,
            description=f"Apply EDL jump-cuts to {src.name} ({len(intervals)} cuts)"
        )
        return final_output

    # Chunked processing for long EDLs (> chunk_size intervals)
    with tempfile.TemporaryDirectory(prefix="edl_chunks_") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        chunk_files: list[Path] = []
        batches = [intervals[i:i + chunk_size] for i in range(0, len(intervals), chunk_size)]

        for b_idx, batch in enumerate(batches):
            chunk_path = tmp_dir / f"chunk_{b_idx:03d}{src.suffix}"
            _render_edl_chunk(
                runner,
                src,
                batch,
                chunk_path,
                encoder_args,
                description=f"Apply EDL chunk {b_idx + 1}/{len(batches)} ({len(batch)} cuts) for {src.name}"
            )
            chunk_files.append(chunk_path)

        concat_list = tmp_dir / "concat_list.txt"
        with open(concat_list, "w", encoding="utf-8") as cf:
            for cp in chunk_files:
                clean_cp = str(cp).replace("\\", "/")
                cf.write(f"file '{clean_cp}'\n")

        runner.run_ffmpeg(
            ["-f", "concat", "-safe", "0", "-i", str(concat_list), "-c", "copy", str(final_output)],
            description=f"Concatenate {len(chunk_files)} EDL chunks into {final_output.name}"
        )

    return final_output
