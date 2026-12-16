# FFmpeg Distribution & Licensing Decision (Phase 14A)

## 1. Audited Local Build Configuration

Inspected on the development workstation (`2026-12-13`):

- **FFmpeg binary path:** `C:\ffmpeg\bin\ffmpeg.exe` (`231,390,720` bytes)
- **FFprobe binary path:** `C:\ffmpeg\bin\ffprobe.exe` (`231,174,144` bytes)
- **Version:** `ffmpeg version 2026-11-16-git-d35e13b9e0-full_build-www.gyan.dev`
- **Compiler:** `gcc 16.2.0 (Rev6, Built by MSYS2 project)`
- **Exact `./configure` flags:**
  `--enable-gpl --enable-version3 --enable-static --disable-w32threads --disable-autodetect --enable-cairo --enable-fontconfig --enable-iconv --enable-gnutls --enable-lcms2 --enable-libxml2 --enable-gmp --enable-bzlib --enable-lzma --enable-libsnappy --enable-zlib --enable-libcurl --enable-librabbitmq --enable-librist --enable-libsrt --enable-libssh --enable-libzmq --enable-avisynth --enable-libbluray --enable-libcaca --enable-libdvdnav --enable-libdvdread --enable-sdl2 --enable-vapoursynth --enable-libaribb24 --enable-libaribcaption --enable-libdav1d --enable-libdavs2 --enable-liblcevc-dec --enable-libopenjpeg --enable-libquirc --enable-libuavs3d --enable-libxevd --enable-libzvbi --enable-libastcenc --enable-liboapv --enable-libqrencode --enable-librav1e --enable-libsvtav1 --enable-libvvenc --enable-libwebp --enable-libx264 --enable-libx265 --enable-libxavs2 --enable-libxeve --enable-libxvid --enable-libaom --enable-libjxl --enable-libsvtjpegxs --enable-libvpx --enable-mediafoundation --enable-libass --enable-frei0r --enable-libfreetype --enable-libfribidi --enable-libharfbuzz --enable-liblensfun --enable-libopencolorio --enable-libvidstab --enable-libvmaf --enable-libzimg --enable-amf --enable-cuda-llvm --enable-cuvid --enable-dxva2 --enable-d3d11va --enable-d3d12va --enable-ffnvcodec --enable-libvpl --enable-nvdec --enable-nvenc --enable-vaapi --enable-vulkan --enable-libplacebo --enable-opencl --enable-libcdio --enable-openal --enable-libgme --enable-libmodplug --enable-libopenmpt --enable-libopencore-amrwb --enable-libmp3lame --enable-libshine --enable-libtheora --enable-libtwolame --enable-libvo-amrwbenc --enable-libcodec2 --enable-libilbc --enable-libgsm --enable-liblc3 --enable-libopencore-amrnb --enable-libopus --enable-libspeex --enable-libvorbis --enable-ladspa --enable-libbs2b --enable-libflite --enable-libmysofa --enable-librubberband --enable-libsoxr --enable-chromaprint --enable-whisper`

### Verified Application Capabilities (`C:\ffmpeg\bin\ffmpeg.exe`)

| Category | Verified Components Required by Phases 1–14 | Status |
|---|---|---|
| **Video Encoders** | `libx264` (CPU H.264), `h264_nvenc` (GPU H.264), `libx265` (CPU HEVC), `hevc_nvenc` (GPU HEVC) | All Present |
| **Audio Encoders** | `aac`, `pcm_s16le`, `libmp3lame` | All Present |
| **Decoders** | `h264`, `hevc`, `aac`, `mp3`, `pcm_s16le`, `png`, `mjpeg`, `webp` | All Present |
| **Video / Subtitle Filters** | `ass`, `subtitles` (`libass`), `lut3d`, `vidstabdetect`, `vidstabtransform` (`libvidstab`), `hqdn3d`, `unsharp`, `blackdetect`, `xfade` | All Present |
| **Audio Filters** | `loudnorm`, `sidechaincompress`, `showwavespic`, `acrossfade` | All Present |

