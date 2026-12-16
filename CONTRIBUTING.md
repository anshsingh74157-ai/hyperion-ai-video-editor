# Contributing to HYPERION

Thank you for contributing to **HYPERION — AI Video Editor**.

## Development Setup
1. Use Windows 11 (64-bit) with Python `3.12` and an isolated `.venv` virtual environment (`pip install -r requirements.txt`).
2. Configure external `FFmpeg` and `FFprobe` locally (never commit FFmpeg binaries).
3. Run `.\.venv\Scripts\python.exe main.py env-check` to verify your setup.

## Engineering Rules
- Keep desktop UI strictly **native PySide6 / Qt Widgets** — do not introduce Electron, WebViews, React, or unnecessary packages.
- Preserve non-destructive editing: never mutate original media files or bypass `QUndoStack` for timeline edits.
- Keep `gemini_allow_api=False` as the default and preserve the strict `SUPPORTED_AI_OPERATIONS` action whitelist.
- Never commit `.env`, API keys, tokens, personal media, `.venv/`, `.build_venv/`, `output/`, `previews/`, or compiled `release/` artifacts.
- Keep frozen `v1.0.0-rc1` release artifacts untouched unless explicitly authorized for a rebuild.
- Update relevant documentation and tests alongside behavior changes.

## Before Opening a Pull Request
1. Run syntax and CI checks matching `.github/workflows/ci.yml`.
2. Run the automated test suites relevant to the modules you touched (using `.\.venv\Scripts\python.exe`).
3. Verify `git status` and `git diff --staged` contain no secrets, caches, or unintended binary files.
4. Report honestly which checks passed, failed, or could not be run on your hardware.
