# Security Policy

## Reporting a Vulnerability
If you discover a security vulnerability, credential leak, or unsafe command-execution path in **HYPERION**, please report it privately through GitHub's private security advisory feature or open a minimal private issue without posting sensitive details, API keys, or exploit payloads publicly.

## Security & Privacy Architecture
- **Secrets Management:** API keys (such as `GEMINI_API_KEY`) must reside strictly in local `.env` files (or `%LOCALAPPDATA%\AI Video Editor\.env` for packaged builds). `.env` is ignored by Git and must never be committed or logged.
- **Opt-In Cloud AI:** `gemini_allow_api=False` is enforced by default. Users must explicitly enable live Gemini API calls in Studio Settings.
- **Strict Action Whitelist:** The AI Director converts natural-language prompts into validated `AIAction` JSON operations strictly limited to `SUPPORTED_AI_OPERATIONS` — arbitrary Python, shell, or FFmpeg command execution from model output is blocked.
- **Approval Gates:** Destructive or major timeline/export operations require explicit user approval (`Approve`, `Reject`, `Revise`).
- **Read-Only Source Footage:** Original media files remain untouched on disk during import, proxy creation, editing, and export.
- **If a Secret Is Ever Committed:** Deleting the file from a later commit does **not** erase it from Git history. Rotate/revoke the exposed credential immediately before taking any history-remediation action.

## Third-Party Dependencies
External GPLv3 `ffmpeg.exe` / `ffprobe.exe` binaries are not bundled or redistributed in this repository or portable release candidate. See [`FFMPEG_DISTRIBUTION_DECISION.md`](FFMPEG_DISTRIBUTION_DECISION.md) and [`packaging/NOTICE.txt`](packaging/NOTICE.txt).
