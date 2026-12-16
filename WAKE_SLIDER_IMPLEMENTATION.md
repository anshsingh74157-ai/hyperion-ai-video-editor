# HYPERION — WakeSlider Timeline & Video Scrubbing Implementation

**Reference:** `@react-bits/WakeSlider-JS-CSS` (visual & interaction reference only — zero React/npm/Motion packages installed).  
**Native Implementation:** [`ui/components/wake_slider.py`](file:///d:/AI_VIDEO_EDITOR/ui/components/wake_slider.py)

---

## 1. Where WakeSlider Was Applied (and Intentionally NOT Applied)

| Control | File | Treatment |
| :--- | :--- | :--- |
| **Program Monitor Scrubber** (`scrub_slider`) | `ui/widgets/program_monitor.py` | Full `HyperionWakeSlider` (32 vertical rounded bars, Coral `#F45745` active, Cyprus `#163331` inactive, `#F79B8F` wave crest), frame-accurate `set_frame_range(duration_sec, fps)` |
| **Main Timeline Ruler** (`TimelineRulerWidget`) | `ui/widgets/timeline_editor.py` | Preserved ticks, markers, playhead triangle, click/drag seek, snapping, zoom & scroll; added compact WakeSlider-inspired micro-bar wave strip along lower ruler edge reacting to live drag velocity |
| Audio volume slider (`volume_slider`) | `ui/widgets/program_monitor.py` | **Kept standard `QSlider`** (non-seek parameter) |
| Timeline zoom slider (`zoom_slider`) | `ui/widgets/timeline_editor.py` | **Kept standard `QSlider`** (non-seek parameter) |
| Inspector parameter sliders (`_SliderSpinRow`) | `ui/widgets/inspector_panel.py` | **Kept standard `QSlider`** (color/transform/effect parameters) |

---

## 2. Physics, Frame Accuracy & Performance
- **Spring Wave Physics**: Critically damped head spring (`SETTLE=9.23`, `glide=0.3`) + smoothed velocity spring (`smoothing=100`, `FULL_SPEED=320`, `MIN_REACH=1.5`, `reach=6.0`, `skew=0.6`) modulating bar height via cosine-squared kernel.
- **Zero Perpetual Idle Timers**: Timers stop completely once `amp < 0.002` and settled, on `hideEvent()`, or when `is_reduced_motion_enabled()` is active.
- **Frame Accuracy**: Range maps directly to `0 .. round(duration_sec * fps)` with `page_step = round(fps)`. Verified across `24`, `25`, `30`, `50`, and `60` FPS with zero off-by-one drift (`abs(value_to_seconds() - target) < 0.5 / fps`).
- **Scrub Throttling & Sync**: Drag seeks throttle live Qt Multimedia decoder calls to ~25 Hz (`40 ms`) while updating timecode instantaneously; mouse release commits the exact target frame. `StudioMainWindow._on_monitor_scrubbed()` uses a frame-aware `0.5 / fps` tolerance.
- **Accessibility**: Full keyboard control (`ArrowLeft/Right/Up/Down`, `PageUp/PageDown`, `Home/End`), accessible name/description, and disabled opacity handling.
- **Timeline Engine Preservation**: Zero changes to `ui/timeline/timeline_model.py`, clip dragging/trimming/splitting, snapping, zoom, or `QUndoStack`.
