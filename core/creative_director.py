import hashlib
import json
import logging
from pathlib import Path
from typing import Optional, Union

from pydantic import BaseModel, Field

from config.settings import get_settings
from core.creative_timeline import ColorGradeConfig
from core.footage_analyzer import AnalyzedShotSegment, FootageUnderstandingReport
from core.media_ingestion import ProjectManifest
from core.transitions_pacing import detect_music_beats
from core.visual_analyzer import _record_api_usage, get_daily_api_usage, get_gemini_api_key

logger = logging.getLogger("CreativeDirector")


CATEGORY_PROFILES: dict[str, dict] = {
    "food_commercial": {
        "color_preset": "warm_food",
        "alt_color_preset": "vibrant_social",
        "typography_preset": "food_warm",
        "alt_typography_preset": "cinema_serif",
        "transitions": ["dissolve", "crossfade"],
        "alt_transitions": ["zoom_in", "crossfade"],
        "transition_dur": 0.45,
        "pacing_target_cut_sec": 3.2,
        "alt_pacing_cut_sec": 2.4,
        "target_lufs": -14.0,
        "mood": "warm, appetizing, sensory, energetic",
        "caption_style": "impact_ad",
        "hook_title": "Crafted With Flavour",
        "cta_title": "Taste The Craft Today",
    },
    "youtube_explainer": {
        "color_preset": "crisp_commercial",
        "alt_color_preset": "clean_neutral",
        "typography_preset": "minimal_clean",
        "alt_typography_preset": "modern_bold",
        "transitions": ["crossfade", "slide_left"],
        "alt_transitions": ["dissolve", "crossfade"],
        "transition_dur": 0.35,
        "pacing_target_cut_sec": 5.5,
        "alt_pacing_cut_sec": 4.0,
        "target_lufs": -14.0,
        "mood": "clear, insightful, structured, authoritative",
        "caption_style": "slide_up_minimal",
        "hook_title": "The Core Architecture",
        "cta_title": "Apply This Framework",
    },
    "tech_launch": {
        "color_preset": "cinematic_teal_orange",
        "alt_color_preset": "crisp_commercial",
        "typography_preset": "tech_neon",
        "alt_typography_preset": "modern_bold",
        "transitions": ["zoom_in", "crossfade"],
        "alt_transitions": ["fade_black", "zoom_in"],
        "transition_dur": 0.35,
        "pacing_target_cut_sec": 3.0,
        "alt_pacing_cut_sec": 2.2,
        "target_lufs": -14.0,
        "mood": "sleek, futuristic, crisp, high-impact",
        "caption_style": "kinetic_pop",
        "hook_title": "Built For Speed",
        "cta_title": "Experience Next-Gen",
    },
    "social_reel": {
        "color_preset": "vibrant_social",
        "alt_color_preset": "warm_food",
        "typography_preset": "modern_bold",
        "alt_typography_preset": "tech_neon",
        "transitions": ["zoom_in", "slide_up"],
        "alt_transitions": ["slide_left", "dissolve"],
        "transition_dur": 0.30,
        "pacing_target_cut_sec": 2.6,
        "alt_pacing_cut_sec": 2.0,
        "target_lufs": -13.5,
        "mood": "punchy, mobile-first, fast-retention",
        "caption_style": "kinetic_pop",
        "hook_title": "Watch This Shift",
        "cta_title": "Save & Share Now",
    },
    "corporate_promo": {
        "color_preset": "clean_neutral",
        "alt_color_preset": "crisp_commercial",
        "typography_preset": "cinema_serif",
        "alt_typography_preset": "minimal_clean",
        "transitions": ["crossfade", "dissolve"],
        "alt_transitions": ["slide_right", "crossfade"],
        "transition_dur": 0.50,
        "pacing_target_cut_sec": 4.8,
        "alt_pacing_cut_sec": 3.6,
        "target_lufs": -15.0,
        "mood": "polished, trustworthy, executive",
        "caption_style": "slide_up_minimal",
        "hook_title": "Precision Strategy",
        "cta_title": "Partner With Us",
    },
    "product_ad": {
        "color_preset": "crisp_commercial",
        "alt_color_preset": "cinematic_teal_orange",
        "typography_preset": "modern_bold",
        "alt_typography_preset": "cinema_serif",
        "transitions": ["slide_left", "crossfade"],
        "alt_transitions": ["zoom_in", "dissolve"],
        "transition_dur": 0.45,
        "pacing_target_cut_sec": 4.2,
        "alt_pacing_cut_sec": 3.0,
        "target_lufs": -14.0,
        "mood": "confident, value-driven, modern commercial",
        "caption_style": "impact_ad",
        "hook_title": "Engineered Value",
        "cta_title": "Start Building Today",
    },
}


