import base64
import datetime
import hashlib
import json
import logging
import os
import time
from pathlib import Path
from typing import Optional, Union
from dotenv import load_dotenv
from pydantic import BaseModel, Field

from config.runtime_paths import get_user_env_file
from config.settings import get_settings
from core.metadata import extract_metadata
from core.subtitle_styler import parse_srt_file
from core.thumbnail import generate_adaptive_contact_sheets
from core.transcriber import transcribe_audio, TranscriptionResult, SubtitleSegment

logger = logging.getLogger("VisualAnalyzer")


class Chapter(BaseModel):
    seconds: float
    timestamp_str: str
    title: str


class SceneDescription(BaseModel):
    start_time: float
    end_time: float
    visual_summary: str
    objects_detected: list[str] = Field(default_factory=list)
    transcript_excerpt: str = ""
    suggested_broll: str = ""


class HighlightCandidate(BaseModel):
    id: int
    title: str
    start_time: float
    end_time: float
    duration: float
    reason: str
    virality_score: float = 8.0  # 1.0 to 10.0


class VisualAnalysisReport(BaseModel):
    source_file: Path
    source_sha256: Optional[str] = None
    api_status: str  # "GEMINI_ONLINE", "GEMINI_CACHED", "LOCAL_OFFLINE_FALLBACK", "LOCAL_BUDGET_GUARD", "LOCAL_API_DISABLED"
    model_used: str
    video_summary: str
    chapters: list[Chapter] = Field(default_factory=list)
    scenes: list[SceneDescription] = Field(default_factory=list)
    highlight_candidates: list[HighlightCandidate] = Field(default_factory=list)
    editing_suggestions: list[str] = Field(default_factory=list)
    sampled_frame_timestamps: list[float] = Field(default_factory=list)
    contact_sheet_count: int = 1
    contact_sheet_bytes: Optional[int] = None
    tokens_used: Optional[int] = None
    response_time_sec: Optional[float] = None
    api_error: Optional[str] = None
    report_path: Optional[Path] = None


# Flat JSON Schema without $defs/$ref for strict Interactions API compatibility
VISUAL_ANALYSIS_JSON_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "video_summary": {"type": "string"},
        "chapters": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "seconds": {"type": "number"},
                    "timestamp_str": {"type": "string"},
                    "title": {"type": "string"},
                },
                "required": ["seconds", "timestamp_str", "title"],
            },
        },
        "scenes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "start_time": {"type": "number"},
                    "end_time": {"type": "number"},
                    "visual_summary": {"type": "string"},
                    "objects_detected": {"type": "array", "items": {"type": "string"}},
                    "transcript_excerpt": {"type": "string"},
                    "suggested_broll": {"type": "string"},
                },
                "required": ["start_time", "end_time", "visual_summary", "objects_detected", "suggested_broll"],
            },
        },
        "highlight_candidates": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "title": {"type": "string"},
                    "start_time": {"type": "number"},
                    "end_time": {"type": "number"},
                    "duration": {"type": "number"},
                    "reason": {"type": "string"},
                    "virality_score": {"type": "number"},
                },
                "required": ["id", "title", "start_time", "end_time", "duration", "reason", "virality_score"],
            },
        },
        "editing_suggestions": {
            "type": "array",
            "items": {"type": "string"},
        },
    },
    "required": ["video_summary", "chapters", "scenes", "highlight_candidates", "editing_suggestions"],
}


