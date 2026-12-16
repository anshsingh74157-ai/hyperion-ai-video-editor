"""
Subphase 13A Verification Suite: Desktop Application Foundation.
Verifies PySide6 + QtMultimedia environment, dark NLE workspace, 5 dockable panels,
project creation/opening (CreativeProject JSON), Settings & Gemini opt-in safety,
workspace layout persistence, live desktop window rendering, memory telemetry, and raw integrity.
"""

import hashlib
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QDockWidget

from config.env_check import verify_environment
from config.settings import get_settings
from core.color_enhancement import COLOR_PRESETS
from core.motion_graphics import TYPOGRAPHY_PRESETS
from core.subtitle_styler import STYLE_PRESETS
from core.transitions_pacing import TRANSITION_MAP
from tests.test_phase9_modules import get_python_process_memory_mb
from ui.app_state import StudioController
from ui.dialogs import NewProjectDialog, ProjectPropertiesDialog, SettingsDialog
from ui.main_window import StudioMainWindow
from ui.theme import apply_studio_theme


def _sha256_upper(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest().upper()


def _get_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv[:1])
    apply_studio_theme(app)
    return app


def run_phase13a_tests() -> int:
    print("\n" + "=" * 72)
    print("SUBPHASE 13A VERIFICATION SUITE: DESKTOP APPLICATION FOUNDATION")
    print("=" * 72)

    settings = get_settings()
    raw_files = [
        settings.input_dir / "real_sample_1.mp4",
        settings.input_dir / "real_sample_2.mp4",
        settings.input_dir / "real_long_sample.mp4",
    ]
    before_hashes = {p.name: _sha256_upper(p) for p in raw_files if p.exists()}

    app = _get_qapp()
    results: list[tuple[str, bool, str, float]] = []

    def record(name: str, ok: bool, detail: str, dt: float) -> None:
        results.append((name, ok, detail, dt))
        tag = "[PASS]" if ok else "[FAIL]"
        print(f"{tag} {name} ({dt:.2f}s) - {detail}")

    # Test 1: Environment & PySide6 / QtMultimedia Readiness
    t0 = time.perf_counter()
    env_rep = verify_environment()
    pyside_pkg = next((p for p in env_rep["packages"] if p["package"].lower() == "pyside6"), None)
    ok1 = bool(env_rep["all_ok"] and pyside_pkg and pyside_pkg["ok"])
    record(
        "PySide6 & Environment Verification",
        ok1,
        f"pyside6={pyside_pkg['version'] if pyside_pkg else None} | all_ok={env_rep['all_ok']}",
        time.perf_counter() - t0,
    )

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        state_file = tmp_path / "studio_state.json"

        # Test 2: Main Window, Menus, Toolbar, 5 Dockable Panels & Theme
        t0 = time.perf_counter()
        ctrl = StudioController(state_file=state_file)
        win = StudioMainWindow(controller=ctrl, restore_layout=False, prompt_on_close=False)
        win.show()
        app.processEvents()

        menu_titles = [act.text() for act in win.menuBar().actions()]
        all_movable = all(
            bool(d.features() & QDockWidget.DockWidgetFeature.DockWidgetMovable)
            and bool(d.features() & QDockWidget.DockWidgetFeature.DockWidgetClosable)
            and bool(d.features() & QDockWidget.DockWidgetFeature.DockWidgetFloatable)
            for d in win.all_docks
        )
        effects_groups = win.effects_panel.tree.topLevelItemCount()
        ok2 = (
            all(m in menu_titles for m in ("&File", "&Edit", "&View", "&AI", "&Help"))
            and len(win.all_docks) == 5
            and all_movable
            and win.isDockNestingEnabled()
            and win.main_toolbar.isVisible()
            and effects_groups == 4
            and len(TRANSITION_MAP) > 0
            and len(TYPOGRAPHY_PRESETS) > 0
            and len(COLOR_PRESETS) > 0
            and len(STYLE_PRESETS) > 0
        )
        record(
            "Dark Studio Shell, Menus, Toolbar & 5 Dockable Panels",
            ok2,
            f"Menus={len(menu_titles)} | Docks={len(win.all_docks)} | Movable/Floatable={all_movable} | EffectGroups={effects_groups}",
            time.perf_counter() - t0,
        )

        # Test 3: Project Creation, Opening Phase 12 Timeline, Dirty Tracking & Properties Edit
        t0 = time.perf_counter()
        new_proj_path = tmp_path / "p13a_custom_project.json"
        created = ctrl.new_project(
            project_name="p13a_studio_test",
            aspect_ratio="9:16",
            quality="1080p",
            fps=60.0,
            target_lufs=-14.0,
            output_path=new_proj_path,
        )
        app.processEvents()
        created_ok = (
            new_proj_path.exists()
            and created.aspect_ratio == "9:16"
            and "1080x1920" in win.monitor_panel.aspect_badge.text()
            and not ctrl.dirty
        )
        ctrl.update_project_properties(
            project_name="p13a_studio_edited",
            aspect_ratio="16:9",
            quality="preview",
            fps=30.0,
            target_lufs=-16.0,
        )
        app.processEvents()
        dirty_ok = ctrl.dirty and "*" in win.windowTitle() and "854x480" in win.monitor_panel.aspect_badge.text()
        ctrl.save_project()
        saved_ok = not ctrl.dirty and "*" not in win.windowTitle()

        # Also open real Phase 12 timeline if present
        real_tl = settings.projects_dir / "phase12_real_ad_concept_a_timeline.json"
        if real_tl.exists():
            opened = ctrl.open_project(real_tl)
            app.processEvents()
            open_ok = (
                opened.project_name.startswith("phase12_real_ad")
                and len(opened.clips) > 0
                and win.media_panel.asset_list.count() >= 1
                and "Video Clips:" in win.inspector_panel.summary_box.toPlainText()
            )
        else:
            open_ok = True

        # Check dialogs can instantiate & validate cleanly
        ndlg = NewProjectDialog(parent=win)
        pdlg = ProjectPropertiesDialog(
            project_name=ctrl.active_project.project_name,
            aspect_ratio=ctrl.active_project.aspect_ratio,
            quality=ctrl.active_project.quality,
            fps=ctrl.active_project.fps,
            target_lufs=ctrl.active_project.target_lufs,
            timeline_path=ctrl.active_project_path,
            parent=win,
        )
        dlg_ok = ndlg.values()["aspect_ratio"] == "16:9" and bool(pdlg.values()["project_name"])
        ndlg.close()
        pdlg.close()

        ok3 = created_ok and dirty_ok and saved_ok and open_ok and dlg_ok
        record(
            "Project Creation, Open (Phase 12 JSON), Dirty Save & Dialogs",
            ok3,
            f"created={created_ok} | dirty={dirty_ok} | saved={saved_ok} | real_open={open_ok} | dialogs={dlg_ok}",
            time.perf_counter() - t0,
        )

        # Test 4: Settings Persistence & Gemini Opt-In Safety
        t0 = time.perf_counter()
        sdlg = SettingsDialog(ctrl.preferences, parent=win)
        default_safe = not ctrl.preferences.gemini_allow_api
        sdlg.nvenc_preset_combo.setCurrentIndex(sdlg.nvenc_preset_combo.findData("p2"))
        sdlg.preview_height_combo.setCurrentIndex(sdlg.preview_height_combo.findData(360))
        sdlg.autosave_spin.setValue(45)
        # Keep gemini_allow_api strictly False
        assert not sdlg.gemini_allow_checkbox.isChecked()
        updated_prefs = sdlg.build_preferences()
        ctrl.update_preferences(updated_prefs)
        sdlg.close()

        ctrl_reloaded = StudioController(state_file=state_file)
        prefs_ok = (
            default_safe
            and not ctrl_reloaded.preferences.gemini_allow_api
            and ctrl_reloaded.preferences.nvenc_preset == "p2"
            and ctrl_reloaded.preferences.preview_height == 360
            and ctrl_reloaded.preferences.autosave_interval_sec == 45
            and len(ctrl_reloaded.preferences.recent_projects) >= 1
        )
        record(
            "Settings Persistence & Gemini Opt-In Safety Guard",
            prefs_ok,
            f"allow_api=False enforced | preset={ctrl_reloaded.preferences.nvenc_preset} | preview={ctrl_reloaded.preferences.preview_height}p | recents={len(ctrl_reloaded.preferences.recent_projects)}",
            time.perf_counter() - t0,
        )

        # Test 5: Workspace Dock Layout Save & Restore + Factory Reset
        t0 = time.perf_counter()
        win.dock_ai.hide()
        win.resize(1320, 800)
        app.processEvents()
        win.save_layout()
        win.close()

        ctrl2 = StudioController(state_file=state_file)
        win2 = StudioMainWindow(controller=ctrl2, restore_layout=True, prompt_on_close=False)
        win2.show()
        app.processEvents()
        persisted_hidden = not win2.dock_ai.isVisible()
        persisted_w = win2.width()

        win2.reset_workspace_layout(clear_persisted=True)
        app.processEvents()
        reset_visible = all(d.isVisible() for d in win2.all_docks)
        win2.close()

        ok5 = persisted_hidden and persisted_w == 1320 and reset_visible
        record(
            "Workspace Layout Persistence (saveState/restoreState) & Reset",
            ok5,
            f"hidden_ai_persisted={persisted_hidden} | width={persisted_w} | reset_visible={reset_visible}",
            time.perf_counter() - t0,
        )

    # Test 6: Live CLI Launch (`main.py gui`) Snapshot + Non-Destructive Integrity
    t0 = time.perf_counter()
    snap_path = settings.previews_dir / "phase13a_desktop_preview.png"
    if snap_path.exists():
        snap_path.unlink()
    real_tl = settings.projects_dir / "phase12_real_ad_concept_a_timeline.json"
    cmd = [
        sys.executable,
        str(settings.base_dir / "main.py"),
        "gui",
        "--screenshot",
        str(snap_path),
        "--auto-close-ms",
        "700",
    ]
    if real_tl.exists():
        cmd.extend(["--project", str(real_tl)])

    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=45)
    img = QImage(str(snap_path)) if snap_path.exists() else QImage()
    ok6 = (
        proc.returncode == 0
        and snap_path.exists()
        and not img.isNull()
        and img.width() >= 1080
        and img.height() >= 680
    )
    record(
        "Live Windows Desktop Startup & Snapshot (`main.py gui`)",
        ok6,
        f"exit={proc.returncode} | snapshot={img.width()}x{img.height()} ({snap_path.stat().st_size if snap_path.exists() else 0} bytes)",
        time.perf_counter() - t0,
    )

    # Test 7: Raw Footage SHA-256 Integrity & Memory Telemetry
    t0 = time.perf_counter()
    after_hashes = {p.name: _sha256_upper(p) for p in raw_files if p.exists()}
    sha_ok = before_hashes == after_hashes
    mem = get_python_process_memory_mb()
    ok7 = sha_ok and len(before_hashes) > 0
    record(
        "Raw Footage Integrity & Memory Telemetry",
        ok7,
        f"SHA-256 unchanged={sha_ok} ({len(after_hashes)} files) | Peak RSS={mem.get('peak_rss_mb')} MB",
        time.perf_counter() - t0,
    )

    passed = sum(1 for _, ok, _, _ in results if ok)
    failed = len(results) - passed
    print("=" * 72)
    print(f"SUBPHASE 13A RESULT: {passed}/{len(results)} Passed ({failed} Failed)")
    print("=" * 72)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(run_phase13a_tests())