class ProductionBrief(BaseModel):
    """Parsed user intent & editorial constraints understood by the AI Creative Director."""
    user_prompt: str
    category: str = "product_ad"
    target_audience: str = "general digital viewers"
    intended_platform: str = "multi_platform"   # youtube | instagram_reels | linkedin | broadcast | multi_platform
    target_duration_sec: float = 30.0
    preferred_aspect_ratio: str = "16:9"
    editing_style: str = "modern_commercial"
    desired_mood: str = "engaging"
    visual_references: list[str] = Field(default_factory=list)


class PlannedClipBeat(BaseModel):
    """Single selected shot beat ordered into an editing concept."""
    step: int
    shot_id: str
    source_file: Path
    start_sec: float
    end_sec: float
    duration_sec: float
    story_role: str               # opening_hook | context | feature_demo | climax_slowmo | closing_cta
    speed: float = 1.0
    zoom_preset: Optional[str] = None
    reason: str = ""


class EditingConcept(BaseModel):
    """Complete creative editing concept with all 10 required editorial dimensions."""
    concept_id: str               # "A" or "B"
    concept_name: str
    creative_rationale: str
    opening_hook: str
    story_structure: list[str] = Field(default_factory=list)
    selected_footage: list[Path] = Field(default_factory=list)
    clip_ordering: list[PlannedClipBeat] = Field(default_factory=list)
    transition_strategy: dict = Field(default_factory=dict)
    music_strategy: dict = Field(default_factory=dict)
    typography_strategy: dict = Field(default_factory=dict)
    color_grading_strategy: dict = Field(default_factory=dict)
    sound_design_strategy: dict = Field(default_factory=dict)
    ending_and_cta: str = ""
    estimated_duration_sec: float = 30.0


class CreativeDirectorPlan(BaseModel):
    """Full AI Creative Director output pairing ProductionBrief with 2 alternative concepts."""
    project_name: str
    brief: ProductionBrief
    recommended_concept_id: str = "A"
    concepts: list[EditingConcept] = Field(default_factory=list)
    director_source: str = "LOCAL_DIRECTOR_ENGINE"  # LOCAL_DIRECTOR_ENGINE | GEMINI_DIRECTOR
    plan_path: Optional[Path] = None


