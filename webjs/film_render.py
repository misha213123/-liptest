#!/usr/bin/env python3
"""Film & Series Studio: source acquisition, face-follow reframing, subtitles, HQ export.

Only process media you are authorized to download and edit. This module does not
bypass DRM, authentication, subscriptions or inaccessible streams.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import math
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import traceback
import uuid
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from core.streamer_export import ASPECT_PRESETS
from utils.helpers import get_ffmpeg_path
from film_video2x import (
    options as video2x_options,
    only_settings as video2x_only_settings,
    require_binary as require_video2x,
    run_steps as run_video2x,
    resources_root as video2x_resources_root,
    select_vulkan_device as video2x_select_device,
    upscale_factor as video2x_upscale_factor,
    intermediate_dimensions as video2x_intermediate_dimensions,
)
from film_runtime import face_detector, optional_profile_detector, transcribe_segments
from film_openai import transcribe_openai, availability as openai_availability
from film_openai_max import transcribe_max
from film_captions import save_ass, append_title, STYLES, validate as validate_caption_style
from film_transcript_cache import transcribe_cached, cached_episode_excerpt
from film_filters import color_filters, clean_hd_filters, adapt_grade
from film_pro_color import pro_filters
from film_vivid import vivid_filters, vivid_cleanup_filters, cinematic_job, adaptive_job, adaptive_enabled
from film_aniflow import scaling_filter, preflight as aniflow_preflight, gpu_command, uses_aniflow
from film_beauty import (
    settings as beauty_settings, active as beauty_active,
    preflight as beauty_preflight, process_clip as beauty_process_clip,
)
from film_ai_detail import restore_clip as run_neural_detail_restore
from film_ai_detail import require_binary as require_neural_detail_restore
from film_ai_detail import MODELS as AI_DETAIL_MODELS, ai_source_dimensions, speed_jobs
from film_render_status import phase as ui_phase, attempt as ui_attempt, metrics as ui_metrics, event as ui_event

OUT = ROOT / "output"
INPUT_DIR = OUT / "film_inputs"
CACHE_DIR = OUT / "film_source_cache"
RENDER_DIR = OUT / "film_clips"
FFMPEG = get_ffmpeg_path()
FFPROBE = str(Path(FFMPEG).with_name("ffprobe.exe" if os.name == "nt" else "ffprobe"))
FLAGS = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def progress(message: str, percent: int):
    print(f"[progress] {message} (overall: {percent:.1f}%)", flush=True)


def run(command, timeout=7200):
    command = gpu_command(command)
    p = subprocess.run(
        command, capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, creationflags=FLAGS,
    )
    if p.returncode:
        raise RuntimeError("FFmpeg: " + "\n".join((p.stderr or "").splitlines()[-15:])[:2500])
    return p


def encode_with_progress(command: list[str], duration: float, timeout: int = 10800, progress_start: int = 62, progress_span: int = 36, stage: str = "Кодирую итоговый MP4"):
    """Keep the UI updated during long 4K/optical-flow encodes."""
    command = gpu_command(command)
    device="NVIDIA NVENC + CPU-фильтры" if "h264_nvenc" in command else "CPU"
    ui_attempt(device)
    command = command[:1] + ["-progress", "pipe:1", "-nostats"] + command[1:]
    process = subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", bufsize=1,
        creationflags=FLAGS,
    )
    print("[ffmpeg] Command: " + subprocess.list2cmdline(command), flush=True)
    started = time.monotonic()
    lines = []
    diagnostic_lines = []
    last_percent = progress_start - 1
    last_metric=0.0
    frame_rate=None
    try:
        for line in process.stdout:
            line = line.strip()
            if line:
                lines.append(line)
                if len(lines) > 80:
                    lines.pop(0)
                if "UDTA parsing failed retrying raw" not in line and re.search(r"error|failed|invalid|cannot|unable|memory|no space|fatal|denied|conversion failed", line, re.I):
                    diagnostic_lines.append(line)
                    diagnostic_lines = diagnostic_lines[-30:]
                # Preserve actual FFmpeg output in the job log, excluding the
                # frequent machine-readable progress records.
                if not re.match(r"^[a-zA-Z_0-9]+=.*$", line):
                    print("[ffmpeg] " + line, flush=True)
            if line.startswith("fps="):
                try:
                    frame_rate=float(line.split("=",1)[1])
                except ValueError:
                    frame_rate=None
            if line.startswith("out_time="):
                raw = line[len("out_time="):]
                try:
                    current = sec(raw)
                    now=time.monotonic()
                    if now-last_metric>=1.0 or current>=duration:
                        ui_metrics(current,duration,now-started,fps=frame_rate)
                        last_metric=now
                    pct = min(progress_start + progress_span, progress_start + int(current / max(1, duration) * progress_span))
                    if pct > last_percent:
                        progress(stage, pct)
                        last_percent = pct
                except (ValueError, ZeroDivisionError):
                    pass
            if time.monotonic() - started > timeout:
                process.kill()
                raise TimeoutError("Рендер превысил установленный лимит времени.")
        code = process.wait(timeout=30)
        if code:
            details = "\n".join(diagnostic_lines or lines[-25:])[-5000:]
            raise RuntimeError(
                f"FFmpeg не завершил рендер (код {code}, 0x{code & 0xffffffff:08X}):\n" + details
            )
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


_NVENC_READY = None
_NVENC_BINARY = None


def _probe_nvenc(binary):
    run([str(binary), "-hide_banner", "-loglevel", "error", "-f", "lavfi",
         "-i", "color=c=black:s=320x240:r=25", "-frames:v", "2",
         "-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr",
         "-cq", "16", "-b:v", "0", "-f", "null", "-"], timeout=25)


def _compatible_ffmpeg():
    """Private, checksum-verified Windows fallback; do not replace system FFmpeg."""
    import shutil
    import tempfile
    import zipfile
    from urllib.request import urlopen, Request
    folder = OUT / "film_tools" / "ffmpeg-8.0.1"
    exe = folder / "ffmpeg.exe"
    if exe.is_file():
        return exe
    folder.mkdir(parents=True, exist_ok=True)
    url = ("https://github.com/GyanD/codexffmpeg/releases/download/"
           "8.0.1/ffmpeg-8.0.1-full_build.zip")
    expected = "467cde100a47ed4b03a897988aeb4a296890c1e2b2d2864204657d002bc5fb90"
    print("[gpu] One-time download of compatible FFmpeg 8.0.1; checking SHA256.", flush=True)
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        archive = Path(temp) / "ffmpeg.zip"
        digest = hashlib.sha256()
        total = 0
        with urlopen(Request(url, headers={"User-Agent": "AutoClipper"}), timeout=60) as response, archive.open("wb") as file:
            while True:
                block = response.read(1024 * 1024)
                if not block:
                    break
                total += len(block)
                if total > 350 * 1024 * 1024:
                    raise RuntimeError("FFmpeg archive exceeded size limit.")
                digest.update(block)
                file.write(block)
        if digest.hexdigest() != expected:
            raise RuntimeError("FFmpeg archive SHA256 mismatch.")
        with zipfile.ZipFile(archive) as bundle:
            member = next(name for name in bundle.namelist() if name.endswith("/bin/ffmpeg.exe"))
            unpacked = Path(temp) / "ffmpeg.exe"
            with bundle.open(member) as src, unpacked.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            _probe_nvenc(unpacked)
            unpacked.replace(exe)
    return exe


def nvenc_ready():
    global _NVENC_READY, _NVENC_BINARY
    if _NVENC_READY is None:
        try:
            _probe_nvenc(FFMPEG)
            _NVENC_BINARY = FFMPEG
            _NVENC_READY = True
        except Exception as exc:
            _NVENC_READY = False
            if os.name == "nt" and "required nvenc api version" in str(exc).lower():
                try:
                    candidate = _compatible_ffmpeg()
                    _probe_nvenc(candidate)
                    _NVENC_BINARY = str(candidate)
                    _NVENC_READY = True
                    print("[gpu] Compatible FFmpeg 8.0.1 NVENC probe succeeded.", flush=True)
                except Exception as fallback_error:
                    print("[gpu] Compatible encoder unavailable: " + str(fallback_error)[:350], flush=True)
            if not _NVENC_READY:
                print("[gpu] NVENC unavailable; CPU fallback: " + str(exc)[:400], flush=True)
    return _NVENC_READY


def is_access_violation(error):
    return "0xC0000005" in str(error).upper().replace("0X", "0x")


def serial_render_command(command):
    """Keep the entire filter graph; limit decoder/filter concurrency on retry."""
    result = list(command)
    for flag in ("-filter_threads", "-filter_complex_threads"):
        while flag in result:
            index = result.index(flag)
            del result[index:index+2]
    result[1:1] = ["-filter_threads", "1", "-filter_complex_threads", "1"]
    # Decoder options belong immediately before each input.
    for index in reversed([i for i, value in enumerate(result) if value == "-i"]):
        result[index:index] = ["-threads:v", "1"]
    if "libx264" in result or "ffv1" in result:
        for index in reversed([i for i, value in enumerate(result) if value == "-threads:v"
                               and i > max(j for j, v in enumerate(result) if v == "-i")]):
            del result[index:index+2]
        result[-1:-1] = ["-threads:v", "2"]
    return result


def encode_resilient(command, duration, **kwargs):
    try:
        return encode_with_progress(command, duration, **kwargs)
    except RuntimeError as exc:
        if not is_access_violation(exc):
            raise
        print("[ffmpeg] Access violation; retry with isolated decoder/filter threads. All filters and subtitles retained.", flush=True)
        progress("Повтор рендера в стабильном режиме", kwargs.get("progress_start", 62))
    stable = serial_render_command(command)
    try:
        return encode_with_progress(stable, duration, **kwargs)
    except RuntimeError as exc:
        if not is_access_violation(exc) or os.name != "nt" or uses_aniflow(stable):
            raise
        # The previously installed, verified 8.0.1 binary is independent of
        # the system build. No new download and no replacement of FFmpeg.
        alternate = OUT / "film_tools" / "ffmpeg-8.0.1" / "ffmpeg.exe"
        if not alternate.is_file() or Path(stable[0]).resolve() == alternate.resolve():
            raise
        if "h264_nvenc" in stable:
            # NVENC already selected a compatible binary. Let caller retry CPU.
            raise
        stable[0] = str(alternate)
        print("[ffmpeg] Retrying with existing compatible FFmpeg 8.0.1.", flush=True)
        return encode_with_progress(stable, duration, **kwargs)


EXPORT_BITRATES = {"compact": 8000, "high": 12000, "detail": 16000, "ultra": 20000}


def export_bitrate(profile, size):
    """Target video bitrate in kbit/s; scale with selected output resolution."""
    if profile not in EXPORT_BITRATES:
        raise ValueError("Неизвестный режим размера MP4.")
    return round(EXPORT_BITRATES[profile] * (size / 1080) ** 2)


def delivery_size_limit(kbps, duration):
    """Allow audio, container overhead and 15% rate-control tolerance."""
    return math.ceil((kbps+320)*1000*duration/8*1.15)


def delivery_rate_args(kbps):
    return ["-b:v", f"{kbps}k", "-maxrate", f"{round(kbps*1.25)}k",
            "-bufsize", f"{kbps*2}k"]


def apply_delivery_bitrate(command, kbps):
    """Replace CRF with one-pass ABR/VBV for final delivery only."""
    result = list(command)
    for flag in ("-crf", "-b:v", "-maxrate", "-bufsize"):
        if flag in result:
            index = result.index(flag)
            del result[index:index+2]
    result[-1:-1] = delivery_rate_args(kbps)
    return result


def encode_accelerated(command, duration, *, turbo=True, delivery_kbps=None, **kwargs):
    cpu = list(command)
    if delivery_kbps is not None and "libx264" in cpu:
        cpu = apply_delivery_bitrate(cpu, delivery_kbps)
        print(f"[export] Target video bitrate {delivery_kbps} kbit/s.", flush=True)
    if not turbo or "libx264" not in command:
        return encode_resilient(cpu, duration, **kwargs)
    if "-preset" in cpu:
        cpu[cpu.index("-preset")+1] = "fast"
    if not nvenc_ready():
        return encode_resilient(cpu, duration, **kwargs)
    gpu = list(command)
    gpu[0] = _NVENC_BINARY or FFMPEG
    if uses_aniflow(gpu) and gpu[0] != command[0]:
        # A driver-compatible encoder binary may not include libplacebo.
        # Probe the exact alternate binary before trying a full GPU encode.
        try:
            graph = next(arg for arg in gpu if "libplacebo=" in arg)
            import re
            match = re.search(r"libplacebo=[^,;]+", graph)
            if not match:
                raise RuntimeError("Aniflow graph unavailable")
            aniflow_preflight(gpu[0], match.group(0))
        except Exception as exc:
            print("[gpu] Compatible NVENC build cannot run Aniflow; use original FFmpeg with CPU encoding.", flush=True)
            return encode_resilient(cpu, duration, **kwargs)
    crf = gpu[gpu.index("-crf")+1] if "-crf" in gpu else "16"
    for flag in ("-c:v", "-preset", "-crf", "-threads:v", "-x264-params"):
        if flag in gpu:
            i = gpu.index(flag)
            del gpu[i:i+2]
    gpu[-1:-1] = ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr"]
    if delivery_kbps is None:
        gpu[-1:-1] = ["-cq", crf, "-b:v", "0"]
    else:
        gpu[-1:-1] = delivery_rate_args(delivery_kbps)
    try:
        print("[gpu] NVIDIA NVENC H.264 active; CPU handles filters.", flush=True)
        return encode_resilient(gpu, duration, **kwargs)
    except RuntimeError as exc:
        print("[gpu] NVENC export failed; retry CPU H.264: " + str(exc)[-350:], flush=True)
        return encode_resilient(cpu, duration, **kwargs)


def probe(path: Path) -> dict:
    p = run(
        [FFPROBE, "-v", "error", "-show_entries",
         "stream=width,height,avg_frame_rate,codec_type:format=duration",
         "-of", "json", str(path)], timeout=30
    )
    info = json.loads(p.stdout or "{}")
    videos = [stream for stream in info.get("streams") or [] if stream.get("codec_type") == "video"]
    if not videos:
        raise RuntimeError("Исходник не содержит видеодорожку.")
    video = videos[0]
    num, _, den = str(video.get("avg_frame_rate") or "30/1").partition("/")
    try:
        fps = float(num) / max(1.0, float(den or "1"))
    except ValueError:
        fps = 30.0
    return {
        "width": int(video["width"]),
        "height": int(video["height"]),
        "fps": min(240, max(1, fps)),
        "duration": float(info.get("format", {}).get("duration") or 0),
    }


def sec(raw):
    pieces = str(raw or "0").replace(",", ".").strip().split(":")
    if len(pieces) > 3:
        raise ValueError("Неверный таймкод.")
    values = [float(v) for v in pieces]
    return sum(value * (60 ** i) for i, value in enumerate(reversed(values)))


def authorized_input(job: dict) -> Path:
    input_id = str(job.get("input_id") or "")
    if input_id:
        if not re.fullmatch(r"[a-f0-9]{24}\.(mp4|mkv|mov|webm|m4v)", input_id):
            raise ValueError("Некорректный идентификатор загруженного файла.")
        path = INPUT_DIR / input_id
        if not path.is_file():
            raise FileNotFoundError("Загруженный файл не найден. Загрузи его повторно.")
        return path

    from film_catalog import stream_url, validate_url
    url = validate_url(str(job.get("url") or ""))
    season = str(job.get("season") or "").strip()
    episode = str(job.get("episode") or "").strip()
    voice = str(job.get("voice") or "").strip()
    if bool(season) != bool(episode):
        raise ValueError("Выбери и сезон, и серию.")
    media_url, resolution = stream_url(url, season, episode, voice)
    url_host = urlparse(media_url).hostname or ""
    # Basic SSRF protection: reject explicit private/loopback IP addresses.
    try:
        ip = ipaddress.ip_address(url_host)
        if not ip.is_global:
            raise ValueError("Приватные адреса видеопотоков запрещены.")
    except ValueError as exc:
        if "запрещены" in str(exc):
            raise
    key = hashlib.sha256(
        (url + "|" + season + "|" + episode + "|" + voice + "|" + resolution).encode()
    ).hexdigest()[:24]
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    target = CACHE_DIR / (key + ".mp4")
    if target.is_file() and target.stat().st_size > 100_000:
        progress("♻ Исходник найден в кэше", 14)
        return target

    tmp = CACHE_DIR / (key + ".partial.mp4")
    progress("Скачиваю выбранную серию в максимальном доступном качестве " + resolution, 5)
    # The provider supplies the playable stream; yt-dlp handles MP4 and HLS.
    # No cookies, decrypted content or protected-site bypass.
    import yt_dlp
    opts = {
        "outtmpl": str(tmp),
        "format": "bestvideo+bestaudio/best",
        "merge_output_format": "mp4",
        "continuedl": True,
        "retries": 5,
        "fragment_retries": 5,
        "concurrent_fragment_downloads": 4,
        "socket_timeout": 30,
        "noplaylist": True,
        "http_headers": {"Referer": url},
        "ffmpeg_location": str(Path(FFMPEG).parent),
    }
    with yt_dlp.YoutubeDL(opts) as dl:
        dl.download([media_url])
    possible = [tmp, CACHE_DIR / (key + ".partial.mp4.mp4"), *CACHE_DIR.glob(key + ".partial.*")]
    file = next((p for p in possible if p.is_file() and p.stat().st_size > 100_000 and not p.name.endswith(".part")), None)
    if not file:
        raise RuntimeError("Сайт не разрешил получить видеопоток. Используй импорт своего видеофайла.")
    file.replace(target)
    return target


def _track_centres(
    video: Path, start: float, duration: float,
    width: int, height: int, focus: str = "auto",
):
    """Follow a face using Haar detections plus optical flow between detections.

    Frontal face Haar by itself can miss profiles/occluded faces in films.
    LK flow keeps the same face moving between sparse detections. Hard scene
    cuts reset tracked points, reducing the chance of following background.
    """
    try:
        import cv2
        import numpy as np
        if focus not in ("auto", "left", "center", "right"):
            raise ValueError("Неизвестный выбор лица.")
        detector = face_detector(cv2, ROOT / "output" / "film_models")
        profile_detector = optional_profile_detector(cv2, ROOT / "output" / "film_models")
        cap = cv2.VideoCapture(str(video))
        points = []
        preferred_x = {"auto": 0.5, "left": 0.25, "center": 0.5, "right": 0.75}[focus] * width
        last_x, last_y = preferred_x, height / 2
        last_gray = None
        features = None
        detected = 0
        followed = 0
        scene_cuts = 0
        try:
            count = min(180, max(4, int(duration * 2)))
            for i in range(count + 1):
                t = duration * i / count
                cap.set(cv2.CAP_PROP_POS_MSEC, (start + t) * 1000)
                ok, frame = cap.read()
                if not ok:
                    continue
                factor = min(1, 640 / max(1, frame.shape[1]))
                small = cv2.resize(frame, None, fx=factor, fy=factor) if factor < 1 else frame
                gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
                changed = False
                if last_gray is not None and last_gray.shape == gray.shape:
                    # Ignore optical-flow points after a hard cut.
                    if float(cv2.absdiff(gray, last_gray).mean()) > 45:
                        scene_cuts += 1
                        features = None
                        last_x, last_y = preferred_x, height / 2
                        changed = True
                faces = list(detector.detectMultiScale(
                    gray, scaleFactor=1.08, minNeighbors=3, minSize=(24, 24)
                ))
                if profile_detector is not None:
                    try:
                        profiles = profile_detector.detectMultiScale(
                            gray, scaleFactor=1.1, minNeighbors=3, minSize=(28,28)
                        )
                        faces.extend(list(profiles))
                        flipped = cv2.flip(gray, 1)
                        other_side = profile_detector.detectMultiScale(
                            flipped, scaleFactor=1.1, minNeighbors=3, minSize=(28,28)
                        )
                        faces.extend([
                            (gray.shape[1]-x-w, y, w, h)
                            for x,y,w,h in other_side
                        ])
                    except cv2.error:
                        pass
                if len(faces):
                    candidates = [
                        ((x + w/2)/factor, (y + h/2)/factor, w * h, x, y, w, h)
                        for x,y,w,h in faces
                    ]
                    if focus == "auto":
                        picked = max(
                            candidates,
                            key=lambda p: p[2] - .035 * (
                                (p[0]-last_x)**2 + (p[1]-last_y)**2
                            )
                        )
                    else:
                        picked = max(
                            candidates,
                            # User can select which side to follow when
                            # several actors appear in the same shot.
                            key=lambda p: -.13*(p[0]-preferred_x)**2 + .01*p[2]
                        )
                    fx, fy = picked[:2]
                    last_x = last_x * .58 + fx * .42
                    last_y = last_y * .58 + fy * .42
                    detected += 1
                    x,y,w,h = picked[3:]
                    mask = np.zeros_like(gray)
                    mask[max(0,y):min(mask.shape[0],y+h),
                         max(0,x):min(mask.shape[1],x+w)] = 255
                    features = cv2.goodFeaturesToTrack(
                        gray, maxCorners=65, qualityLevel=.025,
                        minDistance=5, mask=mask
                    )
                elif features is not None and last_gray is not None and not changed:
                    try:
                        new, status, _ = cv2.calcOpticalFlowPyrLK(
                            last_gray, gray, features, None,
                            winSize=(19,19), maxLevel=2
                        )
                        if new is not None and status is not None:
                            good = status.ravel() == 1
                            if int(good.sum()) >= 6:
                                shifts = new[good].reshape(-1,2) - features[good].reshape(-1,2)
                                dx, dy = np.median(shifts, axis=0) / factor
                                if abs(dx) < width * .18 and abs(dy) < height * .18:
                                    last_x = min(width, max(0, last_x + float(dx)))
                                    last_y = min(height, max(0, last_y + float(dy)))
                                    features = new[good].reshape(-1,1,2)
                                    followed += 1
                                else:
                                    features = None
                            else:
                                features = None
                    except cv2.error:
                        features = None
                last_gray = gray
                points.append((t, last_x, last_y))
        finally:
            cap.release()
        print(
            f"[faces] Tracking focus={focus}; "
            f"face detected in {detected}/{len(points)} samples, "
            f"optical-flow follow in {followed} samples, "
            f"hard cuts {scene_cuts}.",
            flush=True,
        )
        if not detected:
            print("[faces] No face found; crop falls back to scene center.", flush=True)
        return points if detected else []
    except Exception as err:
        print("[faces] Tracking unavailable; center crop fallback:", str(err)[:260], flush=True)
        return []


def _curve(points, axis: int, size: int, crop_size: int) -> str:
    if not points:
        return str(max(0, (size-crop_size)//2))
    trajectory = [(t, int(max(0, min(size - crop_size, centre - crop_size / 2))))
                  for t, *xy in points for centre in [xy[axis]]]
    # Balanced branches preserve the interpolation without exceeding the
    # FFmpeg expression parser's recursion limit on long clips.
    segments = []
    for (t0, v0), (t1, v1) in zip(trajectory[:-1], trajectory[1:]):
        gap = max(0.001, t1 - t0)
        motion = str(v0) if v0 == v1 else f"({v0}+({v1-v0})*(t-{t0:.3f})/{gap:.3f})"
        segments.append((t1, motion))
    segments.append((float("inf"), str(trajectory[-1][1])))

    def tree(lo, hi):
        if hi - lo == 1:
            return segments[lo][1]
        mid = (lo + hi) // 2
        return f"if(lt(t,{segments[mid-1][0]:.3f}),{tree(lo, mid)},{tree(mid, hi)})"

    return tree(0, len(segments))


def detect_letterbox(source, start, end, width, height):
    """Remove only stable, near-black horizontal borders detected across the clip."""
    try:
        import cv2
        import numpy as np
        cap = cv2.VideoCapture(str(source))
        candidates = []
        try:
            if not cap.isOpened():
                return 0, 0
            for fraction in (.05, .16, .27, .38, .50, .62, .73, .84, .95):
                cap.set(cv2.CAP_PROP_POS_MSEC, (start + (end-start)*fraction)*1000)
                ok, frame = cap.read()
                if not ok or frame is None:
                    continue
                gray = cv2.cvtColor(cv2.resize(frame, (min(width, 320), height),
                                                interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
                center = gray[height//3:height*2//3]
                if np.percentile(center, 85) < 30 and center.std() < 12:
                    continue
                rows = ((gray <= 30).mean(axis=1) >= .96) & (gray.std(axis=1) <= 8)
                top = bottom = 0
                for dark in rows:
                    if not dark:
                        break
                    top += 1
                for dark in rows[::-1]:
                    if not dark:
                        break
                    bottom += 1
                if max(top, bottom) <= height*.25 and abs(top-bottom) <= max(8,height*.035):
                    candidates.append((top,bottom))
        finally:
            cap.release()
        if len(candidates) < 3:
            return 0, 0
        med = np.median(candidates, axis=0)
        stable = [(a,b) for a,b in candidates if abs(a-med[0]) <= max(4,height*.015)
                  and abs(b-med[1]) <= max(4,height*.015)]
        if len(stable) < max(3, (len(candidates)+1)//2):
            return 0, 0
        top, bottom = min(a for a,b in stable), min(b for a,b in stable)
        if min(top,bottom) < 4:
            return 0, 0
        top, bottom = top-top%2, bottom-bottom%2
        print(f"[crop] Source letterbox detected: top={top}px bottom={bottom}px", flush=True)
        return top, bottom
    except Exception as exc:
        print("[crop] Letterbox detection unavailable: " + str(exc)[:180], flush=True)
        return 0, 0


def blur_canvas_dimensions(ratio, size):
    if ratio not in ASPECT_PRESETS:
        raise ValueError("Неизвестный формат холста.")
    w, h = ASPECT_PRESETS[ratio]
    w, h = round(w * size / 1080), round(h * size / 1080)
    return w + w % 2, h + h % 2


def source_borders(job, source, start, end, iw, ih):
    if job.get("blur_background") is not True:
        return 0, 0
    manual = str(job.get("letterbox_trim") or "auto")
    if manual != "auto":
        percent = int(manual)
        if not 0 <= percent <= 24:
            raise ValueError("Обрезка полос: от 0 до 24% с каждой стороны.")
        trim = int(ih * percent / 200) * 2
        return trim, trim
    return detect_letterbox(source, start, end, iw, ih)


def fit_frame(iw, ih, w, h):
    scale = min(w / iw, h / ih)
    return (max(2, min(w, int(iw * scale / 2) * 2)),
            max(2, min(h, int(ih * scale / 2) * 2)))


def foreground_geometry(iw, ih, top, bottom, target_w, target_h, same_canvas=False):
    """Same-format blur fits the clean source instead of stretching/cropping
    to the canvas. Different-format blur retains the chosen foreground crop."""
    active_h = ih - top - bottom
    if same_canvas:
        cw, ch = iw, active_h
    else:
        cw = min(iw, int(active_h * target_w / target_h))
        ch = min(active_h, int(iw * target_h / target_w))
    cw, ch = max(2, cw-cw%2), max(2, ch-ch%2)
    if same_canvas:
        target_w, target_h = fit_frame(cw, ch, target_w, target_h)
    return cw, ch, target_w, target_h


def blur_canvas_filter(iw, ih, w, h, strength=35):
    """Fit the sharp frame inside a canvas; fill only margins with blurred video."""
    fw, fh = fit_frame(iw, ih, w, h)
    sigma = max(1, min(80, int(strength)))
    # Blurred pixels have no fine detail. Process the background at quarter
    # size for speed, then upscale it; the sharp foreground stays full size.
    bw, bh = max(2, int(w / 8) * 2), max(2, int(h / 8) * 2)
    zw, zh = max(bw, int(bw * 1.10 / 2) * 2), max(bh, int(bh * 1.10 / 2) * 2)
    return (
        f"split=2[background][foreground];"
        f"[background]scale={zw}:{zh}:force_original_aspect_ratio=increase:"
        f"force_divisible_by=2,crop={bw}:{bh},gblur=sigma={max(.25,sigma/4):.2f},"
        f"scale={w}:{h}:flags=bicubic,setsar=1[bg];"
        f"[foreground]scale={fw}:{fh}:flags=lanczos,setsar=1[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuv420p"
    )


def _make_subtitles(
    source: Path, start: float, end: float, out: Path, w: int, h: int,
    style: str = "bold", position: int = 78,
    model: str = "medium", language: str = "ru", offset: float = 0.0,
    engine: str = "local",
    words_per_caption: int = 3,
    remove_punctuation: bool = False,
    caption_size_percent: int = 100,
    caption_case: str = "source",
    caption_font: str = "",
    censor_profanity: bool = False,
):
    style, position = validate_caption_style(style, position)
    font_family = ""
    if caption_font:
        from film_fonts import ensure_font
        import shutil
        progress("Подготавливаю выбранный шрифт субтитров", 23)
        font_file, font_family = ensure_font(caption_font, bool(STYLES[style]["bold"]))
        font_dir = out / "caption_fonts"
        font_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(font_file, font_dir / font_file.name)
    engine = str(engine or "local").lower()
    if engine not in ("local", "openai", "openai_max"):
        raise ValueError("Неизвестный движок распознавания речи.")

    def recognize():
        if engine != "openai_max":
            cached = cached_episode_excerpt(source, start, end, language,
                                            root=OUT / "film_highlights")
            if cached is not None:
                print("[speech] Reusing episode transcript; no new API calls.", flush=True)
                return cached
        audio = out / "speech.wav"
        progress("Извлекаю голос для субтитров", 24)
        run([FFMPEG, "-y", "-nostdin", "-loglevel", "error",
             "-ss", str(start), "-i", str(source), "-t", str(end - start),
             "-vn", "-ar", "16000", "-ac", "1", str(audio)], timeout=1200)
        if engine == "openai_max":
            progress("OpenAI GPT-Transcribe: максимум качества + таймкоды слов", 32)
            return transcribe_max(audio, language=language)
        if engine == "openai":
            progress("OpenAI: распознаю речь и таймкоды слов (облачный API)", 32)
            return transcribe_openai(audio, language=language)
        progress("Локальный Whisper: распознаю речь", 32)
        return transcribe_segments(
            str(audio), model_name=model, language=language,
        )

    segments = transcribe_cached(
        source, start, end, engine, model, language,
        recognize, cache_dir=OUT / "film_transcripts",
    )
    progress("Речь распознана; формирую субтитры", 47)
    ass = out / "subtitles.ass"
    count = save_ass(
        segments, ass, w, h, style, position, offset,
        words_per_caption, remove_punctuation,
        caption_size_percent, caption_case, font_family, censor_profanity,
    )
    progress(
        f"Субтитры готовы: {count} фрагментов · шаблон {style} · "
        f"слов на экране: {words_per_caption} · "
        f"без пунктуации: {remove_punctuation}", 58,
    )
    return ass, count


def _ass_filter(path: Path) -> str:
    # FFmpeg filtergraph escaping for Windows drive colon, backslashes and quotes.
    name = str(path.resolve()).replace("\\", "/")
    name = name.replace(":", "\\:").replace("'", "\\'")
    font_dir = path.parent / "caption_fonts"
    if font_dir.is_dir():
        directory = str(font_dir.resolve()).replace("\\", "/")
        directory = directory.replace(":", "\\:").replace("'", "\\'")
        return f"ass=filename='{name}':fontsdir='{directory}'"
    return f"ass=filename='{name}'"


def optical_motion_filter(source_fps: float, requested_fps: float, enabled: bool, turbo: bool = False) -> str:
    """Real motion-compensated in-between frames, not duplicated fps=60 labels.

    Source material below the requested frame rate is interpolated only when
    requested, otherwise the plain fps converter may duplicate frames.
    """
    if not enabled or requested_fps <= source_fps + 0.5:
        return ""
    if requested_fps not in (30, 60):
        raise ValueError("Optical interpolation only supports 30 or 60 FPS.")
    if turbo:
        return (f"minterpolate=fps={int(requested_fps)}:mi_mode=mci:"
                "mc_mode=obmc:me_mode=bilat:me=epzs:search_param=8:vsbmc=0:scd=fdiff:scd_threshold=10")
    return (
        f"minterpolate=fps={int(requested_fps)}:mi_mode=mci:"
        "mc_mode=aobmc:me_mode=bidir:vsbmc=1:scd=fdiff:scd_threshold=10"
    )


def turbo_rife_multiplier(source_fps: float, requested_fps: float) -> int:
    """Choose the smallest supported GPU rate at or above delivery FPS."""
    if not math.isfinite(source_fps) or not math.isfinite(requested_fps):
        return 1
    if source_fps <= 0 or requested_fps <= source_fps + 0.5:
        return 1
    for multiplier in (2, 3, 4):
        if source_fps * multiplier >= requested_fps - 0.5:
            return multiplier
    return 1


def ai_detail_finish_filters(source_fps: float, requested_fps: float | None,
                             optical: bool, subtitles: Path | None = None) -> list[str]:
    """The order is essential: motion interpolation BEFORE caption burn-in.

    Neural enhancement has already happened at source fps; returning
    subtitles last protects their fine edge details from the AI model.
    """
    filters = []
    if requested_fps is not None and abs(source_fps - requested_fps) > .4:
        interpolator = optical_motion_filter(source_fps, requested_fps, optical)
        filters.append(interpolator or f"fps={int(requested_fps)}")
    if subtitles is not None:
        filters.append(_ass_filter(subtitles))
    filters.append("format=yuv420p")
    return filters


def render(job: dict) -> dict:
    ui_phase("source","Подготовка исходного видео")
    job = video2x_only_settings(job)
    if bool(job.get("captions", True)):
        engine = str(job.get("speech_engine") or "local").lower()
        if engine not in ("local", "openai", "openai_max"):
            raise ValueError("Неизвестный движок субтитров.")
    ai_model, rife_multiplier = video2x_options(job)
    ai_enabled = ai_model != "off" or rife_multiplier > 1
    detail_requested = job.get("ai_detail_restore", False) is True
    try:
        detail_strength = float(job.get("ai_detail_strength", 100))
    except (TypeError, ValueError) as exc:
        raise ValueError("Интенсивность AI Detail должна быть от 0 до 100%.") from exc
    if not math.isfinite(detail_strength) or not 0 <= detail_strength <= 100:
        raise ValueError("Интенсивность AI Detail должна быть от 0 до 100%.")
    detail_requested = detail_requested and detail_strength > 0
    if detail_requested:
        if ai_enabled:
            raise ValueError("Выбери либо AI Detail Restore, либо Video2X, не оба режима одновременно.")
        if str(job.get("size") or 1080) != "1080":
            raise ValueError("Для AI Detail Restore выбери 1080p. Режим 2K/4K доступен через обычный FFmpeg.")
        model = str(job.get("ai_detail_model") or "realesrgan-x4plus")
        if model not in AI_DETAIL_MODELS:
            raise ValueError("AI Detail Restore: неизвестная модель улучшения.")
        try:
            tile = int(job.get("ai_detail_tile", 64))
        except (TypeError, ValueError) as exc:
            raise ValueError("AI Detail Restore: неверный размер GPU-блока.") from exc
        if tile not in (32, 64, 96, 128):
            raise ValueError("AI Detail Restore: блоки GPU должны быть 32, 64, 96 или 128 px.")
        detail_speed = str(job.get("ai_detail_speed") or "balanced")
        speed_jobs(detail_speed)
        require_neural_detail_restore()
    if ai_enabled:
        # Fail before downloading a long film if the external CLI is unavailable.
        require_video2x(ai_model, rife_multiplier)
    source = authorized_input(job)
    metadata = probe(source)
    beauty_opts = beauty_settings(job)
    beauty_enabled = beauty_active(beauty_opts)
    if beauty_enabled:
        beauty_preflight(beauty_opts, OUT / "film_models")
    start, end = sec(job.get("start", 0)), sec(job.get("end", 0))
    if end <= start or end - start > 300:
        raise ValueError("Выбери отрезок от 1 до 300 секунд.")
    if detail_requested and end - start > 30:
        raise ValueError("AI Detail Restore на GTX 1650 поддерживает отрезки до 30 секунд. Уменьши сцену.")
    if metadata["duration"] and end > metadata["duration"] + 0.5:
        raise ValueError("Конец клипа выходит за пределы исходного видео.")
    ratio = str(job.get("ratio") or "9:16")
    if ratio not in ASPECT_PRESETS:
        raise ValueError("Неизвестный формат кадра.")
    size = int(job.get("size") or 1080)
    if size not in (1080, 1440, 2160):
        raise ValueError("Допустимые размеры: 1080, 1440, 2160.")
    bitrate_profile = str(job.get("export_bitrate") or "high")
    delivery_kbps = export_bitrate(bitrate_profile, size)
    speed_mode = str(job.get("render_speed") or "turbo")
    fast = speed_mode == "fast" and not ai_enabled and not detail_requested
    turbo = speed_mode != "quality"
    print(f"[render] Speed mode={speed_mode}; beauty={beauty_enabled}; Video2X={ai_enabled}",flush=True)
    fps_choice = str(job.get("fps") or "source")
    if fps_choice not in ("source", "30", "60"):
        raise ValueError("Неверная частота кадров.")
    base_w, base_h = ASPECT_PRESETS[ratio]
    target_w, target_h = round(base_w * size / 1080), round(base_h * size / 1080)
    target_w += target_w % 2
    target_h += target_h % 2
    iw, ih = metadata["width"], metadata["height"]
    blur_enabled = job.get("blur_background") is True
    canvas_ratio = str(job.get("canvas_ratio") or ratio)
    canvas_w, canvas_h = blur_canvas_dimensions(canvas_ratio, size) if blur_enabled else (target_w, target_h)
    top, bottom = source_borders(job, source, start, end, iw, ih)
    if adaptive_enabled(job) and job.get("adaptive_hdr_export") is not True:
        job={**job,"adaptive_ultra_hdr":False}
        print("[color] Experimental Adaptive Ultra HDR is preview-only; exporting regular grade.",flush=True)
    job = cinematic_job(adapt_grade(job, source, start, end, top, bottom), source, start, end, top, bottom)
    if adaptive_enabled(job):
        ui_phase("adaptive", "Анализ освещения сцен · Adaptive HDR", "CPU")
        job = adaptive_job(job, source, start, end, top, bottom)
    if job.get("grade_adaptation"):
        print("[color] " + job["grade_adaptation"], flush=True)
    active_h = ih - top - bottom
    cw, ch, target_w, target_h = foreground_geometry(
        iw, ih, top, bottom, target_w, target_h, blur_enabled and canvas_ratio == ratio)
    if blur_enabled:
        print(f"[blur] Source borders {top}/{bottom}px; sharp {target_w}x{target_h}; canvas {canvas_w}x{canvas_h}.", flush=True)
    # Avoid feeding a 270x480 image to an AI model when the cropped source
    # contains roughly 404x720 pixels. Preserve native source detail as far
    # as practical without producing a gigantic 4x AI intermediate.
    scale = video2x_upscale_factor(ai_model)
    render_w, render_h = video2x_intermediate_dimensions(
        cw, ch, target_w, target_h, ai_model
    )
    video2x_native = job.get("video2x_only") is True and ai_model != "off"
    if video2x_native:
        render_w, render_h = cw, ch
        print("[video2x] Native crop, original FPS; motion interpolation AFTER AI.", flush=True)
    if detail_requested:
        # Prepare the neural input directly at its intended source dimensions,
        # rather than upscaling to the delivery resolution and shrinking again.
        render_w, render_h = ai_source_dimensions(cw, ch)
    if scale > 1:
        print(
            f"[video2x] Source crop {cw}x{ch}; preparing {render_w}x{render_h} "
            f"for native {scale}x AI upscale, target {target_w}x{target_h}.",
            flush=True,
        )

    # The blur canvas fits the foreground again. Scale straight to its final
    # size instead of upscaling beyond that size then shrinking it.
    if blur_enabled and not ai_enabled and not detail_requested:
        render_w,render_h=fit_frame(target_w,target_h,canvas_w,canvas_h)
    if fast:
        print("[render] Maximum speed: no synthetic motion frames; requested FPS via frame repetition.",flush=True)
    job_id = str(job.get("id") or uuid.uuid4().hex[:12])
    out = RENDER_DIR / job_id
    out.mkdir(parents=True, exist_ok=True)
    dest = out / "final.mp4"
    duration = end-start
    progress("Получен исходник " + str(iw) + "x" + str(ih), 16)

    ui_event("config",duration=duration,width=canvas_w if blur_enabled else target_w,
             height=canvas_h if blur_enabled else target_h,fps=fps_choice if fps_choice!="source" else metadata["fps"],
             mode=speed_mode)
    ui_phase("framing","Кадрирование и отслеживание лиц","CPU")
    face_tracking = bool(job.get("face_tracking", True))
    progress("Отслеживаю лица и выравниваю кадр", 19)
    centres = _track_centres(
        source, start, duration, iw, ih,
        str(job.get("face_focus") or "auto"),
    ) if face_tracking else []
    progress("Кадрирование подготовлено", 22)
    if face_tracking:
        print(f"[faces] Найдено {len(centres)} точек отслеживания", flush=True)
    x_expr = _curve(centres, 0, iw, cw)
    active_centres = [(t, x, y-top) for t, x, y in centres]
    y_expr = _curve(active_centres, 1, active_h, ch)
    if top:
        y_expr = f"({top}+({y_expr}))"

    # Interpolate motion at the *native crop resolution* before 1080p scaling.
    # A 900x720 source is ~2.25x fewer pixels than 1350x1080 output, saving
    # CPU cycles for optical-flow quality instead of wasting them on upscale.
    # Final resample/color/subtitles are applied after the motion stage.
    fps = metadata["fps"] if fps_choice == "source" else int(fps_choice)
    optical = (
        not (rife_multiplier > 1)
        and bool(job.get("optical_flow", False))
        and not fast
        and fps_choice != "source"
        and fps > metadata["fps"] + 0.5
    )
    vf = [
        "setpts=PTS-STARTPTS",
        f"crop={cw}:{ch}:x='{x_expr}':y='{y_expr}'",
    ]
    clean_hd = job.get("clean_hd") is True
    clean_pre, clean_post = clean_hd_filters(job) if clean_hd else ([], [])
    vf.extend(clean_pre)
    cleanup=vivid_cleanup_filters(job)
    vf.extend(cleanup)
    if cleanup:
        print('[vivid] Native crop cleanup: '+', '.join(cleanup),flush=True)
    if optical and not detail_requested and not video2x_native:
        vf.append(optical_motion_filter(metadata["fps"], fps, True, False))
        print(
            f"[motion] Real motion-compensated interpolation "
            f"{metadata['fps']:.2f} -> {fps} FPS, at native "
            f"cropped resolution {cw}x{ch}.",
            flush=True,
        )
    if (ai_enabled or detail_requested) and (job.get("aniflow_mode","off")!="off" or job.get("aniflow_deband") is True):
        raise ValueError("Выбери Aniflow или отдельный нейросетевой апскейл, не оба одновременно.")
    scale_graph = scaling_filter(job, render_w, render_h)
    if scale_graph.startswith("libplacebo="):
        progress("Проверяю Aniflow / Vulkan на NVIDIA", 24)
        aniflow_preflight(FFMPEG, scale_graph)
        print("[aniflow] "+str(job.get("aniflow_mode","off"))+" at "+str(render_w)+"x"+str(render_h),flush=True)
    vf += [scale_graph, "setsar=1"]
    vf.extend(clean_post if clean_hd else color_filters(job, ai_enabled=ai_enabled))
    # Professional color is applied to the foreground before captions.
    vf.extend(pro_filters(job))
    # Keep Video2X's input ungraded; color is added once after AI.
    if not ai_enabled:
        vf.extend(vivid_filters(job))
    fps_convert = fps_choice != "source" and rife_multiplier == 1 and not optical and not detail_requested and not video2x_native
    if fps_convert and not fast:
        vf.append(f"fps={int(fps)}")
    caption_count = 0
    ass = out / "subtitles.ass"
    # Avoid carrying a stale overlay into a rerender of the same job.
    ass.unlink(missing_ok=True)
    if bool(job.get("captions", True)):
        ui_phase("captions","Подготовка субтитров")
        ass, caption_count = _make_subtitles(
            source, start, end, out,
            canvas_w if blur_enabled else (target_w if detail_requested else render_w),
            canvas_h if blur_enabled else (target_h if detail_requested else render_h),
            str(job.get("caption_style") or "bold"),
            int(job.get("caption_position", 78)),
            str(job.get("whisper_model") or "medium"),
            str(job.get("speech_language") or "ru"),
            float(job.get("caption_offset", 0)),
            str(job.get("speech_engine") or "local"),
            int(job.get("caption_words", 3)),
            job.get("caption_no_punctuation", False),
            int(job.get("caption_size_percent", 100)),
            str(job.get("caption_case") or "lower"),
            str(job.get("caption_font") or ""),
            job.get("caption_censor", True) is True,
        )
    dialogue_count = caption_count
    title_added = False
    if job.get("title_enabled") is True and str(job.get("title_text") or "").strip():
        title_font_family = ""
        title_font = str(job.get("title_font") or "")
        title_style, _ = validate_caption_style(str(job.get("title_style") or "bold"),78)
        if title_font:
            from film_fonts import ensure_font
            import shutil
            font_file,title_font_family=ensure_font(title_font,bool(STYLES[title_style]["bold"]))
            font_dir=out / "caption_fonts"
            font_dir.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(font_file,font_dir / font_file.name)
        title_added=append_title(ass,
            canvas_w if blur_enabled else (target_w if detail_requested else render_w),
            canvas_h if blur_enabled else (target_h if detail_requested else render_h),
            duration,job,title_font_family)
        if title_added:
            caption_count += 1
            print("[title] Static text overlay prepared for final MP4.",flush=True)
    compose_inline = blur_enabled and not ai_enabled and not detail_requested
    # Leave AI intermediates unrestricted. If a separate canvas pass is
    # expected, apply the delivery bitrate there instead of compressing twice.
    separate_canvas = blur_enabled and not compose_inline and (
        (target_w, target_h) != (canvas_w, canvas_h) or caption_count > 0)
    final_kbps = None if separate_canvas else delivery_kbps
    if compose_inline and (render_w, render_h) != (canvas_w, canvas_h):
        vf.append(blur_canvas_filter(render_w, render_h, canvas_w, canvas_h, job.get("blur_strength", 35)))
    # In fast mode denoise, LUT, scaling and blur run at source FPS; only
    # the final rate conversion and captions run at the delivery FPS.
    if fps_convert and fast:
        vf.append(f"fps={int(fps)}")
    if caption_count and not detail_requested and not ai_enabled and (not blur_enabled or compose_inline):
        vf.append(_ass_filter(ass))
    vf.append("format=yuv420p")
    beauty_stats = {}
    beauty_source = out / "beauty_source.mp4"
    if beauty_enabled:
        ui_phase("beauty","Ретушь лиц и сглаживание кожи","CPU · OpenCV")
        beauty_started=time.monotonic()
        beauty_source, beauty_stats = beauty_process_clip(
            source, beauty_source, FFMPEG, start, duration,
            metadata["fps"], iw, ih, beauty_opts,
            OUT / "film_models", report=progress, use_gpu=turbo,
        )
        print(f"[timing] Face Beauty: {time.monotonic()-beauty_started:.1f} s",flush=True)
    progress("Рендер Ultra HD / плавность", 61)
    prepared = out / "film_prepared.mp4" if (ai_enabled or detail_requested) else dest
    if beauty_enabled:
        # Video comes from the retouched excerpt (timestamps start at zero).
        # Audio comes from the original full episode at the selected timestamp.
        # No second beauty pass is applied to optical-flow generated frames.
        input_args = [
            "-i", str(beauty_source),
            "-ss", str(start), "-i", str(source),
            "-t", str(duration), "-map", "0:v:0", "-map", "1:a:0?",
        ]
    else:
        input_args = ["-ss", str(start), "-i", str(source), "-t", str(duration)]
    cmd = [
        FFMPEG, "-hide_banner", "-y", "-nostdin",
        *(["-filter_threads", "4", "-filter_complex_threads", "4"] if fast else
          (["-filter_threads", "4" if turbo else "2"] if clean_hd else [])), *input_args,
        "-vf", ",".join(vf),
        "-c:v", "libx264", "-preset", "medium" if clean_hd else "slow",
        *(["-threads:v", "6", "-x264-params", "rc-lookahead=20"] if clean_hd else []),
        "-crf", "12" if detail_requested else ("15" if clean_hd else "16"),
        "-c:a", "aac", "-b:a", "256k",
        "-movflags", "+faststart", str(prepared),
    ]
    motion_temp = out / "motion_native.mkv"
    motion_gpu_dir = None
    try:
        if optical and not ai_enabled and not detail_requested:
            # Keep expensive native motion estimation separate from scaling,
            # LUT, blur composition and libass. Lossless FFV1 preserves detail.
            motion_filter = optical_motion_filter(metadata["fps"], fps, True, False)
            split = vf.index(motion_filter)
            first_filters = vf[:split] + ["format=yuv420p", motion_filter,
                                          "tpad=stop_mode=clone:stop_duration=0.25"]
            first_cmd = [
                FFMPEG, "-hide_banner", "-y", "-nostdin", "-filter_threads", "1",
                *(["-i",str(beauty_source)] if beauty_enabled else ["-ss",str(start),"-i",str(source)]),
                "-t", str(duration), "-map", "0:v:0", "-an", "-vf", ",".join(first_filters),
                "-c:v", "ffv1", "-level", "3", "-slices", "4",
                "-threads:v", "4" if turbo else "2", str(motion_temp),
            ]
            motion_started=time.monotonic()
            motion_result = motion_temp
            gpu_success = False
            multiplier = turbo_rife_multiplier(metadata["fps"], fps) if turbo else 1
            if turbo and multiplier == 1:
                print("[motion] Exact-cadence HQ CPU interpolation: RIFE multiplier does not match delivery FPS.",flush=True)
            if multiplier > 1:
                gpu_stage_started = False
                try:
                    exe = require_video2x("off", multiplier)
                    video2x_select_device(exe, video2x_resources_root(exe))
                    motion_gpu_dir = tempfile.TemporaryDirectory(prefix="motion_rife_", dir=out)
                    gpu_folder = Path(motion_gpu_dir.name)
                    gpu_input = gpu_folder / "native.mkv"
                    gpu_prep = list(first_cmd)
                    gpu_prep[gpu_prep.index("-vf") + 1] = ",".join(vf[:split] + ["format=yuv420p"])
                    gpu_prep[-1] = str(gpu_input)
                    ui_phase("motion_prepare", "Подготовка кадров для RIFE", "CPU")
                    gpu_stage_started = True
                    encode_resilient(gpu_prep, duration, progress_start=62, progress_span=4,
                                     stage="Подготовка кадров для RIFE")
                    native_info = probe(gpu_input)
                    # Smoke test the exact crop/codec/rate on this GPU before
                    # investing minutes in the entire clip. Keep short clips
                    # single-pass, and don't test with a different resolution.
                    if duration > 12:
                        ui_phase("motion_test", "Проверка RIFE на 3 секундах", "GPU · Vulkan")
                        sample = gpu_folder / "sample.mkv"
                        run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-nostdin",
                             "-i", str(gpu_input), "-t", "3", "-map", "0:v:0",
                             "-an", "-c:v", "copy", str(sample)],timeout=30)
                        sample_result = run_video2x(
                            sample, gpu_folder / "sample_result", "off", multiplier,
                            cw, ch, timeout_seconds=60, ffprobe=FFPROBE, verify_output=True)
                        sample_info=probe(sample_result)
                        if (sample_info["width"],sample_info["height"]) != (native_info["width"],native_info["height"]):
                            raise RuntimeError("RIFE: тест изменил размер исходного кадра.")
                        if sample_info["fps"] < fps-.5:
                            raise RuntimeError("RIFE: тест не достиг требуемого FPS.")
                    ui_phase("motion", f"Интерполяция RIFE {multiplier}× → {int(fps)} FPS", "GPU · Vulkan")
                    candidate = run_video2x(
                        gpu_input, gpu_folder, "off", multiplier, cw, ch,
                        report=lambda message, pct: progress(message, min(78, max(66, int(pct)))),
                        ffprobe=FFPROBE, verify_output=True,
                    )
                    info = probe(candidate)
                    if ((info["width"], info["height"]) != (native_info["width"], native_info["height"])
                            or info["fps"] < fps - 0.5
                            or abs(info["duration"] - native_info["duration"]) > max(0.5, 4 / metadata["fps"])):
                        raise RuntimeError(f"RIFE: {info['width']}x{info['height']}, {info['fps']:.3f} FPS, {info['duration']:.3f}s; expected {cw}x{ch}, {fps} FPS, {duration:.3f}s.")
                    motion_result = candidate
                    gpu_success = True
                    print("[motion] GPU RIFE completed; normalize to requested FPS before captions.", flush=True)
                except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
                    if gpu_stage_started:
                        ui_event("phase_error", message=str(exc)[-500:])
                    print("[motion] GPU RIFE unavailable; retry real CPU interpolation: " + str(exc)[-500:], flush=True)
            if not gpu_success:
                ui_phase("motion", f"Максимальная плавность · точные {int(fps)} FPS", "CPU · HQ motion")
                progress(f"Этап 1/2: плавность {int(fps)} FPS на исходном разрешении", 62)
                # The bundled compatible build avoids repeating the known
                # Windows FFmpeg 9.0 native motion crash when available.
                alternate = OUT / "film_tools" / "ffmpeg-8.0.1" / "ffmpeg.exe"
                if os.name == "nt" and alternate.is_file():
                    first_cmd[0] = str(alternate)
                try:
                    encode_resilient(first_cmd, duration, progress_start=62, progress_span=17, stage="Этап 1/2: интерполяция движения")
                except RuntimeError as exc:
                    if not is_access_violation(exc):
                        raise
                    print("[motion] Native crash; retrying with simpler motion compensation (still real interpolation).", flush=True)
                    first_filters[-2] = (
                        f"minterpolate=fps={int(fps)}:mi_mode=mci:mc_mode=obmc:"
                        "me_mode=bilat:vsbmc=0:scd=fdiff:scd_threshold=10"
                    )
                    first_cmd[first_cmd.index("-vf") + 1] = ",".join(first_filters)
                    encode_resilient(first_cmd, duration, progress_start=62, progress_span=17, stage="Этап 1/2: интерполяция движения")
            print(f"[timing] Native motion interpolation: {time.monotonic()-motion_started:.1f} s",flush=True)
            ui_phase("export","Цвет, субтитры и кодирование MP4")
            final_started=time.monotonic()
            progress("Этап 2/2: апскейл, цвет и субтитры", 79)
            final_filters = vf[split+1:]
            if gpu_success:
                final_filters = ["tpad=stop_mode=clone:stop_duration=0.25", f"fps={int(fps)}"] + final_filters
            cmd = [
                FFMPEG, "-hide_banner", "-y", "-nostdin",
                "-filter_threads", "4" if turbo else "1",
                "-filter_complex_threads", "4" if turbo else "1",
                "-i", str(motion_result), "-ss", str(start), "-i", str(source),
                "-t", str(duration), "-map", "0:v:0", "-map", "1:a:0?",
                "-vf", ",".join(final_filters),
                "-c:v", "libx264", "-preset", "medium", "-threads:v", "6",
                "-x264-params", "rc-lookahead=20", "-crf", "15",
                "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart",
                str(prepared),
            ]
            encode_accelerated(cmd, duration, turbo=turbo, delivery_kbps=final_kbps, progress_start=79, progress_span=19,
                               stage="Этап 2/2: цвет, субтитры и MP4")
            print(f"[timing] Final export: {time.monotonic()-final_started:.1f} s",flush=True)
        else:
            ui_phase("prepare" if ai_enabled or detail_requested else "export",
                     "Подготовка видео для нейросети" if ai_enabled or detail_requested else "Обработка изображения и кодирование MP4")
            final_started=time.monotonic()
            encode_accelerated(
                cmd, duration, turbo=turbo, delivery_kbps=final_kbps if prepared == dest else None,
                timeout=10800, progress_start=62,
                progress_span=9 if (ai_enabled or detail_requested) else 36,
            )
            print(f"[timing] FFmpeg export: {time.monotonic()-final_started:.1f} s",flush=True)
    finally:
        motion_temp.unlink(missing_ok=True)
        if motion_gpu_dir is not None:
            motion_gpu_dir.cleanup()
        if beauty_enabled:
            beauty_source.unlink(missing_ok=True)
    video2x_warning = ""
    ai_succeeded = False
    detail_warning = ""
    detail_succeeded = False
    if ai_enabled:
        ui_phase("ai","Улучшение качества Video2X","GPU · Vulkan")
        progress("Запускаю Video2X (на видеокарте Vulkan)", 72)
        enhanced = prepared
        try:
            enhanced = run_video2x(
                prepared, out, ai_model, rife_multiplier,
                target_w, target_h, report=progress, ffprobe=FFPROBE,
            )
            ai_succeeded = True
        except Exception as err:
            if job.get("video2x_only") is True:
                raise RuntimeError("Video2X не завершил AI-обработку: " + str(err)[:700]) from err
            video2x_warning = (
                "Video2X не завершился, готовый клип будет экспортирован "
                "обычным FFmpeg (без AI-улучшения и RIFE): " + str(err)[:400]
            )
            print("[video2x] WARNING: " + video2x_warning, flush=True)
            # This is a legitimate finished video with face crop, captions
            # and color grading. Do not discard it when Vulkan gets stuck.
            enhanced = prepared
            progress("Video2X недоступен; сохраняю обычный MP4", 88)
        enhanced_info = probe(enhanced)
        final_filters = []
        if enhanced_info["width"] != target_w or enhanced_info["height"] != target_h:
            final_filters.append(f"scale={target_w}:{target_h}:flags=lanczos")
        if fps_choice != "source" and abs(enhanced_info["fps"] - float(fps_choice)) > 0.4:
            # If RIFE failed or returned an unexpected rate, still deliver
            # motion-interpolated frames when the user asked for 60 FPS.
            # In the old code this unconditionally duplicated source frames.
            target_fps = int(fps_choice)
            interpolator = optical_motion_filter(
                enhanced_info["fps"], target_fps,
                bool(job.get("optical_flow", False)) or (
                    rife_multiplier > 1 and not ai_succeeded
                ), turbo=False
            )
            final_filters.append(interpolator or f"fps={target_fps}")
            if interpolator:
                print(f"[motion] Post-Video2X FFmpeg motion interpolation {enhanced_info['fps']:.2f} → {target_fps} FPS.", flush=True)
        if job.get("video2x_only") is True:
            # Cover the decoder/interpolator's short end-of-stream delay,
            # then constrain the output to the original clip duration.
            final_filters.append("tpad=stop_mode=clone:stop_duration=0.25")
        final_filters.extend(vivid_filters(job))
        if job.get("vivid_enabled") is True:
            print("[vivid] Color and skin-tone lift applied after Video2X.",flush=True)
        if caption_count and not blur_enabled:
            final_filters.append(_ass_filter(ass))
        if final_filters or job.get("video2x_only") is True or final_kbps is not None:
            ui_phase("export","Финальный экспорт MP4")
            progress("Финальный экспорт MP4", 90)
            normalize_cmd = [
                FFMPEG, "-hide_banner", "-y", "-nostdin", "-i", str(enhanced),
                "-i", str(prepared),
                "-map", "0:v:0", "-map", "1:a:0?", "-t", str(duration),
                "-vf", ",".join(final_filters + ["setsar=1", "format=yuv420p"]),
                "-c:v", "libx264", "-preset", "slow", "-crf", "15",
                "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", str(dest),
            ]
            encode_accelerated(
                normalize_cmd, duration, turbo=turbo, delivery_kbps=final_kbps, timeout=10800,
                progress_start=90, progress_span=8,
            )
        else:
            enhanced.replace(dest)
        # Do not let old video intermediates fill up the user's disk.
        for intermediate in (
            prepared, out / "video2x_upscaled.mp4", out / "video2x_rife.mp4",
        ):
            if intermediate != dest:
                intermediate.unlink(missing_ok=True)
    elif detail_requested:
        # Genuine model inference runs on the source frame rate and before
        # optical-flow frame synthesis. Otherwise 30→60 FPS doubles the
        # number of expensive GPU frames and can harm temporal consistency.
        # ASS captions are added ONLY after the neural stage so letters are
        # pixel-sharp and untouched by the upscaler.
        detail_model = str(job.get("ai_detail_model") or "realesrgan-x4plus")
        detail_tile = int(job.get("ai_detail_tile", 64))
        print(
            f"[detail] Model={detail_model}, tile={detail_tile}, jobs={speed_jobs(detail_speed)}, strength={detail_strength:.0f}%, "
            f"source FPS={metadata['fps']:.3f}; "
            "AI -> motion interpolation -> subtitles.",
            flush=True,
        )
        ui_phase("ai","Нейросетевое восстановление деталей","GPU · Vulkan")
        progress("AI Detail Restore: восстанавливаю исходные кадры нейросетью", 72)
        processed = prepared
        try:
            processed = run_neural_detail_restore(
                prepared, out, FFMPEG, duration, probe(prepared)["fps"],
                report=progress, crop_width=cw, crop_height=ch,
                target_width=target_w, target_height=target_h,
                tile=detail_tile, model=detail_model,
                strength=detail_strength, speed=detail_speed,
            )
            detail_succeeded = True
            print("[detail] Neural frame restoration completed.", flush=True)
        except Exception as error:
            detail_warning = (
                "Real-ESRGAN не завершился; сохраняю обычное "
                "видео с 60 FPS и субтитрами: " + str(error)[:350]
            )
            print("[detail] WARNING: " + detail_warning, flush=True)
            progress("Нейросеть недоступна — завершаю экспорт через FFmpeg", 89)

        processed_info = probe(processed)
        finish_filters = ai_detail_finish_filters(
            processed_info["fps"],
            None if fps_choice == "source" else float(fps),
            optical,
            ass if caption_count and not blur_enabled else None,
        )
        if (processed_info["width"], processed_info["height"]) != (target_w, target_h):
            # A neural failure must still export at the selected delivery size.
            finish_filters.insert(0, f"scale={target_w}:{target_h}:flags=lanczos")
        if any(f.startswith("minterpolate") for f in finish_filters):
            print(
                f"[motion] Post-AI motion-compensated interpolation "
                f"{processed_info['fps']:.2f} -> {fps} FPS.",
                flush=True,
            )

        ui_phase("export","Финальный экспорт MP4")
        progress("Собираю финальный MP4: плавность, звук, чёткие субтитры", 90)
        finish_command = [
            FFMPEG, "-hide_banner", "-y", "-nostdin",
            "-i", str(processed), "-vf", ",".join(finish_filters),
            "-c:v", "libx264", "-preset", "slow", "-crf", "16",
            "-c:a", "copy", "-movflags", "+faststart", str(dest),
        ]
        # Do not delete the prepared fallback until final MP4 is written.
        encode_accelerated(
            finish_command, duration, turbo=turbo, delivery_kbps=final_kbps, timeout=10800,
            progress_start=90, progress_span=8,
        )
        for intermediate in (prepared, out / "ai_detail_restored.mp4"):
            if intermediate != dest:
                intermediate.unlink(missing_ok=True)
    if not dest.is_file() or dest.stat().st_size < 100_000:
        raise RuntimeError("Файл рендера не создан.")
    finished = probe(dest)
    if blur_enabled and not compose_inline:
        needs_canvas = (finished["width"], finished["height"]) != (canvas_w, canvas_h)
        if needs_canvas or caption_count:
            ui_phase("canvas","Размытый фон и оформление")
            progress("Заполняю поля размытым видео", 98)
            canvas_output = out / "film_canvas.mp4"
            graph = blur_canvas_filter(finished["width"], finished["height"], canvas_w, canvas_h,
                                       job.get("blur_strength", 35)) if needs_canvas else "setsar=1"
            if caption_count:
                graph += "," + _ass_filter(ass)
            encode_accelerated([
                FFMPEG, "-hide_banner", "-y", "-nostdin", "-filter_complex_threads", "4" if turbo else "1", "-i", str(dest),
                "-vf", graph, "-c:v", "libx264", "-preset", "medium", "-crf", "15",
                "-c:a", "copy", "-movflags", "+faststart", str(canvas_output),
            ], duration, turbo=turbo, delivery_kbps=delivery_kbps, progress_start=98, progress_span=1)
            canvas_output.replace(dest)
            finished = probe(dest)
    ui_phase("verify","Проверка и сохранение готового ролика")
    expected_dimensions = (canvas_w, canvas_h) if blur_enabled else (target_w, target_h)
    if (finished["width"], finished["height"]) != expected_dimensions:
        raise RuntimeError("Итоговое разрешение не соответствует выбранному формату.")
    if fps_choice != "source" and abs(finished["fps"] - float(fps_choice)) > .5:
        raise RuntimeError("Итоговый FPS не соответствует настройкам.")
    if abs(finished["duration"] - duration) > .85:
        raise RuntimeError("Итоговый файл неполный: длительность не совпадает с выбранным отрезком.")
    # Some delivery branches or encoder builds can overshoot the requested
    # size. Re-encode only the already finished MP4, never repeat expensive
    # motion interpolation, retouch, color, or subtitle generation.
    size_limit=delivery_size_limit(delivery_kbps,duration)
    if dest.stat().st_size>size_limit:
        print(f"[export] Size {dest.stat().st_size/1e6:.1f} MB exceeds budget {size_limit/1e6:.1f} MB; correcting final encode only.",flush=True)
        ui_phase("size","Ограничение размера готового MP4","CPU · H.264")
        compacted=out/"final_size_checked.mp4"
        try:
            # ABR with a tight VBV cap; source already contains all effects.
            command=[FFMPEG,"-hide_banner","-y","-nostdin","-i",str(dest),
                     "-map","0:v:0","-map","0:a:0?","-c:v","libx264","-preset","fast",
                     "-b:v",f"{delivery_kbps}k","-maxrate",f"{delivery_kbps}k",
                     "-bufsize",f"{delivery_kbps}k","-pix_fmt","yuv420p",
                     "-c:a","aac","-b:a","192k","-movflags","+faststart",str(compacted)]
            encode_resilient(command,duration,progress_start=98,progress_span=1,timeout=10800)
            checked=probe(compacted)
            if ((checked["width"],checked["height"])!=expected_dimensions
                    or abs(checked["fps"]-finished["fps"])>.1
                    or abs(checked["duration"]-duration)>.85
                    or compacted.stat().st_size>size_limit):
                raise RuntimeError("Не удалось подтвердить размер или параметры сжатого MP4. Исходный результат сохранён.")
            compacted.replace(dest)
            finished=checked
        finally:
            compacted.unlink(missing_ok=True)
        ui_phase("verify","Проверка и сохранение готового ролика")
    print(f"[export] Final MP4: {dest.stat().st_size/1e6:.1f} MB; size budget {size_limit/1e6:.1f} MB.",flush=True)
    from film_exports import publish_final
    export_name = publish_final(dest, OUT / "film_exports", job, start, end)
    (out / "export_name.txt").write_text(export_name, encoding="utf-8")
    print("[export] " + str(OUT / "film_exports" / export_name), flush=True)
    progress("Клип готов", 100)
    return {
        "ok": True, "id": job_id, "file": "final.mp4",
        "export_name": export_name,
        "export_bitrate": bitrate_profile, "target_video_kbps": delivery_kbps,
        "size_bytes": dest.stat().st_size,
        "width": finished["width"], "height": finished["height"],
        "fps": finished["fps"],
        "source_resolution": str(iw) + "x" + str(ih),
        "captions": dialogue_count, "title_added":title_added, "tracked_samples": len(centres),
        "optical_flow": optical,
        "face_beauty": {
            "enabled": beauty_enabled and beauty_opts["beauty"],
            "smart_colors": beauty_enabled and beauty_opts["smart"],
            "frames": beauty_stats.get("frames", 0),
            "detected_face_regions": beauty_stats.get("faces_detected_frames", 0),
            "frames_with_faces": beauty_stats.get("frames_with_faces",0),
            "frames_retouched":beauty_stats.get("frames_retouched",0),
            "retouched_regions":beauty_stats.get("retouched_regions",0),
            "engine": "OpenCV skin mask / CLAHE",
            "opencl_bilateral_used": beauty_stats.get("opencl_bilateral_used",False),
            "opencl_device": beauty_stats.get("opencl_device",""),
        },
        "detail_restore": {
            "enabled": detail_succeeded, "requested": detail_requested,
            "engine": "Real-ESRGAN NCNN Vulkan",
            "model": str(job.get("ai_detail_model") or "realesrgan-x4plus") if detail_requested else "off",
            "strength": detail_strength if detail_requested else 0,
            "warning": detail_warning,
        },
        "video2x": {
            "enabled": ai_succeeded, "requested": ai_enabled,
            "upscale": ai_model if ai_succeeded else "off",
            "rife_multiplier": rife_multiplier if ai_succeeded else 1,
            "warning": video2x_warning,
        },
    }


def main():
    if len(sys.argv) != 3:
        raise SystemExit("Usage: film_render.py job.json result.json")
    job = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    destination = Path(sys.argv[2])
    try:
        result = render(job)
        destination.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False), flush=True)
    except Exception as exc:
        traceback.print_exc()
        destination.write_text(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), encoding="utf-8")
        raise


if __name__ == "__main__":
    main()
