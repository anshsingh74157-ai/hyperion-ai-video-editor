# Glide Select — Native PySide6 Implementation (`GLIDE_SELECT_IMPLEMENTATION.md`)

Implemented natively in [`ui/components/glide_select.py`](ui/components/glide_select.py) as a faithful PySide6 recreation of `@react-bits/GlideSelect-JS-CSS`. Zero React, WebView, or npm packages.

---

## 1. Features

- **Uniform Trigger Height:** Matches `CONTROL_H["sm"]` (`26 px`) in dense editor strips and `CONTROL_H["md"]` (`30 px`) in dialogs.
- **Rotating Chevron:** Crisp Sand Dune chevron flips upward while the menu is open.
- **Frameless Popup & Edge Flip:** Automatically opens above or below depending on screen space and clamps horizontally inside the active monitor.
- **Gliding Highlight Pill:** Smooth ease-out cubic Cyprus (`#004643`) highlight pill slides between rows on mouse hover and keyboard navigation.
- **Metadata Tags & Checkmark:** Optional muted secondary tag column (`tag` strings sourced strictly from real preset/codec/mode metadata) plus Sand/Coral checkmark tick on the active option.
- **Full Keyboard & Typeahead Support:** `ArrowUp`, `ArrowDown`, `Home`, `End`, `Enter`, `Space`, `Escape`, and printable-character prefix jump.
- **100% Backwards-Compatible Sync:** `GlideSelect.from_combo(combo, tags=..., size=..., menu_width=...)` wraps any existing `QComboBox` bidirectionally so every existing caller and automated test accessing `.currentData()`, `.currentText()`, or `.setCurrentIndex()` continues working unchanged.
- **Timer Hygiene & Reduced Motion:** Popup timer stops immediately when settled or hidden (`hideEvent`).

## 2. Where Deployed

- **Media Bin:** `Media Type` (`All Types`, `Video`, `Audio`, `Images`), `Sort By` (`Name`, `Duration`, `Date`, `Size`), `Proxy Tier` (`360p`, `480p`, `720p`)
- **AI Assistant:** `Video Category` (`Auto Detect` + real `AI_DIRECTOR_CATEGORIES`)
- **Export Dialog:** `Preset`, `Video Codec` (with real HEVC support tags), `Encoder Preset`, `Rate Mode`, `Audio Codec`, `Sample Rate`, `Channels`
- **Settings Dialog:** `NVENC Preset`, `Whisper Model`, `Gemini Model`, `Default Aspect`, `Default Quality`
- **New Project / Project Properties Dialog:** `Target Quality` (`480p`, `1080p`, `4K`)