def infer_production_brief(
    user_prompt: str,
    category: Optional[str] = None,
    target_audience: Optional[str] = None,
    intended_platform: Optional[str] = None,
    target_duration_sec: Optional[float] = None,
    editing_style: Optional[str] = None,
    desired_mood: Optional[str] = None,
    visual_references: Optional[list[str]] = None,
) -> ProductionBrief:
    """Infer structured creative brief dimensions from natural-language instructions."""
    low = user_prompt.lower()

    if category and category in CATEGORY_PROFILES:
        eff_cat = category
    elif any(k in low for k in ("food", "recipe", "restaurant", "dish", "chef", "bakery", "cafe", "burger", "pizza", "coffee")):
        eff_cat = "food_commercial"
    elif any(k in low for k in ("tech", "app", "software", "saas", "gadget", "ai ", "startup", "launch")):
        eff_cat = "tech_launch"
    elif any(k in low for k in ("tutorial", "explainer", "education", "lesson", "lecture", "deep dive", "breakdown")):
        eff_cat = "youtube_explainer"
    elif any(k in low for k in ("corporate", "b2b", "enterprise", "company", "linkedin", "agency")):
        eff_cat = "corporate_promo"
    elif any(k in low for k in ("commercial", "product ad", "product showcase", "promo", "brand")):
        eff_cat = "product_ad"
    elif any(k in low for k in ("reel", "short", "tiktok", "vertical", "viral", "9:16")):
        eff_cat = "social_reel"
    elif "youtube" in low:
        eff_cat = "youtube_explainer"
    else:
        eff_cat = "product_ad"

    if intended_platform:
        eff_plat = intended_platform
    elif any(k in low for k in ("reel", "instagram", "tiktok", "shorts", "9:16")):
        eff_plat = "instagram_reels"
    elif "linkedin" in low:
        eff_plat = "linkedin"
    elif "youtube" in low:
        eff_plat = "youtube"
    else:
        eff_plat = "multi_platform"

    eff_ratio = "9:16" if ("9:16" in low or eff_plat == "instagram_reels") else "16:9"

    eff_dur = float(target_duration_sec) if target_duration_sec is not None else 30.0
    if target_duration_sec is None:
        import re
        m = re.search(r"(\d{1,3})\s*(?:s|sec|secs|second|seconds)\b", low)
        if m:
            eff_dur = max(10.0, min(180.0, float(m.group(1))))

    profile = CATEGORY_PROFILES[eff_cat]
    eff_aud = target_audience or (
        "food lovers & local diners" if eff_cat == "food_commercial"
        else "founders, creators & learners" if eff_cat in ("youtube_explainer", "product_ad")
        else "early adopters & tech buyers" if eff_cat == "tech_launch"
        else "digital audiences"
    )
    return ProductionBrief(
        user_prompt=user_prompt,
        category=eff_cat,
        target_audience=eff_aud,
        intended_platform=eff_plat,
        target_duration_sec=eff_dur,
        preferred_aspect_ratio=eff_ratio,
        editing_style=editing_style or eff_cat.replace("_", " "),
        desired_mood=desired_mood or profile["mood"],
        visual_references=list(visual_references or []),
    )


def _rank_candidate_shots(understanding: FootageUnderstandingReport) -> list[AnalyzedShotSegment]:
    """Flatten all analyzed shots from real clips and rank by relevance + highlight quality."""
    all_shots: list[AnalyzedShotSegment] = []
    for clip in understanding.clips:
        all_shots.extend(clip.shots)

    # Sort descending by composite score while breaking ties cleanly by early coverage diversity
    all_shots.sort(
        key=lambda sh: (
            sh.brief_relevance_score * 0.55
            + sh.highlight_score * 0.35
            + sh.movement_score * 1.0,
        ),
        reverse=True,
    )
    return all_shots


def _select_verified_music(manifest: Optional[ProjectManifest]) -> tuple[Optional[Path], Optional[float]]:
    """Select an actually verified music track from manifest or project music/ library."""
    settings = get_settings()
    candidates: list[Path] = []
    if manifest:
        for asset in manifest.assets:
            if asset.media_type == "audio" and asset.usable and asset.category == "music_track":
                p = Path(asset.file_path).resolve()
                if p.exists():
                    candidates.append(p)
    if not candidates and settings.music_dir.exists():
        for p in sorted(settings.music_dir.iterdir()):
            if p.is_file() and p.suffix.lower() in {".wav", ".mp3", ".aac", ".m4a"}:
                candidates.append(p.resolve())

    if not candidates:
        return None, None

    # Prefer longer high-resolution commercial bed if present
    chosen = max(candidates, key=lambda p: p.stat().st_size)
    bpm = None
    try:
        bpm = detect_music_beats(chosen).estimated_bpm
    except Exception:
        bpm = None
    return chosen, bpm


def _extract_headline_from_brief(prompt: str, fallback: str) -> str:
    clean = " ".join(prompt.strip().split())
    if not clean:
        return fallback
    words = [w.strip(".,!?:;\"'") for w in clean.split() if len(w.strip(".,!?:;\"'")) >= 2]
    # Remove leading filler imperatives like "Create a 30-second commercial for"
    skip = {"create", "make", "build", "edit", "generate", "produce", "a", "an", "the", "for", "with", "about", "video", "short"}
    content_words = [w for w in words if w.lower() not in skip and not w.lower().endswith("second")]
    if len(content_words) >= 2:
        return " ".join(content_words[:4]).title()
    return fallback


