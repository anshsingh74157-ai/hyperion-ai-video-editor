"""
Thread-safe PySide6 background workers for media import, metadata extraction,
thumbnails/waveforms, and FFmpeg proxy generation (360p / 480p / 720p).
Designed for Ryzen 5 5600H / 16GB RAM / RTX 3050 (capped worker concurrency + duplicate-job guard).
"""

from __future__ import annotations

import os
from pathlib import Path
import threading
from typing import Iterable, Optional
from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, Signal, Slot

from config.settings import get_settings
from core.creative_timeline import MediaBinAsset
from core.ffmpeg_runner import FFmpegCanceledError
from core.media_ingestion import (
    AUDIO_EXTENSIONS,
    IMAGE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    inspect_single_media_file,
)
from core.preview import generate_video_preview


ALL_SUPPORTED_MEDIA_EXTENSIONS = VIDEO_EXTENSIONS | AUDIO_EXTENSIONS | IMAGE_EXTENSIONS


def expand_media_paths(raw_paths: Iterable[Path]) -> list[Path]:
    """Expand dropped or selected files/directories deterministically to supported media files."""
    results: list[Path] = []
    seen: set[str] = set()
    for item in raw_paths:
        p = Path(item).resolve()
        if not p.exists():
            continue
        if p.is_dir():
            for child in sorted(p.rglob("*")):
                if child.is_file() and child.suffix.lower() in ALL_SUPPORTED_MEDIA_EXTENSIONS:
                    key = str(child.resolve()).lower() if os.name == "nt" else str(child.resolve())
                    if key not in seen:
                        seen.add(key)
                        results.append(child.resolve())
        elif p.is_file():
            key = str(p).lower() if os.name == "nt" else str(p)
            if key not in seen:
                seen.add(key)
                results.append(p)
    return results


def default_folder_for_asset(media_type: str, category: str) -> str:
    if media_type == "audio":
        return "Audio"
    if media_type == "image":
        return "Images"
    if "broll" in (category or "").lower():
        return "B-Roll"
    return "Video"


class _ImportSignals(QObject):
    progress = Signal(int, int, str)       # done_count, total_count, current_filename
    asset_ready = Signal(object, str)      # MediaBinAsset (without final id), job_key
    duplicate_skipped = Signal(str, str)   # file_name, existing_name
    file_failed = Signal(str, str)         # file_name, error_reason
    batch_finished = Signal(str, int, int, int)  # job_key, imported, duplicates, errors
    job_done = Signal(str)                 # job_key (emitted last for queued GUI cleanup)


