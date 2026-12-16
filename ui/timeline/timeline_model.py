"""
Interactive Multitrack Timeline Model & QUndoStack Command Architecture (Phase 13C).
Directly reads & mutates `core.creative_timeline.CreativeProject` so visual timeline state,
JSON project saving, and FFmpeg rendering (`render_creative_project`) stay 100% synchronized.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from typing import Literal, Optional
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QUndoCommand, QUndoStack

from core.ai_assistant import (
    AIAction,
    AIEditProposal,
    apply_actions_to_project,
)
from core.color_enhancement import resolve_grade_config
from core.creative_timeline import (
    AssistantTurn,
    AudioTrackSpec,
    ColorGradeConfig,
    CreativeProject,
    EffectStackItem,
    MediaBinAsset,
    MotionGraphicSpec,
    OverlaySpec,
    SubtitleStyleConfig,
    TimelineClip,
    TimelineMarker,
    TimelineTrackSpec,
    TransitionSpec,
    default_timeline_tracks,
)
from core.keyframes import (
    EFFECT_CATALOG,
    add_or_update_keyframe,
    move_keyframe_time,
    remove_keyframe_at,
)


MIN_CLIP_DURATION_SEC = 0.25


def quantize_to_frame(seconds: float, fps: float = 30.0) -> float:
    """Round arbitrary seconds cleanly to the nearest frame boundary at timeline FPS."""
    eff_fps = max(1.0, float(fps or 30.0))
    frames = round(max(0.0, float(seconds)) * eff_fps)
    return round(frames / eff_fps, 4)


def is_media_compatible_with_track(media_type: str, track_kind: str) -> bool:
    if media_type == "video":
        return track_kind in ("video", "overlay")
    if media_type == "image":
        return track_kind in ("video", "overlay")
    if media_type == "audio":
        return track_kind == "audio"
    if media_type == "subtitle":
        return track_kind == "subtitle"
    return False


@dataclass
class TimelineItemRef:
    """Normalized visual/editing descriptor backed by a real CreativeProject item."""
    kind: Literal["clip", "overlay", "graphic", "audio"]
    item_id: int
    track_id: str
    label: str
    start_sec: float
    duration_sec: float
    source_in_sec: float
    source_out_sec: float
    max_source_duration_sec: float
    source_path: Optional[Path]
    gain: float
    speed: float
    locked: bool = False

    @property
    def end_sec(self) -> float:
        return self.start_sec + self.duration_sec


def _capture_timeline_snapshot(project: CreativeProject) -> dict:
    return {
        "approval_status": project.approval_status,
        "aspect_ratio": project.aspect_ratio,
        "target_lufs": project.target_lufs,
        "subtitle_srt": str(project.subtitle_srt) if project.subtitle_srt else None,
        "global_color_grade": project.global_color_grade.model_dump(mode="json"),
        "subtitle_style": project.subtitle_style.model_dump(mode="json"),
        "clips": [c.model_dump(mode="json") for c in project.clips],
        "transitions": [t.model_dump(mode="json") for t in project.transitions],
        "motion_graphics": [m.model_dump(mode="json") for m in project.motion_graphics],
        "overlays": [o.model_dump(mode="json") for o in project.overlays],
        "audio_tracks": [a.model_dump(mode="json") for a in project.audio_tracks],
        "timeline_tracks": [tr.model_dump(mode="json") for tr in project.timeline_tracks],
        "markers": [mk.model_dump(mode="json") for mk in project.markers],
    }


def _apply_timeline_snapshot(project: CreativeProject, snap: dict) -> None:
    project.approval_status = snap["approval_status"]
    if "aspect_ratio" in snap:
        project.aspect_ratio = snap["aspect_ratio"]
    if "target_lufs" in snap:
        project.target_lufs = float(snap["target_lufs"])
    if "subtitle_srt" in snap:
        project.subtitle_srt = Path(snap["subtitle_srt"]) if snap["subtitle_srt"] else None
    if "global_color_grade" in snap:
        project.global_color_grade = ColorGradeConfig(**snap["global_color_grade"])
    if "subtitle_style" in snap:
        project.subtitle_style = SubtitleStyleConfig(**snap["subtitle_style"])
    project.clips = [TimelineClip(**c) for c in snap["clips"]]
    project.transitions = [TransitionSpec(**t) for t in snap["transitions"]]
    project.motion_graphics = [MotionGraphicSpec(**m) for m in snap["motion_graphics"]]
    project.overlays = [OverlaySpec(**o) for o in snap["overlays"]]
    project.audio_tracks = [AudioTrackSpec(**a) for a in snap["audio_tracks"]]
    project.timeline_tracks = [TimelineTrackSpec(**tr) for tr in snap["timeline_tracks"]]
    project.markers = [TimelineMarker(**mk) for mk in snap["markers"]]


class _TimelineMutationCommand(QUndoCommand):
    """Exact before/after undoable timeline mutation command restoring full CreativeProject JSON."""

    def __init__(
        self,
        model: "TimelineModel",
        description: str,
        before_snapshot: dict,
        after_snapshot: dict,
    ):
        super().__init__(description)
        self.model = model
        self.before_snapshot = before_snapshot
        self.after_snapshot = after_snapshot
        self._first_redo = True

    def undo(self) -> None:
        if self.model.project is None:
            return
        _apply_timeline_snapshot(self.model.project, copy.deepcopy(self.before_snapshot))
        self.model._notify_mutated()

    def redo(self) -> None:
        if self.model.project is None:
            return
        if self._first_redo:
            self._first_redo = False
            # State is already at after_snapshot upon initial push
            return
        _apply_timeline_snapshot(self.model.project, copy.deepcopy(self.after_snapshot))
        self.model._notify_mutated()


class TimelineModel(QObject):
    """
    Synchronized facade over CreativeProject tracks, clips, markers, snapping & QUndoStack.
    All structural edits execute cleanly as undoable QUndoCommand operations.
    """

    timeline_changed = Signal()
    selection_changed = Signal(list)   # list[tuple[str, int]]
    playhead_changed = Signal(float)   # seconds
    dirty_triggered = Signal()

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.project: Optional[CreativeProject] = None
        self.undo_stack = QUndoStack(self)
        self.undo_stack.setUndoLimit(100)
        self.playhead_sec: float = 0.0
        self.snap_enabled: bool = True
        self.selected_keys: list[tuple[str, int]] = []
        self._clipboard: list[dict] = []
        self._dur_cache: dict[str, float] = {}

    def bind_project(self, project: Optional[CreativeProject], *, reset_history: bool = True) -> None:
        self.project = project
        if reset_history:
            self.undo_stack.clear()
        self.selected_keys.clear()
        self.playhead_sec = 0.0
        if self.project is not None:
            if not self.project.timeline_tracks:
                self.project.timeline_tracks = default_timeline_tracks()
            self._normalize_v1_positions()
        self.timeline_changed.emit()
        self.selection_changed.emit([])
        self.playhead_changed.emit(0.0)

    def _notify_mutated(self) -> None:
        self.dirty_triggered.emit()
        self.timeline_changed.emit()

    def _source_duration_for(self, path: Optional[Path]) -> float:
        if path is None:
            return 30.0
        key = str(Path(path)).lower()
        if key in self._dur_cache:
            return self._dur_cache[key]
        if self.project is not None:
            for a in self.project.media_bin:
                if str(Path(a.file_path)).lower() == key and a.duration_seconds > 0:
                    self._dur_cache[key] = float(a.duration_seconds)
                    return float(a.duration_seconds)
            if Path(path).suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
                self._dur_cache[key] = 60.0
                return 60.0
        if Path(path).exists():
            try:
                from core.metadata import extract_metadata
                meta = extract_metadata(path)
                if meta.duration_seconds > 0:
                    self._dur_cache[key] = float(meta.duration_seconds)
                    return float(meta.duration_seconds)
            except Exception:
                pass
        return 10.0

    def _clip_duration(self, clip: TimelineClip) -> float:
        src_end = clip.end_in if clip.end_in is not None else self._source_duration_for(clip.source_path)
        raw = max(MIN_CLIP_DURATION_SEC, float(src_end) - float(clip.start_in))
        return max(MIN_CLIP_DURATION_SEC, raw / max(0.1, float(clip.speed or 1.0)))

    def _normalize_v1_positions(self) -> None:
        """Ensure V1 clips have deterministic non-overlapping sequential start times synced to order."""
        if self.project is None or not self.project.clips:
            return
        fps = float(self.project.fps or 30.0)
        any_missing = any(c.timeline_start_sec is None for c in self.project.clips)
        if not any_missing:
            # Keep order consistent with timeline_start_sec while preventing negative overlaps beyond transitions
            self.project.clips.sort(key=lambda c: float(c.timeline_start_sec or 0.0))
        cursor = 0.0
        trans_map = {t.between_clip_index: t.duration_sec for t in self.project.transitions}
        for idx, clip in enumerate(self.project.clips):
            dur = self._clip_duration(clip)
            if clip.timeline_start_sec is None or any_missing:
                clip.timeline_start_sec = quantize_to_frame(cursor, fps)
            else:
                clip.timeline_start_sec = quantize_to_frame(max(cursor - trans_map.get(idx - 1, 0.0), float(clip.timeline_start_sec)), fps)
            cursor = float(clip.timeline_start_sec) + dur

    def _commit_mutation(self, description: str, before: dict) -> None:
        if self.project is None:
            return
        self.project.approval_status = "PENDING_APPROVAL"
        after = _capture_timeline_snapshot(self.project)
        cmd = _TimelineMutationCommand(self, description, before, after)
        self.undo_stack.push(cmd)
        self._notify_mutated()

    # ---- Queries ----
    def fps(self) -> float:
        return float(self.project.fps or 30.0) if self.project else 30.0

    def get_track(self, track_id: str) -> Optional[TimelineTrackSpec]:
        if self.project is None:
            return None
        for tr in self.project.timeline_tracks:
            if tr.track_id == track_id:
                return tr
        return None

    def is_track_locked(self, track_id: str) -> bool:
        tr = self.get_track(track_id)
        return bool(tr and tr.locked)

    def get_all_items(self) -> list[TimelineItemRef]:
        if self.project is None:
            return []
        locked_ids = {t.track_id for t in self.project.timeline_tracks if t.locked}
        items: list[TimelineItemRef] = []

        cursor = 0.0
        for clip in self.project.clips:
            dur = self._clip_duration(clip)
            start = float(clip.timeline_start_sec) if clip.timeline_start_sec is not None else cursor
            end_in = float(clip.end_in) if clip.end_in is not None else (float(clip.start_in) + dur * max(0.1, clip.speed))
            src_total = max(end_in, self._source_duration_for(clip.source_path))
            tid = clip.track_id or "V1"
            items.append(
                TimelineItemRef(
                    kind="clip",
                    item_id=clip.id,
                    track_id=tid,
                    label=clip.label or Path(clip.source_path).name,
                    start_sec=start,
                    duration_sec=dur,
                    source_in_sec=float(clip.start_in),
                    source_out_sec=end_in,
                    max_source_duration_sec=src_total,
                    source_path=Path(clip.source_path),
                    gain=float(clip.audio_gain),
                    speed=float(clip.speed),
                    locked=tid in locked_ids,
                )
            )
            cursor = start + dur

        for ov in self.project.overlays:
            tid = ov.track_id or "V2"
            dur = float(ov.duration_sec or min(4.0, self._source_duration_for(ov.source_path)))
            src_total = max(dur, self._source_duration_for(ov.source_path))
            items.append(
                TimelineItemRef(
                    kind="overlay",
                    item_id=ov.id,
                    track_id=tid,
                    label=Path(ov.source_path).name,
                    start_sec=float(ov.start_sec),
                    duration_sec=max(MIN_CLIP_DURATION_SEC, dur),
                    source_in_sec=0.0,
                    source_out_sec=dur,
                    max_source_duration_sec=src_total,
                    source_path=Path(ov.source_path),
                    gain=0.0,
                    speed=1.0,
                    locked=tid in locked_ids,
                )
            )

        for mg in self.project.motion_graphics:
            tid = mg.track_id or "T1"
            items.append(
                TimelineItemRef(
                    kind="graphic",
                    item_id=mg.id,
                    track_id=tid,
                    label=mg.title,
                    start_sec=float(mg.start_sec),
                    duration_sec=max(MIN_CLIP_DURATION_SEC, float(mg.duration_sec)),
                    source_in_sec=0.0,
                    source_out_sec=float(mg.duration_sec),
                    max_source_duration_sec=60.0,
                    source_path=None,
                    gain=0.0,
                    speed=1.0,
                    locked=tid in locked_ids,
                )
            )

        for at in self.project.audio_tracks:
            tid = at.track_id or ("A1" if at.track_type == "voiceover" else "A2")
            src_total = max(1.0, self._source_duration_for(at.source_path))
            dur = float(at.duration_sec) if at.duration_sec is not None else min(15.0, src_total)
            items.append(
                TimelineItemRef(
                    kind="audio",
                    item_id=at.id,
                    track_id=tid,
                    label=at.label or Path(at.source_path).name,
                    start_sec=float(at.start_sec),
                    duration_sec=max(MIN_CLIP_DURATION_SEC, dur),
                    source_in_sec=0.0,
                    source_out_sec=dur,
                    max_source_duration_sec=max(dur, src_total),
                    source_path=Path(at.source_path),
                    gain=float(at.gain),
                    speed=1.0,
                    locked=tid in locked_ids,
                )
            )
        return items

    def find_item(self, kind: str, item_id: int) -> Optional[TimelineItemRef]:
        for it in self.get_all_items():
            if it.kind == kind and it.item_id == item_id:
                return it
        return None

    def sequence_duration(self) -> float:
        items = self.get_all_items()
        if not items:
            return 10.0
        return max(10.0, max(it.end_sec for it in items))

    def compute_clip_timeline_spans(self) -> list[tuple[TimelineClip, float, float]]:
        """Return active V1 TimelineClips paired with exact sequence [start_sec, end_sec] spans."""
        if self.project is None:
            return []
        spans: list[tuple[TimelineClip, float, float]] = []
        cursor = 0.0
        for clip in self.project.clips:
            dur = self._clip_duration(clip)
            st = float(clip.timeline_start_sec) if clip.timeline_start_sec is not None else cursor
            en = st + dur
            spans.append((clip, st, en))
            cursor = en
        return spans

    def active_clip_at(self, time_sec: float) -> Optional[tuple[TimelineClip, float]]:
        """Return (TimelineClip, exact_source_time_sec) under `time_sec`, if any."""
        t = max(0.0, float(time_sec))
        for clip, st, en in self.compute_clip_timeline_spans():
            if st - 1e-4 <= t <= en + 1e-4:
                tr = self.get_track(clip.track_id or "V1")
                if tr and not tr.enabled:
                    return None
                local_offset = max(0.0, t - st) * max(0.1, float(clip.speed or 1.0))
                src_t = min(float(clip.start_in) + local_offset, float(clip.end_in or (clip.start_in + 60.0)))
                return clip, src_t
        return None

    def collect_snap_points(self, exclude_keys: Optional[set[tuple[str, int]]] = None) -> list[float]:
        pts: set[float] = {0.0, float(self.playhead_sec)}
        excl = exclude_keys or set()
        for it in self.get_all_items():
            if (it.kind, it.item_id) not in excl:
                pts.add(round(it.start_sec, 4))
                pts.add(round(it.end_sec, 4))
        if self.project is not None:
            for mk in self.project.markers:
                pts.add(round(float(mk.time_sec), 4))
        return sorted(pts)

    def snap_time(
        self,
        candidate_sec: float,
        threshold_sec: float = 0.25,
        exclude_keys: Optional[set[tuple[str, int]]] = None,
    ) -> tuple[float, Optional[float]]:
        """Snap candidate time to playhead, clip edges, or markers if enabled & within threshold."""
        q = quantize_to_frame(max(0.0, candidate_sec), self.fps())
        if not self.snap_enabled:
            return q, None
        best_pt: Optional[float] = None
        best_dist = float(threshold_sec)
        for pt in self.collect_snap_points(exclude_keys=exclude_keys):
            d = abs(q - pt)
            if d <= best_dist:
                best_dist = d
                best_pt = pt
        if best_pt is not None:
            return quantize_to_frame(best_pt, self.fps()), best_pt
        return q, None

    def timeline_structure_hash(self) -> str:
        """Compute deterministic hash of editable timeline items + track states for preview cache."""
        if self.project is None:
            return "empty"
        snap = _capture_timeline_snapshot(self.project)
        snap["aspect_ratio"] = self.project.aspect_ratio
        snap["fps"] = self.project.fps
        snap["subtitle_srt"] = str(self.project.subtitle_srt) if self.project.subtitle_srt else None
        raw = json.dumps(snap, sort_keys=True).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()[:16]

    def set_playhead(self, seconds: float) -> float:
        q = quantize_to_frame(max(0.0, float(seconds)), self.fps())
        if abs(q - self.playhead_sec) > 1e-4:
            self.playhead_sec = q
            self.playhead_changed.emit(q)
        return q

    def set_selection(self, keys: list[tuple[str, int]]) -> None:
        self.selected_keys = list(dict.fromkeys(keys))
        self.selection_changed.emit(list(self.selected_keys))

    # ---- Undoable Track Management ----
    def add_track(self, kind: Literal["video", "overlay", "subtitle", "audio"], name: Optional[str] = None) -> TimelineTrackSpec:
        if self.project is None:
            raise RuntimeError("No active project.")
        before = _capture_timeline_snapshot(self.project)
        prefix = {"video": "V", "overlay": "V", "subtitle": "T", "audio": "A"}[kind]
        existing_nums = [
            int(tr.track_id[1:])
            for tr in self.project.timeline_tracks
            if tr.track_id.startswith(prefix) and tr.track_id[1:].isdigit()
        ]
        next_num = max(existing_nums, default=0) + 1
        tid = f"{prefix}{next_num}"
        spec = TimelineTrackSpec(
            track_id=tid,
            name=(name or f"{kind.title()} {next_num}").strip(),
            kind=kind,
            height_px=54,
        )
        self.project.timeline_tracks.append(spec)
        self._commit_mutation(f"Add track {tid}", before)
        return spec

    def remove_track(self, track_id: str) -> bool:
        if self.project is None or track_id == "V1":
            return False
        before = _capture_timeline_snapshot(self.project)
        removed = any(t.track_id == track_id for t in self.project.timeline_tracks)
        if not removed:
            return False
        self.project.timeline_tracks = [t for t in self.project.timeline_tracks if t.track_id != track_id]
        self.project.clips = [c for c in self.project.clips if (c.track_id or "V1") != track_id]
        self.project.overlays = [o for o in self.project.overlays if (o.track_id or "V2") != track_id]
        self.project.motion_graphics = [m for m in self.project.motion_graphics if (m.track_id or "T1") != track_id]
        self.project.audio_tracks = [
            a for a in self.project.audio_tracks
            if (a.track_id or ("A1" if a.track_type == "voiceover" else "A2")) != track_id
        ]
        self._commit_mutation(f"Remove track {track_id}", before)
        return True

    def update_track(
        self,
        track_id: str,
        *,
        name: Optional[str] = None,
        enabled: Optional[bool] = None,
        locked: Optional[bool] = None,
        muted: Optional[bool] = None,
        solo: Optional[bool] = None,
        height_px: Optional[int] = None,
    ) -> bool:
        if self.project is None:
            return False
        tr = self.get_track(track_id)
        if tr is None:
            return False
        before = _capture_timeline_snapshot(self.project)
        if name is not None and name.strip():
            tr.name = name.strip()
        if enabled is not None:
            tr.enabled = bool(enabled)
        if locked is not None:
            tr.locked = bool(locked)
        if muted is not None:
            tr.muted = bool(muted)
        if solo is not None:
            tr.solo = bool(solo)
        if height_px is not None:
            tr.height_px = max(36, min(140, int(height_px)))
        self._commit_mutation(f"Update track {track_id}", before)
        return True

    # ---- Undoable Item Operations ----
    def _insert_asset_unlocked(
        self,
        asset: MediaBinAsset,
        tr: TimelineTrackSpec,
        q_start: float,
        *,
        insert_at_drop: bool = False,
        max_initial_duration_sec: Optional[float] = 6.0,
    ) -> Optional[tuple[str, int]]:
        if self.project is None:
            return None
        fps = self.fps()
        if tr.kind == "video":
            src_dur = float(asset.duration_seconds) if asset.duration_seconds > 0 else 4.0
            if asset.media_type == "video":
                clip_dur = min(src_dur, float(max_initial_duration_sec)) if max_initial_duration_sec is not None else src_dur
            else:
                clip_dur = 4.0
            clip_dur = max(MIN_CLIP_DURATION_SEC, round(clip_dur, 4))

            same_track_clips = [c for c in self.project.clips if (c.track_id or "V1") == tr.track_id]
            if insert_at_drop:
                eff_start = q_start
                # Shift overlapping / subsequent clips right on this track without losing metadata
                overlaps_existing = any(
                    float(c.timeline_start_sec or 0.0) < eff_start + clip_dur - 1e-4
                    and (float(c.timeline_start_sec or 0.0) + self._clip_duration(c)) > eff_start + 1e-4
                    for c in same_track_clips
                )
                if overlaps_existing:
                    # Insert cleanly after the drop point or push overlapping clips right by clip_dur
                    for c in same_track_clips:
                        cs = float(c.timeline_start_sec or 0.0)
                        if cs + self._clip_duration(c) > eff_start + 1e-4:
                            c.timeline_start_sec = quantize_to_frame(cs + clip_dur, fps)
            else:
                end_v1 = max(
                    (float(c.timeline_start_sec or 0.0) + self._clip_duration(c) for c in same_track_clips),
                    default=0.0,
                )
                eff_start = quantize_to_frame(max(q_start, end_v1) if q_start < end_v1 else q_start, fps)

            new_id = max((c.id for c in self.project.clips), default=0) + 1
            clip = TimelineClip(
                id=new_id,
                source_path=Path(asset.file_path),
                label=asset.file_name,
                track_id=tr.track_id,
                timeline_start_sec=eff_start,
                start_in=0.0,
                end_in=round(clip_dur, 4),
            )
            self.project.clips.append(clip)
            self._normalize_v1_positions()
            return ("clip", new_id)

        if tr.kind == "overlay":
            src_dur = float(asset.duration_seconds) if asset.duration_seconds > 0 else 4.0
            if asset.media_type == "video":
                dur = min(src_dur, float(max_initial_duration_sec)) if max_initial_duration_sec is not None else src_dur
            else:
                dur = 3.5
            new_id = max((o.id for o in self.project.overlays), default=0) + 1
            ov = OverlaySpec(
                id=new_id,
                source_path=Path(asset.file_path),
                kind="broll" if asset.media_type == "video" else "image",
                track_id=tr.track_id,
                start_sec=q_start,
                duration_sec=max(MIN_CLIP_DURATION_SEC, round(dur, 4)),
                position="fullscreen" if asset.media_type == "video" else "top_right",
                width_ratio=1.0 if asset.media_type == "video" else 0.30,
            )
            self.project.overlays.append(ov)
            return ("overlay", new_id)

        if tr.kind == "audio":
            src_dur = float(asset.duration_seconds) if asset.duration_seconds > 0 else 10.0
            if max_initial_duration_sec is not None:
                dur = min(src_dur, max(self.sequence_duration(), 12.0))
            else:
                dur = src_dur
            new_id = max((a.id for a in self.project.audio_tracks), default=0) + 1
            atype: Literal["music", "sfx", "voiceover"] = (
                "voiceover" if (tr.track_id == "A1" or asset.category == "voiceover") else (
                    "sfx" if asset.category == "sound_effect" else "music"
                )
            )
            at = AudioTrackSpec(
                id=new_id,
                source_path=Path(asset.file_path),
                track_type=atype,
                track_id=tr.track_id,
                start_sec=q_start,
                duration_sec=max(MIN_CLIP_DURATION_SEC, round(dur, 4)),
                gain=0.95 if atype == "voiceover" else 0.45,
                fade_in_sec=0.15 if atype == "sfx" else 0.6,
                fade_out_sec=0.15 if atype == "sfx" else 0.8,
                label=asset.file_name,
            )
            self.project.audio_tracks.append(at)
            return ("audio", new_id)

        return None

    def add_asset_to_track(
        self,
        asset: MediaBinAsset,
        track_id: str,
        at_sec: float,
        *,
        insert_at_drop: bool = False,
        max_initial_duration_sec: Optional[float] = 6.0,
    ) -> Optional[tuple[str, int]]:
        if self.project is None:
            return None
        tr = self.get_track(track_id)
        if tr is None or tr.locked:
            return None
        if not is_media_compatible_with_track(asset.media_type, tr.kind):
            return None

        before = _capture_timeline_snapshot(self.project)
        q_start = quantize_to_frame(max(0.0, at_sec), self.fps())
        res = self._insert_asset_unlocked(
            asset,
            tr,
            q_start,
            insert_at_drop=insert_at_drop,
            max_initial_duration_sec=max_initial_duration_sec,
        )
        if res is not None:
            self._commit_mutation(f"Add {asset.file_name} to {track_id}", before)
        return res

    def add_assets_batch(
        self,
        assets: list[MediaBinAsset],
        track_id: str,
        at_sec: float,
        *,
        insert_at_drop: bool = True,
        max_initial_duration_sec: Optional[float] = None,
    ) -> tuple[list[tuple[str, int]], list[MediaBinAsset]]:
        """
        Insert multiple compatible Media Bin assets sequentially at `at_sec` inside ONE undo command.
        Returns `(added_keys, skipped_incompatible_assets)`.
        """
        if self.project is None or not assets:
            return [], list(assets)
        tr = self.get_track(track_id)
        if tr is None or tr.locked:
            return [], list(assets)

        compatible = [a for a in assets if is_media_compatible_with_track(a.media_type, tr.kind)]
        skipped = [a for a in assets if not is_media_compatible_with_track(a.media_type, tr.kind)]
        if not compatible:
            return [], skipped

        before = _capture_timeline_snapshot(self.project)
        fps = self.fps()
        cursor_sec = quantize_to_frame(max(0.0, at_sec), fps)
        added_keys: list[tuple[str, int]] = []
        for asset in compatible:
            res = self._insert_asset_unlocked(
                asset,
                tr,
                cursor_sec,
                insert_at_drop=insert_at_drop,
                max_initial_duration_sec=max_initial_duration_sec,
            )
            if res is not None:
                added_keys.append(res)
                it = self.find_item(*res)
                dur = it.duration_sec if it is not None else max(1.0, float(asset.duration_seconds or 3.0))
                cursor_sec = quantize_to_frame(cursor_sec + dur, fps)
        if added_keys:
            label = (
                f"Drop {compatible[0].file_name} onto {track_id}"
                if len(added_keys) == 1
                else f"Drop {len(added_keys)} items onto {track_id}"
            )
            self._commit_mutation(label, before)
        return added_keys, skipped

    def add_title_graphic(
        self,
        title: str,
        *,
        track_id: str = "T1",
        start_sec: Optional[float] = None,
        duration_sec: float = 3.5,
        kind: Literal["title_card", "lower_third", "animated_caption", "intro", "outro"] = "title_card",
        subtitle: str = "",
    ) -> Optional[int]:
        if self.project is None or self.is_track_locked(track_id):
            return None
        before = _capture_timeline_snapshot(self.project)
        st = quantize_to_frame(self.playhead_sec if start_sec is None else max(0.0, start_sec), self.fps())
        new_id = max((m.id for m in self.project.motion_graphics), default=0) + 1
        mg = MotionGraphicSpec(
            id=new_id,
            kind=kind,
            title=title.strip() or "Title Card",
            subtitle=subtitle.strip(),
            track_id=track_id,
            start_sec=st,
            duration_sec=max(MIN_CLIP_DURATION_SEC, quantize_to_frame(duration_sec, self.fps())),
            position="bottom_center" if kind == "lower_third" else "center",
        )
        self.project.motion_graphics.append(mg)
        self._commit_mutation(f"Add title '{mg.title}'", before)
        return new_id

    def move_items(self, moves: list[tuple[str, int, float, Optional[str]]]) -> bool:
        """Move one or more items `(kind, item_id, new_start_sec, target_track_id)` cleanly."""
        if self.project is None or not moves:
            return False
        before = _capture_timeline_snapshot(self.project)
        changed = False
        fps = self.fps()
        v1_moved = False

        for kind, item_id, raw_start, target_tid in moves:
            new_start = quantize_to_frame(max(0.0, raw_start), fps)
            if kind == "clip":
                clip = next((c for c in self.project.clips if c.id == item_id), None)
                if clip is None or self.is_track_locked(clip.track_id or "V1"):
                    continue
                if target_tid:
                    tr = self.get_track(target_tid)
                    if tr and not tr.locked and tr.kind == "video":
                        clip.track_id = target_tid
                clip.timeline_start_sec = new_start
                v1_moved = True
                changed = True
            elif kind == "overlay":
                ov = next((o for o in self.project.overlays if o.id == item_id), None)
                if ov is None or self.is_track_locked(ov.track_id or "V2"):
                    continue
                if target_tid:
                    tr = self.get_track(target_tid)
                    if tr and not tr.locked and tr.kind == "overlay":
                        ov.track_id = target_tid
                ov.start_sec = new_start
                changed = True
            elif kind == "graphic":
                mg = next((m for m in self.project.motion_graphics if m.id == item_id), None)
                if mg is None or self.is_track_locked(mg.track_id or "T1"):
                    continue
                if target_tid:
                    tr = self.get_track(target_tid)
                    if tr and not tr.locked and tr.kind == "subtitle":
                        mg.track_id = target_tid
                mg.start_sec = new_start
                changed = True
            elif kind == "audio":
                at = next((a for a in self.project.audio_tracks if a.id == item_id), None)
                if at is None or self.is_track_locked(at.track_id or "A2"):
                    continue
                if target_tid:
                    tr = self.get_track(target_tid)
                    if tr and not tr.locked and tr.kind == "audio":
                        at.track_id = target_tid
                at.start_sec = new_start
                changed = True

        if not changed:
            return False
        if v1_moved:
            # Resolve V1 order & close/prevent illegal overlaps seamlessly
            self.project.clips.sort(key=lambda c: float(c.timeline_start_sec or 0.0))
            cursor = 0.0
            for c in self.project.clips:
                dur = self._clip_duration(c)
                if float(c.timeline_start_sec or 0.0) < cursor:
                    c.timeline_start_sec = quantize_to_frame(cursor, fps)
                cursor = float(c.timeline_start_sec or 0.0) + dur

        self._commit_mutation("Move timeline item(s)", before)
        return True

    def trim_item(
        self,
        kind: str,
        item_id: int,
        edge: Literal["left", "right"],
        new_edge_time_sec: float,
    ) -> bool:
        """Trim left or right edge preserving source media boundaries & >= MIN_CLIP_DURATION_SEC."""
        if self.project is None:
            return False
        ref = self.find_item(kind, item_id)
        if ref is None or ref.locked:
            return False

        fps = self.fps()
        before = _capture_timeline_snapshot(self.project)
        t_new = quantize_to_frame(max(0.0, new_edge_time_sec), fps)

        if kind == "clip":
            clip = next(c for c in self.project.clips if c.id == item_id)
            cur_start = ref.start_sec
            cur_end = ref.end_sec
            spd = max(0.1, float(clip.speed or 1.0))
            if edge == "left":
                max_start = cur_end - MIN_CLIP_DURATION_SEC
                min_start = max(0.0, cur_start - (clip.start_in / spd))
                clamped = quantize_to_frame(max(min_start, min(max_start, t_new)), fps)
                delta = clamped - cur_start
                clip.timeline_start_sec = clamped
                clip.start_in = round(max(0.0, float(clip.start_in) + delta * spd), 4)
            else:
                min_end = cur_start + MIN_CLIP_DURATION_SEC
                max_dur_avail = (ref.max_source_duration_sec - float(clip.start_in)) / spd
                max_end = cur_start + max(MIN_CLIP_DURATION_SEC, max_dur_avail)
                clamped_end = quantize_to_frame(max(min_end, min(max_end, t_new)), fps)
                new_dur = clamped_end - cur_start
                clip.end_in = round(float(clip.start_in) + new_dur * spd, 4)
            # Push/pull subsequent V1 clips only if trimming would collide cleanly
            self._normalize_v1_positions()
            self._commit_mutation(f"Trim {edge} edge", before)
            return True

        if kind == "overlay":
            ov = next(o for o in self.project.overlays if o.id == item_id)
            if edge == "left":
                clamped = quantize_to_frame(min(ref.end_sec - MIN_CLIP_DURATION_SEC, t_new), fps)
                new_dur = ref.end_sec - clamped
                ov.start_sec = clamped
                ov.duration_sec = round(max(MIN_CLIP_DURATION_SEC, new_dur), 4)
            else:
                clamped_end = quantize_to_frame(max(ref.start_sec + MIN_CLIP_DURATION_SEC, t_new), fps)
                ov.duration_sec = round(min(ref.max_source_duration_sec, clamped_end - ref.start_sec), 4)
            self._commit_mutation(f"Trim {edge} edge", before)
            return True

        if kind == "graphic":
            mg = next(m for m in self.project.motion_graphics if m.id == item_id)
            if edge == "left":
                clamped = quantize_to_frame(min(ref.end_sec - MIN_CLIP_DURATION_SEC, t_new), fps)
                mg.duration_sec = round(max(MIN_CLIP_DURATION_SEC, ref.end_sec - clamped), 4)
                mg.start_sec = clamped
            else:
                clamped_end = quantize_to_frame(max(ref.start_sec + MIN_CLIP_DURATION_SEC, t_new), fps)
                mg.duration_sec = round(max(MIN_CLIP_DURATION_SEC, clamped_end - ref.start_sec), 4)
            self._commit_mutation(f"Trim {edge} edge", before)
            return True

        if kind == "audio":
            at = next(a for a in self.project.audio_tracks if a.id == item_id)
            if edge == "left":
                clamped = quantize_to_frame(min(ref.end_sec - MIN_CLIP_DURATION_SEC, t_new), fps)
                at.duration_sec = round(max(MIN_CLIP_DURATION_SEC, ref.end_sec - clamped), 4)
                at.start_sec = clamped
            else:
                clamped_end = quantize_to_frame(max(ref.start_sec + MIN_CLIP_DURATION_SEC, t_new), fps)
                at.duration_sec = round(min(ref.max_source_duration_sec, clamped_end - ref.start_sec), 4)
            self._commit_mutation(f"Trim {edge} edge", before)
            return True

        return False

    def split_at_playhead(self, targets: Optional[list[tuple[str, int]]] = None) -> int:
        """Split targeted items (or any unlocked item spanning playhead) into two non-destructive segments."""
        if self.project is None:
            return 0
        t = self.playhead_sec
        fps = self.fps()
        candidates = (
            [self.find_item(k, i) for k, i in targets]
            if targets
            else self.get_all_items()
        )
        valid_refs = [
            it for it in candidates
            if it is not None
            and not it.locked
            and (it.start_sec + MIN_CLIP_DURATION_SEC) <= t <= (it.end_sec - MIN_CLIP_DURATION_SEC)
        ]
        if not valid_refs:
            return 0

        before = _capture_timeline_snapshot(self.project)
        split_count = 0

        for it in valid_refs:
            left_dur = quantize_to_frame(t - it.start_sec, fps)
            right_dur = quantize_to_frame(it.end_sec - t, fps)
            if left_dur < MIN_CLIP_DURATION_SEC or right_dur < MIN_CLIP_DURATION_SEC:
                continue

            if it.kind == "clip":
                idx = next(i for i, c in enumerate(self.project.clips) if c.id == it.item_id)
                orig = self.project.clips[idx]
                spd = max(0.1, float(orig.speed or 1.0))
                split_src_t = round(float(orig.start_in) + left_dur * spd, 4)
                orig_end_in = float(orig.end_in) if orig.end_in is not None else round(split_src_t + right_dur * spd, 4)
                new_id = max((c.id for c in self.project.clips), default=0) + 1
                right_clip = orig.model_copy(
                    update={
                        "id": new_id,
                        "timeline_start_sec": quantize_to_frame(t, fps),
                        "start_in": split_src_t,
                        "end_in": orig_end_in,
                        "label": f"{orig.label} (pt2)".strip(),
                    }
                )
                orig.end_in = split_src_t
                self.project.clips.insert(idx + 1, right_clip)
                # Shift downstream transition indices cleanly
                for tr_spec in self.project.transitions:
                    if tr_spec.between_clip_index >= idx:
                        tr_spec.between_clip_index += 1
                split_count += 1

            elif it.kind == "overlay":
                orig_ov = next(o for o in self.project.overlays if o.id == it.item_id)
                new_id = max((o.id for o in self.project.overlays), default=0) + 1
                right_ov = orig_ov.model_copy(
                    update={"id": new_id, "start_sec": quantize_to_frame(t, fps), "duration_sec": right_dur}
                )
                orig_ov.duration_sec = left_dur
                self.project.overlays.append(right_ov)
                split_count += 1

            elif it.kind == "graphic":
                orig_mg = next(m for m in self.project.motion_graphics if m.id == it.item_id)
                new_id = max((m.id for m in self.project.motion_graphics), default=0) + 1
                right_mg = orig_mg.model_copy(
                    update={"id": new_id, "start_sec": quantize_to_frame(t, fps), "duration_sec": right_dur}
                )
                orig_mg.duration_sec = left_dur
                self.project.motion_graphics.append(right_mg)
                split_count += 1

            elif it.kind == "audio":
                orig_at = next(a for a in self.project.audio_tracks if a.id == it.item_id)
                new_id = max((a.id for a in self.project.audio_tracks), default=0) + 1
                right_at = orig_at.model_copy(
                    update={
                        "id": new_id,
                        "start_sec": quantize_to_frame(t, fps),
                        "duration_sec": right_dur,
                        "label": f"{orig_at.label} (pt2)".strip(),
                    }
                )
                orig_at.duration_sec = left_dur
                self.project.audio_tracks.append(right_at)
                split_count += 1

        if split_count > 0:
            self._commit_mutation(f"Split {split_count} clip(s) at {t:.2f}s", before)
        return split_count

    def delete_items(self, targets: list[tuple[str, int]], *, ripple: bool = False) -> int:
        if self.project is None or not targets:
            return 0
        items_to_del = [self.find_item(k, i) for k, i in targets]
        valid = [it for it in items_to_del if it is not None and not it.locked]
        if not valid:
            return 0

        before = _capture_timeline_snapshot(self.project)
        fps = self.fps()
        del_set = {(it.kind, it.item_id) for it in valid}

        # Calculate ripple offsets per track before deleting
        ripple_spans_by_track: dict[str, list[tuple[float, float]]] = {}
        if ripple:
            for it in valid:
                ripple_spans_by_track.setdefault(it.track_id, []).append((it.start_sec, it.duration_sec))

        self.project.clips = [c for c in self.project.clips if ("clip", c.id) not in del_set]
        # Prune invalid transition indices after clip deletions
        max_tr_idx = len(self.project.clips) - 2
        self.project.transitions = [
            tr for tr in self.project.transitions if 0 <= tr.between_clip_index <= max_tr_idx
        ]
        self.project.overlays = [o for o in self.project.overlays if ("overlay", o.id) not in del_set]
        self.project.motion_graphics = [m for m in self.project.motion_graphics if ("graphic", m.id) not in del_set]
        self.project.audio_tracks = [a for a in self.project.audio_tracks if ("audio", a.id) not in del_set]

        if ripple:
            # Shift remaining V1 clips cleanly or shift track items after removed intervals
            for c in self.project.clips:
                spans = ripple_spans_by_track.get(c.track_id or "V1", [])
                shift = sum(dur for st, dur in spans if st < float(c.timeline_start_sec or 0.0))
                if shift > 0:
                    c.timeline_start_sec = quantize_to_frame(max(0.0, float(c.timeline_start_sec or 0.0) - shift), fps)
            for ov in self.project.overlays:
                shift = sum(dur for st, dur in ripple_spans_by_track.get(ov.track_id or "V2", []) if st < ov.start_sec)
                if shift > 0:
                    ov.start_sec = quantize_to_frame(max(0.0, ov.start_sec - shift), fps)
            for mg in self.project.motion_graphics:
                shift = sum(dur for st, dur in ripple_spans_by_track.get(mg.track_id or "T1", []) if st < mg.start_sec)
                if shift > 0:
                    mg.start_sec = quantize_to_frame(max(0.0, mg.start_sec - shift), fps)
            for at in self.project.audio_tracks:
                tid = at.track_id or ("A1" if at.track_type == "voiceover" else "A2")
                shift = sum(dur for st, dur in ripple_spans_by_track.get(tid, []) if st < at.start_sec)
                if shift > 0:
                    at.start_sec = quantize_to_frame(max(0.0, at.start_sec - shift), fps)

        self.selected_keys = [k for k in self.selected_keys if k not in del_set]
        self.selection_changed.emit(list(self.selected_keys))
        self._commit_mutation("Ripple delete" if ripple else "Delete item(s)", before)
        return len(valid)

    def copy_items(self, targets: list[tuple[str, int]]) -> int:
        if self.project is None or not targets:
            return 0
        self._clipboard.clear()
        for k, iid in targets:
            if k == "clip":
                obj = next((c for c in self.project.clips if c.id == iid), None)
            elif k == "overlay":
                obj = next((o for o in self.project.overlays if o.id == iid), None)
            elif k == "graphic":
                obj = next((m for m in self.project.motion_graphics if m.id == iid), None)
            elif k == "audio":
                obj = next((a for a in self.project.audio_tracks if a.id == iid), None)
            else:
                obj = None
            if obj is not None:
                self._clipboard.append({"kind": k, "data": obj.model_dump(mode="json")})
        return len(self._clipboard)

    def paste_clipboard(self, at_sec: Optional[float] = None) -> list[tuple[str, int]]:
        if self.project is None or not self._clipboard:
            return []
        before = _capture_timeline_snapshot(self.project)
        fps = self.fps()
        base_t = quantize_to_frame(self.playhead_sec if at_sec is None else max(0.0, at_sec), fps)
        created: list[tuple[str, int]] = []

        for entry in self._clipboard:
            k = entry["kind"]
            d = copy.deepcopy(entry["data"])
            if k == "clip":
                nid = max((c.id for c in self.project.clips), default=0) + 1
                d["id"] = nid
                end_v1 = max(
                    (float(c.timeline_start_sec or 0.0) + self._clip_duration(c) for c in self.project.clips),
                    default=0.0,
                )
                d["timeline_start_sec"] = quantize_to_frame(max(base_t, end_v1), fps)
                self.project.clips.append(TimelineClip(**d))
                created.append(("clip", nid))
            elif k == "overlay":
                nid = max((o.id for o in self.project.overlays), default=0) + 1
                d["id"] = nid
                d["start_sec"] = quantize_to_frame(base_t, fps)
                self.project.overlays.append(OverlaySpec(**d))
                created.append(("overlay", nid))
            elif k == "graphic":
                nid = max((m.id for m in self.project.motion_graphics), default=0) + 1
                d["id"] = nid
                d["start_sec"] = quantize_to_frame(base_t, fps)
                self.project.motion_graphics.append(MotionGraphicSpec(**d))
                created.append(("graphic", nid))
            elif k == "audio":
                nid = max((a.id for a in self.project.audio_tracks), default=0) + 1
                d["id"] = nid
                d["start_sec"] = quantize_to_frame(base_t, fps)
                self.project.audio_tracks.append(AudioTrackSpec(**d))
                created.append(("audio", nid))

        if created:
            self._normalize_v1_positions()
            self._commit_mutation(f"Paste {len(created)} item(s)", before)
            self.set_selection(created)
        return created

    def duplicate_items(self, targets: list[tuple[str, int]]) -> list[tuple[str, int]]:
        if not targets:
            return []
        saved = list(self._clipboard)
        self.copy_items(targets)
        refs = [self.find_item(k, i) for k, i in targets]
        max_end = max((r.end_sec for r in refs if r is not None), default=self.playhead_sec)
        created = self.paste_clipboard(at_sec=max_end)
        self._clipboard = saved
        return created

    def set_item_volume(self, kind: str, item_id: int, gain: float) -> bool:
        if self.project is None:
            return False
        clamped = round(max(0.0, min(2.0, float(gain))), 3)
        before = _capture_timeline_snapshot(self.project)
        if kind == "clip":
            c = next((x for x in self.project.clips if x.id == item_id), None)
            if c is None:
                return False
            c.audio_gain = clamped
        elif kind == "audio":
            a = next((x for x in self.project.audio_tracks if x.id == item_id), None)
            if a is None:
                return False
            a.gain = clamped
        else:
            return False
        self._commit_mutation("Change audio volume", before)
        return True

    def set_transition(self, between_clip_index: int, transition_type: str = "crossfade", duration_sec: float = 0.5) -> bool:
        if self.project is None or between_clip_index < 0 or between_clip_index >= len(self.project.clips) - 1:
            return False
        before = _capture_timeline_snapshot(self.project)
        existing = next((t for t in self.project.transitions if t.between_clip_index == between_clip_index), None)
        if existing:
            existing.transition_type = transition_type
            existing.duration_sec = max(0.15, min(2.0, float(duration_sec)))
        else:
            self.project.transitions.append(
                TransitionSpec(
                    between_clip_index=between_clip_index,
                    transition_type=transition_type,
                    duration_sec=max(0.15, min(2.0, float(duration_sec))),
                )
            )
        self._commit_mutation(f"Set transition {transition_type}", before)
        return True

    def add_marker(self, time_sec: Optional[float] = None, label: str = "") -> Optional[TimelineMarker]:
        if self.project is None:
            return None
        before = _capture_timeline_snapshot(self.project)
        qt_t = quantize_to_frame(self.playhead_sec if time_sec is None else max(0.0, time_sec), self.fps())
        nid = max((m.id for m in self.project.markers), default=0) + 1
        mk = TimelineMarker(id=nid, time_sec=qt_t, label=label or f"Marker {nid}")
        self.project.markers.append(mk)
        self._commit_mutation(f"Add marker @ {qt_t:.2f}s", before)
        return mk

    # ---- Phase 13D Inspector Lookup & Undoable Mutations ----
    def _raw_item(self, kind: str, item_id: int):
        if self.project is None:
            return None
        if kind == "clip":
            return next((c for c in self.project.clips if c.id == item_id), None)
        if kind == "overlay":
            return next((o for o in self.project.overlays if o.id == item_id), None)
        if kind == "graphic":
            return next((m for m in self.project.motion_graphics if m.id == item_id), None)
        if kind == "audio":
            return next((a for a in self.project.audio_tracks if a.id == item_id), None)
        return None

    def get_raw_item(self, kind: str, item_id: int):
        return self._raw_item(kind, item_id)

    def mutate_project_properties(self, description: str, updater_fn) -> bool:
        """Apply an undoable edit to CreativeProject-level settings (grading, subtitles, LUFS)."""
        if self.project is None:
            return False
        before = _capture_timeline_snapshot(self.project)
        changed = updater_fn(self.project)
        if changed is False:
            return False
        after = _capture_timeline_snapshot(self.project)
        if before == after:
            return False
        self._commit_mutation(description, before)
        return True

    def mutate_item_properties(self, kind: str, item_id: int, description: str, updater_fn) -> bool:
        """Apply an undoable Inspector mutation to a single clip/overlay/graphic/audio item."""
        if self.project is None:
            return False
        obj = self._raw_item(kind, item_id)
        if obj is None:
            return False
        tid = getattr(obj, "track_id", None) or {"clip": "V1", "overlay": "V2", "graphic": "T1", "audio": "A2"}[kind]
        if self.is_track_locked(tid):
            return False
        before = _capture_timeline_snapshot(self.project)
        res = updater_fn(obj)
        if res is False:
            return False
        if kind == "clip":
            self._normalize_v1_positions()
        after = _capture_timeline_snapshot(self.project)
        if before == after:
            return False
        self._commit_mutation(description, before)
        return True

    def mutate_multiple_items(self, keys: list[tuple[str, int]], description: str, updater_fn) -> bool:
        """Apply common-property undoable edits across multiple selected timeline items."""
        if self.project is None or not keys:
            return False
        before = _capture_timeline_snapshot(self.project)
        any_clip = False
        for k, iid in keys:
            obj = self._raw_item(k, iid)
            if obj is None:
                continue
            tid = getattr(obj, "track_id", None) or {"clip": "V1", "overlay": "V2", "graphic": "T1", "audio": "A2"}.get(k, "V1")
            if self.is_track_locked(tid):
                continue
            updater_fn(k, obj)
            if k == "clip":
                any_clip = True
        if any_clip:
            self._normalize_v1_positions()
        after = _capture_timeline_snapshot(self.project)
        if before == after:
            return False
        self._commit_mutation(description, before)
        return True

    def add_effect_node(
        self,
        kind: str,
        item_id: int,
        effect_type: str,
        *,
        intensity: Optional[float] = None,
        params: Optional[dict] = None,
    ) -> Optional[int]:
        if kind not in ("clip", "overlay"):
            return None
        meta_def = EFFECT_CATALOG.get(effect_type, {})
        eff_label = str(meta_def.get("label", effect_type.replace("_", " ").title()))
        eff_int = float(intensity if intensity is not None else meta_def.get("default_intensity", 1.0))
        eff_params = dict(meta_def.get("default_params", {}))
        if params:
            eff_params.update(params)

        created_id: list[int] = []

        def _add(obj) -> bool:
            nid = max((e.id for e in obj.effect_stack), default=0) + 1
            obj.effect_stack.append(
                EffectStackItem(
                    id=nid,
                    effect_type=effect_type,
                    label=eff_label,
                    enabled=True,
                    intensity=round(eff_int, 3),
                    params=eff_params,
                )
            )
            created_id.append(nid)
            return True

        ok = self.mutate_item_properties(kind, item_id, f"Add {eff_label}", _add)
        return created_id[0] if (ok and created_id) else None

    def remove_effect_node(self, kind: str, item_id: int, effect_id: int) -> bool:
        def _rem(obj) -> bool:
            before_n = len(obj.effect_stack)
            obj.effect_stack = [e for e in obj.effect_stack if e.id != effect_id]
            return len(obj.effect_stack) != before_n
        return self.mutate_item_properties(kind, item_id, "Remove effect", _rem)

    def toggle_effect_node(self, kind: str, item_id: int, effect_id: int, enabled: Optional[bool] = None) -> bool:
        def _tog(obj) -> bool:
            node = next((e for e in obj.effect_stack if e.id == effect_id), None)
            if node is None:
                return False
            node.enabled = (not node.enabled) if enabled is None else bool(enabled)
            return True
        return self.mutate_item_properties(kind, item_id, "Toggle effect", _tog)

    def move_effect_node(self, kind: str, item_id: int, effect_id: int, delta: int) -> bool:
        def _mov(obj) -> bool:
            idx = next((i for i, e in enumerate(obj.effect_stack) if e.id == effect_id), -1)
            new_idx = idx + int(delta)
            if idx < 0 or new_idx < 0 or new_idx >= len(obj.effect_stack):
                return False
            obj.effect_stack[idx], obj.effect_stack[new_idx] = obj.effect_stack[new_idx], obj.effect_stack[idx]
            return True
        return self.mutate_item_properties(kind, item_id, "Reorder effect stack", _mov)

    def duplicate_effect_node(self, kind: str, item_id: int, effect_id: int) -> Optional[int]:
        created_id: list[int] = []

        def _dup(obj) -> bool:
            node = next((e for e in obj.effect_stack if e.id == effect_id), None)
            if node is None:
                return False
            nid = max((e.id for e in obj.effect_stack), default=0) + 1
            cloned = node.model_copy(deep=True)
            cloned.id = nid
            obj.effect_stack.append(cloned)
            created_id.append(nid)
            return True

        ok = self.mutate_item_properties(kind, item_id, "Duplicate effect", _dup)
        return created_id[0] if (ok and created_id) else None

    def reset_effect_node(self, kind: str, item_id: int, effect_id: int) -> bool:
        def _rst(obj) -> bool:
            node = next((e for e in obj.effect_stack if e.id == effect_id), None)
            if node is None:
                return False
            meta_def = EFFECT_CATALOG.get(node.effect_type, {})
            node.enabled = True
            node.intensity = float(meta_def.get("default_intensity", 1.0))
            node.params = dict(meta_def.get("default_params", {}))
            return True
        return self.mutate_item_properties(kind, item_id, "Reset effect", _rst)

    def update_effect_node(
        self,
        kind: str,
        item_id: int,
        effect_id: int,
        *,
        intensity: Optional[float] = None,
        params: Optional[dict] = None,
    ) -> bool:
        def _upd(obj) -> bool:
            node = next((e for e in obj.effect_stack if e.id == effect_id), None)
            if node is None:
                return False
            if intensity is not None:
                node.intensity = round(max(0.0, float(intensity)), 3)
            if params:
                merged = dict(node.params)
                merged.update(params)
                node.params = merged
            return True
        return self.mutate_item_properties(kind, item_id, "Adjust effect parameter", _upd)

    def set_keyframe(self, kind: str, item_id: int, param: str, time_sec: float, value: float) -> bool:
        def _set(obj) -> bool:
            add_or_update_keyframe(obj.keyframes, param, max(0.0, float(time_sec)), float(value))
            return True
        return self.mutate_item_properties(kind, item_id, f"Set {param} keyframe", _set)

    def remove_keyframe(self, kind: str, item_id: int, param: str, time_sec: float) -> bool:
        def _rem(obj) -> bool:
            return remove_keyframe_at(obj.keyframes, param, float(time_sec))
        return self.mutate_item_properties(kind, item_id, f"Remove {param} keyframe", _rem)

    def move_keyframe(self, kind: str, item_id: int, param: str, old_time_sec: float, new_time_sec: float) -> bool:
        def _mov(obj) -> bool:
            return move_keyframe_time(obj.keyframes, param, float(old_time_sec), max(0.0, float(new_time_sec)))
        return self.mutate_item_properties(kind, item_id, f"Move {param} keyframe", _mov)

    def clear_keyframes(self, kind: str, item_id: int, param: Optional[str] = None) -> bool:
        def _clr(obj) -> bool:
            if not obj.keyframes:
                return False
            if param is None:
                obj.keyframes.clear()
                return True
            return obj.keyframes.pop(param, None) is not None
        return self.mutate_item_properties(kind, item_id, "Clear keyframes", _clr)

    def apply_color_preset_to_target(self, preset_name: str) -> bool:
        grade = resolve_grade_config(preset=preset_name)
        clip_keys = [(k, i) for k, i in self.selected_keys if k == "clip"]
        if clip_keys:
            return self.mutate_multiple_items(
                clip_keys,
                f"Apply color preset '{preset_name}'",
                lambda _k, obj: setattr(obj, "color_grade", grade.model_copy(deep=True)),
            )
        return self.mutate_project_properties(
            f"Apply global color preset '{preset_name}'",
            lambda p: setattr(p, "global_color_grade", grade.model_copy(deep=True)),
        )

    def apply_ai_actions(
        self,
        description: str,
        actions: list[AIAction],
    ) -> tuple[bool, list[str]]:
        """Execute approved whitelisted AI actions in one atomic QUndoStack transaction."""
        if self.project is None or not actions:
            return False, []
        before = _capture_timeline_snapshot(self.project)
        changed, notes = apply_actions_to_project(self.project, actions)
        if not changed:
            return False, notes
        self._normalize_v1_positions()
        after = _capture_timeline_snapshot(self.project)
        if before == after:
            return False, notes
        self._commit_mutation(description, before)
        return True, notes

    def append_assistant_turn(self, turn: AssistantTurn) -> None:
        if self.project is None:
            return
        self.project.assistant_history.append(turn)
        if len(self.project.assistant_history) > 50:
            self.project.assistant_history = self.project.assistant_history[-50:]
        self.dirty_triggered.emit()

    def clear_assistant_history(self) -> None:
        if self.project is None:
            return
        self.project.assistant_history.clear()
        self.dirty_triggered.emit()

    def build_preview_project_copy(self, *, prefer_proxies: bool = True) -> CreativeProject:
        """
        Return a clean isolated copy of CreativeProject respecting track enable/mute/solo flags
        and substituting verified lightweight 360p/480p proxies when available for fast previewing.
        """
        if self.project is None:
            raise RuntimeError("No active project.")
        copy_proj = self.project.model_copy(deep=True)
        tracks_by_id = {tr.track_id: tr for tr in copy_proj.timeline_tracks}

        proxy_lookup: dict[str, Path] = {}
        if prefer_proxies:
            for asset in copy_proj.media_bin:
                if asset.media_type == "video" and asset.proxy_paths:
                    for tier in ("480", "360", "720"):
                        p = asset.proxy_paths.get(tier)
                        if p and Path(p).exists():
                            proxy_lookup[str(Path(asset.file_path).resolve()).lower()] = Path(p)
                            break

        any_solo = any(tr.solo for tr in copy_proj.timeline_tracks if tr.kind == "audio")

        enabled_clips: list[TimelineClip] = []
        for clip in copy_proj.clips:
            tr = tracks_by_id.get(clip.track_id or "V1")
            if tr and not tr.enabled:
                continue
            if tr and (tr.muted or (any_solo and not tr.solo)):
                clip.audio_gain = 0.0
            src_key = str(Path(clip.source_path).resolve()).lower()
            if src_key in proxy_lookup and not clip.speed_ramp:
                clip.source_path = proxy_lookup[src_key]
            enabled_clips.append(clip)
        copy_proj.clips = enabled_clips
        copy_proj.transitions = [
            t for t in copy_proj.transitions if 0 <= t.between_clip_index <= max(-1, len(enabled_clips) - 2)
        ]

        copy_proj.overlays = [
            ov for ov in copy_proj.overlays
            if (tracks_by_id.get(ov.track_id or "V2") is None or tracks_by_id[ov.track_id or "V2"].enabled)
        ]
        copy_proj.motion_graphics = [
            mg for mg in copy_proj.motion_graphics
            if (tracks_by_id.get(mg.track_id or "T1") is None or tracks_by_id[mg.track_id or "T1"].enabled)
        ]

        kept_audio: list[AudioTrackSpec] = []
        for at in copy_proj.audio_tracks:
            tid = at.track_id or ("A1" if at.track_type == "voiceover" else "A2")
            tr = tracks_by_id.get(tid)
            if tr and (not tr.enabled or tr.muted or (any_solo and not tr.solo)):
                continue
            kept_audio.append(at)
        copy_proj.audio_tracks = kept_audio
        return copy_proj