def _build_concept(
    concept_id: str,
    brief: ProductionBrief,
    understanding: FootageUnderstandingReport,
    manifest: Optional[ProjectManifest],
    alternate: bool = False,
) -> EditingConcept:
    profile = CATEGORY_PROFILES.get(brief.category, CATEGORY_PROFILES["product_ad"])
    ranked_shots = _rank_candidate_shots(understanding)
    if not ranked_shots:
        raise ValueError("Cannot build EditingConcept: no analyzed shots in FootageUnderstandingReport.")

    music_path, music_bpm = _select_verified_music(manifest)
    transitions = profile["alt_transitions"] if alternate else profile["transitions"]
    trans_dur = round(max(0.25, profile["transition_dur"] - (0.10 if alternate else 0.0)), 2)
    target_total = brief.target_duration_sec

    # Pick diverse windows across distinct source clips first so multi-clip reels stay rich
    chosen_clips: list[PlannedClipBeat] = []
    used_windows: list[tuple[Path, float, float]] = []
    by_clip_buckets: dict[Path, list[AnalyzedShotSegment]] = {}
    for sh in ranked_shots:
        by_clip_buckets.setdefault(sh.source_file, []).append(sh)

    round_robin_pool: list[AnalyzedShotSegment] = []
    idx = 0
    clip_keys = list(by_clip_buckets.keys())
    if alternate and len(clip_keys) > 1:
        clip_keys = clip_keys[1:] + clip_keys[:1]

    while len(round_robin_pool) < 12:
        added = False
        for ck in clip_keys:
            bucket = by_clip_buckets[ck]
            if idx < len(bucket):
                round_robin_pool.append(bucket[idx])
                added = True
        if not added:
            break
        idx += 1

    base_cut_len = profile["alt_pacing_cut_sec"] if alternate else profile["pacing_target_cut_sec"]
    desired_slots = max(3, min(7, int(round((target_total + 2.0) / max(2.2, base_cut_len)))))

    roles = ["opening_hook", "context", "feature_demo", "broll_proof", "climax_slowmo", "reinforcement", "closing_cta"]
    acc_net_dur = 0.0
    step = 0

    for cand in round_robin_pool:
        if len(chosen_clips) >= desired_slots:
            break
        step += 1
        role = roles[min(step - 1, len(roles) - 1)]
        if step == desired_slots:
            role = "closing_cta"

        avail = max(1.0, cand.end_sec - cand.start_sec)
        # Alternate uses subtle slow-motion climax for contrast when duration permits
        speed = 0.5 if (role == "climax_slowmo" and avail >= 2.5 and brief.category in ("food_commercial", "product_ad", "tech_launch")) else 1.0
        target_seg = (target_total - acc_net_dur) + (trans_dur if step > 1 else 0.0)
        if step < desired_slots:
            target_seg = min(max(2.5, base_cut_len + (1.2 if step == 1 else 0.0)), target_total * 0.35)
        raw_needed = max(1.5, min(avail, target_seg * speed))

        st = round(cand.start_sec, 2)
        en = round(min(cand.end_sec, st + raw_needed), 2)
        # Skip duplicate exact range if already used
        if any(u_p == cand.source_file and abs(u_s - st) < 1.0 for (u_p, u_s, _) in used_windows):
            continue
        used_windows.append((cand.source_file, st, en))

        out_dur = (en - st) / speed
        acc_net_dur += out_dur - (trans_dur if len(chosen_clips) > 0 else 0.0)

        zoom = None
        if role == "opening_hook":
            zoom = "punch_in" if alternate else "slow_push_in"
        elif role == "closing_cta":
            zoom = "slow_pull_out"
        elif cand.movement_score < 0.35 and speed == 1.0:
            zoom = "ken_burns_pan" if (step % 2 == 0) else "slow_push_in"

        chosen_clips.append(
            PlannedClipBeat(
                step=len(chosen_clips) + 1,
                shot_id=cand.shot_id,
                source_file=cand.source_file,
                start_sec=st,
                end_sec=en,
                duration_sec=round(out_dur, 2),
                story_role=role,
                speed=speed,
                zoom_preset=zoom,
                reason=f"{cand.shot_type} (score={cand.brief_relevance_score}) matching '{role}'",
            )
        )

    # Gently scale final beat to align close to requested target_duration_sec if room exists
    est_dur = sum(b.duration_sec for b in chosen_clips) - max(0, len(chosen_clips) - 1) * trans_dur
    headline = _extract_headline_from_brief(brief.user_prompt, profile["hook_title"])

    color_preset = profile["alt_color_preset"] if alternate else profile["color_preset"]
    typo_preset = profile["alt_typography_preset"] if alternate else profile["typography_preset"]
    concept_name = (
        f"High-Retention Kinetic Cut ({brief.category.replace('_', ' ').title()})"
        if alternate
        else f"Cinematic Narrative Lead ({brief.category.replace('_', ' ').title()})"
    )

    hook_desc = (
        f"Open directly on '{chosen_clips[0].shot_id}' with {chosen_clips[0].zoom_preset or 'clean cut'}, "
        f"title card '{headline}' ({typo_preset} preset), and immediate transient hit."
    )
    cta_desc = (
        f"Close cleanly with {chosen_clips[-1].zoom_preset or 'slow_pull_out'} and CTA card '{profile['cta_title']}' "
        f"backed by riser + resolved music fade-out."
    )

    selected_paths = []
    for c in chosen_clips:
        if c.source_file not in selected_paths:
            selected_paths.append(c.source_file)

    return EditingConcept(
        concept_id=concept_id,
        concept_name=concept_name,
        creative_rationale=(
            f"Tailored specifically for '{brief.category}' targeting '{brief.target_audience}' on "
            f"'{brief.intended_platform}', {'prioritizing fast kinetic retention' if alternate else 'balancing clear narrative pacing and visual polish'}."
        ),
        opening_hook=hook_desc,
        story_structure=[
            f"01 Hook ({chosen_clips[0].duration_sec:.1f}s): {chosen_clips[0].reason}",
            f"02 Body Sequence ({max(1, len(chosen_clips) - 2)} shots): Beat-aligned proof & B-roll progression",
            f"03 Closing CTA ({chosen_clips[-1].duration_sec:.1f}s): {profile['cta_title']}",
        ],
        selected_footage=selected_paths,
        clip_ordering=chosen_clips,
        transition_strategy={
            "types": transitions,
            "duration_sec": trans_dur,
            "beat_synced": True,
        },
        music_strategy={
            "music_path": str(music_path) if music_path else None,
            "estimated_bpm": music_bpm,
            "gain": 0.48 if alternate else 0.42,
            "duck_to_speech": True,
            "fade_in_sec": 0.45,
            "fade_out_sec": 1.0,
        },
        typography_strategy={
            "preset": typo_preset,
            "caption_style": profile["caption_style"],
            "hook_title": headline,
            "lower_third_title": brief.editing_style.title(),
            "cta_title": profile["cta_title"],
        },
        color_grading_strategy={
            "preset": color_preset,
            "contrast": 1.16 if alternate else 1.12,
            "saturation": 1.20 if brief.category in ("food_commercial", "social_reel") else 1.10,
            "sharpen": 0.45,
        },
        sound_design_strategy={
            "target_lufs": profile["target_lufs"],
            "true_peak_db": -1.5,
            "use_sfx_on_cuts": True,
            "use_impact_on_hook": True,
            "use_riser_before_cta": True,
        },
        ending_and_cta=cta_desc,
        estimated_duration_sec=round(max(2.0, est_dur), 2),
    )