class MediaImportWorker(QRunnable):
    """Background worker extracting metadata, SHA-256, thumbnails & waveforms off the GUI thread."""

    def __init__(
        self,
        job_key: str,
        file_paths: list[Path],
        existing_sha256_to_name: dict[str, str],
        target_folder: Optional[str],
        cancel_event: threading.Event,
        on_done_callback=None,
    ):
        super().__init__()
        self.setAutoDelete(True)
        self.job_key = job_key
        self.file_paths = file_paths
        self.existing_sha256_to_name = dict(existing_sha256_to_name)
        self.target_folder = target_folder
        self.cancel_event = cancel_event
        self._on_done_callback = on_done_callback
        self.signals = _ImportSignals()

    def run(self) -> None:
        imported = 0
        duplicates = 0
        errors = 0
        total = len(self.file_paths)
        seen_batch_shas: dict[str, str] = dict(self.existing_sha256_to_name)

        try:
            for idx, fpath in enumerate(self.file_paths, start=1):
                if self.cancel_event.is_set():
                    break
                self.signals.progress.emit(idx - 1, total, fpath.name)
                try:
                    ext = fpath.suffix.lower()
                    if ext not in ALL_SUPPORTED_MEDIA_EXTENSIONS:
                        raise ValueError(f"Unsupported format '{ext or 'none'}'")

                    ingested = inspect_single_media_file(
                        fpath,
                        asset_id=idx,
                        generate_preview=True,
                        generate_waveform=True,
                    )
                    if not ingested.usable:
                        raise ValueError("; ".join(ingested.issues) or "Media file is unusable")

                    if ingested.sha256 in seen_batch_shas:
                        duplicates += 1
                        self.signals.duplicate_skipped.emit(
                            fpath.name,
                            seen_batch_shas[ingested.sha256],
                        )
                        continue

                    seen_batch_shas[ingested.sha256] = fpath.name
                    folder = self.target_folder or default_folder_for_asset(
                        ingested.media_type,
                        ingested.category,
                    )
                    bin_asset = MediaBinAsset(
                        id=0,  # Assigned on main thread by StudioController
                        file_path=ingested.file_path,
                        file_name=ingested.file_name,
                        media_type=ingested.media_type,
                        folder=folder,
                        file_size_bytes=ingested.file_size_bytes,
                        sha256=ingested.sha256,
                        duration_seconds=ingested.duration_seconds,
                        width=ingested.width,
                        height=ingested.height,
                        display_width=ingested.display_width,
                        display_height=ingested.display_height,
                        fps=ingested.fps,
                        video_codec=ingested.video_codec,
                        audio_codec=ingested.audio_codec,
                        audio_channels=ingested.audio_channels,
                        audio_sample_rate=ingested.audio_sample_rate,
                        category=ingested.category,
                        thumbnail_path=ingested.thumbnail_path,
                        waveform_path=ingested.waveform_path,
                        usable=ingested.usable,
                        issues=list(ingested.issues),
                    )
                    imported += 1
                    self.signals.asset_ready.emit(bin_asset, self.job_key)
                except Exception as exc:
                    errors += 1
                    self.signals.file_failed.emit(fpath.name, str(exc))
                finally:
                    self.signals.progress.emit(idx, total, fpath.name)
        finally:
            self.signals.batch_finished.emit(self.job_key, imported, duplicates, errors)
            self.signals.job_done.emit(self.job_key)
            if self._on_done_callback:
                self._on_done_callback(self.job_key)


class _ProxySignals(QObject):
    progress = Signal(str, int, float)     # source_path_str, height, percent
    completed = Signal(str, int, str)      # source_path_str, height, proxy_path_str
    failed = Signal(str, int, str)         # source_path_str, height, error
    canceled = Signal(str, int)            # source_path_str, height
    job_done = Signal(str)                 # job_key


class ProxyGenerationWorker(QRunnable):
    """Runs FFmpeg proxy transcode asynchronously with live -progress callbacks and cancellation."""

    def __init__(
        self,
        job_key: str,
        source_path: Path,
        sha256: str,
        height: int,
        cancel_event: threading.Event,
        on_done_callback=None,
    ):
        super().__init__()
        self.setAutoDelete(True)
        self.job_key = job_key
        self.source_path = Path(source_path).resolve()
        self.sha256 = sha256 or "local"
        self.height = int(height)
        self.cancel_event = cancel_event
        self._on_done_callback = on_done_callback
        self.signals = _ProxySignals()

    def run(self) -> None:
        src_str = str(self.source_path)
        settings = get_settings()
        proxies_dir = settings.previews_dir / "proxies"
        proxies_dir.mkdir(parents=True, exist_ok=True)
        proxy_target = proxies_dir / f"{self.source_path.stem}_{self.sha256[:8]}_proxy_{self.height}p.mp4"
        bitrate = "600k" if self.height <= 360 else ("1M" if self.height <= 480 else "2.2M")

        try:
            if self.cancel_event.is_set():
                self.signals.canceled.emit(src_str, self.height)
                return

            if proxy_target.exists() and proxy_target.stat().st_size > 1024:
                # Re-use already built verified proxy for exact SHA + tier cleanly
                self.signals.progress.emit(src_str, self.height, 100.0)
                self.signals.completed.emit(src_str, self.height, str(proxy_target))
                return

            def _on_pct(pct: float) -> None:
                self.signals.progress.emit(src_str, self.height, float(pct))

            out_path = generate_video_preview(
                video_path=self.source_path,
                output_path=proxy_target,
                height=self.height,
                fps=30,
                bitrate=bitrate,
                overwrite=True,
                progress_callback=_on_pct,
                cancel_event=self.cancel_event,
                show_progress=False,
            )
            self.signals.completed.emit(src_str, self.height, str(out_path))
        except FFmpegCanceledError:
            if proxy_target.exists():
                try:
                    proxy_target.unlink()
                except Exception:
                    pass
            self.signals.canceled.emit(src_str, self.height)
        except Exception as exc:
            self.signals.failed.emit(src_str, self.height, str(exc))
        finally:
            self.signals.job_done.emit(self.job_key)
            if self._on_done_callback:
                self._on_done_callback(self.job_key)


