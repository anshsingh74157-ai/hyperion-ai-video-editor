"""
Real local voice dictation controller for HYPERION AI Instructor Bar.

Uses PySide6 Qt Multimedia (QAudioSource, 16 kHz mono Int16 PCM) to record into a
temporary WAV file and transcribes locally via the already-cached faster-whisper
model (`allow_model_download=False`, CPU INT8). Never fakes audio or downloads
models silently; stays completely idle (zero mic / CPU) until requested.
"""

from __future__ import annotations

import os
import tempfile
import threading
import wave
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QBuffer, QIODevice, QObject, QRunnable, QThreadPool, Qt, Signal
from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices


def _is_local_whisper_cached(model_size: str = "base") -> bool:
    """Check local HuggingFace cache + user-data whisper dir without network access."""
    hf_hub = Path.home() / ".cache" / "huggingface" / "hub"
    if (hf_hub / f"models--Systran--faster-whisper-{model_size}").exists():
        return True
    try:
        from config.runtime_paths import get_user_data_dir

        ud = Path(get_user_data_dir()) / "models" / "whisper"
        if ud.exists() and any(ud.rglob(f"*{model_size}*")):
            return True
    except Exception:
        pass
    return False


def probe_dictation_availability(model_size: str = "base") -> tuple[bool, str]:
    """Return (available, human_reason) without opening any microphone."""
    try:
        inputs = QMediaDevices.audioInputs()
    except Exception as exc:
        return False, f"Audio input unavailable ({type(exc).__name__})."
    if not inputs:
        return False, "No microphone detected on this system."
    if not _is_local_whisper_cached(model_size):
        return False, f"Local Whisper '{model_size}' cache not found (no auto-download)."
    return True, f"Local dictation ready ({model_size}, CPU INT8)."


class _DictateSignals(QObject):
    done = Signal(int, str)     # session_id, transcribed_text
    error = Signal(int, str)    # session_id, message


class _TranscribeTask(QRunnable):
    def __init__(self, session_id: int, wav_path: Path, model_size: str, cancel_evt: threading.Event):
        super().__init__()
        self.setAutoDelete(True)
        self.session_id = session_id
        self.wav_path = wav_path
        self.model_size = model_size
        self.cancel_evt = cancel_evt
        self.signals = _DictateSignals()

    def run(self) -> None:
        try:
            if self.cancel_evt.is_set():
                return
            from core.transcriber import transcribe_audio

            tmp_srt = self.wav_path.with_suffix(".srt")
            res = transcribe_audio(
                self.wav_path,
                output_srt=tmp_srt,
                language=None,
                model_size=self.model_size,
                device="cpu",
                compute_type="int8",
                overwrite=True,
                allow_model_download=False,
            )
            if self.cancel_evt.is_set():
                return
            text = " ".join(seg.text.strip() for seg in res.segments if seg.text.strip()).strip()
            self.signals.done.emit(self.session_id, text)
            try:
                tmp_srt.unlink(missing_ok=True)
            except Exception:
                pass
        except Exception as exc:
            if not self.cancel_evt.is_set():
                self.signals.error.emit(self.session_id, str(exc))
        finally:
            try:
                self.wav_path.unlink(missing_ok=True)
            except Exception:
                pass


class VoiceDictationController(QObject):
    """Non-blocking Qt Multimedia recorder paired with cached local Whisper CPU INT8."""

    state_changed = Signal(str)    # "idle" | "listening" | "transcribing"
    text_ready = Signal(str)
    error_occurred = Signal(str)

    def __init__(self, model_size: str = "base", parent: Optional[QObject] = None):
        super().__init__(parent)
        self._model_size = model_size
        self._audio_source: Optional[QAudioSource] = None
        self._buffer: Optional[QBuffer] = None
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._session_id = 0
        self._cancel_evt = threading.Event()
        self._state = "idle"
        self._sample_rate = 16000

    def is_available(self) -> tuple[bool, str]:
        return probe_dictation_availability(self._model_size)

    def state(self) -> str:
        return self._state

    def start(self) -> bool:
        if self._state != "idle":
            return False
        ok, reason = self.is_available()
        if not ok:
            self.error_occurred.emit(reason)
            return False
        try:
            dev = QMediaDevices.defaultAudioInput()
            fmt = QAudioFormat()
            fmt.setSampleRate(16000)
            fmt.setChannelCount(1)
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            if not dev.isFormatSupported(fmt):
                fmt = dev.preferredFormat()
                fmt.setChannelCount(1)
                fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            self._sample_rate = int(fmt.sampleRate() or 16000)

            buf = QBuffer(self)
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            src = QAudioSource(dev, fmt, self)
            src.start(buf)
            self._buffer = buf
            self._audio_source = src
            self._session_id += 1
            self._cancel_evt = threading.Event()
            self._state = "listening"
            self.state_changed.emit("listening")
            return True
        except Exception as exc:
            self._cleanup_audio()
            self.error_occurred.emit(f"Microphone error: {exc}")
            return False

    def stop_and_transcribe(self) -> None:
        if self._state != "listening":
            return
        raw_bytes = b""
        if self._audio_source is not None:
            try:
                self._audio_source.stop()
            except Exception:
                pass
        if self._buffer is not None:
            try:
                self._buffer.close()
                raw_bytes = bytes(self._buffer.data())
            except Exception:
                raw_bytes = b""
        self._cleanup_audio()

        if len(raw_bytes) < 3200:
            self._state = "idle"
            self.state_changed.emit("idle")
            self.error_occurred.emit("Recording was too short to transcribe.")
            return

        fd, tmp_name = tempfile.mkstemp(prefix="hyperion_dict_", suffix=".wav")
        os.close(fd)
        wav_path = Path(tmp_name)
        try:
            with wave.open(str(wav_path), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(self._sample_rate)
                wf.writeframes(raw_bytes)
        except Exception as exc:
            wav_path.unlink(missing_ok=True)
            self._state = "idle"
            self.state_changed.emit("idle")
            self.error_occurred.emit(f"Audio buffer write failed: {exc}")
            return

        self._state = "transcribing"
        self.state_changed.emit("transcribing")
        sid = self._session_id
        task = _TranscribeTask(sid, wav_path, self._model_size, self._cancel_evt)
        task.signals.done.connect(self._on_done, Qt.ConnectionType.QueuedConnection)
        task.signals.error.connect(self._on_error, Qt.ConnectionType.QueuedConnection)
        self._pool.start(task)

    def cancel(self) -> None:
        self._session_id += 1
        self._cancel_evt.set()
        if self._audio_source is not None:
            try:
                self._audio_source.stop()
            except Exception:
                pass
        self._cleanup_audio()
        if self._state != "idle":
            self._state = "idle"
            self.state_changed.emit("idle")

    def _on_done(self, sid: int, text: str) -> None:
        if sid != self._session_id:
            return
        self._state = "idle"
        self.state_changed.emit("idle")
        if text:
            self.text_ready.emit(text)
        else:
            self.error_occurred.emit("No speech recognized.")

    def _on_error(self, sid: int, msg: str) -> None:
        if sid != self._session_id:
            return
        self._state = "idle"
        self.state_changed.emit("idle")
        self.error_occurred.emit(msg)

    def _cleanup_audio(self) -> None:
        self._audio_source = None
        self._buffer = None

    def shutdown(self, wait_ms: int = 1500) -> None:
        self.cancel()
        self._pool.waitForDone(wait_ms)
