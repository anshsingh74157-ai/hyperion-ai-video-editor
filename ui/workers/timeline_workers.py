"""
Asynchronous Phase 13C Timeline Workers:
1. AudioEnvelopeWorker: fast FFmpeg f32le PCM downsampled waveform peaks for instant NLE painting.
2. ThumbnailStripWorker: lightweight 48px filmstrip tiles for timeline video clips.
3. SequencePreviewWorker: background CreativeEngine preview render (`quality="preview"`) with cache check.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import threading
from pathlib import Path
from typing import Optional

import numpy as np
from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, Signal, Slot

from config.runtime_paths import windows_subprocess_flags
from config.settings import get_settings
from core.color_enhancement import render_color_before_after_preview
from core.creative_engine import render_creative_project
from core.creative_timeline import ColorGradeConfig, CreativeProject
from core.ffmpeg_runner import FFmpegRunner
from core.metadata import extract_metadata


def _short_path_hash(path: Path) -> str:
    st = path.stat() if path.exists() else None
    key = f"{path.resolve()}|{st.st_size if st else 0}|{st.st_mtime_ns if st else 0}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:10]


class _WaveformSignals(QObject):
    ready = Signal(str, list)   # source_path_str, list[float] peaks (0..1)
    job_done = Signal(str)


class AudioEnvelopeWorker(QRunnable):
    """Extracts 120 normalized RMS amplitude bars via FFmpeg PCM pipe without blocking GUI."""

    def __init__(self, job_key: str, source_path: Path, bins: int = 120):
        super().__init__()
        self.setAutoDelete(True)
        self.job_key = job_key
        self.source_path = Path(source_path).resolve()
        self.bins = bins
        self.signals = _WaveformSignals()

    def run(self) -> None:
        settings = get_settings()
        try:
            if not self.source_path.exists():
                return
            cache_dir = settings.previews_dir / "waveforms"
            cache_dir.mkdir(parents=True, exist_ok=True)
            tag = _short_path_hash(self.source_path)
            cache_file = cache_dir / f"{self.source_path.stem}_{tag}_env.json"

            if cache_file.exists():
                peaks = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(peaks, list) and peaks:
                    self.signals.ready.emit(str(self.source_path), peaks)
                    return

            meta = extract_metadata(self.source_path)
            if not meta.has_audio:
                return

            cmd = [
                settings.ffmpeg_bin,
                "-hide_banner", "-loglevel", "error",
                "-i", str(self.source_path),
                "-vn", "-ac", "1", "-ar", "4000",
                "-f", "f32le", "pipe:1",
            ]
            proc = subprocess.run(
                cmd,
                capture_output=True,
                check=False,
                timeout=30,
                creationflags=windows_subprocess_flags(),
            )
            if proc.returncode != 0 or not proc.stdout:
                return

            samples = np.frombuffer(proc.stdout, dtype=np.float32)
            if samples.size == 0:
                return

            chunks = np.array_split(np.abs(samples), self.bins)
            raw_peaks = [float(np.percentile(c, 92)) if c.size > 0 else 0.0 for c in chunks]
            top = max(raw_peaks) if raw_peaks else 1.0
            scale = top if top > 1e-5 else 1.0
            norm_peaks = [round(min(1.0, max(0.05, p / scale)), 3) for p in raw_peaks]

            cache_file.write_text(json.dumps(norm_peaks), encoding="utf-8")
            self.signals.ready.emit(str(self.source_path), norm_peaks)
        except Exception:
            pass
        finally:
            self.signals.job_done.emit(self.job_key)


class _StripSignals(QObject):
    ready = Signal(str, str)   # source_path_str, strip_jpg_path_str
    job_done = Signal(str)


class ThumbnailStripWorker(QRunnable):
    """Extracts a lightweight 5-frame horizontal filmstrip image (48px tall) for timeline clips."""

    def __init__(self, job_key: str, source_path: Path, frames: int = 5):
        super().__init__()
        self.setAutoDelete(True)
        self.job_key = job_key
        self.source_path = Path(source_path).resolve()
        self.frames = frames
        self.signals = _StripSignals()

    def run(self) -> None:
        settings = get_settings()
        try:
            if not self.source_path.exists():
                return
            strips_dir = settings.previews_dir / "strips"
            strips_dir.mkdir(parents=True, exist_ok=True)
            tag = _short_path_hash(self.source_path)
            strip_file = strips_dir / f"{self.source_path.stem}_{tag}_strip.jpg"
            if strip_file.exists() and strip_file.stat().st_size > 256:
                self.signals.ready.emit(str(self.source_path), str(strip_file))
                return

            meta = extract_metadata(self.source_path)
            if not meta.has_video:
                return
            dur = max(0.5, float(meta.duration_seconds or 1.0))
            rate = max(0.05, self.frames / dur)
            runner = FFmpegRunner()
            runner.run_ffmpeg(
                [
                    "-i", str(self.source_path),
                    "-vf", f"fps={rate:.4f},scale=-2:48,tile={self.frames}x1",
                    "-frames:v", "1",
                    "-q:v", "4",
                    str(strip_file),
                ],
                description=f"Timeline filmstrip for {self.source_path.name}",
                show_progress=False,
                timeout=30,
            )
            if strip_file.exists():
                self.signals.ready.emit(str(self.source_path), str(strip_file))
        except Exception:
            pass
        finally:
            self.signals.job_done.emit(self.job_key)


class _SeqPreviewSignals(QObject):
    started = Signal(str)         # timeline_hash
    ready = Signal(str, str)      # preview_video_path_str, timeline_hash
    failed = Signal(str, str)     # error_message, timeline_hash
    job_done = Signal(str)


class SequencePreviewWorker(QRunnable):
    """Renders low-resolution stitched CreativeProject sequence preview off the GUI thread."""

    def __init__(self, job_key: str, preview_project: CreativeProject, timeline_hash: str):
        super().__init__()
        self.setAutoDelete(True)
        self.job_key = job_key
        self.preview_project = preview_project
        self.timeline_hash = timeline_hash
        self.cancel_event = threading.Event()
        self.signals = _SeqPreviewSignals()

    def request_cancel(self) -> None:
        self.cancel_event.set()

    def run(self) -> None:
        settings = get_settings()
        try:
            self.signals.started.emit(self.timeline_hash)
            seq_dir = settings.previews_dir / "sequences"
            seq_dir.mkdir(parents=True, exist_ok=True)
            safe_name = "".join(
                c if c.isalnum() or c in "-_" else "_" for c in self.preview_project.project_name
            ).strip("_") or "sequence"
            out_path = seq_dir / f"{safe_name}_{self.timeline_hash}_preview.mp4"

            if out_path.exists() and out_path.stat().st_size > 2048:
                self.signals.ready.emit(str(out_path), self.timeline_hash)
                return

            rendered = render_creative_project(
                self.preview_project,
                aspect_ratio=self.preview_project.aspect_ratio,
                quality="preview",
                output_path=out_path,
                overwrite=True,
                cancel_event=self.cancel_event,
            )
            if not self.cancel_event.is_set():
                self.signals.ready.emit(str(rendered), self.timeline_hash)
        except Exception as exc:
            if not self.cancel_event.is_set():
                self.signals.failed.emit(str(exc), self.timeline_hash)
        finally:
            self.signals.job_done.emit(self.job_key)


class _CompareSignals(QObject):
    ready = Signal(str)
    failed = Signal(str)
    job_done = Signal(str)


class ColorCompareWorker(QRunnable):
    """Generates a split Before/After grade comparison PNG asynchronously."""

    def __init__(
        self,
        job_key: str,
        source_path: Path,
        grade: ColorGradeConfig,
        time_sec: float = 1.0,
    ):
        super().__init__()
        self.setAutoDelete(True)
        self.job_key = job_key
        self.source_path = Path(source_path).resolve()
        self.grade = grade.model_copy(deep=True)
        self.time_sec = float(time_sec)
        self.signals = _CompareSignals()

    def run(self) -> None:
        settings = get_settings()
        try:
            tag = _short_path_hash(self.source_path)
            out_p = settings.previews_dir / f"{self.source_path.stem}_{tag}_before_after.png"
            res = render_color_before_after_preview(
                self.source_path,
                config=self.grade,
                time_sec=self.time_sec,
                width=854,
                output_path=out_p,
                overwrite=True,
            )
            self.signals.ready.emit(str(res))
        except Exception as exc:
            self.signals.failed.emit(str(exc))
        finally:
            self.signals.job_done.emit(self.job_key)


class TimelineWorkerPool(QObject):
    """Manages async waveform/strip/sequence-preview workers with deduplication & clean teardown."""

    def __init__(self, max_workers: int = 2, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(max(1, min(3, int(max_workers))))
        # Serialize heavy multi-clip sequence preview renders cleanly on 4GB VRAM GPU
        self.seq_pool = QThreadPool(self)
        self.seq_pool.setMaxThreadCount(1)
        self._lock = threading.Lock()
        self._live: dict[str, QRunnable] = {}

    @Slot(str)
    def _on_done(self, job_key: str) -> None:
        with self._lock:
            self._live.pop(job_key, None)

    def submit_waveform(self, source_path: Path) -> Optional[AudioEnvelopeWorker]:
        p = Path(source_path).resolve()
        key = f"wave:{str(p).lower()}"
        with self._lock:
            if key in self._live:
                return None
            worker = AudioEnvelopeWorker(key, p)
            worker.signals.job_done.connect(self._on_done, Qt.ConnectionType.QueuedConnection)
            self._live[key] = worker
        return worker

    def submit_strip(self, source_path: Path) -> Optional[ThumbnailStripWorker]:
        p = Path(source_path).resolve()
        key = f"strip:{str(p).lower()}"
        with self._lock:
            if key in self._live:
                return None
            worker = ThumbnailStripWorker(key, p)
            worker.signals.job_done.connect(self._on_done, Qt.ConnectionType.QueuedConnection)
            self._live[key] = worker
        return worker

    def submit_sequence_preview(self, preview_project: CreativeProject, timeline_hash: str) -> Optional[SequencePreviewWorker]:
        key = f"seq:{timeline_hash}"
        with self._lock:
            if key in self._live:
                return None
            worker = SequencePreviewWorker(key, preview_project, timeline_hash)
            worker.signals.job_done.connect(self._on_done, Qt.ConnectionType.QueuedConnection)
            self._live[key] = worker
        return worker

    def submit_color_compare(
        self,
        source_path: Path,
        grade: ColorGradeConfig,
        time_sec: float = 1.0,
    ) -> Optional[ColorCompareWorker]:
        p = Path(source_path).resolve()
        key = f"cmp:{str(p).lower()}"
        with self._lock:
            if key in self._live:
                return None
            worker = ColorCompareWorker(key, p, grade, time_sec=time_sec)
            worker.signals.job_done.connect(self._on_done, Qt.ConnectionType.QueuedConnection)
            self._live[key] = worker
        return worker

    def start(self, worker: QRunnable) -> None:
        if isinstance(worker, SequencePreviewWorker):
            self.seq_pool.start(worker)
        else:
            self.pool.start(worker)

    def cancel_all(self) -> None:
        with self._lock:
            for worker in list(self._live.values()):
                if hasattr(worker, "request_cancel"):
                    worker.request_cancel()

    def wait_for_done(self, timeout_ms: int = 3000) -> None:
        self.cancel_all()
        self.pool.waitForDone(timeout_ms)
        self.seq_pool.waitForDone(timeout_ms)