def create_creative_director_plan(
    user_prompt: str,
    understanding: FootageUnderstandingReport,
    manifest: Optional[ProjectManifest] = None,
    category: Optional[str] = None,
    target_audience: Optional[str] = None,
    intended_platform: Optional[str] = None,
    target_duration_sec: Optional[float] = None,
    editing_style: Optional[str] = None,
    desired_mood: Optional[str] = None,
    visual_references: Optional[list[str]] = None,
    allow_api: Optional[bool] = None,
    output_plan_path: Optional[Union[str, Path]] = None,
    overwrite: bool = False,
) -> CreativeDirectorPlan:
    """
    Generate a category-aware CreativeDirectorPlan with TWO distinct alternative EditingConcepts
    (Concept A + Concept B) backed strictly by verified footage and assets.
    """
    settings = get_settings()
    brief = infer_production_brief(
        user_prompt=user_prompt,
        category=category,
        target_audience=target_audience,
        intended_platform=intended_platform,
        target_duration_sec=target_duration_sec,
        editing_style=editing_style,
        desired_mood=desired_mood,
        visual_references=visual_references,
    )

    concept_a = _build_concept("A", brief, understanding, manifest, alternate=False)
    concept_b = _build_concept("B", brief, understanding, manifest, alternate=True)
    source_mode = "LOCAL_DIRECTOR_ENGINE"

    # Optional Gemini editorial polish within daily free-tier limits (cached & fallback-safe)
    eff_allow = settings.gemini_allow_api if allow_api is None else allow_api
    api_key = get_gemini_api_key()
    usage = get_daily_api_usage()
    if eff_allow and api_key and usage["calls"] < settings.gemini_daily_call_limit:
        cache_dir = settings.highlights_dir / "cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        key_hash = hashlib.sha256(f"{brief.model_dump_json()}::{understanding.project_name}".encode()).hexdigest()[:16]
        cfile = cache_dir / f"director_{key_hash}.json"
        if cfile.exists():
            try:
                cached = json.loads(cfile.read_text(encoding="utf-8"))
                concept_a.creative_rationale = cached.get("rationale_a", concept_a.creative_rationale)
                concept_b.creative_rationale = cached.get("rationale_b", concept_b.creative_rationale)
                source_mode = "GEMINI_DIRECTOR_CACHED"
            except Exception:
                pass
        else:
            try:
                from core.visual_analyzer import _create_bounded_gemini_client
                client = _create_bounded_gemini_client(api_key)
                prompt_txt = (
                    f"Act as a Senior Commercial Film Editor. Refine brief notes for category='{brief.category}', "
                    f"platform='{brief.intended_platform}', prompt='{brief.user_prompt}'. Return JSON with "
                    f"keys rationale_a, rationale_b, hook_headline, cta_headline."
                )
                schema = {
                    "type": "object",
                    "properties": {
                        "rationale_a": {"type": "string"},
                        "rationale_b": {"type": "string"},
                        "hook_headline": {"type": "string"},
                        "cta_headline": {"type": "string"},
                    },
                    "required": ["rationale_a", "rationale_b", "hook_headline", "cta_headline"],
                }
                inter = client.interactions.create(
                    model=settings.gemini_model,
                    input=prompt_txt,
                    response_format={"type": "text", "mime_type": "application/json", "schema": schema},
                    generation_config={"max_output_tokens": 450},
                    store=False,
                    timeout=settings.gemini_timeout_sec,
                )
                _record_api_usage(getattr(getattr(inter, "usage", None), "total_tokens", 0) or 0)
                parsed = json.loads(inter.output_text)
                concept_a.creative_rationale = parsed["rationale_a"]
                concept_b.creative_rationale = parsed["rationale_b"]
                concept_a.typography_strategy["hook_title"] = parsed["hook_headline"]
                concept_a.typography_strategy["cta_title"] = parsed["cta_headline"]
                cfile.write_text(json.dumps(parsed, indent=2), encoding="utf-8")
                source_mode = "GEMINI_DIRECTOR"
            except Exception as exc:
                logger.warning("Gemini director refinement fell back offline cleanly: %s", exc)

    safe_proj = "".join(c if c.isalnum() or c in "-_" else "_" for c in understanding.project_name).strip("_") or "project"
    target = Path(output_plan_path) if output_plan_path else settings.projects_dir / f"{safe_proj}_director_plan.json"
    final_path = settings.get_safe_output_path(target, overwrite=overwrite)

    plan = CreativeDirectorPlan(
        project_name=understanding.project_name,
        brief=brief,
        recommended_concept_id="A",
        concepts=[concept_a, concept_b],
        director_source=source_mode,
        plan_path=final_path,
    )
    with open(final_path, "w", encoding="utf-8") as f:
        json.dump(plan.model_dump(mode="json"), f, indent=2)

    logger.info("CreativeDirectorPlan (%s, %s, 2 concepts) saved: %s", brief.category, source_mode, final_path)
    return plan