def compute_file_sha256(path: Path) -> str:
    """Compute SHA-256 hex digest of a file in 64KB chunks."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest().lower()


def _load_authorized_env() -> Optional[Path]:
    """
    Load .env only from the authorized location for the active mode:
    - Packaged mode: %LOCALAPPDATA%\\AI Video Editor\\.env
    - Development mode: <repo_root>\\.env
    Never searches arbitrary working directories in packaged mode.
    """
    env_path = get_user_env_file()
    if env_path.is_file():
        load_dotenv(dotenv_path=env_path, override=False)
        return env_path
    return None


def get_gemini_api_key() -> Optional[str]:
    """Retrieve GEMINI_API_KEY safely from authorized environment or .env without logging secrets."""
    _load_authorized_env()
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    return key if key and key != "your_gemini_api_key_here" else None


def is_gemini_available() -> bool:
    """Check if a valid Gemini API key is configured."""
    return get_gemini_api_key() is not None


def _get_usage_file() -> Path:
    settings = get_settings()
    return settings.highlights_dir / "api_usage.json"


def _get_cache_path(file_sha256: str, model_name: str) -> Path:
    settings = get_settings()
    cache_dir = settings.highlights_dir / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    safe_model = model_name.replace("/", "_").replace(":", "_")
    return cache_dir / f"{file_sha256[:16]}_{safe_model}.json"


def get_daily_api_usage() -> dict:
    """Read today's local API call counter for cost/quota safety."""
    today = datetime.date.today().isoformat()
    usage_file = _get_usage_file()
    if usage_file.exists():
        try:
            with open(usage_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            if data.get("date") == today:
                return data
        except Exception:
            pass
    return {"date": today, "calls": 0, "total_tokens": 0}


def _record_api_usage(tokens: int = 0) -> None:
    """Atomically increment today's local API call counter."""
    usage = get_daily_api_usage()
    usage["calls"] = int(usage.get("calls", 0)) + 1
    usage["total_tokens"] = int(usage.get("total_tokens", 0)) + max(0, int(tokens))
    usage_file = _get_usage_file()
    usage_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = usage_file.with_suffix(".tmp")
    with open(tmp_file, "w", encoding="utf-8") as f:
        json.dump(usage, f, indent=2)
    os.replace(tmp_file, usage_file)


def _create_bounded_gemini_client(api_key: str):
    """Instantiate google.genai.Client with bounded timeout and retry configuration."""
    from google import genai
    settings = get_settings()
    return genai.Client(
        api_key=api_key,
        http_options={
            "timeout": int(settings.gemini_timeout_sec * 1000),
            "retry_options": {
                "attempts": max(1, settings.gemini_max_retries + 1),
                "initial_delay": 1.0,
                "max_delay": 3.0,
                "exp_base": 2.0,
            },
        },
    )


def check_gemini_connectivity(probe_live: bool = False, allow_api: Optional[bool] = None) -> dict:
    """
    Safely verify Gemini API configuration, cost-control budget, and optional live connectivity.
    Never logs or returns the API key.
    """
    settings = get_settings()
    api_key = get_gemini_api_key()
    usage = get_daily_api_usage()
    effective_allow = settings.gemini_allow_api if allow_api is None else allow_api

    status = {
        "key_configured": api_key is not None,
        "api_allowed": effective_allow,
        "model": settings.gemini_model,
        "fallback_models": list(settings.gemini_fallback_models),
        "daily_calls_used": usage["calls"],
        "daily_call_limit": settings.gemini_daily_call_limit,
        "max_output_tokens": settings.gemini_max_output_tokens,
        "timeout_sec": settings.gemini_timeout_sec,
        "max_retries": settings.gemini_max_retries,
        "online_verified": False,
        "error": None,
    }

    if not effective_allow:
        status["error"] = "Gemini API disabled by default (gemini_allow_api=False). Pass --allow-api / allow_api=True to opt in."
        return status

    if usage["calls"] >= settings.gemini_daily_call_limit:
        status["error"] = f"Daily API call limit reached ({usage['calls']}/{settings.gemini_daily_call_limit})."
        return status

    if not api_key:
        status["error"] = "GEMINI_API_KEY not found in environment or .env."
        return status

    if probe_live:
        try:
            client = _create_bounded_gemini_client(api_key)
            interaction = client.interactions.create(
                model=settings.gemini_model,
                input="Reply with OK.",
                generation_config={"max_output_tokens": 8},
                store=False,
                timeout=settings.gemini_timeout_sec,
            )
            tokens = getattr(getattr(interaction, "usage", None), "total_tokens", 0) or 0
            _record_api_usage(tokens)
            status["daily_calls_used"] = get_daily_api_usage()["calls"]
            status["online_verified"] = bool(interaction.output_text)
        except Exception as e:
            status["error"] = f"Connectivity probe failed: {type(e).__name__}: {e}"

    return status


def format_timestamp_chapter(seconds: float) -> str:
    """Format seconds into chapter timestamp: MM:SS or HH:MM:SS"""
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def _load_or_transcribe(src: Path, transcript: Optional[TranscriptionResult]) -> Optional[TranscriptionResult]:
    """Reuse existing SRT in output/subtitles/ if present, otherwise run Whisper."""
    if transcript is not None:
        return transcript
    settings = get_settings()
    existing_srt = settings.subtitles_dir / f"{src.stem}.srt"
    meta = extract_metadata(src)
    if existing_srt.exists():
        try:
            parsed = parse_srt_file(existing_srt)
            if parsed:
                segs = [
                    SubtitleSegment(id=s.index, start=s.start_sec, end=s.end_sec, text=s.text)
                    for s in parsed
                ]
                logger.info("Reusing existing SRT subtitle: %s (%d segments)", existing_srt.name, len(segs))
                return TranscriptionResult(
                    file_path=src,
                    srt_path=existing_srt,
                    language="auto",
                    language_probability=1.0,
                    duration_seconds=meta.duration_seconds,
                    segments=segs,
                )
        except Exception as e:
            logger.debug("Could not reuse existing SRT (%s): %s", existing_srt, e)

    if meta.has_audio:
        try:
            return transcribe_audio(src, model_size="base")
        except Exception as e:
            logger.warning("Transcription skipped during visual analysis: %s", e)
    return None


def _is_retryable_or_transient_error(exc: Exception) -> bool:
    """Identify transient HTTP 503/429/timeout errors eligible for fallback model routing."""
    msg = str(exc).lower()
    return any(tok in msg for tok in ("503", "429", "unavailable", "rate", "timeout", "timed out", "overloaded"))


def analyze_video_with_gemini(
    video_path: Union[str, Path],
    transcript: Optional[TranscriptionResult] = None,
    output_report_path: Optional[Union[str, Path]] = None,
    allow_api: Optional[bool] = None,
    use_cache: bool = True,
    client_factory=None,
    overwrite: bool = False
) -> VisualAnalysisReport:
    """
    Analyze video content by combining adaptive timestamped contact sheets
    with evenly sampled Whisper speech transcripts using Google Gemini Vision
    (or deterministic offline fallback).

    Features:
    - Disabled by default unless allow_api=True or settings.gemini_allow_api=True.
    - SHA-256 visual analysis cache prevents repeated API calls on unchanged videos.
    - Bounded HTTP timeouts/retries and verified model fallback on transient 503/429 errors.
    """
    settings = get_settings()
    src = Path(video_path).resolve()
    if not src.exists():
        raise FileNotFoundError(f"Video file not found: {src}")

    if output_report_path is None:
        target = settings.highlights_dir / f"{src.stem}_analysis.json"
    else:
        target = Path(output_report_path)
    final_report_path = settings.get_safe_output_path(target, overwrite=overwrite)

    file_sha256 = compute_file_sha256(src)
    effective_allow = settings.gemini_allow_api if allow_api is None else allow_api

    # 0. Check SHA-256 visual analysis cache (consumes zero API calls)
    candidate_models = [settings.gemini_model, *settings.gemini_fallback_models]
    if use_cache and effective_allow:
        for mdl in candidate_models:
            cache_file = _get_cache_path(file_sha256, mdl)
            if cache_file.exists():
                try:
                    cached_data = json.loads(cache_file.read_text(encoding="utf-8"))
                    cached_data["api_status"] = "GEMINI_CACHED"
                    cached_data["tokens_used"] = 0
                    cached_data["response_time_sec"] = 0.0
                    cached_data["report_path"] = str(final_report_path)
                    report = VisualAnalysisReport(**cached_data)
                    with open(final_report_path, "w", encoding="utf-8") as f:
                        json.dump(report.model_dump(mode="json"), f, indent=2)
                    logger.info("Returned SHA-256 cached Gemini analysis (%s): %s", cache_file.name, final_report_path)
                    return report
                except Exception as e:
                    logger.debug("Cache read ignored (%s): %s", cache_file, e)

    meta = extract_metadata(src)
    total_dur = meta.duration_seconds
    transcript = _load_or_transcribe(src, transcript)

    # 1. Generate adaptive timestamped contact sheets (scene detection + uniform coverage)
    contact_sheets, sampled_timestamps = generate_adaptive_contact_sheets(
        src,
        max_grids=settings.gemini_max_contact_sheets,
        rows=2,
        cols=3,
        frame_width=480,
        overwrite=True,
    )
    contact_sheet_bytes = sum(p.stat().st_size for p in contact_sheets)

    api_key = get_gemini_api_key()
    usage = get_daily_api_usage()
    budget_ok = usage["calls"] < settings.gemini_daily_call_limit
    api_err_msg = None

    if effective_allow and api_key and budget_ok:
        client = client_factory(api_key) if client_factory else _create_bounded_gemini_client(api_key)

        # Evenly sample up to 48 timestamped transcript segments across full duration
        if transcript and transcript.segments:
            segs = transcript.segments
            if len(segs) > 48:
                step = len(segs) / 48.0
                sampled_segs = [segs[int(i * step)] for i in range(48)]
            else:
                sampled_segs = segs
            ts_lines = [f"[{s.start:.1f}s-{s.end:.1f}s] {s.text}" for s in sampled_segs]
            transcript_text = "\n".join(ts_lines)
        else:
            transcript_text = "No speech detected."

        hl_target_min = 30.0 if total_dur >= 60.0 else total_dur
        hl_target_max = 60.0 if total_dur >= 60.0 else total_dur
        ts_summary = ", ".join(f"{t:.1f}s" for t in sampled_timestamps)

        prompt = (
            f"You are an expert AI video editor. Analyze these {len(contact_sheets)} storyboard contact sheet(s) "
            f"({len(sampled_timestamps)} adaptive timestamped frames at: {ts_summary}) "
            f"from a video of duration {total_dur:.2f} seconds.\n\n"
            f"Timestamped Audio Transcript:\n{transcript_text}\n\n"
            f"Return structured JSON with:\n"
            f"1. video_summary: concise 1-2 sentence summary of the visual content and topic.\n"
            f"2. chapters: timestamped chapters spanning 0s to {total_dur:.1f}s.\n"
            f"3. scenes: visual_summary, objects_detected (visible objects/people/text/UI), transcript_excerpt, and suggested_broll per scene.\n"
            f"4. highlight_candidates: 1-3 engaging segments (between {hl_target_min:.0f}s and {hl_target_max:.0f}s when video length permits) aligned to natural speech boundaries.\n"
            f"5. editing_suggestions: concrete pacing, visual overlay, and retention edits."
        )

        input_parts: list[dict] = [{"type": "text", "text": prompt}]
        for grid_path in contact_sheets:
            with open(grid_path, "rb") as gf:
                b64_img = base64.b64encode(gf.read()).decode("utf-8")
            input_parts.append({"type": "image", "data": b64_img, "mime_type": "image/jpeg"})

        errors_seen: list[str] = []
        for model_name in candidate_models:
            # Re-verify daily limit before every model attempt
            cur_usage = get_daily_api_usage()
            if cur_usage["calls"] >= settings.gemini_daily_call_limit:
                api_err_msg = f"Daily API limit reached ({cur_usage['calls']}/{settings.gemini_daily_call_limit})."
                logger.warning(api_err_msg)
                break

            t0 = time.time()
            try:
                logger.info("Connecting to Gemini Vision API (%s) via Interactions API...", model_name)
                interaction = client.interactions.create(
                    model=model_name,
                    input=input_parts,
                    response_format={
                        "type": "text",
                        "mime_type": "application/json",
                        "schema": VISUAL_ANALYSIS_JSON_SCHEMA,
                    },
                    generation_config={
                        "max_output_tokens": settings.gemini_max_output_tokens,
                    },
                    store=False,
                    timeout=settings.gemini_timeout_sec,
                )

                resp_time = round(time.time() - t0, 2)
                tokens_used = getattr(getattr(interaction, "usage", None), "total_tokens", None)
                _record_api_usage(tokens_used or 0)

                parsed = json.loads(interaction.output_text)
                report = VisualAnalysisReport(
                    source_file=src,
                    source_sha256=file_sha256,
                    api_status="GEMINI_ONLINE",
                    model_used=model_name,
                    video_summary=parsed.get("video_summary", "Video summary generated via Gemini."),
                    chapters=[Chapter(**c) for c in parsed.get("chapters", [])],
                    scenes=[SceneDescription(**s) for s in parsed.get("scenes", [])],
                    highlight_candidates=[HighlightCandidate(**h) for h in parsed.get("highlight_candidates", [])],
                    editing_suggestions=parsed.get("editing_suggestions", []),
                    sampled_frame_timestamps=sampled_timestamps,
                    contact_sheet_count=len(contact_sheets),
                    contact_sheet_bytes=contact_sheet_bytes,
                    tokens_used=tokens_used,
                    response_time_sec=resp_time,
                    report_path=final_report_path
                )

                # Persist both output report and SHA-256 cache entry
                payload_json = report.model_dump(mode="json")
                with open(final_report_path, "w", encoding="utf-8") as f:
                    json.dump(payload_json, f, indent=2)
                cache_file = _get_cache_path(file_sha256, model_name)
                with open(cache_file, "w", encoding="utf-8") as cf:
                    json.dump(payload_json, cf, indent=2)

                logger.info("Gemini Visual Analysis completed in %.2fs (%s, tokens=%s): %s", resp_time, model_name, tokens_used, final_report_path)
                return report

            except Exception as e:
                err_desc = f"{model_name}: {type(e).__name__}: {e}"
                errors_seen.append(err_desc)
                logger.warning("Gemini request failed on %s (%s).", model_name, type(e).__name__)
                if not _is_retryable_or_transient_error(e):
                    # Non-transient error (e.g. bad auth/schema) -> stop fallback loop immediately
                    break

        if errors_seen:
            api_err_msg = " | ".join(errors_seen)

    elif effective_allow and api_key and not budget_ok:
        api_err_msg = f"Daily API limit reached ({usage['calls']}/{settings.gemini_daily_call_limit})."
        logger.warning("Gemini API call blocked by daily limit guard (%d/%d).", usage["calls"], settings.gemini_daily_call_limit)

    # Deterministic Offline Fallback Analysis
    if effective_allow and api_key and not budget_ok:
        fallback_status = "LOCAL_BUDGET_GUARD"
    elif not effective_allow:
        fallback_status = "LOCAL_API_DISABLED"
    else:
        fallback_status = "LOCAL_OFFLINE_FALLBACK"

    logger.info("Using local offline scene analyzer (%s).", fallback_status)

    num_scenes = max(1, min(6, int(total_dur // 30) or int(total_dur // 3) or 1))
    step = total_dur / num_scenes
    scenes = []
    chapters = []

    for i in range(num_scenes):
        st = round(i * step, 2)
        et = round(min(total_dur, (i + 1) * step), 2)
        ts_str = format_timestamp_chapter(st)
        chapters.append(Chapter(seconds=st, timestamp_str=ts_str, title=f"Part {i+1}"))

        excerpt = ""
        if transcript:
            matched = [seg.text for seg in transcript.segments if seg.start <= et and seg.end >= st]
            excerpt = " ".join(matched[:4])

        scenes.append(
            SceneDescription(
                start_time=st,
                end_time=et,
                visual_summary=f"Scene {i+1} (Offline heuristic segment from {st}s to {et}s; enable Gemini API for visual recognition)",
                objects_detected=[],
                transcript_excerpt=excerpt,
                suggested_broll="Add dynamic zoom or text overlay" if i == 0 else "Cut to close-up"
            )
        )

    if total_dur >= 60.0:
        hl_start = 0.0
        hl_end = 45.0
        highlights = [
            HighlightCandidate(
                id=1,
                title="Opening Hook Segment (30-60s)",
                start_time=hl_start,
                end_time=hl_end,
                duration=round(hl_end - hl_start, 2),
                reason="Opening 45s sequence for viewer hook",
                virality_score=8.5
            )
        ]
        if total_dur >= 120.0:
            mid_st = round(total_dur * 0.4, 2)
            mid_et = round(min(total_dur, mid_st + 45.0), 2)
            highlights.append(
                HighlightCandidate(
                    id=2,
                    title="Mid-Video Core Segment (30-60s)",
                    start_time=mid_st,
                    end_time=mid_et,
                    duration=round(mid_et - mid_st, 2),
                    reason="Mid-video explanation segment",
                    virality_score=8.0
                )
            )
    else:
        hl_duration = min(total_dur, 30.0)
        highlights = [
            HighlightCandidate(
                id=1,
                title="Primary Highlight Segment",
                start_time=0.0,
                end_time=round(hl_duration, 2),
                duration=round(hl_duration, 2),
                reason="Opening segment with primary visual and speech energy",
                virality_score=8.5
            )
        ]

    report = VisualAnalysisReport(
        source_file=src,
        source_sha256=file_sha256,
        api_status=fallback_status,
        model_used="local_heuristics",
        video_summary=f"Offline structural analysis of {src.name} ({meta.resolution_str}, {total_dur:.2f}s).",
        chapters=chapters,
        scenes=scenes,
        highlight_candidates=highlights,
        editing_suggestions=[
            "Trim leading silent frames for immediate hook",
            "Add high-contrast styled subtitles for mobile retention",
            "Incorporate sidechain ducked background music to elevate pacing"
        ],
        sampled_frame_timestamps=sampled_timestamps,
        contact_sheet_count=len(contact_sheets),
        contact_sheet_bytes=contact_sheet_bytes,
        api_error=api_err_msg,
        report_path=final_report_path
    )

    with open(final_report_path, "w", encoding="utf-8") as f:
        json.dump(report.model_dump(mode="json"), f, indent=2)

    logger.info("Offline Visual Analysis saved to: %s", final_report_path)
    return report
