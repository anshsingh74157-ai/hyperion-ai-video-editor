# HYPERION — Product Branding Specification (`UI Upgrade 3`)

## Centralized Source of Truth
Defined in [`config/branding.py`](file:///d:/AI_VIDEO_EDITOR/config/branding.py):

| Constant | Value | Purpose |
| :--- | :--- | :--- |
| `PRODUCT_NAME` | `"HYPERION"` | Primary wordmark, window titles, About, AI prompt identity |
| `PRODUCT_TAGLINE` | `"AI Video Editor"` | Subtitle in About, empty stage, installer description, CLI help |
| `PRODUCT_VERSION` | `"1.0.0"` | Displayed product version |
| `PRODUCT_FULL_TITLE` | `"HYPERION — AI Video Editor"` | `QApplication.applicationDisplayName`, status ready message |
| `PRODUCT_ORG_NAME` | `"AI Video Editor"` | Preserved internal Qt org key |
| `DATA_DIR_NAME` | `"AI Video Editor"` | Preserved `%LOCALAPPDATA%\AI Video Editor\` folder name |

## User-Facing Screens Updated
- Main application window title (`{project} — HYPERION` / `HYPERION — No Project`) via `format_window_title()`.
- `QApplication.applicationName` (`HYPERION`) & `applicationDisplayName` (`HYPERION — AI Video Editor`).
- Left navigation rail brand badge (`● HYPERION` + `AI` badge).
- `Help -> About HYPERION` dialog (version, tagline, engine credits, user-data preservation note).
- Status bar ready notice (`HYPERION — AI Video Editor ready.`).
- Program Monitor & legacy stub empty stages (`HYPERION / AI Video Editor`).
- AI panel header (`HYPERION AI INSTRUCTOR`) & composer placeholder (`Ask HYPERION anything about your video...`).
- Dialog titles: `HYPERION Export — {project}`, `HYPERION — Settings & Hardware Preferences`, `HYPERION — Project Manager, Relinking & Recovery`.
- `core/ai_assistant.py` system prompt identity (`HYPERION (AI Video Editor)`).
- `main.py` & `app.py` CLI help descriptions.
- Future installer template created at [`packaging/installer_hyperion.iss`](file:///d:/AI_VIDEO_EDITOR/packaging/installer_hyperion.iss) (preserves `AppId` and `%LOCALAPPDATA%\AI Video Editor\`).

## Intentionally Preserved (Zero Data Loss & Frozen RC Integrity)
- **`%LOCALAPPDATA%\AI Video Editor\`** (`config/runtime_paths.py:APP_DIR_NAME`) is **NOT** renamed — existing projects, settings, autosaves, logs, caches, FFmpeg paths, and Whisper models remain intact without destructive migration.
- **Frozen `v1.0.0-rc1` release artifacts** (`release/portable/AI Video Editor/`, `release/installer/AI Video Editor Setup.exe`, `packaging/installer.iss`, `RELEASE_MANIFEST.json`) remain untouched bit-for-bit.
- No company name, publisher, or copyright identity was invented.