---

## 2. Distribution Options & Trade-Off Comparison

| Option | Functional Compatibility | Licensing Model & Obligations | Technical / Legal Blockers |
|---|---|---|---|
| **Option A: Bundle GPLv3 `full_build` (`ffmpeg.exe` + `ffprobe.exe`) as separate CLI subprocess binaries** | **100% parity** (`libx264`, `libx265`, `libvidstab`, `h264_nvenc`, `hevc_nvenc`, `libass`, all audio/video filters). | Governed by **GPLv3** + **LGPLv3**. Must include full GPLv3 + LGPLv3 license texts in `licenses/`, copyright notices, exact build configuration attribution, and a compliant written offer / hosted archive of the **exact corresponding FFmpeg + third-party library source code** (`2026-11-16-git-d35e13b9e0`). Invoking standalone `ffmpeg.exe` / `ffprobe.exe` via `subprocess` avoids linking GPL code into the Python/PySide6 executable, though distributor license compatibility must still be reviewed. | Adds **~441 MB** uncompressed (`~220 MB` `ffmpeg.exe` + `~220 MB` `ffprobe.exe`) to installer/portable package; requires hosting/providing exact matching FFmpeg source archive for GPLv3 compliance if distributed publicly. |
| **Option B: Switch to an LGPLv3-only FFmpeg Windows build (no `--enable-gpl`)** | **Incomplete / Breaking** for current features. | **LGPLv3** only (no GPLv3 obligations, still requires LGPL attribution + source availability). | **Drops GPL-only libraries**: loses **`libx264`**, **`libx265`**, and **`libvidstab`** (`vidstabdetect`/`vidstabtransform`). Breaks Phase 11D stabilization and software CPU H.264/H.265 encoding fallback (e.g., non-NVIDIA laptops or H.265 fallback) unless replaced with `libopenh264` / Windows MediaFoundation encoders, which would require engine changes and re-validation. |
| **Option C: Do not bundle binaries; require system `PATH` or user-approved first-run download** | Depends on user setup (`100%` when `gyan.dev` `full_build` installed). | Zero binary redistribution inside AI Video Editor installer package. | **Fails clean-environment offline requirement**: clean Windows machines without global FFmpeg cannot preview waveforms/thumbnails or render exports until the user separately installs FFmpeg or approves a first-run download. |

---

## 3. Selected Architecture & Outstanding Legal Obligations

1. **Runtime Path Preparation (Completed in Phase 14A):**
   - `config/runtime_paths.py` (`resolve_ffmpeg_binary`) resolves `<app_dir>/FFmpeg/ffmpeg.exe` and `<app_dir>/FFprobe/ffprobe.exe` first in packaged mode, falling back to development `PATH` discovery cleanly.
   - This keeps **Option A** functionally intact with zero loss of codecs, encoders (`libx264`, `libx265`, `h264_nvenc`, `hevc_nvenc`, `aac`), or filters (`libass`, `libvidstab`, `lut3d`, `loudnorm`, `sidechaincompress`).
2. **No Redistribution Performed Yet in Phase 14A:**
   - **Zero `ffmpeg.exe` / `ffprobe.exe` binaries are bundled, copied, or redistributed in Phase 14A.**
3. **Required Pre-Release Legal / Compliance Actions Before Public Distribution (Phase 14B / 14C):**
   - Confirm whether final public distribution uses **Option A** (GPLv3 `full_build` with `licenses/GPLv3.txt`, `licenses/LGPLv3.txt`, `licenses/FFMPEG_ATTRIBUTION.txt`, and mirrored corresponding FFmpeg + dependency source archive alongside the release) or **Option C** (external user-approved downloader at first launch).
   - Confirm license compatibility of PySide6 (LGPLv3) + Python dependencies + AI Video Editor distribution terms with chosen FFmpeg distribution model before shipping any public installer.
   - **Never** silently substitute a stripped LGPL build lacking `libx264`, `libx265`, or `libvidstab` without updating and re-verifying all dependent engine modules.
