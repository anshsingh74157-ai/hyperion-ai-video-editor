"""
Phase 14C Verification Suite: Professional Windows Installer & Uninstaller.

Tests `release/installer/AI Video Editor Setup.exe` across all 18 Phase 14C requirements
using isolated temporary installation directories and temporary %LOCALAPPDATA% user-data
directories. Never deletes or modifies real `%LOCALAPPDATA%\\AI Video Editor\\` user data
or real development files.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SETUP_EXE = ROOT / "release" / "installer" / "AI Video Editor Setup.exe"
REAL_CLIP = ROOT / "input" / "raw_footage" / "real_sample_1.mp4"
SAMPLE_PROJ = ROOT / "output" / "projects" / "sample_30s_ad_timeline.json"

RESULTS: list[tuple[str, bool, float, str]] = []


def _record(name: str, ok: bool, dt: float, info: str) -> None:
    RESULTS.append((name, ok, dt, info))
    tag = "PASS" if ok else "FAIL"
    print(f"[{tag}] {name} ({dt:.2f}s) - {info}")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest().lower()


def _snapshot_tree(root_dir: Path) -> dict[str, str]:
    if not root_dir.exists():
        return {}
    return {
        str(p.relative_to(root_dir)): _sha256(p)
        for p in sorted(root_dir.rglob("*"))
        if p.is_file()
    }


def _build_clean_env(tmp_localappdata: Path, tmp_userprofile: Path) -> dict[str, str]:
    sys_root = os.environ.get("SystemRoot", r"C:\Windows")
    clean_path = ";".join(
        [
            str(Path(sys_root) / "System32"),
            sys_root,
            str(Path(sys_root) / "System32" / "Wbem"),
            str(Path(sys_root) / "System32" / "WindowsPowerShell" / "v1.0"),
        ]
    )
    env: dict[str, str] = {}
    for k in (
        "ALLUSERSPROFILE",
        "CommonProgramFiles",
        "CommonProgramFiles(x86)",
        "CommonProgramW6432",
        "ComSpec",
        "HOMEDRIVE",
        "NUMBER_OF_PROCESSORS",
        "OS",
        "PATHEXT",
        "PROCESSOR_ARCHITECTURE",
        "PROCESSOR_IDENTIFIER",
        "ProgramData",
        "ProgramFiles",
        "ProgramFiles(x86)",
        "ProgramW6432",
        "SystemDrive",
        "SystemRoot",
        "WINDIR",
    ):
        if k in os.environ:
            env[k] = os.environ[k]
    tdir = tmp_localappdata / "Temp"
    tdir.mkdir(parents=True, exist_ok=True)
    roaming = tmp_userprofile / "AppData" / "Roaming"
    roaming.mkdir(parents=True, exist_ok=True)
    env["PATH"] = clean_path
    env["LOCALAPPDATA"] = str(tmp_localappdata)
    env["APPDATA"] = str(roaming)
    env["USERPROFILE"] = str(tmp_userprofile)
    env["HOME"] = str(tmp_userprofile)
    env["TEMP"] = str(tdir)
    env["TMP"] = str(tdir)
    for drop_k in (
        "GEMINI_API_KEY",
        "AI_VEDITOR_FFMPEG_BIN",
        "AI_VEDITOR_FFPROBE_BIN",
        "AI_VEDITOR_BUNDLE_DIR",
        "AI_VEDITOR_USER_DATA_DIR",
        "AI_VEDITOR_PACKAGED",
    ):
        env.pop(drop_k, None)
    return env


def _resolve_shortcut_target(lnk_path: Path) -> tuple[str, str]:
    ps = (
        f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{str(lnk_path)}');"
        "Write-Output ($s.TargetPath + '|' + $s.WorkingDirectory)"
    )
    res = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps],
        capture_output=True,
        text=True,
        check=True,
    )
    parts = res.stdout.strip().split("|", 1)
    return parts[0], parts[1] if len(parts) > 1 else ""


def _wait_for_uninstall_cleanup(exe_path: Path, timeout_sec: float = 12.0) -> bool:
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        if not exe_path.exists():
            return True
        time.sleep(0.25)
    return not exe_path.exists()


def run_all_tests() -> int:
    print("=== PHASE 14C WINDOWS INSTALLER & UNINSTALLER VERIFICATION ===")

    host_localappdata_app = Path(os.environ.get("LOCALAPPDATA", "")) / "AI Video Editor"
    host_userdata_before = _snapshot_tree(host_localappdata_app)
    host_clip_sha_before = _sha256(REAL_CLIP) if REAL_CLIP.is_file() else None
    dev_ffmpeg = shutil.which("ffmpeg")
    dev_ffprobe = shutil.which("ffprobe")

    # Resolve current Windows Start Menu Programs & Desktop folders safely
    folders_out = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "[Environment]::GetFolderPath('Programs'); [Environment]::GetFolderPath('Desktop')",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    start_programs_dir = Path(folders_out[0].strip())
    desktop_dir = Path(folders_out[1].strip())
    test_group_name = "AI Video Editor Test_14C"
    start_menu_group = start_programs_dir / test_group_name
    desktop_lnk = desktop_dir / "AI Video Editor.lnk"
    preexisting_desktop_lnk = desktop_lnk.exists()

    # 1 & 2. Installer exists & PE metadata / Authenticode status check
    t0 = time.time()
    try:
        assert SETUP_EXE.is_file(), f"Missing installer binary: {SETUP_EXE}"
        size_mb = SETUP_EXE.stat().st_size / (1024 * 1024)
        ps_meta = (
            f"$v=(Get-Item '{str(SETUP_EXE)}').VersionInfo;"
            "$s=(Get-AuthenticodeSignature '{0}').Status;"
            "Write-Output \"$($v.ProductName)|$($v.ProductVersion)|$($v.CompanyName)|$($v.FileDescription)|$s\""
        ).format(str(SETUP_EXE))
        meta_out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_meta],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        prod, pver, comp, desc, sig_status = [s.strip() for s in meta_out.split("|")]
        assert prod == "AI Video Editor", f"Unexpected ProductName: {prod}"
        assert pver == "1.0.0", f"Unexpected ProductVersion: {pver}"
        assert comp == "AI Video Editor", f"Unexpected CompanyName: {comp}"
        assert "Installer" in desc, f"Unexpected FileDescription: {desc}"
        _record(
            "1-2. Installer binary exists & valid PE version metadata",
            True,
            time.time() - t0,
            f"size={size_mb:.2f}MB | ver={pver} | sig={sig_status} (expected unsigned self-build)",
        )
    except Exception as exc:
        _record("1-2. Installer binary exists & valid PE version metadata", False, time.time() - t0, str(exc))
        return 1

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        install_dir = tmp_path / "Installed App" / "AI Video Editor"
        user_root = tmp_path / "TestUser"
        local_app = user_root / "LocalAppData"
        local_app.mkdir(parents=True, exist_ok=True)
        installed_exe = install_dir / "AI Video Editor.exe"
        uninst_exe = install_dir / "unins000.exe"

        try:
            # 3 & 4 & 18. Silent install into custom directory + shortcuts + zero secrets/FFmpeg
            t0 = time.time()
            tasks_arg = "/TASKS=desktopicon" if not preexisting_desktop_lnk else "/TASKS="
            res_inst = subprocess.run(
                [
                    str(SETUP_EXE),
                    "/VERYSILENT",
                    "/SUPPRESSMSGBOXES",
                    "/NORESTART",
                    f"/DIR={str(install_dir)}",
                    f"/GROUP={test_group_name}",
                    tasks_arg,
                    f"/LOG={str(tmp_path / 'install.log')}",
                ],
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )
            assert res_inst.returncode == 0, f"Install failed ({res_inst.returncode}): {res_inst.stderr}"
            assert installed_exe.is_file(), f"Installed exe missing: {installed_exe}"
            assert uninst_exe.is_file(), f"Uninstaller missing: {uninst_exe}"

            forbidden = [
                str(p.relative_to(install_dir))
                for p in install_dir.rglob("*")
                if p.name.lower().startswith(".env")
                or p.name.lower() in {"ffmpeg.exe", "ffprobe.exe", "warm_amber_test.cube", "test_bgm.aac"}
                or (p.is_dir() and p.name in {".venv", ".build_venv", "tests", "input", "output", "previews"})
            ]
            assert not forbidden, f"Forbidden files inside installed dir: {forbidden}"
            _record(
                "3-4 & 18. Silent install into custom dir & clean package audit",
                True,
                time.time() - t0,
                f"dir={install_dir}",
            )

            # 6 & 7. Start Menu shortcut & optional Desktop shortcut verification
            t0 = time.time()
            sm_app_lnk = start_menu_group / "AI Video Editor.lnk"
            sm_uninst_lnk = start_menu_group / "Uninstall AI Video Editor.lnk"
            assert sm_app_lnk.is_file(), f"Start Menu shortcut missing: {sm_app_lnk}"
            assert sm_uninst_lnk.is_file(), f"Start Menu uninstall shortcut missing: {sm_uninst_lnk}"
            sm_target, sm_wd = _resolve_shortcut_target(sm_app_lnk)
            assert Path(sm_target).resolve() == installed_exe.resolve(), f"Start Menu target mismatch: {sm_target}"
            assert Path(sm_wd).resolve() == install_dir.resolve()

            desk_note = "preexisting-skipped"
            if not preexisting_desktop_lnk:
                assert desktop_lnk.is_file(), f"Desktop shortcut missing: {desktop_lnk}"
                d_target, _ = _resolve_shortcut_target(desktop_lnk)
                assert Path(d_target).resolve() == installed_exe.resolve(), f"Desktop target mismatch: {d_target}"
                desk_note = "verified"

            _record("6-7. Start Menu & Desktop shortcuts resolve to installed exe", True, time.time() - t0, f"desktop={desk_note}")

            # 5, 8, 9, 10, 12, 13. Launch installed exe WITHOUT Python or FFmpeg on PATH
            t0 = time.time()
            clean_env = _build_clean_env(local_app, user_root)
            copied_proj = tmp_path / "existing_compat.json"
            if SAMPLE_PROJ.is_file():
                shutil.copy2(SAMPLE_PROJ, copied_proj)
            diag1 = tmp_path / "diag_no_ff.json"
            cmd1 = [str(sm_target), "--diagnostic-json", str(diag1), "--auto-close-ms", "800"]
            if copied_proj.is_file():
                cmd1.extend(["--project", str(copied_proj)])
            r1 = subprocess.run(cmd1, env=clean_env, capture_output=True, text=True, timeout=90, check=False)
            assert r1.returncode == 0, f"Installed exe exited {r1.returncode}: {r1.stderr}"
            d1 = json.loads(diag1.read_text(encoding="utf-8"))
            assert d1["packaged_mode"] is True and d1["window_visible"] is True
            assert Path(d1["bundle_dir"]).resolve() == install_dir.resolve()
            assert d1["ffmpeg"]["both_available"] is False
            assert "Missing" in d1["status_hw_pill"]
            assert d1["project_save_reopen_ok"] is True
            assert d1["gemini_allow_api"] is False
            _record(
                "5,8-10,12-13. Installed exe launches sans Python/FFmpeg, opens & saves projects",
                True,
                time.time() - t0,
                f"pill='{d1['status_hw_pill']}' | startup={d1['startup_ms']}ms",
            )

            # 11. Configure external FFmpeg inside temp %LOCALAPPDATA% & verify workflows
            t0 = time.time()
            assert dev_ffmpeg and dev_ffprobe and REAL_CLIP.is_file()
            user_data_root = local_app / "AI Video Editor"
            state_file = user_data_root / "settings" / "studio_state.json"
            state_file.parent.mkdir(parents=True, exist_ok=True)
            state_file.write_text(
                json.dumps(
                    {
                        "external_ffmpeg_path": dev_ffmpeg,
                        "external_ffprobe_path": dev_ffprobe,
                        "preview_height": 720,
                        "gemini_allow_api": False,
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            diag2 = tmp_path / "diag_ext_ff.json"
            r2 = subprocess.run(
                [
                    str(installed_exe),
                    "--diagnostic-json",
                    str(diag2),
                    "--verify-media",
                    str(REAL_CLIP),
                    "--auto-close-ms",
                    "800",
                ],
                env=clean_env,
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )
            assert r2.returncode == 0, f"Installed workflow exited {r2.returncode}: {r2.stderr}"
            d2 = json.loads(diag2.read_text(encoding="utf-8"))
            assert d2["ffmpeg"]["both_available"] is True
            assert Path(d2["ffmpeg"]["ffmpeg_path"]).resolve() == Path(dev_ffmpeg).resolve()
            assert d2["workflow"]["h264_cpu"]["passed"] is True
            assert d2["workflow"]["h265"]["passed"] is True
            _record(
                "11. External FFmpeg config works on installed application",
                True,
                time.time() - t0,
                f"pill='{d2['status_hw_pill']}' | cpu=h264 | h265=hevc",
            )

            # Create sentinel user data across ALL user-data buckets to prove Upgrade & Uninstall preservation
            sentinel_files = {
                "settings": state_file,
                "project": user_data_root / "output" / "projects" / "user_important_project.json",
                "autosave": user_data_root / "autosaves" / "recovery_snap_01.json",
                "model": user_data_root / "models" / "whisper" / "custom_model_marker.bin",
                "log": user_data_root / "logs" / "session_history.log",
            }
            sentinel_files["project"].parent.mkdir(parents=True, exist_ok=True)
            sentinel_files["autosave"].parent.mkdir(parents=True, exist_ok=True)
            sentinel_files["model"].parent.mkdir(parents=True, exist_ok=True)
            sentinel_files["log"].parent.mkdir(parents=True, exist_ok=True)
            sentinel_files["project"].write_text('{"project_name": "PreserveMe"}', encoding="utf-8")
            sentinel_files["autosave"].write_text('{"snapshot": 1}', encoding="utf-8")
            sentinel_files["model"].write_bytes(b"WHISPER_MODEL_SENTINEL_DATA")
            sentinel_files["log"].write_text("log entry preserved\n", encoding="utf-8")
            sentinel_hashes = {k: _sha256(p) for k, p in sentinel_files.items()}

            # 17. Upgrade install over existing installation preserves settings and projects
            t0 = time.time()
            res_upg = subprocess.run(
                [
                    str(SETUP_EXE),
                    "/VERYSILENT",
                    "/SUPPRESSMSGBOXES",
                    "/NORESTART",
                    f"/DIR={str(install_dir)}",
                    f"/GROUP={test_group_name}",
                    tasks_arg,
                ],
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )
            assert res_upg.returncode == 0, f"Upgrade install failed: {res_upg.returncode}"
            assert installed_exe.is_file()
            for k, p in sentinel_files.items():
                assert p.is_file() and _sha256(p) == sentinel_hashes[k], f"Upgrade modified user data '{k}'"
            # Re-verify installed exe still reads preserved settings after upgrade
            diag_upg = tmp_path / "diag_after_upgrade.json"
            r_u = subprocess.run(
                [str(installed_exe), "--diagnostic-json", str(diag_upg), "--auto-close-ms", "700"],
                env=clean_env,
                capture_output=True,
                text=True,
                timeout=90,
                check=False,
            )
            assert r_u.returncode == 0
            assert json.loads(diag_upg.read_text(encoding="utf-8"))["ffmpeg"]["both_available"] is True
            _record(
                "17. Upgrade installation preserves settings, projects, autosaves & models",
                True,
                time.time() - t0,
                f"preserved={len(sentinel_files)}/5 sentinel artifacts",
            )

            # 14 & 15. Uninstaller removes application files & shortcuts while preserving ALL user data
            t0 = time.time()
            # Re-snapshot hashes right before uninstall (r_u app launch saved window geometry on close)
            pre_uninst_hashes = {k: _sha256(p) for k, p in sentinel_files.items()}
            res_uninst = subprocess.run(
                [str(uninst_exe), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            assert res_uninst.returncode == 0, f"Uninstaller failed: {res_uninst.returncode}"
            assert _wait_for_uninstall_cleanup(installed_exe), "Installed executable still exists after uninstall"
            assert not sm_app_lnk.exists(), "Start Menu app shortcut survived uninstall"
            if not preexisting_desktop_lnk:
                assert not desktop_lnk.exists(), "Desktop shortcut survived uninstall"
            for k, p in sentinel_files.items():
                assert p.is_file() and _sha256(p) == pre_uninst_hashes[k], f"Uninstaller deleted/modified user data '{k}'!"
            st_data = json.loads(state_file.read_text(encoding="utf-8"))
            assert st_data.get("preview_height") == 720 and st_data.get("external_ffmpeg_path") == dev_ffmpeg
            _record(
                "14-15. Uninstaller removes app/shortcuts & preserves 100% user data",
                True,
                time.time() - t0,
                "exeRemoved=True | userDataPreserved=5/5",
            )

            # 16. Reinstallation after uninstall works cleanly
            t0 = time.time()
            pre_reinst_hashes = {k: _sha256(p) for k, p in sentinel_files.items()}
            res_reinst = subprocess.run(
                [
                    str(SETUP_EXE),
                    "/VERYSILENT",
                    "/SUPPRESSMSGBOXES",
                    "/NORESTART",
                    f"/DIR={str(install_dir)}",
                    f"/GROUP={test_group_name}",
                    tasks_arg,
                ],
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )
            assert res_reinst.returncode == 0 and installed_exe.is_file()
            for k, p in sentinel_files.items():
                assert p.is_file() and _sha256(p) == pre_reinst_hashes[k]
            diag_re = tmp_path / "diag_reinstall.json"
            r_re = subprocess.run(
                [str(installed_exe), "--diagnostic-json", str(diag_re), "--auto-close-ms", "700"],
                env=clean_env,
                capture_output=True,
                text=True,
                timeout=90,
                check=False,
            )
            assert r_re.returncode == 0
            d_re = json.loads(diag_re.read_text(encoding="utf-8"))
            assert d_re["ffmpeg"]["both_available"] is True
            for k, p in sentinel_files.items():
                if k != "settings":
                    assert p.is_file() and _sha256(p) == pre_reinst_hashes[k]
            _record(
                "16. Reinstallation works and reconnects to preserved user data",
                True,
                time.time() - t0,
                f"startup={d_re['startup_ms']}ms | ffmpeg=preserved",
            )
        finally:
            # Always uninstall via the latest unins*.exe cleanly so no test shortcuts/registry keys remain
            for candidate_uninst in sorted(install_dir.glob("unins*.exe"), reverse=True):
                subprocess.run(
                    [str(candidate_uninst), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"],
                    capture_output=True,
                    timeout=120,
                    check=False,
                )
                _wait_for_uninstall_cleanup(candidate_uninst, timeout_sec=10.0)
            _wait_for_uninstall_cleanup(installed_exe, timeout_sec=10.0)
            if not preexisting_desktop_lnk and desktop_lnk.exists():
                desktop_lnk.unlink(missing_ok=True)
            if start_menu_group.exists():
                shutil.rmtree(start_menu_group, ignore_errors=True)

    # Final safety guard: verify host real %LOCALAPPDATA%\AI Video Editor\ & raw_footage were untouched
    try:
        assert _snapshot_tree(host_localappdata_app) == host_userdata_before, "Host %LOCALAPPDATA% data changed!"
        if host_clip_sha_before:
            assert _sha256(REAL_CLIP) == host_clip_sha_before, "Raw footage modified!"
    except Exception as exc:
        _record("Host data & raw footage non-destructive guard", False, 0.0, str(exc))
        return 1

    passed = sum(1 for _, ok, _, _ in RESULTS if ok)
    total = len(RESULTS)
    print(f"\nPhase 14C Installer Summary: {passed}/{total} checks passed.")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(run_all_tests())