class BackgroundTaskManager(QObject):
    """Coordinates bounded QThreadPool execution, duplicate job suppression & safe shutdown."""

    active_count_changed = Signal(int)

    def __init__(self, max_workers: int = 2, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(max(1, min(4, int(max_workers))))
        self._lock = threading.Lock()
        self._active_jobs: dict[str, threading.Event] = {}
        self._live_workers: dict[str, QRunnable] = {}

    def is_job_active(self, job_key: str) -> bool:
        with self._lock:
            return job_key in self._active_jobs

    def active_job_count(self) -> int:
        with self._lock:
            return len(self._active_jobs)

    @Slot(str)
    def _finish_job(self, job_key: str) -> None:
        with self._lock:
            self._active_jobs.pop(job_key, None)
            self._live_workers.pop(job_key, None)
            count = len(self._active_jobs)
        self.active_count_changed.emit(count)

    def start_import_batch(
        self,
        raw_paths: list[Path],
        existing_sha256_to_name: dict[str, str],
        target_folder: Optional[str] = None,
    ) -> Optional[MediaImportWorker]:
        expanded = expand_media_paths(raw_paths)
        if not expanded:
            return None

        batch_sig = "|".join(sorted(str(p).lower() for p in expanded))
        job_key = f"import:{hash(batch_sig)}"
        with self._lock:
            if job_key in self._active_jobs:
                return None
            cancel_ev = threading.Event()
            self._active_jobs[job_key] = cancel_ev
            count = len(self._active_jobs)

        self.active_count_changed.emit(count)
        worker = MediaImportWorker(
            job_key=job_key,
            file_paths=expanded,
            existing_sha256_to_name=existing_sha256_to_name,
            target_folder=target_folder,
            cancel_event=cancel_ev,
            on_done_callback=None,
        )
        worker.signals.job_done.connect(self._finish_job, Qt.ConnectionType.QueuedConnection)
        return worker

    def submit_import_worker(self, worker: MediaImportWorker) -> None:
        with self._lock:
            self._live_workers[worker.job_key] = worker
        self.pool.start(worker)

    def create_proxy_worker(
        self,
        source_path: Path,
        sha256: str,
        height: int,
    ) -> Optional[ProxyGenerationWorker]:
        resolved = str(Path(source_path).resolve())
        norm = resolved.lower() if os.name == "nt" else resolved
        job_key = f"proxy:{norm}:{int(height)}"
        with self._lock:
            if job_key in self._active_jobs:
                return None
            cancel_ev = threading.Event()
            self._active_jobs[job_key] = cancel_ev
            count = len(self._active_jobs)

        self.active_count_changed.emit(count)
        worker = ProxyGenerationWorker(
            job_key=job_key,
            source_path=Path(source_path),
            sha256=sha256,
            height=int(height),
            cancel_event=cancel_ev,
            on_done_callback=None,
        )
        worker.signals.job_done.connect(self._finish_job, Qt.ConnectionType.QueuedConnection)
        return worker

    def submit_proxy_worker(self, worker: ProxyGenerationWorker) -> None:
        with self._lock:
            self._live_workers[worker.job_key] = worker
        self.pool.start(worker)

    def cancel_all(self, wait_ms: int = 5000) -> None:
        with self._lock:
            events = list(self._active_jobs.values())
        for ev in events:
            ev.set()
        self.pool.waitForDone(wait_ms)
