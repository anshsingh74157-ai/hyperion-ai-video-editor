from collections import deque
import json
import logging
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional, Union
from tqdm import tqdm
from config.runtime_paths import windows_subprocess_flags
from config.settings import get_settings

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] [%(name)s]: %(message)s",
    datefmt="%H:%M:%S"
)
logger = logging.getLogger("FFmpegRunner")

# Shared FFmpeg filter prefix to bake non-square SAR into square 1:1 pixels (divisible by 2)
SAR_NORMALIZE_FILTER = "scale='trunc(iw*sar/2)*2':ih,setsar=1"


class FFmpegError(Exception):
    """Raised when an FFmpeg or FFprobe command fails."""
    def __init__(self, message: str, stderr: str = "", command: list[str] = None):
        super().__init__(message)
        self.stderr = stderr
        self.command = command or []


class FFmpegCanceledError(FFmpegError):
    """Raised when a running FFmpeg operation is safely canceled via cancel_event."""
    pass


class FFmpegRunner:
    def __init__(self):
        self.settings = get_settings()

    def _normalize_args(self, args: list[Union[str, Path]]) -> list[str]:
        return [str(arg) for arg in args]

    def run_ffmpeg(
        self,
        args: list[Union[str, Path]],
        description: str = "",
        timeout: Optional[int] = None,
        total_duration: Optional[float] = None,
        show_progress: bool = True,
        progress_callback: Optional[Callable[[float], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> subprocess.CompletedProcess:
        """
        Execute an FFmpeg command with live -progress pipe:1 monitoring,
        bounded stderr memory buffer (safe for 30-60 min videos), and configurable timeout.
        """
        effective_timeout = timeout if timeout is not None else self.settings.ffmpeg_timeout_sec
        norm_args = self._normalize_args(args)
        use_progress_pipe = (total_duration is not None and total_duration > 0) or (progress_callback is not None)

        cmd = [self.settings.ffmpeg_bin, "-hide_banner", "-y"]
        if use_progress_pipe:
            cmd.extend(["-nostats", "-progress", "pipe:1"])
        cmd.extend(norm_args)

        if description:
            logger.info("Executing FFmpeg: %s", description)
        logger.debug("Full command: %s", " ".join(cmd))

        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE if use_progress_pipe else subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=windows_subprocess_flags(),
            )
        except FileNotFoundError as e:
            raise FFmpegError(
                f"FFmpeg binary not found at '{self.settings.ffmpeg_bin}'. Ensure bundled or PATH FFmpeg is available.",
                command=cmd,
            ) from e

        # Bounded stderr ring buffer keeps RAM flat even on hour-long encodes
        stderr_tail: deque[str] = deque(maxlen=250)

        def _drain_stderr():
            if proc.stderr is None:
                return
            for line in proc.stderr:
                stderr_tail.append(line.rstrip("\r\n"))

        stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
        stderr_thread.start()

        timed_out = False
        canceled = False
        done_event = threading.Event()

        def _watchdog():
            nonlocal timed_out
            timed_out = True
            try:
                proc.kill()
            except Exception:
                pass

        def _cancel_monitor():
            nonlocal canceled
            while not done_event.is_set() and proc.poll() is None:
                if cancel_event is not None and cancel_event.wait(0.1):
                    canceled = True
                    try:
                        proc.kill()
                    except Exception:
                        pass
                    return

        timer = threading.Timer(effective_timeout, _watchdog) if effective_timeout and effective_timeout > 0 else None
        if timer:
            timer.start()

        cancel_thread = (
            threading.Thread(target=_cancel_monitor, daemon=True)
            if cancel_event is not None
            else None
        )
        if cancel_thread:
            cancel_thread.start()

        pbar = None
        if use_progress_pipe and show_progress and total_duration and total_duration > 0:
            pbar = tqdm(
                total=round(total_duration, 2),
                desc=description[:36] if description else "FFmpeg",
                unit="s",
                leave=False,
            )

        last_sec = 0.0
        try:
            if use_progress_pipe and proc.stdout is not None:
                for raw_line in proc.stdout:
                    line = raw_line.strip()
                    if line.startswith("out_time_us="):
                        val_str = line.split("=", 1)[1]
                        if val_str.isdigit():
                            cur_sec = int(val_str) / 1_000_000.0
                            if total_duration and total_duration > 0:
                                clamped = min(cur_sec, total_duration)
                                delta = max(0.0, clamped - last_sec)
                                if pbar and delta > 0:
                                    pbar.update(round(delta, 2))
                                last_sec = max(last_sec, clamped)
                                if progress_callback:
                                    progress_callback(min(100.0, (clamped / total_duration) * 100.0))
                            elif progress_callback:
                                progress_callback(cur_sec)
                    elif line == "progress=end":
                        if pbar and total_duration and last_sec < total_duration:
                            pbar.update(round(total_duration - last_sec, 2))
                        if progress_callback and total_duration:
                            progress_callback(100.0)
            returncode = proc.wait()
        finally:
            done_event.set()
            if timer:
                timer.cancel()
            if pbar:
                pbar.close()
            stderr_thread.join(timeout=5)
            if cancel_thread:
                cancel_thread.join(timeout=2)

        stderr_text = "\n".join(stderr_tail)

        if canceled:
            raise FFmpegCanceledError(
                f"FFmpeg operation canceled: {description}",
                stderr=stderr_text,
                command=cmd,
            )

        if timed_out:
            raise FFmpegError(
                f"FFmpeg operation timed out after {effective_timeout}s: {description}",
                stderr=stderr_text,
                command=cmd,
            )

        if returncode != 0:
            tail_lines = list(stderr_tail)[-12:]
            tail_stderr = "\n".join(tail_lines) if tail_lines else "No stderr output."
            error_msg = f"FFmpeg failed with exit code {returncode} for: {description}\nTail error:\n{tail_stderr}"
            logger.error(error_msg)
            raise FFmpegError(error_msg, stderr=stderr_text, command=cmd)

        logger.debug("FFmpeg completed successfully: %s", description)
        return subprocess.CompletedProcess(cmd, returncode, stdout="", stderr=stderr_text)

    def run_ffprobe(
        self,
        target_file: Union[str, Path],
        extra_args: list[Union[str, Path]] = None
    ) -> dict[str, Any]:
        """
        Run FFprobe on a media file and return the parsed JSON representation.
        """
        path = Path(target_file)
        if not path.exists():
            raise FileNotFoundError(f"Media file does not exist: {path}")

        cmd = [
            self.settings.ffprobe_bin,
            "-hide_banner",
            "-v", "quiet",
            "-print_format", "json",
            "-show_format",
            "-show_streams",
            str(path)
        ]

        if extra_args:
            cmd.extend(self._normalize_args(extra_args))

        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
                check=False,
                creationflags=windows_subprocess_flags(),
            )
        except Exception as e:
            raise FFmpegError(f"Failed to execute FFprobe on '{path}': {e}", command=cmd) from e

        if result.returncode != 0:
            raise FFmpegError(f"FFprobe failed for file: {path}", stderr=result.stderr, command=cmd)

        try:
            return json.loads(result.stdout)
        except json.JSONDecodeError as e:
            raise FFmpegError(f"Failed to parse FFprobe JSON output: {e}\nRaw stdout: {result.stdout}") from e
