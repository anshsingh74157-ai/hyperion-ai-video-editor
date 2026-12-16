#!/usr/bin/env python3
"""
AI Video Editor - Command Line Interface
Fast, modular, hardware-accelerated video editing engine.
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent


def _ensure_project_venv() -> None:
    """
    Ensure project CLI commands always run inside the local `.venv` when available,
    preventing global-Python ModuleNotFoundError failures without installing packages globally.
    Bypassed automatically when running as a packaged executable.
    """
    if (
        os.environ.get("AI_VEDITOR_PACKAGED", "").strip().lower() in ("1", "true", "yes")
        or getattr(sys, "frozen", False)
        or hasattr(sys, "_MEIPASS")
        or "__compiled__" in globals()
    ):
        return
    if sys.prefix != sys.base_prefix:
        return
    if os.environ.get("_AI_VEDITOR_VENV_HANDOFF") == "1":
        return
    venv_py = PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"
    if not venv_py.exists():
        venv_py = PROJECT_ROOT / ".venv" / "bin" / "python"
    if venv_py.exists() and Path(sys.executable).resolve() != venv_py.resolve():
        env = os.environ.copy()
        env["_AI_VEDITOR_VENV_HANDOFF"] = "1"
        res = subprocess.run(
            [str(venv_py), str(Path(__file__).resolve()), *sys.argv[1:]],
            env=env,
            check=False,
        )
        sys.exit(res.returncode)


_ensure_project_venv()

# Add project root to sys.path
sys.path.insert(0, str(PROJECT_ROOT))

from config.env_check import verify_environment, print_environment_report

try:
    from config.settings import get_settings
    from core import (
    extract_metadata,
    generate_thumbnail,
    generate_thumbnail_grid,
    trim_video,
    merge_videos,
    extract_audio,
    remove_audio,
    replace_audio,
    generate_video_preview,
    generate_fast_scrub_preview,
    transcribe_audio,
    detect_silence,
    apply_edl_cuts,
    mix_background_music,
    burn_subtitles,
    preview_styled_subtitles,
    analyze_video_with_gemini,
    check_gemini_connectivity,
    suggest_highlights,
    approve_highlight,
    render_approved_highlight,
    MotionGraphicSpec,
    TYPOGRAPHY_PRESETS,
    apply_motion_graphics,
    apply_lower_third,
    apply_animated_captions,
    render_intro_outro_card,
    TRANSITION_MAP,
    detect_music_beats,
    apply_fade_in_out,
    apply_speed_change,
    apply_dynamic_zoom,
    transition_merge_clips,
    create_beat_synced_edit,
    OverlaySpec,
    apply_overlays,
    suggest_verified_overlays,
    COLOR_PRESETS,
    import_lut,
    enhance_video,
    AudioTrackSpec,
    generate_open_source_sfx_pack,
    suggest_sfx_placements,
    mix_layered_audio,
    measure_loudness,
    approve_creative_timeline,
    render_creative_project,
    ingest_media,
    analyze_footage,
    create_creative_director_plan,
    build_autonomous_timeline,
    evaluate_creative_quality,
    revise_timeline_from_feedback,
    export_dual_previews,
    export_verified_production,
    run_autonomous_production,
)
except ModuleNotFoundError as exc:
    print(f"\n[ERROR] Missing dependency '{exc.name}' in Python environment: {sys.executable}")
    print("Run setup inside the project virtual environment (.venv):")
    print("  python -m venv .venv")
    print("  .\\.venv\\Scripts\\Activate.ps1")
    print("  .\\.venv\\Scripts\\python.exe -m pip install -r requirements.txt")
    print("  .\\.venv\\Scripts\\python.exe main.py env-check\n")
    sys.exit(1)

def cmd_env_check(args):
    report = verify_environment(PROJECT_ROOT)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print_environment_report(report)
    if not report["all_ok"]:
        sys.exit(1)

def cmd_info(args):
    meta = extract_metadata(args.file)
    print("\n" + "=" * 50)
    print(f"FILE: {meta.file_name}")
    print("=" * 50)
    print(f"Path:       {meta.file_path}")
    print(f"Size:       {meta.file_size_bytes / (1024 * 1024):.2f} MB")
    print(f"Duration:   {meta.duration_seconds:.2f} seconds")
    print(f"Container:  {meta.format_name}")
    
    if meta.has_video:
        v = meta.video
        print("\n[VIDEO STREAM]")
        print(f"  Codec:      {v.codec_name} ({v.codec_long_name or ''})")
        print(f"  Resolution: {v.width}x{v.height} (Aspect: {meta.aspect_ratio}:1)")
        print(f"  Frame Rate: {v.fps} fps")
        if v.bitrate:
            print(f"  Bitrate:    {v.bitrate / 1000:.1f} kbps")
    else:
        print("\n[VIDEO STREAM]: None")

    if meta.has_audio:
        a = meta.audio
        print("\n[AUDIO STREAM]")
        print(f"  Codec:       {a.codec_name}")
        print(f"  Channels:    {a.channels}")
        print(f"  Sample Rate: {a.sample_rate} Hz")
        if a.bitrate:
            print(f"  Bitrate:     {a.bitrate / 1000:.1f} kbps")
    else:
        print("\n[AUDIO STREAM]: None")
    print("=" * 50 + "\n")

def cmd_thumb(args):
    if args.grid:
        out = generate_thumbnail_grid(
            args.file,
            output_path=args.output,
            rows=args.rows,
            cols=args.cols,
            overwrite=args.overwrite
        )
        print(f"[SUCCESS] Storyboard grid generated: {out}")
    else:
        out = generate_thumbnail(
            args.file,
            output_path=args.output,
            timestamp=args.time,
            width=args.width,
            overwrite=args.overwrite
        )
        print(f"[SUCCESS] Thumbnail generated: {out}")

def cmd_trim(args):
    out = trim_video(
        args.file,
        start_time=args.start,
        end_time=args.end,
        duration=args.duration,
        output_path=args.output,
        exact=not args.fast,
        overwrite=args.overwrite
    )
    print(f"[SUCCESS] Trimmed video created: {out}")

def cmd_merge(args):
    res = (1920, 1080)
    if args.res:
        parts = args.res.lower().split("x")
        if len(parts) == 2:
            res = (int(parts[0]), int(parts[1]))

    out = merge_videos(
        args.files,
        output_path=args.output,
        reencode=args.reencode,
        target_resolution=res,
        target_fps=args.fps,
        overwrite=args.overwrite
    )
    print(f"[SUCCESS] Merged video created: {out}")

def cmd_audio(args):
    if args.action == "extract":
        out = extract_audio(
            args.file,
            output_path=args.output,
            audio_format=args.format,
            overwrite=args.overwrite
        )
        print(f"[SUCCESS] Audio extracted: {out}")
    elif args.action == "mute":
        out = remove_audio(args.file, output_path=args.output, overwrite=args.overwrite)
        print(f"[SUCCESS] Muted video created: {out}")
    elif args.action == "replace":
        if not args.audio_source:
            print("[ERROR] --audio-source is required for audio replace action.")
            sys.exit(1)
        out = replace_audio(
            args.file,
            args.audio_source,
            output_path=args.output,
            overwrite=args.overwrite
        )
        print(f"[SUCCESS] Audio replaced: {out}")

def cmd_preview(args):
    if args.scrub:
        out = generate_fast_scrub_preview(
            args.file,
            speed_multiplier=args.speed,
            output_path=args.output,
            overwrite=args.overwrite
        )
        print(f"[SUCCESS] Scrub timelapse preview created: {out}")
    else:
        out = generate_video_preview(
            args.file,
            height=args.height,
            output_path=args.output,
            overwrite=args.overwrite
        )
        print(f"[SUCCESS] Proxy preview created: {out}")

def cmd_transcribe(args):
    res = transcribe_audio(
        args.file,
        output_srt=args.output,
        language=args.lang,
        model_size=args.model,
        device=args.device,
        overwrite=args.overwrite
    )
    print("\n" + "=" * 50)
    print("TRANSCRIPTION COMPLETED")
    print("=" * 50)
    print(f"Source:       {res.file_path.name}")
    print(f"Language:     {res.language} ({res.language_probability * 100:.1f}% confidence)")
    print(f"Segments:     {len(res.segments)}")
    print(f"SRT Subtitle: {res.srt_path}")
    print("=" * 50 + "\n")

def cmd_silence_detect(args):
    edl = detect_silence(
        args.file,
        noise_threshold_db=args.threshold,
        min_silence_duration_sec=args.min_silence,
        padding_sec=args.padding,
        output_edl_path=args.output,
        overwrite=args.overwrite
    )
    print("\n" + "=" * 50)
    print("SILENCE DETECTION & EDL SUMMARY")
    print("=" * 50)
    print(f"Source:          {edl.source_file.name}")
    print(f"Total Duration:  {edl.total_duration:.2f}s")
    print(f"Silences Found:  {len(edl.silence_intervals)} (total: {edl.total_silence_duration:.2f}s)")
    print(f"Speech Segments: {len(edl.kept_intervals)} (est trimmed: {edl.estimated_trimmed_duration:.2f}s)")
    print(f"EDL File Saved:  {edl.edl_path}")
    print("=" * 50)
    print("To execute jump-cut with this EDL, run:")
    print(f'  python main.py silence-cut "{args.file}" --edl "{edl.edl_path}"\n')

def cmd_silence_cut(args):
    out = apply_edl_cuts(
        args.file,
        edl_path_or_obj=args.edl,
        output_path=args.output,
        overwrite=args.overwrite
    )
    print(f"[SUCCESS] Jump-cut video created: {out}")

def cmd_mix_music(args):
    out = mix_background_music(
        args.file,
        music_path=args.music,
        output_path=args.output,
        music_volume=args.volume,
        ducking=not args.no_ducking,
        ducking_threshold=args.duck_threshold,
        fade_in_sec=args.fade_in,
        fade_out_sec=args.fade_out,
        overwrite=args.overwrite
    )
    print(f"[SUCCESS] Mixed video with music created: {out}")

def cmd_subtitle(args):
    if args.action == "burn":
        out = burn_subtitles(
            args.file,
            subtitles_path=args.subtitles,
            output_path=args.output,
            style_preset=args.preset,
            is_vertical=args.vertical,
            overwrite=args.overwrite
        )
        print(f"[SUCCESS] Subtitled video rendered: {out}")
    elif args.action == "preview":
        out = preview_styled_subtitles(
            args.file,
            subtitles_path=args.subtitles,
            style_preset=args.preset,
            is_vertical=args.vertical,
            height=args.height,
            output_path=args.output,
            overwrite=args.overwrite
        )
        print(f"[SUCCESS] Subtitle preview proxy generated: {out}")

def cmd_vision(args):
    if args.check:
        status = check_gemini_connectivity(probe_live=args.allow_api, allow_api=args.allow_api)
        print("\n" + "=" * 50)
        print("GEMINI API STATUS & COST CONTROLS")
        print("=" * 50)
        print(f"Key Configured:   {status['key_configured']}")
        print(f"API Allowed:      {status['api_allowed']}")
        print(f"Model:            {status['model']}")
        print(f"Daily Calls Used: {status['daily_calls_used']} / {status['daily_call_limit']}")
        print(f"Max Output Tokens:{status['max_output_tokens']}")
        print(f"Online Verified:  {status['online_verified']}")
        if status['error']:
            print(f"Note:             {status['error']}")
        print("=" * 50 + "\n")
        return

    if not args.file:
        print("[ERROR] Video file path is required unless --check is passed.")
        sys.exit(1)

    report = analyze_video_with_gemini(
        args.file,
        output_report_path=args.output,
        allow_api=args.allow_api,
        overwrite=args.overwrite
    )
    print("\n" + "=" * 50)
    print("AI VISUAL ANALYSIS REPORT")
    print("=" * 50)
    print(f"Source:          {report.source_file.name}")
    print(f"Status:          {report.api_status} (Model: {report.model_used})")
    print(f"Summary:         {report.video_summary}")
    print(f"\nChapters ({len(report.chapters)}):")
    for c in report.chapters:
        print(f"  {c.timestamp_str} - {c.title}")
    print(f"\nScenes ({len(report.scenes)}):")
    for s in report.scenes:
        print(f"  [{s.start_time:.1f}s -> {s.end_time:.1f}s]: {s.visual_summary}")
    print(f"\nHighlight Candidates ({len(report.highlight_candidates)}):")
    for h in report.highlight_candidates:
        print(f"  #{h.id} {h.title} [{h.start_time:.1f}s -> {h.end_time:.1f}s] (score: {h.virality_score})")
    print(f"\nReport Saved: {report.report_path}")
    print("=" * 50 + "\n")

def cmd_highlight(args):
    if args.action == "suggest":
        tl = suggest_highlights(
            args.file,
            output_timeline_path=args.output,
            allow_api=args.allow_api,
            overwrite=args.overwrite
        )
        print("\n" + "=" * 50)
        print("HIGHLIGHT SUGGESTIONS TIMELINE")
        print("=" * 50)
        print(f"Source:     {tl.source_file.name} ({tl.total_duration:.1f}s)")
        print(f"Candidates: {len(tl.highlights)}")
        for h in tl.highlights:
            print(f"  #{h.id}: '{h.title}' [{h.start_time:.1f}s -> {h.end_time:.1f}s] ({h.duration:.1f}s, status: {h.status})")
        print("=" * 50)
        print(f"Timeline saved: {tl.timeline_path}")
        print("To approve and render a highlight, run:")
        print(f'  python main.py highlight approve "{args.file}" --id 1')
        print(f'  python main.py highlight render "{args.file}" --id 1\n')
    elif args.action == "approve":
        settings = get_settings()
        tl_path = Path(args.timeline) if args.timeline else (settings.highlights_dir / f"{Path(args.file).stem}_timeline.json")
        tl = approve_highlight(tl_path, highlight_id=args.id)
        print(f"[SUCCESS] Highlight #{args.id} approved in {tl.timeline_path}")
    elif args.action == "render":
        out = render_approved_highlight(
            args.file,
            highlight_id=args.id,
            timeline_path_or_obj=args.timeline,
            output_path=args.output,
            layout=args.layout,
            burn_subtitles=not args.no_subs,
            subtitle_preset=args.preset,
            approved=args.approve,
            overwrite=args.overwrite
        )
        print(f"[SUCCESS] Approved vertical 9:16 highlight rendered: {out}")

def cmd_motion(args):
    if args.action in ("intro", "outro"):
        out = render_intro_outro_card(
            template_type=args.action,
            title=args.title,
            subtitle=args.subtitle or "",
            duration_sec=args.duration,
            preset=args.preset,
            aspect_ratio=args.aspect if args.aspect != "auto" else "16:9",
            quality=args.quality,
            anim_in_sec=args.anim_in,
            anim_out_sec=args.anim_out,
            output_path=args.output,
            overwrite=args.overwrite,
        )
        print(f"[SUCCESS] {args.action.capitalize()} template rendered: {out}")
    elif args.action == "lower-third":
        if not args.file:
            print("[ERROR] Video file is required for lower-third.")
            sys.exit(1)
        out = apply_lower_third(
            args.file,
            title=args.title,
            subtitle=args.subtitle or "",
            start_sec=args.start,
            duration_sec=args.duration,
            preset=args.preset,
            position=args.position,
            anim_in_sec=args.anim_in,
            anim_out_sec=args.anim_out,
            aspect_ratio=args.aspect,
            quality=args.quality,
            output_path=args.output,
            overwrite=args.overwrite,
        )
        print(f"[SUCCESS] Lower third applied: {out}")
    elif args.action == "title-card":
        if not args.file:
            print("[ERROR] Video file is required for title-card.")
            sys.exit(1)
        elem = MotionGraphicSpec(
            id=1,
            kind="title_card",
            title=args.title,
            subtitle=args.subtitle or "",
            start_sec=args.start,
            duration_sec=args.duration,
            anim_in_sec=args.anim_in,
            anim_out_sec=args.anim_out,
            preset=args.preset,
            position=args.position,
        )
        out = apply_motion_graphics(
            args.file,
            elements=[elem],
            aspect_ratio=args.aspect,
            quality=args.quality,
            output_path=args.output,
            overwrite=args.overwrite,
        )
        print(f"[SUCCESS] Title card applied: {out}")
    elif args.action == "captions":
        if not args.file or not args.subtitles:
            print("[ERROR] Video file and --subtitles are required for animated captions.")
            sys.exit(1)
        out = apply_animated_captions(
            args.file,
            srt_path=args.subtitles,
            preset=args.preset,
            caption_style=args.caption_style,
            position=args.position,
            anim_in_sec=args.anim_in,
            anim_out_sec=args.anim_out,
            aspect_ratio=args.aspect,
            quality=args.quality,
            output_path=args.output,
            overwrite=args.overwrite,
        )
        print(f"[SUCCESS] Animated captions rendered: {out}")

def cmd_transition(args):
    if args.action == "merge":
        if len(args.files) < 2:
            print("[ERROR] At least 2 files are required for transition merge.")
            sys.exit(1)
        out = transition_merge_clips(
            args.files,
            default_transition=args.type,
            default_duration_sec=args.duration,
            aspect_ratio=args.aspect if args.aspect != "auto" else "16:9",
            quality=args.quality,
            output_path=args.output,
            overwrite=args.overwrite,
        )
        print(f"[SUCCESS] Transition merge created: {out}")
    elif args.action == "fade":
        out = apply_fade_in_out(
            args.files[0],
            fade_in_sec=args.fade_in,
            fade_out_sec=args.fade_out,
            color=args.color,
            aspect_ratio=args.aspect,
            quality=args.quality,
            output_path=args.output,
            overwrite=args.overwrite,
        )
        print(f"[SUCCESS] Fade rendered: {out}")
    elif args.action == "speed":
        out = apply_speed_change(
            args.files[0],
            speed=args.speed,
            aspect_ratio=args.aspect,
            quality=args.quality,
            output_path=args.output,
            overwrite=args.overwrite,
        )
        print(f"[SUCCESS] Speed scaling rendered: {out}")
    elif args.action == "zoom":
        out = apply_dynamic_zoom(
            args.files[0],
            preset=args.zoom_preset,
            zoom_amount=args.zoom_amount,
            aspect_ratio=args.aspect,
            quality=args.quality,
            output_path=args.output,
            overwrite=args.overwrite,
        )
        print(f"[SUCCESS] Dynamic zoom rendered: {out}")
    elif args.action == "beat-sync":
        if not args.music:
            print("[ERROR] --music is required for beat-sync action.")
            sys.exit(1)
        out, beat_info = create_beat_synced_edit(
            args.files,
            music_path=args.music,
            beats_per_cut=args.beats_per_cut,
            max_duration_sec=args.max_duration,
            transition_type=args.type,
            transition_duration_sec=args.duration,
            aspect_ratio=args.aspect if args.aspect != "auto" else "16:9",
            quality=args.quality,
            output_path=args.output,
            overwrite=args.overwrite,
        )
        print(f"[SUCCESS] Beat-synced edit (~{beat_info.estimated_bpm} BPM) rendered: {out}")

def cmd_composite(args):
    if args.action == "suggest":
        plan = suggest_verified_overlays(
            args.file,
            allow_api=args.allow_api,
            output_plan_path=args.output,
            overwrite=args.overwrite,
        )
        print(f"[SUCCESS] Overlay suggestion plan saved: {plan.plan_path} ({len(plan.suggestions)} scenes checked)")
        for s in plan.suggestions:
            print(f"  [{s.scene_start:.1f}s->{s.scene_end:.1f}s] {s.status}: {s.suggestion_text} -> {s.matched_asset}")
        return
    if not args.overlay:
        print("[ERROR] --overlay is required for pip/broll/blend compositing.")
        sys.exit(1)
    spec = OverlaySpec(
        id=1,
        source_path=Path(args.overlay),
        kind="broll" if args.action == "broll" else "pip",
        start_sec=args.start,
        duration_sec=args.duration,
        position="fullscreen" if args.action == "broll" else args.position,
        width_ratio=1.0 if args.action == "broll" else args.width_ratio,
        opacity=args.opacity,
        chromakey_color=args.chromakey,
        blend_mode=args.blend,
        mask_shape=args.mask,
    )
    out = apply_overlays(
        args.file,
        overlays=[spec],
        aspect_ratio=args.aspect,
        quality=args.quality,
        output_path=args.output,
        overwrite=args.overwrite,
    )
    print(f"[SUCCESS] Composited video saved: {out}")

def cmd_enhance(args):
    lut_p = import_lut(args.lut, overwrite=True) if args.lut else None
    out = enhance_video(
        args.file,
        preset=args.preset,
        brightness=args.brightness,
        contrast=args.contrast,
        saturation=args.saturation,
        temperature=args.temperature,
        tint=args.tint,
        sharpen=args.sharpen,
        denoise=args.denoise,
        stabilize=args.stabilize,
        lut_path=lut_p,
        aspect_ratio=args.aspect,
        quality=args.quality,
        output_path=args.output,
        overwrite=args.overwrite,
    )
    print(f"[SUCCESS] Enhanced cinematic video saved: {out}")

def cmd_sound(args):
    if args.action == "init-sfx":
        pack = generate_open_source_sfx_pack(overwrite=args.overwrite)
        print(f"[SUCCESS] Generated open-source SFX pack ({len(pack)} files):")
        for k, v in pack.items():
            print(f"  {k}: {v}")
    elif args.action == "loudness":
        if not args.file:
            print("[ERROR] Video/audio file required for loudness check.")
            sys.exit(1)
        stats = measure_loudness(args.file)
        print(f"[SUCCESS] Loudness for {args.file}: Integrated={stats['integrated_lufs']} LUFS, TruePeak={stats['true_peak_db']} dBTP")
    elif args.action == "suggest":
        if not args.file:
            print("[ERROR] Video/audio file required for SFX suggestion plan.")
            sys.exit(1)
        meta = extract_metadata(args.file)
        beat_info = detect_music_beats(args.music) if args.music else None
        plan = suggest_sfx_placements(
            duration_seconds=meta.duration_seconds,
            beat_info=beat_info,
            source_file=args.file,
            overwrite=args.overwrite,
        )
        print(f"[SUCCESS] Sound design plan saved: {plan.plan_path} ({len(plan.sfx_suggestions)} placements)")
    elif args.action == "mix":
        if not args.file:
            print("[ERROR] Video file required for layered sound mixing.")
            sys.exit(1)
        tracks: list[AudioTrackSpec] = []
        if args.music:
            tracks.append(AudioTrackSpec(id=1, source_path=Path(args.music), track_type="music", gain=args.music_volume))
        if args.sfx:
            for idx, sfx_spec in enumerate(args.sfx, start=2):
                p_str, ts_str = sfx_spec.split("@", 1) if "@" in sfx_spec else (sfx_spec, "0.0")
                tracks.append(AudioTrackSpec(id=idx, source_path=Path(p_str), track_type="sfx", start_sec=float(ts_str), gain=0.85))
        if not tracks:
            print("[ERROR] Provide --music and/or --sfx path@sec tracks.")
            sys.exit(1)
        report = mix_layered_audio(
            args.file,
            audio_tracks=tracks,
            duck_to_speech=not args.no_ducking,
            target_lufs=args.target_lufs,
            output_path=args.output,
            overwrite=args.overwrite,
        )
        print(f"[SUCCESS] Mastered audio video: {report.output_file} ({report.integrated_lufs} LUFS, peak={report.true_peak_db} dBTP)")

def cmd_project(args):
    if args.action == "approve":
        proj = approve_creative_timeline(args.timeline)
        print(f"[SUCCESS] Creative project '{proj.project_name}' approved ({proj.timeline_path})")
    elif args.action == "preview":
        out = render_creative_project(
            args.timeline,
            aspect_ratio=args.aspect,
            quality="preview",
            output_path=args.output,
            overwrite=args.overwrite,
        )
        print(f"[SUCCESS] Creative preview rendered: {out}")
    elif args.action == "render":
        out = render_creative_project(
            args.timeline,
            aspect_ratio=args.aspect,
            quality=args.quality,
            approved=args.approve,
            output_path=args.output,
            overwrite=args.overwrite,
        )
        print(f"[SUCCESS] Final creative export rendered: {out}")

def cmd_ingest(args):
    manifest = ingest_media(
        sources=args.sources,
        project_name=args.project,
        generate_previews=not args.no_previews,
        output_manifest_path=args.output,
        overwrite=args.overwrite,
    )
    print(f"[SUCCESS] Manifest created: {manifest.manifest_path}")
    print(
        f"  Scanned={manifest.total_files_scanned} | Usable Videos={manifest.usable_videos} "
        f"| Audio={manifest.usable_audios} | Images={manifest.usable_images} "
        f"| Duplicates={manifest.duplicate_count} | Unusable={manifest.unusable_count}"
    )

def cmd_analyze(args):
    from core.media_ingestion import ProjectManifest
    import json as _json
    if args.manifest:
        man = ProjectManifest(**_json.loads(Path(args.manifest).read_text(encoding="utf-8")))
        src = man
    else:
        src = args.files
    rep = analyze_footage(
        src,
        user_brief=args.brief or "",
        project_name=args.project,
        allow_api=args.allow_api,
        output_report_path=args.output,
        overwrite=args.overwrite,
    )
    print(f"[SUCCESS] Footage understanding saved: {rep.report_path}")
    print(f"  Clips={rep.total_clips_analyzed} | Shots={rep.total_shots_indexed} | Duration={rep.total_usable_duration_sec:.1f}s")

def cmd_direct(args):
    from core.footage_analyzer import FootageUnderstandingReport
    from core.media_ingestion import ProjectManifest
    import json as _json
    und = FootageUnderstandingReport(**_json.loads(Path(args.understanding).read_text(encoding="utf-8")))
    man = ProjectManifest(**_json.loads(Path(args.manifest).read_text(encoding="utf-8"))) if args.manifest else None
    plan = create_creative_director_plan(
        user_prompt=args.prompt,
        understanding=und,
        manifest=man,
        category=args.category,
        intended_platform=args.platform,
        target_duration_sec=args.duration,
        allow_api=args.allow_api,
        output_plan_path=args.output,
        overwrite=args.overwrite,
    )
    print(f"[SUCCESS] CreativeDirectorPlan saved: {plan.plan_path} (category={plan.brief.category}, concepts={len(plan.concepts)})")
    for c in plan.concepts:
        print(f"  Concept {c.concept_id}: {c.concept_name} ({c.estimated_duration_sec:.1f}s, color={c.color_grading_strategy.get('preset')}, font={c.typography_strategy.get('preset')})")

def cmd_assemble(args):
    from core.creative_director import CreativeDirectorPlan
    from core.footage_analyzer import FootageUnderstandingReport
    from core.media_ingestion import ProjectManifest
    import json as _json
    plan = CreativeDirectorPlan(**_json.loads(Path(args.plan).read_text(encoding="utf-8")))
    und = FootageUnderstandingReport(**_json.loads(Path(args.understanding).read_text(encoding="utf-8")))
    man = ProjectManifest(**_json.loads(Path(args.manifest).read_text(encoding="utf-8"))) if args.manifest else None
    proj = build_autonomous_timeline(
        director_plan=plan,
        understanding=und,
        manifest=man,
        concept_id=args.concept,
        aspect_ratio=args.aspect,
        include_subtitles=not args.no_subs,
        output_timeline_path=args.output,
        overwrite=args.overwrite,
    )
    print(f"[SUCCESS] Editable CreativeProject timeline built: {proj.timeline_path}")
    print(f"  Clips={len(proj.clips)} | Transitions={len(proj.transitions)} | MotionGraphics={len(proj.motion_graphics)} | AudioTracks={len(proj.audio_tracks)}")

def cmd_qc(args):
    from core.footage_analyzer import FootageUnderstandingReport
    import json as _json
    und = FootageUnderstandingReport(**_json.loads(Path(args.understanding).read_text(encoding="utf-8"))) if args.understanding else None
    rep = evaluate_creative_quality(
        args.timeline,
        preview_video_path=args.preview,
        understanding=und,
        user_brief=args.brief or "",
        allow_api=args.allow_api,
        output_report_path=args.output,
        overwrite=args.overwrite,
    )
    print(f"[SUCCESS] CreativeQC Report saved: {rep.report_path}")
    print(f"  Score={rep.overall_score}/10 | ReadyForApproval={rep.ready_for_approval} | BlackGaps={rep.black_frame_segments} | LUFS={rep.integrated_lufs} | Sheets={len(rep.contact_sheet_paths)}")
    for c in rep.criteria:
        print(f"  [{c.status}] {c.criterion}: {c.score}/10 - {c.finding}")

def cmd_revise(args):
    from core.footage_analyzer import FootageUnderstandingReport
    from core.media_ingestion import ProjectManifest
    import json as _json
    und = FootageUnderstandingReport(**_json.loads(Path(args.understanding).read_text(encoding="utf-8"))) if args.understanding else None
    man = ProjectManifest(**_json.loads(Path(args.manifest).read_text(encoding="utf-8"))) if args.manifest else None
    proj, changes = revise_timeline_from_feedback(
        args.timeline,
        feedback=args.feedback,
        understanding=und,
        manifest=man,
        output_timeline_path=args.output,
    )
    print(f"[SUCCESS] Timeline revised ({proj.timeline_path}, status={proj.approval_status}):")
    for chg in changes:
        print(f"  - {chg}")

def cmd_produce(args):
    pkg = run_autonomous_production(
        sources=args.sources,
        user_prompt=args.prompt,
        project_name=args.project,
        category=args.category,
        intended_platform=args.platform,
        target_duration_sec=args.duration,
        concept_id=args.concept,
        allow_api=args.allow_api,
        overwrite=args.overwrite,
    )
    print(f"\n[SUCCESS] Autonomous production package created: {pkg.package_path}")
    print(f"  Timeline (status={pkg.approval_status}): {pkg.timeline_path}")
    print(f"  16:9 Preview: {pkg.preview_16_9.file_path} ({pkg.preview_16_9.resolution_str}, {pkg.preview_16_9.duration_seconds}s, QC={pkg.qc_16_9.overall_score}/10)")
    print(f"  9:16 Preview: {pkg.preview_9_16.file_path} ({pkg.preview_9_16.resolution_str}, {pkg.preview_9_16.duration_seconds}s, QC={pkg.qc_9_16.overall_score}/10)")
    print("Review previews and approve before final export:")
    print(f'  .\\venv\\Scripts\\python.exe main.py project approve "{pkg.timeline_path}"')
    print(f'  .\\venv\\Scripts\\python.exe main.py export "{pkg.timeline_path}" --aspect 16:9 --quality 1080p')

def cmd_export(args):
    aud = export_verified_production(
        args.timeline,
        aspect_ratio=args.aspect,
        quality=args.quality,
        approved=args.approve,
        allow_upscale=args.allow_upscale,
        output_path=args.output,
        overwrite=args.overwrite,
    )
    print(f"[SUCCESS] Verified production export: {aud.file_path}")
    print(
        f"  {aud.resolution_str}@{aud.fps}fps | Duration={aud.duration_seconds}s | "
        f"AV_SyncDiff={aud.av_sync_diff_sec}s | BlackGaps={aud.black_frame_segments} | "
        f"LUFS={aud.integrated_lufs} | Clipping={aud.clipping_detected} | PassedAudit={aud.passed_audit}"
    )

def cmd_gui(args):
    from app import launch_studio
    exit_code = launch_studio(
        project_path=Path(args.project) if args.project else None,
        auto_close_ms=args.auto_close_ms,
        screenshot_path=Path(args.screenshot) if args.screenshot else None,
    )
    if exit_code != 0:
        sys.exit(exit_code)

def main():
    parser = argparse.ArgumentParser(
        description="HYPERION — AI Video Editor Automation CLI",
        formatter_class=argparse.RawDescriptionHelpFormatter
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # Info
    p_info = subparsers.add_parser("info", help="Inspect video/audio technical metadata")
    p_info.add_argument("file", help="Path to video or audio file")
    p_info.set_defaults(func=cmd_info)

    # Environment Check
    p_env = subparsers.add_parser("env-check", help="Verify .venv, required dependencies, and FFmpeg/NVENC setup")
    p_env.add_argument("--json", action="store_true", help="Output environment report as JSON")
    p_env.set_defaults(func=cmd_env_check)

    # Thumb
    p_thumb = subparsers.add_parser("thumb", help="Generate single thumbnail or storyboard grid")
    p_thumb.add_argument("file", help="Path to video file")
    p_thumb.add_argument("--time", "-t", type=float, default=None, help="Timestamp in seconds")
    p_thumb.add_argument("--width", "-w", type=int, default=None, help="Thumbnail width")
    p_thumb.add_argument("--grid", action="store_true", help="Generate multi-frame storyboard grid")
    p_thumb.add_argument("--rows", type=int, default=2, help="Grid rows (default: 2)")
    p_thumb.add_argument("--cols", type=int, default=3, help="Grid columns (default: 3)")
    p_thumb.add_argument("--output", "-o", default=None, help="Target output image path")
    p_thumb.add_argument("--overwrite", action="store_true", help="Overwrite existing output")
    p_thumb.set_defaults(func=cmd_thumb)

    # Trim
    p_trim = subparsers.add_parser("trim", help="Cut a clip by start and end timestamp")
    p_trim.add_argument("file", help="Path to input video")
    p_trim.add_argument("--start", "-s", type=float, required=True, help="Start time in seconds")
    p_trim.add_argument("--end", "-e", type=float, default=None, help="End time in seconds")
    p_trim.add_argument("--duration", "-d", type=float, default=None, help="Duration in seconds")
    p_trim.add_argument("--fast", action="store_true", help="Use fast stream-copy (-c copy) instead of exact NVENC cut")
    p_trim.add_argument("--output", "-o", default=None, help="Target output file path")
    p_trim.add_argument("--overwrite", action="store_true", help="Overwrite existing output")
    p_trim.set_defaults(func=cmd_trim)

    # Merge
    p_merge = subparsers.add_parser("merge", help="Concatenate multiple clips in order")
    p_merge.add_argument("files", nargs="+", help="Video files to merge in sequence")
    p_merge.add_argument("--reencode", action="store_true", help="Normalize resolution/fps via NVENC filter")
    p_merge.add_argument("--res", default="1920x1080", help="Target resolution for reencode (e.g. 1920x1080)")
    p_merge.add_argument("--fps", type=int, default=30, help="Target FPS for reencode (default: 30)")
    p_merge.add_argument("--output", "-o", default=None, help="Target output file path")
    p_merge.add_argument("--overwrite", action="store_true", help="Overwrite existing output")
    p_merge.set_defaults(func=cmd_merge)

    # Audio
    p_audio = subparsers.add_parser("audio", help="Audio extraction, muting, and replacement")
    p_audio.add_argument("action", choices=["extract", "mute", "replace"], help="Action to execute")
    p_audio.add_argument("file", help="Path to video file")
    p_audio.add_argument("--format", choices=["wav", "mp3", "aac"], default="wav", help="Extraction format")
    p_audio.add_argument("--audio-source", default=None, help="Path to audio file for 'replace' action")
    p_audio.add_argument("--output", "-o", default=None, help="Target output path")
    p_audio.add_argument("--overwrite", action="store_true", help="Overwrite existing output")
    p_audio.set_defaults(func=cmd_audio)

    # Preview
    p_prev = subparsers.add_parser("preview", help="Generate low-res proxy or scrub timelapse")
    p_prev.add_argument("file", help="Path to video file")
    p_prev.add_argument("--height", type=int, default=480, help="Proxy height in pixels (default: 480)")
    p_prev.add_argument("--scrub", action="store_true", help="Generate fast visual scrub timelapse")
    p_prev.add_argument("--speed", type=float, default=4.0, help="Timelapse speed multiplier (default: 4.0)")
    p_prev.add_argument("--output", "-o", default=None, help="Target output path")
    p_prev.add_argument("--overwrite", action="store_true", help="Overwrite existing output")
    p_prev.set_defaults(func=cmd_preview)

    # Transcribe (Phase 8)
    p_trans = subparsers.add_parser("transcribe", help="Transcribe speech to timecoded SRT subtitles")
    p_trans.add_argument("file", help="Path to video or audio file")
    p_trans.add_argument("--model", "-m", default="base", help="Whisper model size (tiny, base, small)")
    p_trans.add_argument("--lang", "-l", default=None, help="Language code (en, hi, or auto)")
    p_trans.add_argument("--device", default="auto", choices=["auto", "cpu", "cuda"], help="Inference device")
    p_trans.add_argument("--output", "-o", default=None, help="Target SRT output path")
    p_trans.add_argument("--overwrite", action="store_true", help="Overwrite existing output")
    p_trans.set_defaults(func=cmd_transcribe)

    # Silence Detect (Phase 8)
    p_sild = subparsers.add_parser("silence-detect", help="Detect pauses in speech and create an editable EDL")
    p_sild.add_argument("file", help="Path to video or audio file")
    p_sild.add_argument("--threshold", "-t", type=float, default=-30.0, help="Noise threshold in dB (default: -30)")
    p_sild.add_argument("--min-silence", "-d", type=float, default=0.5, help="Minimum silence duration in seconds (default: 0.5)")
    p_sild.add_argument("--padding", "-p", type=float, default=0.1, help="Speech padding in seconds (default: 0.1)")
    p_sild.add_argument("--output", "-o", default=None, help="Target EDL JSON path")
    p_sild.add_argument("--overwrite", action="store_true", help="Overwrite existing output")
    p_sild.set_defaults(func=cmd_silence_detect)

    # Silence Cut (Phase 8)
    p_silc = subparsers.add_parser("silence-cut", help="Apply approved EDL jump-cuts to video")
    p_silc.add_argument("file", help="Path to video file")
    p_silc.add_argument("--edl", required=True, help="Path to EDL JSON file")
    p_silc.add_argument("--output", "-o", default=None, help="Target jump-cut output path")
    p_silc.add_argument("--overwrite", action="store_true", help="Overwrite existing output")
    p_silc.set_defaults(func=cmd_silence_cut)

    # Mix Music (Phase 8)
    p_mix = subparsers.add_parser("mix-music", help="Mix background music with speech ducking & fades")
    p_mix.add_argument("file", help="Path to video file")
    p_mix.add_argument("--music", required=True, help="Path to background music file")
    p_mix.add_argument("--volume", "-v", type=float, default=0.25, help="Baseline music volume (default: 0.25)")
    p_mix.add_argument("--no-ducking", action="store_true", help="Disable dynamic sidechain ducking")
    p_mix.add_argument("--duck-threshold", type=float, default=0.05, help="Sidechain speech threshold (default: 0.05)")
    p_mix.add_argument("--fade-in", type=float, default=1.0, help="Music fade-in duration (default: 1.0s)")
    p_mix.add_argument("--fade-out", type=float, default=2.0, help="Music fade-out duration (default: 2.0s)")
    p_mix.add_argument("--output", "-o", default=None, help="Target mixed output path")
    p_mix.add_argument("--overwrite", action="store_true", help="Overwrite existing output")
    p_mix.set_defaults(func=cmd_mix_music)

    # Subtitle (Phase 9)
    p_sub = subparsers.add_parser("subtitle", help="Burn or preview styled subtitles")
    p_sub.add_argument("action", choices=["burn", "preview"], help="Action: burn into video or generate low-res preview")
    p_sub.add_argument("file", help="Path to video file")
    p_sub.add_argument("--subtitles", "-s", required=True, help="Path to SRT or ASS subtitle file")
    p_sub.add_argument("--preset", default="bold_yellow", choices=["bold_yellow", "clean_white", "cinema", "neon_cyan"], help="Subtitle styling preset")
    p_sub.add_argument("--vertical", action="store_true", help="Format for 9:16 vertical safe zone")
    p_sub.add_argument("--height", type=int, default=480, help="Preview height in pixels (for preview action)")
    p_sub.add_argument("--output", "-o", default=None, help="Target output video path")
    p_sub.add_argument("--overwrite", action="store_true", help="Overwrite existing output")
    p_sub.set_defaults(func=cmd_subtitle)

    # Vision (Phase 9)
    p_vis = subparsers.add_parser("vision", help="Gemini multimodal visual analysis & scene understanding")
    p_vis.add_argument("file", nargs="?", default=None, help="Path to video file")
    p_vis.add_argument("--check", action="store_true", help="Verify Gemini API connectivity and daily cost limits")
    p_vis.add_argument("--allow-api", action="store_true", help="Explicitly allow live Gemini API request for this run")
    p_vis.add_argument("--output", "-o", default=None, help="Target report JSON path")
    p_vis.add_argument("--overwrite", action="store_true", help="Overwrite existing output")
    p_vis.set_defaults(func=cmd_vision)

    # Highlight (Phase 9)
    p_hl = subparsers.add_parser("highlight", help="Automatic vertical highlight generation")
    p_hl.add_argument("action", choices=["suggest", "approve", "render"], help="Action: suggest timeline, approve candidate, or render short")
    p_hl.add_argument("file", help="Path to video file")
    p_hl.add_argument("--id", type=int, default=1, help="Highlight candidate ID to approve/render")
    p_hl.add_argument("--timeline", default=None, help="Path to approved timeline JSON")
    p_hl.add_argument("--layout", choices=["blur_background", "smart_crop"], default="blur_background", help="Vertical layout mode")
    p_hl.add_argument("--no-subs", action="store_true", help="Disable burnt-in subtitles on the rendered short")
    p_hl.add_argument("--preset", default="bold_yellow", help="Subtitle styling preset")
    p_hl.add_argument("--approve", action="store_true", help="Explicitly approve highlight during render")
    p_hl.add_argument("--allow-api", action="store_true", help="Explicitly allow live Gemini API request when suggesting highlights")
    p_hl.add_argument("--output", "-o", default=None, help="Target output video path")
    p_hl.add_argument("--overwrite", action="store_true", help="Overwrite existing output")
    p_hl.set_defaults(func=cmd_highlight)

    # Motion Graphics (Phase 11A)
    p_mg = subparsers.add_parser("motion", help="Animated typography, title cards, lower thirds, intro/outro & captions")
    p_mg.add_argument("action", choices=["title-card", "lower-third", "captions", "intro", "outro"], help="Motion graphic operation")
    p_mg.add_argument("file", nargs="?", default=None, help="Input video file (omit for standalone intro/outro)")
    p_mg.add_argument("--title", default="HYPERION", help="Primary title or headline")
    p_mg.add_argument("--subtitle", default="", help="Secondary tagline or role")
    p_mg.add_argument("--subtitles", "-s", default=None, help="SRT subtitle path for 'captions'")
    p_mg.add_argument("--preset", default="modern_bold", choices=list(TYPOGRAPHY_PRESETS.keys()), help="Typography preset")
    p_mg.add_argument("--caption-style", default="kinetic_pop", choices=["kinetic_pop", "slide_up_minimal", "impact_ad", "typewriter"], help="Animated caption style")
    p_mg.add_argument("--position", default="center", help="Placement preset (center, bottom_left, bottom_center, top_center, etc.)")
    p_mg.add_argument("--aspect", default="auto", choices=["auto", "16:9", "9:16"], help="Target aspect ratio")
    p_mg.add_argument("--quality", default="1080p", choices=["preview", "1080p", "4k"], help="Resolution tier")
    p_mg.add_argument("--start", type=float, default=0.5, help="Overlay start time in seconds")
    p_mg.add_argument("--duration", type=float, default=3.5, help="Overlay/card duration in seconds")
    p_mg.add_argument("--anim-in", type=float, default=0.4, help="Fade/motion-in duration in seconds")
    p_mg.add_argument("--anim-out", type=float, default=0.35, help="Fade/motion-out duration in seconds")
    p_mg.add_argument("--output", "-o", default=None, help="Target output video path")
    p_mg.add_argument("--overwrite", action="store_true", help="Overwrite existing output")
    p_mg.set_defaults(func=cmd_motion)

    # Transitions & Pacing (Phase 11B)
    p_tr = subparsers.add_parser("transition", help="Transitions, fades, slow-motion, speed ramps, dynamic zoom & beat sync")
    p_tr.add_argument("action", choices=["merge", "fade", "speed", "zoom", "beat-sync"], help="Transition/pacing operation")
    p_tr.add_argument("files", nargs="+", help="One or more input clip paths")
    p_tr.add_argument("--type", default="crossfade", choices=list(TRANSITION_MAP.keys()), help="Transition style")
    p_tr.add_argument("--duration", type=float, default=0.5, help="Transition duration in seconds")
    p_tr.add_argument("--fade-in", type=float, default=0.5, help="Fade-in seconds for 'fade'")
    p_tr.add_argument("--fade-out", type=float, default=0.5, help="Fade-out seconds for 'fade'")
    p_tr.add_argument("--color", default="black", choices=["black", "white"], help="Fade color")
    p_tr.add_argument("--speed", type=float, default=0.5, help="Playback speed multiplier (e.g. 0.5 slow-mo, 2.0 fast)")
    p_tr.add_argument("--zoom-preset", default="slow_push_in", choices=["slow_push_in", "slow_pull_out", "punch_in", "ken_burns_pan"], help="Dynamic zoom style")
    p_tr.add_argument("--zoom-amount", type=float, default=1.18, help="Target zoom factor (default: 1.18)")
    p_tr.add_argument("--music", default=None, help="Music path for 'beat-sync'")
    p_tr.add_argument("--beats-per-cut", type=int, default=4, help="Musical beats between cuts")
    p_tr.add_argument("--max-duration", type=float, default=30.0, help="Target max duration for beat-sync")
    p_tr.add_argument("--aspect", default="auto", choices=["auto", "16:9", "9:16"], help="Target aspect ratio")
    p_tr.add_argument("--quality", default="1080p", choices=["preview", "1080p", "4k"], help="Resolution tier")
    p_tr.add_argument("--output", "-o", default=None, help="Target output video path")
    p_tr.add_argument("--overwrite", action="store_true", help="Overwrite existing output")
    p_tr.set_defaults(func=cmd_transition)

    # Smart Compositing (Phase 11C)
    p_cp = subparsers.add_parser("composite", help="PiP, B-roll, image/alpha, chromakey & Gemini-verified overlay plans")
    p_cp.add_argument("action", choices=["pip", "broll", "suggest"], help="Compositing operation")
    p_cp.add_argument("file", help="Base video path")
    p_cp.add_argument("--overlay", default=None, help="Overlay image or video path")
    p_cp.add_argument("--position", default="top_right", help="Overlay placement (top_left, top_right, bottom_left, bottom_right, center, fullscreen)")
    p_cp.add_argument("--width-ratio", type=float, default=0.32, help="Relative overlay width vs canvas")
    p_cp.add_argument("--opacity", type=float, default=1.0, help="Overlay opacity 0.0-1.0")
    p_cp.add_argument("--chromakey", default=None, help="Hex color to key out (e.g. 0x00FF00)")
    p_cp.add_argument("--blend", default="normal", choices=["normal", "screen", "multiply", "overlay", "addition"], help="Blend mode")
    p_cp.add_argument("--mask", default="rect", choices=["rect", "rounded", "circle"], help="Mask shape")
    p_cp.add_argument("--start", type=float, default=0.0, help="Overlay start time in seconds")
    p_cp.add_argument("--duration", type=float, default=None, help="Overlay duration in seconds")
    p_cp.add_argument("--allow-api", action="store_true", help="Allow live Gemini API call during 'suggest'")
    p_cp.add_argument("--aspect", default="auto", choices=["auto", "16:9", "9:16"], help="Target aspect ratio")
    p_cp.add_argument("--quality", default="1080p", choices=["preview", "1080p", "4k"], help="Resolution tier")
    p_cp.add_argument("--output", "-o", default=None, help="Target output path")
    p_cp.add_argument("--overwrite", action="store_true", help="Overwrite existing output")
    p_cp.set_defaults(func=cmd_composite)

    # Cinematic Enhancement (Phase 11D)
    p_en = subparsers.add_parser("enhance", help="Color grading presets, LUT import/apply, WB, denoise, sharpen & stabilization")
    p_en.add_argument("file", help="Input video file")
    p_en.add_argument("--preset", default="warm_food", choices=list(COLOR_PRESETS.keys()), help="Color grading preset")
    p_en.add_argument("--brightness", type=float, default=None, help="Manual brightness override (-1.0 to 1.0)")
    p_en.add_argument("--contrast", type=float, default=None, help="Manual contrast override (0.0 to 3.0)")
    p_en.add_argument("--saturation", type=float, default=None, help="Manual saturation override (0.0 to 3.0)")
    p_en.add_argument("--temperature", type=float, default=None, help="Manual white balance warm/cool (-1.0 to 1.0)")
    p_en.add_argument("--tint", type=float, default=None, help="Manual green/magenta tint (-1.0 to 1.0)")
    p_en.add_argument("--sharpen", type=float, default=None, help="Sharpen strength (0.0 to 2.0)")
    p_en.add_argument("--denoise", type=float, default=None, help="Noise reduction strength (0.0 to 10.0)")
    p_en.add_argument("--lut", default=None, help="Path to .cube or .3dl 3D LUT file")
    p_en.add_argument("--stabilize", action="store_true", help="Run 2-pass video stabilization")
    p_en.add_argument("--aspect", default="auto", choices=["auto", "16:9", "9:16"], help="Target aspect ratio")
    p_en.add_argument("--quality", default="1080p", choices=["preview", "1080p", "4k"], help="Resolution tier")
    p_en.add_argument("--output", "-o", default=None, help="Target output path")
    p_en.add_argument("--overwrite", action="store_true", help="Overwrite existing output")
    p_en.set_defaults(func=cmd_enhance)

    # Advanced Sound Design (Phase 11E)
    p_sd = subparsers.add_parser("sound", help="SFX pack/suggestions, layered mixing, EBU R128 loudness & anti-clipping")
    p_sd.add_argument("action", choices=["init-sfx", "loudness", "suggest", "mix"], help="Sound design operation")
    p_sd.add_argument("file", nargs="?", default=None, help="Input media file")
    p_sd.add_argument("--music", default=None, help="Background music track path")
    p_sd.add_argument("--music-volume", type=float, default=0.35, help="Music gain (default: 0.35)")
    p_sd.add_argument("--sfx", action="append", default=None, help="SFX entry as path@start_sec (repeatable)")
    p_sd.add_argument("--no-ducking", action="store_true", help="Disable sidechain ducking against dialogue")
    p_sd.add_argument("--target-lufs", type=float, default=-14.0, help="Target EBU R128 integrated loudness LUFS")
    p_sd.add_argument("--output", "-o", default=None, help="Target output file")
    p_sd.add_argument("--overwrite", action="store_true", help="Overwrite existing output")
    p_sd.set_defaults(func=cmd_sound)

    # Unified Creative Timeline Project (Phase 11)
    p_pr = subparsers.add_parser("project", help="Preview, approve, and render unified Phase 11 CreativeProject JSON timelines")
    p_pr.add_argument("action", choices=["preview", "approve", "render"], help="Timeline workflow action")
    p_pr.add_argument("timeline", help="Path to CreativeProject timeline JSON")
    p_pr.add_argument("--aspect", default=None, choices=["16:9", "9:16"], help="Override canvas aspect ratio")
    p_pr.add_argument("--quality", default="1080p", choices=["preview", "1080p", "4k"], help="Target export quality")
    p_pr.add_argument("--approve", action="store_true", help="Approve during render")
    p_pr.add_argument("--output", "-o", default=None, help="Target output file")
    p_pr.add_argument("--overwrite", action="store_true", help="Overwrite existing output")
    p_pr.set_defaults(func=cmd_project)

    # Media Ingestion (Phase 12A)
    p_in = subparsers.add_parser("ingest", help="Ingest videos/audio/images, detect duplicates/black clips, generate manifest")
    p_in.add_argument("sources", nargs="+", help="Files or directories to ingest")
    p_in.add_argument("--project", default="autonomous_project", help="Project name")
    p_in.add_argument("--no-previews", action="store_true", help="Skip generating thumbnails/contact sheets")
    p_in.add_argument("--output", "-o", default=None, help="Target manifest JSON path")
    p_in.add_argument("--overwrite", action="store_true", help="Overwrite existing manifest")
    p_in.set_defaults(func=cmd_ingest)

    # Footage Understanding (Phase 12B)
    p_an = subparsers.add_parser("analyze", help="Analyze ingested footage visuals, Whisper speech, shot framing & highlights")
    p_an.add_argument("files", nargs="*", help="Video file paths (or pass --manifest)")
    p_an.add_argument("--manifest", default=None, help="Path to Phase 12A ProjectManifest JSON")
    p_an.add_argument("--brief", default="", help="Optional user creative brief to score relevance")
    p_an.add_argument("--project", default="autonomous_project", help="Project name")
    p_an.add_argument("--allow-api", action="store_true", help="Explicitly opt in to Gemini Vision calls")
    p_an.add_argument("--output", "-o", default=None, help="Target understanding JSON path")
    p_an.add_argument("--overwrite", action="store_true", help="Overwrite existing report")
    p_an.set_defaults(func=cmd_analyze)

    # AI Creative Director (Phase 12C)
    p_dr = subparsers.add_parser("direct", help="Generate category-aware CreativeDirectorPlan with 2 alternative concepts")
    p_dr.add_argument("prompt", help="Natural-language description of desired video")
    p_dr.add_argument("--understanding", required=True, help="Path to Phase 12B FootageUnderstandingReport JSON")
    p_dr.add_argument("--manifest", default=None, help="Optional Phase 12A ProjectManifest JSON")
    p_dr.add_argument("--category", default=None, help="Override inferred video category")
    p_dr.add_argument("--platform", default=None, help="Target platform (youtube, instagram_reels, linkedin)")
    p_dr.add_argument("--duration", type=float, default=None, help="Desired duration in seconds")
    p_dr.add_argument("--allow-api", action="store_true", help="Explicitly opt in to Gemini director refinement")
    p_dr.add_argument("--output", "-o", default=None, help="Target director plan JSON path")
    p_dr.add_argument("--overwrite", action="store_true", help="Overwrite existing plan")
    p_dr.set_defaults(func=cmd_direct)

    # Autonomous Timeline Assembly (Phase 12D)
    p_as = subparsers.add_parser("assemble", help="Assemble editable CreativeProject JSON timeline from a director plan")
    p_as.add_argument("--plan", required=True, help="Path to Phase 12C CreativeDirectorPlan JSON")
    p_as.add_argument("--understanding", required=True, help="Path to Phase 12B FootageUnderstandingReport JSON")
    p_as.add_argument("--manifest", default=None, help="Optional Phase 12A ProjectManifest JSON")
    p_as.add_argument("--concept", default="A", choices=["A", "B"], help="Choose Concept A or Concept B")
    p_as.add_argument("--aspect", default=None, choices=["16:9", "9:16"], help="Override aspect ratio")
    p_as.add_argument("--no-subs", action="store_true", help="Disable auto-mapped SRT subtitles")
    p_as.add_argument("--output", "-o", default=None, help="Target CreativeProject JSON path")
    p_as.add_argument("--overwrite", action="store_true", help="Overwrite existing timeline")
    p_as.set_defaults(func=cmd_assemble)

    # Creative QC (Phase 12E)
    p_qc = subparsers.add_parser("qc", help="Run visual & technical quality control across 8 creative dimensions")
    p_qc.add_argument("timeline", help="Path to CreativeProject timeline JSON")
    p_qc.add_argument("--preview", default=None, help="Existing preview video path (renders one if omitted)")
    p_qc.add_argument("--understanding", default=None, help="Optional Phase 12B understanding JSON")
    p_qc.add_argument("--brief", default="", help="Original user brief for subject alignment check")
    p_qc.add_argument("--allow-api", action="store_true", help="Opt in to Gemini Vision visual QC critique")
    p_qc.add_argument("--output", "-o", default=None, help="Target QC report JSON path")
    p_qc.add_argument("--overwrite", action="store_true", help="Overwrite existing report")
    p_qc.set_defaults(func=cmd_qc)

    # Targeted Feedback Revision (Phase 12E)
    p_rv = subparsers.add_parser("revise", help="Apply targeted creative feedback incrementally to an existing timeline")
    p_rv.add_argument("timeline", help="Path to CreativeProject timeline JSON")
    p_rv.add_argument("--feedback", action="append", required=True, help="Feedback note (e.g. 'Too many transitions')")
    p_rv.add_argument("--understanding", default=None, help="Optional Phase 12B understanding JSON for shot swaps")
    p_rv.add_argument("--manifest", default=None, help="Optional Phase 12A manifest JSON for alternate music")
    p_rv.add_argument("--output", "-o", default=None, help="Target revised timeline JSON path")
    p_rv.set_defaults(func=cmd_revise)

    # End-to-End Autonomous Production (Phase 12)
    p_pr12 = subparsers.add_parser("produce", help="End-to-end autonomous video production from raw footage + creative prompt")
    p_pr12.add_argument("sources", nargs="+", help="Raw footage, music, and asset paths/folders")
    p_pr12.add_argument("--prompt", "-p", required=True, help="Natural-language creative instruction")
    p_pr12.add_argument("--project", default="autonomous_ad", help="Project identifier")
    p_pr12.add_argument("--category", default=None, help="Optional category override")
    p_pr12.add_argument("--platform", default=None, help="Target platform")
    p_pr12.add_argument("--duration", type=float, default=30.0, help="Target output duration in seconds")
    p_pr12.add_argument("--concept", default="A", choices=["A", "B"], help="Director concept choice")
    p_pr12.add_argument("--allow-api", action="store_true", help="Opt in to live Gemini calls")
    p_pr12.add_argument("--overwrite", action="store_true", help="Overwrite existing project artifacts")
    p_pr12.set_defaults(func=cmd_produce)

    # Verified Production Export (Phase 12F)
    p_ex = subparsers.add_parser("export", help="Render & technically audit approved 1080p/4K production export")
    p_ex.add_argument("timeline", help="Path to approved CreativeProject timeline JSON")
    p_ex.add_argument("--aspect", default="16:9", choices=["16:9", "9:16"], help="Target aspect ratio")
    p_ex.add_argument("--quality", default="1080p", choices=["preview", "1080p", "4k"], help="Export quality tier")
    p_ex.add_argument("--approve", action="store_true", help="Explicitly approve during export")
    p_ex.add_argument("--allow-upscale", action="store_true", help="Allow 4K export when source clips are < 2560px")
    p_ex.add_argument("--output", "-o", default=None, help="Target export video path")
    p_ex.add_argument("--overwrite", action="store_true", help="Overwrite existing export")
    p_ex.set_defaults(func=cmd_export)

    # Desktop Studio UI (Phase 13)
    p_gui = subparsers.add_parser("gui", help="Launch HYPERION (PySide6 desktop AI Video Editor)")
    p_gui.add_argument("--project", "-p", default=None, help="Optional CreativeProject timeline JSON to open")
    p_gui.add_argument("--screenshot", default=None, help="Optional PNG path to capture window preview")
    p_gui.add_argument("--auto-close-ms", type=int, default=None, help="Auto-close after N ms (smoke test)")
    p_gui.set_defaults(func=cmd_gui)

    parsed = parser.parse_args()
    parsed.func(parsed)

if __name__ == "__main__":
    main()
